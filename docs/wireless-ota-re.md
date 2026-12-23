# Litter-Robot 4 Reverse Engineering & Zero-Disassembly Wireless OTA

This document records the reverse-engineering investigation, binary findings, dead ends, and proven two-stage wireless flashing workflow used to migrate a **Litter-Robot 4 (`LR4S`, stock `ESP 1.4.4`)** to custom **ESPHome (`esphome-litter-robot`)** firmware **without opening the chassis, soldering, or attaching a USB-UART programmer**, while capturing a double-verified bit-for-bit 8 MiB stock flash backup first.

> [!IMPORTANT]
> Physical cat-safety interlocks (anti-pinch, weight/curtain pause, motor current limits) run on the separate mainboard microcontroller (PIC18F on `LR4C` / STM32 on `LR4S`), **not** on the ESP32. Replacing the ESP32 firmware preserves all factory safety interlocks.

---

## 1. Hardware & On-Chip Flash Architecture

Confirmed directly from the live `LR4S` ESP32 via read-only flash inspection:

| Property | Verified Value |
|---|---|
| SoC | Classic **ESP32** (`esp32dev`, silicon revision `3.01`), dual-core Xtensa LX6 |
| Flash | **8 MiB** SPI flash (`JEDEC 0x204017`, DIO, 40 MHz) |
| Secure Boot / Flash Encryption | **Disabled** (eFuses unblown; unsigned app images boot freely) |
| Bootloader Rollback | **Enabled** (`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE` — new OTA slots boot as `ESP_OTA_IMG_PENDING_VERIFY` and auto-revert to the previous slot on crash/reboot until marked valid) |
| Mainboard UART Link | `UART1` at `256000` baud (`8N1`), ESP32 `TX=GPIO19`, `RX=GPIO5` |
| Hidden Top-Bezel USB-A Port | **5 V / 1 A (5 W max) power-only** — no USB data lines routed to the ESP32 (cannot be used for serial flashing; power rail monitored by mainboard registers `0x04`/`0x38`) |

### Real 8 MiB `LR4S` Partition Table (`0x8000`)

| Name | Type / Subtype | Offset | Size | Purpose |
|---|---|---|---|---|
| `otadata` | data / ota | `0x00D000` | 8 KB | Active OTA slot & rollback state |
| `phy_init` | data / phy | `0x00F000` | 4 KB | RF calibration data |
| `ota_0` | app / ota_0 | `0x010000` | **2 MiB** | Stock `ESP 1.4.4` (`1,562,944 B`) |
| `ota_1` | app / ota_1 | `0x210000` | **2 MiB** | Inactive OTA slot (target for wireless Stage 1 / Stage 2) |
| `target_ota` | data / spiffs | `0x410000` | 2 MiB | Staging partition for mainboard/laserboard firmware images |
| `history` | data / spiffs | `0x610000` | 1 MiB | Event history storage |
| `provisioned` | data / spiffs | `0x710000` | 324 KB | Provisioning state & recovery metadata |
| `coredump` | data / coredump | `0x761000` | 500 KB | Crash core dumps |
| `nvs_keys` | data / nvs_keys | `0x7DE000` | 8 KB | NVS key partition |
| `nvs` | data / nvs | `0x7E0000` | 128 KB | Wi-Fi credentials, MQTT config, factory AWS certs/keys |

> [!TIP]
> **Keep the stock partition table untouched.** Full `esphome-litter-robot` firmware compiles to ~`930 KB`, leaving ~55% free inside the stock 2 MiB `ota_0`/`ota_1` slots. Keeping the stock partition table preserves bootloader auto-rollback and leaves `ota_0` (stock `1.4.4`) + factory `nvs` intact during Stage 1.

---

## 2. Stock Firmware Reverse Engineering (`ESP 1.1.84` vs `ESP 1.4.4`)

Binary analysis was performed first against the publicly archived `ESP_1_1_84_OTA.bin` (`1,513,344 B`, `v1.1.75R-6-g31ccf88-dirty`, ESP-IDF v4.4.8) using `xtensa-linux-objdump` + Python literal-pool annotation, and then verified directly against our full 8 MiB dump of `ESP 1.4.4` (`1,562,944 B` app image):

