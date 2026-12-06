# Architecture

## 1. Dual-MCU Hardware Split (Why BLE Setup Gives Permanent Wi-Fi Control)

Inside the Litter-Robot 4, two processors split responsibilities:

1. **ESP32-series Wi-Fi/BLE SoC** (network brain): runs Wi-Fi, BLE provisioning (ESP-IDF Protocomm), TLS + MQTT (`:8883`), OTA orchestration, and bridges register frames over UART to the mainboard.
2. **Mainboard MCU** (`PIC18F47Q43`, or `STM32` on newer post-Feb 2026 `LR4S*` revisions): drives the globe motor, hall/pinch/cat weight/bonnet/ToF laser sensors, LEDs, control panel, and LitterHopper.

Unlike cloud-only appliances that hardcode an HTTP DNS name (`*.aerogarden.com`) or pin certs inside unmodifiable binary config without a provisioning path, the Litter-Robot 4 stores its MQTT broker host, topic prefixes, trusted Root CA, and client cert/key in **NVS flash** written over ESP-IDF **Protocomm BLE** during Whisker app onboarding.

Because [`whiskerless`](https://github.com/SisyphusMD/whiskerless) writes directly to those same Protocomm GATT characteristics:

- **One-time BLE only:** Once re-provisioned, the LR4 connects natively over Wi-Fi + TLS MQTT to your local Mosquitto broker forever (survives reboots and power cycles).
- **No DNS hacks required:** The broker host is updated cleanly in NVS.
- **No custom firmware risk:** Both factory MCUs keep their signed Whisker firmware; firmware self-checks and safety interlocks remain intact.
- **Instant cloud rollback:** Holding `Connect` for ~3 seconds and onboarding again in the official Whisker app overwrites NVS back to Amazon Root CA + AWS IoT endpoints + a new Whisker device cert.

---

## 2. Home Assistant OS `core_mosquitto` (`8883` mTLS) Integration

The LR4 firmware hardcodes port **`8883`** and has **no MQTT username/password support** — it only authenticates via X.509 client certificates (`mTLS`).

At the same time, Home Assistant, Zigbee2MQTT, and other LAN clients typically use authenticated port **`1883`** with `go-auth.so`.

### Verified HAOS `core_mosquitto` (`7.1.3` / `mosquitto 2.1.2`) Configuration

When `core_mosquitto` reports `SSL is not enabled` on startup (empty `/ssl` directory, port `8883/tcp` already mapped to `8883`):

1. Place **only** public/broker certs on the HAOS host — **never copy `ca/ca.key` off your provisioning machine**:
   - `/ssl/whiskerless/ca.crt` (`0644 root:root`)
   - `/ssl/whiskerless/server.crt` (`0644 root:root`, must list broker IP/hostname in SANs)
   - `/ssl/whiskerless/server.key` (`0600 root:root`)
2. Add `/share/mosquitto/whiskerless.conf`:
   ```conf
   # Included by core_mosquitto when customize.active is true
   listener 8883
   cafile /ssl/whiskerless/ca.crt
   certfile /ssl/whiskerless/server.crt
   keyfile /ssl/whiskerless/server.key
   require_certificate true
   use_identity_as_username true
   ```
3. Set `customize.active: true` (keeping `customize.folder: "mosquitto"`, `require_certificate: false`, and existing `logins` intact!) and restart `core_mosquitto`.

### Empirical Findings (`go-auth.so` + `mosquitto 2.1.2`)

Tested live against HAOS `core_mosquitto` `7.1.3`:

- **Separate auth untouched:** `1883` clients (`zigbee2mqtt`, `homeassistant`, `addons`, etc.) stay on their existing authenticated listener with zero disruption.
- **Unauthenticated TLS rejected:** Connecting to `:8883` with `ca.crt` and no client certificate fails TLS handshake with `TLSV13_ALERT_CERTIFICATE_REQUIRED` (`peer did not return a certificate`).
- **Mutual TLS works end-to-end with `go-auth.so`:** A client presenting a cert signed by `ca.crt` negotiates TLSv1.3 (`use_identity_as_username true` sets username = cert CN, e.g. the robot serial) and both **PUBLISH** (`whiskerless/setup-check` → received immediately by HA on `1883`) and **SUBSCRIBE** (`prod/LR4/<SERIAL>/command` ← published from HA) succeed without modifying `go-auth` ACL files.
- **Do not duplicate `client_id`:** Because Mosquitto kicks an existing session sharing a `client_id`, diagnostic scripts must never connect with a robot's `<SERIAL>` as their MQTT `client_id`.

---

## 3. ESPHome Bluetooth Proxy Provisioning

When Home Assistant's server lives in another room (or inside a VM without a USB Bluetooth adapter), an **ESPHome Bluetooth Proxy** already positioned near the litter box can perform the one-time BLE provisioning over the LAN using `aioesphomeapi` + `bleak-esphome` + `habluetooth`.

### Critical Operational Constraint: Single BLE Subscriber Slot

ESPHome's `bluetooth_proxy` component allows only **one** active client subscribed to raw BLE advertisements (`subscribe_bluetooth_le_raw_advertisements`) at a time:

- Under normal operation, **Home Assistant's own `esphome` integration holds that single slot** to forward BLE advertisements and GATT proxy connections for other room devices.
- Connecting directly with `APIClient.device_info()` (read-only metadata) works concurrently alongside HA, **but** starting a scanner/provision session while HA holds the slot will be silently rejected by the proxy.

**Safe Provisioning Workflow:**
1. Note the proxy's HA `esphome` config entry, IP (`PROXY_HOST`), and Noise PSK (`ESPHOME_PROXY_PSK`).
2. Temporarily **disable** only that proxy's `esphome` config entry in Home Assistant (takes effect immediately; keep idle proxy reboots off if other active BLE devices depend on it, or pick an hour when room BLE devices are idle).
3. Put the LR4 into pairing mode (`Connect` 3s → blinking yellow) and run `scripts/provision_via_proxy.py`.
4. Immediately **re-enable** the proxy's `esphome` config entry in HA so Home Assistant reclaims its scanner slot.

Using `habluetooth.usage.install_multiple_bleak_catcher()` together with `bleak_esphome.connect_scanner(...)` — and initializing the remote proxy scanner via `client_data.scanner.async_setup()` + `manager.async_register_scanner(client_data.scanner)` (without `connection_slots` for `EsphomeScanner`) — lets `whiskerless`'s unmodified `scan()` and `provision_robot()` run cleanly over the proxy with `MTU=500`, preserving every upstream guard (`_assert_lr4`, `_verify_wifi`, chunk size 100 B, topic write, CA + device identity staging, APPLY + REBOOT).

---

## 4. Multi-Cat Attribution (Replacing Whisker's Cloud Classifier)

Whisker's cloud attributes a visit (`Cat A` vs `Cat B`) server-side; the local LR4 firmware emits an undifferentiated `pet_weight` float and `cat_visit` event (`event.<PREFIX>_last_cat_visit`).

Because weight varies within ~0.1–0.3 lb per visit while litter shifts, our local Home Assistant automation pattern uses:

1. **Event Trigger on Real Visit Completion:** Trigger when `event.<PREFIX>_last_cat_visit` updates (and ignore `unavailable`/`unknown` transitions) alongside `sensor.<PREFIX>_pet_weight`.
2. **Minimum Weight Separation + Deadband:** Assign visit to `Cat A` or `Cat B` only when the reading is within tolerance of one cat's `input_number.<cat>_litter_weight` and separated from the other cat's baseline by at least `0.35–0.4 lb` (an exponential moving average updates the winning cat's baseline gently while leaving ambiguous visits unattributed).
3. **Per-Cat Daily Counters + Midnight Reset:** Increment `counter.<cat>_litter_visits_today` per attributed visit and reset all counters cleanly at `00:00:00` local time via a dedicated `time` automation.

---

## 5. Notifications Architecture (Critical & Category-Gated)

Home Assistant receives structured local alert events from `whiskerless` (`whiskerless/alerts.py`) on the internal event bus (`event_type: whiskerless_alert`), carrying `alert`, `severity`, `active` (`true`/`false`), `title`, `message`, `device_id`, and `entity_id`.

An automation routes these events — completely locally — to mobile push targets (`notify.mobile_app_*`) through dashboard-controlled helpers:

| Layer | Purpose | Dashboard Control |
|---|---|---|
| **Master Switch** | `input_boolean.poobot_notifications` | Enables/mutes all mobile pushes |
| **Target Selector** | `input_select.poobot_notification_target` | Routes to Phone 1, Phone 2, or Both Phones |
| **Waste Bin Full (Critical)** | `input_boolean.poobot_notify_waste_bin_critical` | `drawer_full`, `drawer_full_lockout` -> **iOS Critical Alert** (`interruption-level: critical`, volume `1.0`) + `WHISKERLESS_SILENCE` action button |
| **Faults & Offline (Urgent)** | `input_boolean.poobot_notify_faults_offline` | `globe_fault`, `bonnet_removed`, `cat_sensor_blocked`, `excess_weight`, `stuck_cycle`, `offline`, `setup_failed`, `drawer_level` -> **`time-sensitive`** push |
| **Litter & Hopper** | `input_boolean.poobot_notify_litter_hopper` | `litter_low`, `hopper_empty`, `hopper_fault`, `hopper_disconnected` |
| **Cat Visits & Weight** | `input_boolean.poobot_notify_cat_visits` | `visit` / local weight attribution |
| **Clean Cycles & Lockouts** | `input_boolean.poobot_notify_clean_cycles_lock` | `cycle_completed`, `sleep_mode`, `control_lock` |
| **Health & Maintenance** | `input_boolean.poobot_notify_health_maintenance` | Firmware updates and anomaly alerts |

When `active: false` (`cleared`) arrives for a given `alert` slug, the automation automatically sends `command: clear_notification` with `tag: poobot_<alert>` so resolved waste-full or fault alerts dismiss cleanly on mobile devices.

---

## 6. Drop-In ESPHome Upgrade Path

Once custom ESPHome firmware (`firmware.factory.bin`) is flashed onto the LR4's ESP32 (see [`docs/esphome-flashing.md`](esphome-flashing.md)), only Home Assistant's integration backend swaps (`whiskerless` -> `esphome`). `www/poobot-card.js` auto-detects both backends via explicit config or entity prefix, so all dashboard graphics, multi-cat helpers, and notification toggles keep working with minimal entity re-binding.

---

## 7. Future Unified HA Integration & Guided BLE Pairing

**Goal:** Let stock-firmware users decouple from the Whisker cloud completely from inside the Home Assistant UI — without opening the robot, installing a Python venv, or temporarily disabling ESPHome Bluetooth Proxies.

| Improvement | Current Phase 1 (CLI + Proxy) | Planned Phase 1B (Native HA Integration) |
|---|---|---|
| **Discovery** | Manual `Connect` (3s) + run CLI script | `bluetooth` matcher in `manifest.json` auto-pops a **"Discovered Litter-Robot 4"** UI card when `Connect` blinks yellow |
| **Proxy Transport** | `aioesphomeapi` + `bleak-esphome` (requires temporarily disabling proxy HA entry & supplying IP/PSK) | Native HA `bluetooth` manager (`async_ble_device_from_address` + `bleak_retry_connector`) automatically uses the highest-RSSI ESPHome proxy with zero proxy restarts |
| **PKI & Onboarding** | Local CLI CA/cert generation + manual `/ssl` + Mosquitto config | Guided UI Config Flow generates/stores local CA & device certs in HA storage, checks Mosquitto `:8883` mTLS readiness, collects Wi-Fi credentials, and flashes Protocomm over BLE (`MTU=500`, chunked cert/key upload, topic config, `APPLY + REBOOT`) |
| **Dashboard & Card** | Separate Marketplace plugin + YAML helpers | All-in-one integration serving `poobot-card.js` directly + Options Flow controls for multi-cat weight attribution and iOS Critical notifications |

Phase 1B makes stock-firmware cloud exit zero-CLI for users who never want to flash custom firmware, while keeping [`docs/esphome-flashing.md`](esphome-flashing.md) as the clean Phase 2 hardware upgrade path.
