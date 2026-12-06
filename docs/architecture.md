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

Using `habluetooth.usage.install_multiple_bleak_catcher()` together with `bleak_esphome.connect_scanner(...)` lets `whiskerless`'s unmodified `scan()` and `provision_robot()` run transparently over the proxy — preserving every upstream guard (`_assert_lr4`, `_verify_wifi`, chunk size 100 B, topic write, CA + device identity staging, APPLY + REBOOT).

---

## 4. Multi-Cat Attribution (Replacing Whisker's Cloud Classifier)

Whisker's cloud attributes a visit (`Cat A` vs `Cat B`) server-side; the local LR4 firmware emits an undifferentiated `pet_weight` float and `cat_visit` event.

Because weight varies within ~0.1–0.3 lb per visit while litter shifts, a reliable local classifier uses:

1. **Minimum Weight Separation + Deadband:** Assign visit to Cat A if `abs(w - baseline_A) < tol` and closer to `baseline_A` than `baseline_B` by at least a margin (e.g., `0.4 lb`), otherwise mark `"Ambiguous"` / `"Uncertain"`.
2. **Optional Room Sensor Cross-Check:** If a camera or smart feeder in the same room reports recent `cat_X_last_seen` within the visit window, boost confidence cleanly without hiding manual corrections.
3. **HA Storage / Helpers:** Expose `last_attributed_cat`, per-cat `visits_today` counter (reset at midnight), and `rolling_weight` template/automation helpers — completely local inside Home Assistant.