| Behavior | `ESP 1.1.84` | `ESP 1.4.4` (Verified Dump) |
|---|---|---|
| OTA Trigger Transport | AWS IoT Jobs over MQTT (`:8883`) | AWS IoT Jobs over MQTT (`:8883`) |
| HTTP/TLS Client | Raw `esp_http_client` (`cert_pem = NULL` — skipped TLS verification) | `esp_https_ota` + **`esp-x509-crt-bundle`** (Mozilla/public root CAs) |
| OTA Domain Allowlist | **None** (`jobDocument.firmware` accepts any `https://` URL) | **None** (`jobDocument.firmware` accepts any `https://` URL) |
| Software Firmware Signature Check | **None** | **None** |
| App Rollback Protection | Not enforced | **Enabled** (`App marked valid.` via `esp_ota_mark_app_valid_cancel_rollback()`) |
| OTA Failure Heap Leak | Present (`0x400df254` omitted `esp_http_client_cleanup` on error) | Fixed (`esp_https_ota` cleans up properly) |
| Task Watchdog | `esp_task_wdt_init(20, true)` (20 s timeout) | `esp_task_wdt_init(20, true)` (20 s timeout) |
| Secondary MCU OTA | PIC only | PIC + **STM32 System USART Bootloader** (`STMFirmwareVersion`, `whisker_st_ota_baud`) |

### AWS IoT Jobs OTA Flow (Local Broker)

When the robot is onboarded to a local TLS MQTT broker (such as `whiskerless` on port `8883`), the stock firmware automatically subscribes to AWS IoT Jobs topics on that same broker:

- Subscribes:
  - `$aws/things/<SERIAL>/jobs/notify-next`
  - `$aws/things/<SERIAL>/jobs/start-next/accepted`
  - `$aws/things/<SERIAL>/jobs/get/accepted`
- Publishes:
  - `$aws/things/<SERIAL>/jobs/start-next`
  - `$aws/things/<SERIAL>/jobs/<JOB_ID>/update` (`IN_PROGRESS`, `SUCCEEDED`, or `FAILED`)

When the broker delivers a `start-next/accepted` job document containing:

```json
{
  "execution": {
    "jobId": "<JOB_ID>",
    "status": "IN_PROGRESS",
    "jobDocument": {
      "operation": "esp",
      "firmware": "https://<PUBLIC_CA_HOSTNAME>:<PORT>/firmware.ota.bin"
    }
  }
}
```

the stock ESP32 performs an HTTPS GET to `jobDocument.firmware`, streams the ESP32 OTA binary into the inactive OTA partition (`ota_1`), sets the boot partition, publishes `SUCCEEDED`, and reboots into the new firmware.

### Zero-Write TLS 1.2 Verification Probe

Before ever sending an image, a zero-write byte-level TLS 1.2 probe verified what certificates `ESP 1.4.4`'s `esp-x509-crt-bundle` accepts (by requesting a client cert right after `ServerHello` so the probe terminates cleanly without flashing anything):

