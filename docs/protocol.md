# Litter-Robot 4 Protocol Reference

Technical reference compiled from [`SisyphusMD/whiskerless`](https://github.com/SisyphusMD/whiskerless) (`v0.2.0-rc.78`) and local hardware verification work. Items not yet exercised against our live robot after provisioning are explicitly marked in the **Verification Checklist** at the bottom.

---

## 1. BLE Provisioning Transport (ESP-IDF Protocomm)

During pairing mode (hold **Connect** ~3s until light blinks yellow):

- **GATT Service UUID:** `021a9004-0382-4aea-bff4-6b3f1c5adfb4` (matched by service UUID rather than intermittent advertised name)
- **Characteristic Resolution:** Each Protocomm endpoint is exposed as a GATT characteristic identified by its `0x2901` User Description descriptor (`request` = GATT write, `response` = GATT read-back on the same characteristic).
- **Required Endpoints:**
  - `prov-scan` (Wi-Fi AP scan from the robot's own 2.4 GHz radio)
  - `prov-config` (Wi-Fi SSID/passphrase + `ApplyConfig` + `GetStatus` join verify)
  - `mqtt-config` (broker host, command/device topics, Root CA, client cert, client key, apply)
  - `whisker-config` (`DEVICE_ID` / MAC query, `DEVICE_ID_SET` serial write, reboot)

### Proven Provisioning Order

Upstream `whiskerless` proved that skipping or reordering Wi-Fi finalization wedges MQTT topic globals on reboot. Exact order:

1. Read 6-byte device MAC from `whisker-config`
2. *(Optional)* Scan Wi-Fi via `prov-scan` (clamp page reads to `min(4, remaining)` — over-reading drops the BLE link on LR4 firmware!)
3. `DEVICE_ID_SET` with `<SERIAL>` (sets MQTT `client_id` & topic template; must precede Wi-Fi finalize)
4. `prov-config` `SetConfig` + `ApplyConfig` → poll `GetStatus` until `CONNECTED` (and RFC 1918 DHCP lease if reported within timeout; immediately catches `AUTH_ERROR = 0` or `NETWORK_NOT_FOUND`)
5. Write `mqtt-config` endpoints:
   - `HOST`: `<broker IP or hostname>` (port `8883` is compiled-in; never configurable)
   - `CLOUD_ENDPOINT` (robot subscribes): `prod/LR4/<SERIAL>/command`
   - `DEVICE_ENDPOINT` (robot publishes): `prod/LR4/<SERIAL>/activity` *(firmware derives `/state` automatically)*
6. Chunked `CERT_WRITE` (`100` bytes per write — matching the official app even when negotiated BLE MTU is larger):
   - `CERT_AWS_ROOT_CERT` ← local `ca/ca.crt`
   - `CERT_DEVICE_CERT` ← signed `<SERIAL>` client cert (in `mutual`/`supplied` auth modes)
   - `CERT_DEVICE_KEY` ← `<SERIAL>` client private key
7. `MQTT_APPLY`
8. `REBOOT`

---

## 2. Local MQTT Wire Protocol (`:8883` TLS)

| Property | Value |
|---|---|
| Transport | MQTT over TLS (`8883`, port compiled into firmware) |
| Auth | mTLS client certificate (`CN=<SERIAL>`), no username/password fields exist in firmware |
| Client ID | `<SERIAL>` |
| Robot Subscribes | `prod/LR4/<SERIAL>/command` |
| Robot Publishes | `prod/LR4/<SERIAL>/state` (full JSON state) & `prod/LR4/<SERIAL>/activity` (incremental updates + read echoes) |

### Command Payload Format (`command` topic)

```json
{
  "serial": "LR4C123456",
  "data": ["0xTTRRVVVV"]
}
```

- `serial` must match the unit's serial byte-for-byte or the command is silently dropped.
- Every element in `data` MUST be **10 characters**: literal `"0x"` + 8 uppercase/hex nibbles:
  - `TT`: **`01`** = Read register, **`02`** = Write register or invoke Macro
  - `RR`: Register or Macro opcode (`0x00`–`0xFF`)
  - `VVVV`: 16-bit big-endian payload `(HH << 8) | LL` (8-bit values sit in `LL` with `HH=00`; e.g. `0x02190064` sets night-light brightness `0x19` to `100` / `0x64`)

### Activity / Read Echo Format (`activity` topic)

Incremental updates and Read responses omit `TT` (`8` chars: `0xRRVVVV`), e.g. `0x430052` = register `0x43` (`DFILevelPercent`) = `0x52` = `82%`.

### Safe vs Unsafe Macros (`TT = 02`)

| Opcode | Purpose | Safety |
|---|---|---|
| `0xA0` | `requestState` — publishes full named state JSON to `/state` | **Safe** (read-only) |
| `0xA1` | RSSI report (`wifiRssi` on `/activity`) | **Safe** (read-only) |
| `0xA7` | Wi-Fi event report (send `0x02A70000`) | **Safe** |
| `0xA9` | ToF / laser sensor & crosstalk burst | **Safe** (read-only) |
| `0xAE` | Version report (ESP + mainboard + ToF board IDs/versions) | **Safe** (read-only) |
| `0xA3` | Unresolved / reset-adjacent macro (NOT clean cycle!) | **NEVER SEND** |
| `0xA4` | Globe-motor OTA staging | **NEVER SEND** |
| `0xAC` | Mainboard flash erase/write | **NEVER SEND** |
| `0xAD` | Hardware reset pulse | **NEVER SEND** |

### Known Action Commands via Panel Register (`0x01`)

- Clean Cycle: `0x02010201`
- Short Reset Press (clears drawer full / faults): `0x02010401`
- Empty Cycle: `0x02010801` (captured from physical press; treat carefully during live verification)
- Power Toggle: `0x02010101` (**Caution:** powering off drops Wi-Fi/MQTT and requires physical power-on at the unit)

---

## 3. Firmware Notes (`ESP 1.4.4` + `LitterHopper`)

- `SisyphusMD/whiskerless` `v0.2.0-rc.78` added **LitterHopper** telemetry & binary sensors (`hopper_connected`, `hopper_empty`, `hopper_fill`, `hopper_level`, `litter_reference`, `last_hopper_dispensed`) captured against `ESP 1.4.4`.
- `LR4S*` serials built after Feb 2026 may have either a `PIC` or `STM32` mainboard; inspect `sw_version` (`ESP: 1.4.4 / PIC: ...`) first. Units reporting `PIC: ...` match proven PIC register semantics, though `1.4.4` specific command checks remain worth logging locally after cutover.

---

## 4. Live Verification Checklist (After Step 4 Provisioning)

Once provisioned onto the local broker, record observed results in this table:

- [ ] Broker TLS log shows `<SERIAL>` connecting on `:8883` (`TLSv1.3`) and publishing to `prod/LR4/<SERIAL>/state` & `/activity`
- [ ] Macro `0x02AE0000` (version report) & `0x02A00000` (`requestState`) return matching ESP + PIC + ToF versions
- [ ] All LitterHopper entities populate accurately (`hopper_connected`, `hopper_fill`, `hopper_level`, `last_hopper_dispensed`)
- [ ] `select.poobot_night_light_mode`, `number.poobot_night_light_brightness`, and `number.poobot_clean_cycle_wait` read back identically after write
- [ ] `button.poobot_start_clean_cycle` (`0x02010201`) triggers globe clean cycle + live status updates (`cat_detected` / cleaning / dumping / leveling / idle)
- [ ] `status`, `litter_level`, and `waste_drawer_level` match real hardware state before retiring cloud `litterrobot` entry (keeping zero orphaned recorder statistics)
