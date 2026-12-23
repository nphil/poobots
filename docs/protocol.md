# Litter-Robot 4 Protocol Reference

Technical reference compiled from [`SisyphusMD/whiskerless`](https://github.com/SisyphusMD/whiskerless) (`v0.2.0-rc.78`) and local hardware verification work. Items not yet exercised against our live robot after provisioning are explicitly marked in the **Verification Checklist** at the bottom.

---

## 1. BLE Provisioning Transport (ESP-IDF Protocomm)

During pairing mode (hold **Connect** ~3s until light blinks yellow):

- **GATT Service UUID:** `b7ee1c20-dcfd-4208-8813-14845cac5212` (matched by service UUID rather than intermittent advertised name `LitterRobot4`)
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

### Settings registers

| Register | Setting | Value |
|---|---|---|
| `0x0C` | LitterHopper | `0` off, `1` on |
| `0x0E` | Panel brightness | high byte = bright room %, low byte = dark room %. Always write both |
| `0x16` | Clean cycle delay | minutes |
| `0x17` | Lock the buttons | `0` or `1` |
| `0x18`, `0x19` | Night light mode (`0` off, `1` on, `2` auto), brightness % | |
| `0x1D` | Sleep schedule days | bitmask, bit 0 = Sunday, `0x7F` = every day |
| `0x1E` to `0x2B` | Sleep and wake time per day, Sunday first | minutes after midnight. Equal times mean always asleep |

`0x0F` to `0x15` are the robot's **clock** (weekday, hour, minute, second, day, month, year). Writing a setting there silently changes the time, and with it the sleep schedule.

### Known Action Commands via Panel Register (`0x01`)

- Clean Cycle: `0x02010201`
- Short Reset Press (clears drawer full / faults): `0x02010401`
- Empty Cycle: `0x02010801` (captured from physical press; treat carefully during live verification)
- Power Toggle: `0x02010101` (**Caution:** powering off drops Wi-Fi/MQTT and requires physical power-on at the unit)

---

## 3. Firmware Notes (`ESP 1.4.4` + `LitterHopper`)

- `SisyphusMD/whiskerless` `v0.2.0-rc.78` added **LitterHopper** telemetry & binary sensors (`hopper_connected`, `hopper_empty`, `hopper_fill`, `hopper_level`, `litter_reference`, `last_hopper_dispensed`) captured against `ESP 1.4.4`.
- `LR4S*` serials built after Feb 2026 may have either a `PIC` or `STM32` mainboard; inspect `sw_version` (`ESP: 1.4.4 / PIC: ...`) first. Units reporting `PIC: ...` match proven PIC register semantics.
- Observed entity defaults on `ESP 1.4.4`:
  - `binary_sensor.<PREFIX>_hopper` (`hopper_connected`) remains `unknown` until the first LitterHopper dispense event is observed after onboarding.
  - `binary_sensor.<PREFIX>_hopper_out_of_litter` (`hopper_empty`) initializes `off` until the empty floor threshold is learned.

---

## 4. Live Verification Results (`ESP 1.4.4` on Local TLS MQTT)

Verified live against a `LR4S*` unit running `ESP 1.4.4` (`PIC` mainboard) + `SisyphusMD/whiskerless` `v0.2.0-rc.78`:

- [x] **BLE Proxy Provisioning (`MTU=500`):** `scripts/provision_via_proxy.py` completed Wi-Fi credential transfer, custom `prod/LR4/<SERIAL>` topic write, CA + device cert/key staging, and `APPLY + REBOOT` cleanly over an ESPHome Bluetooth Proxy (`BLE_PROXY` → local Wi-Fi).
- [x] **Broker mTLS (`:8883`):** `core_mosquitto` logged `<SERIAL>` connecting cleanly over **`TLSv1.2` mTLS** on `:8883` and publishing live state + activity frames. *(Unauthenticated clients on `:8883` fail TLS handshake.)*
- [x] **Initial State Query (`0x02A00000` / `button.<PREFIX>_refresh`):** Returned matching `ESP: 1.4.4 / PIC: ...` versions plus live `status: ready`, `waste_drawer_level`, `litter_level`, `clean_cycle_count`, `wi_fi_signal` (`-49` to `-51 dBm`), and `litter_reference`.
- [x] **Whiskerless Control & Sensor Entities:** Confirmed exact entity naming on `whiskerless` `v0.2.0-rc.78`: `select.<PREFIX>_night_light`, `number.<PREFIX>_night_light_brightness`, `number.<PREFIX>_clean_cycle_wait_time`, `button.<PREFIX>_clean_cycle`, `button.<PREFIX>_reset`, `button.<PREFIX>_empty_cycle`, `button.<PREFIX>_refresh`, `lock.<PREFIX>_control_lock`, `switch.<PREFIX>_sleep_mode`, `switch.<PREFIX>_hopper`, `sensor.<PREFIX>_hopper_level`.
- [x] **Alerts & Notifications:** Confirmed `whiskerless_alert` bus event contract (`WHISKERLESS_SILENCE` mobile action handling built into `whiskerless/alerts.py`).
- [x] **Zero Orphaned Statistics:** Retired legacy cloud `litterrobot` config entry, cleared stale cloud `recorder` statistics via `recorder/clear_statistics`, verified `0` orphaned statistics remain, and reloaded Spook repairs.

## 5. Additional Registers & OTA Protocols Uncovered in `ESP 1.4.4`

Direct reverse engineering of our full 8 MiB `ESP 1.4.4` dump uncovered two factory diagnostic register tables (`0x3f40a228` and `0x3f40ac24`), local AWS IoT Jobs OTA handling, and STM32 bootloader support (see [`docs/wireless-ota-re.md`](wireless-ota-re.md) for the full breakdown):

- **Direct hardware sensor & control registers (verified via `STM32H563` disassembly):** `0x03` (`Tare Scale` W), `0x04` (`Scale Ready & Tared` R — *ESP 1.4.4 misnamed as `isUSBPowerOn`*), `0x0C` (`Hopper Enable` / `0x01XX` manual dispense for `XX` s R/W), `0x36` (`PINCH_STATUS`), `0x38` (`USB Port Power` R/W — *ESP 1.4.4 misnamed as `USBFaultStatus`*), `0x39` (`USB Port Fault` R), `0x42` (`DFINumberOfCycles`), `0x45` (`DFIFullCounter`), `0x48`/`0x49`/`0x4A` (average/highest/lowest of the three waste piles in mm), `0x4C` (`Laser Dirty`), `0x4D` (`GLOBE_MOTOR_RETRACT_FAULT_STATUS`), `0x4E` (`Cycle Phase` `1..5`), `0x4F` (`Cycle Sub-Status`), `0x50` (`SYSTEM_POWER_SENSOR`, decivolts), `0x51` (`AMBIENT_SENSOR`), `0x52` (`REG_BONNET_SENSOR`), `0x53` (`REG_HALL_SENSOR`), `0x54` (`REG_GLOBE_MOTOR_AMPS`, mA), `0x55` (`Hopper Motor Current`, mA), `0x56` (`DRAWER_SENSOR`), `0x57` (`PIC_REG_WEIGHT`, decipounds), and `0x58`–`0x5A` (`TOF_SENSOR_DIST_1..3` curtain distances in mm). See [`docs/stm32h563-re.md`](stm32h563-re.md) for the complete 83-read / 26-write map.
- **Indexed calibration & MCU version registers:** `0x73`–`0x75[0..2]` (ToF 1–3 Low/Mid/High calibration regs), `0x76[0..7]` (`PIC_REG_SCALE_CAL_VALS`: Calibration Flag, Span, DAC/ADC Offset, Pounds/Bit, Total Weight, Cal Timer, ADC Res — resolving the previously unknown `0x76` "CAL flag"), `0x79`–`0x7A[0..1]` (Mainboard/Laserboard CPU Rev & Dev IDs), and `0x7E`–`0x7F[0..9]` (full Laserboard/Mainboard firmware build metadata).
- **AWS IoT Jobs OTA over local MQTT (`:8883`):** Stock `ESP 1.4.4` subscribes to `$aws/things/<SERIAL>/jobs/#` and accepts any `https://` `jobDocument.firmware` URL served with a valid public-CA certificate (`esp-x509-crt-bundle`) with no domain allowlist and no firmware signature check.
- **Secondary MCU (`LR4S` STM32) ROM Bootloader:** `ESP 1.4.4` contains an AN3155 STM32 USART bootloader updater (`whisker_st_ota_baud`, `Bootloader Initialized`, `Chip ID: 0x%X`, `Ext Erase`, `STM FLASHED`), confirming direct UART bootloader access from the ESP32 to the secondary MCU.

> [!TIP]
> Ready for hardware independence with zero disassembly? See [`docs/wireless-ota-re.md`](wireless-ota-re.md) for the wireless Stage 1 → Stage 2 ESPHome migration, or [`docs/esphome-flashing.md`](esphome-flashing.md) for wired serial flashing and WasteSense / BLE collar tag upgrades.