| Server Certificate Tested | `ESP 1.4.4` TLS Alert / Result |
|---|---|
| Self-signed certificate | Rejected (`bad_certificate`) |
| Local private CA (same CA used for MQTT `:8883`) | Rejected (`access_denied` — HTTPS OTA uses the built-in Mozilla root bundle, **not** NVS `aws_cert`) |
| Public CA cert served on mismatched IP/hostname | Rejected (`bad_certificate` — SAN/SNI checked) |
| **Valid public-CA cert (e.g., Let's Encrypt or Amazon Root CA 1) with matching LAN DNS A-record** | **Accepted cleanly in ~90 ms** |

---

## 3. What Did NOT Work (Dead Ends & Pitfalls)

Documented here so nobody repeats these traps:

1. **BLE Protocomm has no OTA endpoint:** Disassembly of the provisioning service confirmed only four Protocomm endpoints exist (`prov-scan`, `prov-config`, `mqtt-config`, `whisker-config`). BLE can configure Wi-Fi and point MQTT at a local broker, which *enables* the AWS IoT Jobs OTA path, but BLE cannot push firmware directly.
2. **Hidden USB-A port is power-only:** The USB-A port tucked under the top bezel supplies 5 V / 1 A (5 W max) for accessories only. No D+/D− lines reach the ESP32; it cannot enumerate a serial port or flash firmware.
3. **Self-signed / local CA HTTPS fails on `ESP 1.4.4`:** Unlike `ESP 1.1.84` (which passed `cert_pem = NULL`), `ESP 1.4.4` uses `esp_https_ota` with `esp-x509-crt-bundle`. Serving the OTA binary over HTTPS requires a valid certificate chained to a public root CA (such as Let's Encrypt or Amazon Root CA 1) with a temporary local DNS override pointing that hostname to your LAN HTTPS server.
4. **Unpaced 4 KB writes + active `whiskerless` polling caused a 20 s Watchdog reboot at 30.8%:** During the first Stage 1 transfer, the active `whiskerless` Home Assistant integration sent periodic `0x02A00000` (`requestState`) commands while unpaced 4 KB HTTPS writes contended on the MQTT mutex, tripping the 20 s `esp_task_wdt`.
   - **Fix:** Temporarily disable the `whiskerless` HA integration during the 10-second OTA push, and serve the firmware in **2048-byte chunks with `TCP_NODELAY` and 15 ms pacing**. Transfer completed cleanly at **102.6 KB/s in 8.92 s**.
5. **Double-read 8 MiB flash backup differed on first two reads:** Reading the full 8 MiB flash immediately after booting Stage 1 showed 63 bytes changing in `nvs` (`0x7f3000`/`0x7f4000`) and a sector flip in `otadata` (`0xe000`) between reads.
   - **Cause:** ESPHome's `safe_mode` calls `esp_ota_mark_app_valid_cancel_rollback()` at `t = 60 s` after boot, writing `otadata` once.
   - **Then:** Waiting `> 65 s` after boot gave two reads that matched bit for bit.
   - **Now:** Stage 1 never confirms itself and never writes the stock settings partition, so there is nothing to wait for. The integration reads twice and refuses a backup whose reads differ.
6. **`binary_sensor: platform: status` compile collision:** Adding ESPHome's generic `status` binary sensor in YAML collides with `esphome-litter-robot`'s `custom-status.yaml` (`id: status`). Omit `platform: status` — Home Assistant tracks ESPHome API connection availability natively.

---

## 4. Two-Stage Wireless Flashing Workflow

### Stage 1: Minimal Flash-Dumper + Full 8 MiB Backup

1. Compile a minimal ESPHome ESP-IDF (`esp32dev`, DIO, 40 MHz) Stage 1 image (~`850 KB`) containing:
   - Your Wi-Fi credentials + strong ESPHome OTA password
   - A small token-gated read-only HTTP server exposing:
     - `/info` (chip revision, flash size, partition table, running slot)
     - `/flash.bin` (streams raw `spi_flash_read` across all `8,388,608` bytes in 4 KB chunks)
     - `/boot-stock` (checks the stock image in the other slot, selects it and restarts)
     - `/unlock-ota` (after the backup is verified: confirms Stage 1 and allows the next update)
2. Temporarily disable the `whiskerless` HA integration so no MQTT polling commands arrive mid-OTA.
3. Point a temporary LAN DNS record for your public-CA-certified hostname to your local HTTPS server (`2048 B` chunks, `TCP_NODELAY`, `15 ms` pacing).
4. Publish the AWS IoT Job on your local Mosquitto broker (`$aws/things/<SERIAL>/jobs/start-next/accepted`).
5. Wait ~10 seconds for `SUCCEEDED` and reboot into `ota_1`. Remove the temporary LAN DNS record immediately afterward.
6. Pull `/flash.bin` **twice** and verify both 8 MiB files have an identical `sha256sum`. Until `/unlock-ota` is called, any restart or power cut boots the stock firmware again, and Stage 1 refuses every update, because one would overwrite the only copy of the stock firmware. Store the backup offline with `chmod 600` (it contains your factory AWS keys and NVS).

### Stage 2: Full Wi-Fi-Hardened `esphome-litter-robot` Firmware

1. Build your full `poobot.yaml` importing `esphome-litter-robot` (`packages/litter-robot4/default.yaml` + `packages/cat-tracker/weight-detection.yaml`).
   - **Security note:** Omit upstream `packages/common/default.yaml` (or override every credential) so the upstream default password never compiles into your image. Use strong unique values in a private `secrets.yaml` for API Noise encryption, OTA, fallback AP, and web UI digest auth.
2. Flash Stage 2 directly over native encrypted ESPHome OTA (`port 3232`) — ~7.5 seconds (`~930 KB` image, ~`646 KB` compressed).
3. Add the ESPHome device in Home Assistant (`Settings → Devices & Services → ESPHome`) using its API Noise encryption key.

### Wi-Fi Hardening & BLE Proxy Tradeoffs

Stock LR4 firmware was prone to Wi-Fi drops on multi-AP networks. The Stage 2 configuration hardens the Wi-Fi stack with:

```yaml
wifi:
  ssid: !secret wifi_ssid
  password: !secret wifi_password
  power_save_mode: none     # Disable 802.11 modem sleep (eliminates beacon/DTIM drops)
  fast_connect: false       # Full-channel scan on reconnect (survives AP channel changes/reboots)
  enable_rrm: true          # 802.11k Radio Resource Management (multi-AP steering)
  enable_btm: true          # 802.11v BSS Transition Management (multi-AP steering)
  reboot_timeout: 15min     # Clean retry window before soft self-recovery
```

### Verified Overnight Baseline & Active Bluetooth Proxy Benchmarks (`LR4S`, ESP32 rev 3.1, ESP-IDF 5.5.6)

1. **7-Hour Overnight Wi-Fi Baseline (pre-BLE):** Continuous `6.98 h` (`25,142 s`) uptime with **0 reboots**, **0 Wi-Fi disconnects**, **0 `unavailable` blips**, `-58.2 dBm` average RSSI (`-50` to `-65 dBm`), 3 real cat visits (`7.22`–`7.85 lb`), 3 clean cycles, and automatic LitterHopper top-up (`62%` → `71%`).
2. **Active Bluetooth Proxy Enabled (`esp32_ble_tracker: active: true` + `bluetooth_proxy: active: true`, 3 active GATT slots):**
   - Dropping `web_server:` and `captive_portal:` plus setting `logger: level: INFO` (avoiding per-BLE-packet DEBUG formatting) frees enough DRAM that the full LR4 + STM32 telemetry + active BLE proxy build runs with huge headroom on the classic dual-core ESP32:
     - **Flash:** `70.1%` (`1,286,671 / 1,835,008 B` — `30%` / `548 KB` free in the 2 MiB OTA slot)
     - **Static DRAM:** `61.4%` (`76,492 / 124,580 B`)
     - **Live Free Heap:** **`103.2 KB`** (`103,244 B`) — **Largest Contiguous Block:** **`77.8 KB`** (`77,824 B`)
     - **Steady-State Loop Time:** **`20 ms`**
     - **Wi-Fi Coexistence & 11-Hour Sustained Soak:** ESP-IDF automatically enables `software_coexistence: true` while accepting `wifi: power_save_mode: none`. Verified over **`10.98 h` (`39,543 s`)** of continuous uptime with active 3-slot BLE proxy + real cat visits & clean cycles: **`0` Wi-Fi disconnects**, RSSI `-53` to `-62 dBm`, steady-state Free Heap **`102.2 KB`** (`102,156 B`, zero memory leak vs. `101.3 KB` at boot), Largest Block **`73.7 KB`**, Loop Time **`20 ms`**, registered in Home Assistant as `connectable: true` (`3/3` active slots).
   - Include a 25-second `api.on_client_disconnected` → `ble.disable` / `2s` / `ble.enable` guard so Home Assistant restarts cannot leave orphaned active BLE links wedged in the controller.
   - *Bootloader note:* Wireless OTA intentionally leaves the factory ESP32 bootloader at `0x1000` untouched, so ESPHome logs an informational warning that flashing once over USB would update the bootloader to unlock `SRAM1 as IRAM (+40KB)` and IDF rollback. With `103 KB` free heap already measured live, USB bootloader flashing is optional.

---

## 5. Complete Mainboard Register Table (Extracted from `ESP 1.4.4`)

Disassembly of `ESP 1.4.4` `.rodata` uncovered two complete factory diagnostic register tables (`0x3f40a228`, 21 direct registers; and `0x3f40ac24`, 41 indexed registers), including many hardware sensors not previously exposed by `esphome-litter-robot`:

### Table 1 — Direct Sensor & Status Registers (`0x3f40a228`)

| Register | Symbol in `ESP 1.4.4` | Description | Exposed in Upstream `LR4/2026.11.0`? |
|---|---|---|---|
| `0x04` | `isUSBPowerOn` *(ESP misnomer)* | **Scale Ready & Tared Flag** (`1` = calibrated, stable, and tared; verified via STM32H563 disassembly — NOT USB power) | No |
| `0x35` | `GLOBE_MOTOR_FAULT_STATUS` | Globe motor fault code (`0x00`–`0x07`) | Yes (`fault`) |
| `0x36` | `PINCH_STATUS` | Anti-pinch safety bar status (`0` = clear, verified live) | **No** |
| `0x37` | `CAT_DETECT` | Curtain / weight detection event bitmask | Yes (`curtain_detected`, `weight_detected`) |
| `0x38` | `USBFaultStatus` *(ESP misnomer)* | **Hidden 5 V / 1 A USB-A Port Power Switch (R/W)** (`0` = OFF, `1` = ON, EEPROM-persisted; verified via STM32H563 disassembly) | **No** |
| `0x39` | *(STM32H563)* | **USB-A Port Over-Current Fault Flag (R)** (`0` = OK, verified live) | **No** |
| `0x3A` | `BONNET_REMOVED` | Bonnet switch state (`0`=seated, `1`=removed) | Yes (`bonnet`) |
| `0x3B` | `NIGHT_LIGHT_STATE` | Globe night-light LED state | Yes (`night_light`) |
| `0x42` | `DFINumberOfCycles` | Waste drawer cycle count since reset (verified live) | **No** |
| `0x45` | `DFIFullCounter` | Cycles since drawer full (from `3` on the robot ignores cats until Reset) | **No** |
| `0x4D` | `GLOBE_MOTOR_RETRACT_FAULT_STATUS` | Globe motor retract fault status (`0` = clear, verified live) | **No** |
| `0x50` | `SYSTEM_POWER_SENSOR` | Mainboard DC supply rail in decivolts (e.g., `147` = `14.7 V`, verified live) | **No** |
| `0x51` | `AMBIENT_SENSOR` | Ambient light sensor (`0`–`100`, direct read without debug mode, verified live) | **No** (debug `0x84` only) |
| `0x52` | `REG_BONNET_SENSOR` | Raw bonnet sensor ADC/state (e.g., `98` when seated, verified live) | **No** |
| `0x53` | `REG_HALL_SENSOR` | Globe Hall-effect rotation position sensor (verified live) | **No** |
| `0x54` | `REG_GLOBE_MOTOR_AMPS` | Live globe motor current draw (`0` at idle, verified live) | **No** |
| `0x56` | `DRAWER_SENSOR` | Raw waste drawer optical/DFI sensor reading (verified live) | **No** |
| `0x57` | `WEIGHT_SENSOR` / `PIC_REG_WEIGHT` | Raw live scale weight (direct read without debug mode, verified live) | **No** (debug `0x89` only) |
| `0x58` | `TOF_SENSOR_DIST_1` | Left ToF curtain laser distance in mm (verified live) | **No** (not polled directly) |
| `0x59` | `TOF_SENSOR_DIST_2` | Center ToF curtain laser distance in mm (verified live) | **No** (not polled directly) |
| `0x5A` | `TOF_SENSOR_DIST_3` | Right ToF curtain laser distance in mm (verified live) | **No** (not polled directly) |

### Table 2 — Indexed Calibration & MCU Identification Registers (`0x3f40ac24`)

Read with `OP_READ (0x01)` and the sub-index in the low byte of the 16-bit payload:

| Register | Sub-Index | Symbol in `ESP 1.4.4` | Description |
|---|---|---|---|
| `0x73` | `0`, `1`, `2` | `PIC_REG_TOF_1` | ToF 1 Low / Mid / High calibration registers |
| `0x74` | `0`, `1`, `2` | `PIC_REG_TOF_2` | ToF 2 Low / Mid / High calibration registers |
| `0x75` | `0`, `1`, `2` | `PIC_REG_TOF_3` | ToF 3 Low / Mid / High calibration registers |
| `0x76` | `0`..`7` | `PIC_REG_SCALE_CAL_VALS` | `0`=Calibration Flag *(solves the previously unknown "CAL flag 0x76")*, `1`=Scale Span, `2`=DAC Offset, `3`=ADC Offset, `4`=Pounds/Bit, `5`=Total Weight, `6`=Cal Timer, `7`=ADC Res |
| `0x79` | `0`, `1` | `PIC_REG_CPU_REV_ID` | `0`=Mainboard CPU Rev ID, `1`=Laserboard CPU Rev ID |
| `0x7A` | `0`, `1` | `PIC_REG_CPU_DEV_ID` | `0`=Mainboard CPU Dev ID, `1`=Laserboard CPU Dev ID |
| `0x7E` | `0`..`9` | `PIC_REG_CODE_VER_TOF` | Laserboard `Hard Lvl`, `Hard Rev`, `Suite`, `Firmware Rev`, `Year`, `Month`, `Day`, `Hour`, `Minute`, `Compiler` |
| `0x7F` | `0`..`9` | `PIC_REG_CODE_VER_CPU` | Mainboard `Hard Lvl`, `Hard Rev`, `Suite`, `Firmware Rev`, `Year`, `Month`, `Day`, `Hour`, `Minute`, `Compiler` |

---

## 6. Secondary MCU (`LR4S` STM32H563/H573) & Laserboard Access Notes

Disassembly of `ESP 1.4.4` (`whisker_st_ota_baud` at `0x400dedb4` and the STM32 bootloader driver at `0x400e1d0c`–`0x400e1f40`) revealed the exact hardware wiring and protocol between the ESP32 and the secondary MCU on `LR4S` units:

- **Exact Secondary MCU Identified:** AN3155 `Get ID` (`0x02 0xFD`) checks for **`Chip ID 0x484`**, which per ST AN2606 is the **STM32H563 / STM32H573** family (ARM Cortex-M33). Normal operation uses the same 7-byte `256000`-baud `8N1` UART1 register protocol (`TX=GPIO19`, `RX=GPIO5`).
- **STM32 Firmware Version Format (`0x7F`):** `STMFirmwareVersion` reads register `0x7F` sub-indices `0, 1, 2, 3, 99` and formats them as `%X.%X.%d.%d.%d` (for example, raw decimal `10535.2560.4.4` corresponds to `2927.A00.4.4`).
- **Exact ESP32 → STM32 ROM Bootloader Wiring (AN3155):**
  - **`GPIO16`:** Active-HIGH reset control (drives STM32 `NRST` low while high).
  - **`GPIO26`:** STM32 `BOOT0` pin (`1` = System Memory ROM bootloader, `0` = normal main flash boot).
  - **Bootloader UART Mode (`whisker_st_ota_baud`):** Switches `UART1` to **`115200` baud, `8E1` (Even parity)**, then sends `0x7F` sync and expects `0x79` ACK.
  - **Enter sequence (`0x400e1d0c`):** `GPIO16=1` (100 ms) → `GPIO26=1` (100 ms) → switch UART1 to `115200 8E1` → `GPIO16=0` (100 ms) → send `0x7F`.
  - **Exit sequence (`0x400e1d54`):** `GPIO16=1` (100 ms) → `GPIO26=0` (100 ms) → restore UART1 to `256000 8N1` → `GPIO16=0` (100 ms).
- **Read-Only Dump Verified Live:** A strictly read-only AN3155 dump (`Get ID 0x0484`, `1024 KB` flash, `Read Memory 0x11`) succeeded cleanly over UART1 (`7.8 KB/s`), confirming Product State is `OPEN` and capturing the complete `122.1 KB` application image + `8 KB` Bank 2 EEPROM sector (`0x080FE000`). 👉 See [**`docs/stm32h563-re.md`**](stm32h563-re.md) for the full STM32H563 reverse-engineering analysis, exact ADC scaling formulas, and complete 83-read / 26-write UART register map (including switchable USB-A power on `0x38` and manual LitterHopper dispense on `0x0C = 0x01XX`).
- **Safety boundary:** Never issue erase, write, or unprotect commands (`0x44`, `0x31`, `0x73`, `0x92`) against the secondary MCU — it enforces all physical cat-safety interlocks (anti-pinch, weight/curtain pause, motor current limits). All everyday hardware access (curtain ToF sensors, scale, motor current, hall sensor, ambient light, pinch status, USB rail) is safely available over the standard read-only UART register protocol.
