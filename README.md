<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/logo.svg" />
    <img alt="Poobots — Local Litter-Robot 4 Control" src="assets/logo.svg" width="680" />
  </picture>
</p>

<p align="center">
  <a href="https://github.com/nphil/poobots/releases"><img src="https://img.shields.io/github/v/release/nphil/poobots?color=22C55E&label=release" alt="Release" /></a>
  <img src="https://img.shields.io/badge/Home%20Assistant-2026.11%2B-41BDF5?logo=homeassistant&logoColor=white" alt="Home Assistant 2026.11+" />
  <img src="https://img.shields.io/badge/IoT%20Class-local__push-22C55E" alt="IoT Class local_push" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9" alt="MIT License" /></a>
</p>

100% local Home Assistant control, animated UI card, critical notification routing, ESPHome Bluetooth Proxy provisioning tooling, and custom firmware guides for the **Whisker Litter-Robot 4** (including **LitterHopper**) — **no Whisker cloud** and **no DNS spoofing**.

Built directly on top of [`SisyphusMD/whiskerless`](https://github.com/SisyphusMD/whiskerless) (MIT License, Copyright (c) 2026 Cody Bryant), with a clean drop-in upgrade path to custom ESPHome firmware ([`docs/esphome-flashing.md`](docs/esphome-flashing.md)).

---

## Roadmap

| Phase | Status | What You Get |
|---|---|---|
| **Phase 1: Local TLS MQTT (`whiskerless`)** | **Verified Live** | Stock firmware redirected to HAOS `core_mosquitto` `:8883` mTLS, animated Poobot card (`v0.1.2`), local multi-cat weight attribution, iOS Critical & category-gated push notifications, instant rollback via Whisker app |
| **Phase 1B (Planned): Native HA Integration & Guided BLE Pairing** | **Design Captured** | Streamlined stock-firmware onboarding directly inside Home Assistant's UI using HA's native `bluetooth` manager + existing ESPHome Bluetooth Proxies (no CLI, no disabling proxies, no teardown/flashing), automated cert setup, and bundled `poobot-card.js` — see [`docs/architecture.md`](docs/architecture.md#7-future-unified-ha-integration--guided-ble-pairing) |
| **Phase 2: Custom ESPHome Firmware (`esphome-litter-robot`)** | **Verified Live (Wireless OTA)** | **Zero-disassembly wireless flash** from stock `ESP 1.4.4` via local AWS IoT Jobs HTTPS OTA + double-verified 8 MiB stock flash backup, Wi-Fi hardening (`power_save_mode: none`), active BLE proxy (`3` GATT slots), full STM32H563 hardware register access (3× ToF curtain sensors, cycle phase/sub-status, motor/hopper amps, hall/pinch/power/ambient/USB controls), native HA Noise API, and `poobot-card.js` (`v0.2.0`) live globe-position animations — see [`docs/wireless-ota-re.md`](docs/wireless-ota-re.md) & [`docs/stm32h563-re.md`](docs/stm32h563-re.md) |

---

## Features & Dashboard

- **Custom Animated SVG Card (`custom:poobot-card` `v0.2.0`):** Backend-agnostic (`whiskerless`, `esphome-litter-robot` `LR4/2026.11.0`, and stock `litterrobot`), clean non-overlapping globe/pedestal geometry, **live STM32-driven globe position & pause choreography** (`0x4E` cycle phase, `0x4F` sub-status, `0x53` Hall magnets, `0x54`/`0x55` motor currents with automatic CSS fallback), live LitterHopper dispensing animation, live state ring colors, hopper/light chips, and touch-friendly button focus handling.
- **Pop-up Controls (Bubble Card):** Schedule cycles/sleep mode/wait time (`#poobot-schedule`), hardware settings/child lock/brightness (`#poobot-settings`), and full mobile push alert configuration (`#poobot-notifications`).
- **Critical & Category-Gated Notifications:** Routes `whiskerless_alert` events to phones with **iOS Critical Alerts** (`drawer_full` / `drawer_full_lockout` + interactive Silence button), **`time-sensitive`** urgent fault alerts, auto-dismiss on clear, master toggle, recipient selector, and 6 granular category toggles directly in `#poobot-notifications`.
- **100% Local Multi-Cat Attribution:** Matches `pet_weight` + `last_cat_visit` events locally with separation deadbands and midnight counter resets.

---

## Architecture Overview

A single one-time BLE provisioning session rewrites the Litter-Robot 4's MQTT broker target and root CA. Once it reboots onto your Wi-Fi, **all telemetry and control happen permanently over local Wi-Fi TLS MQTT** on port `8883` — no BLE range limitations after setup.

```mermaid
flowchart LR
    subgraph Setup ["One-Time Setup (Pairing Mode ~60s)"]
        Script["scripts/provision_via_proxy.py\n(whiskerless + bleak-esphome)"] -->|Noise API :6053| Proxy["ESPHome BLE Proxy\n(near litter box)"]
        Proxy -->|BLE Protocomm GATT| LR4["Litter-Robot 4\n(ESP32 + PIC)"]
    end

    subgraph Runtime ["Permanent Local Runtime (Wi-Fi)"]
        LR4 -->|MQTT TLS + mTLS :8883\nprod/LR4/SERIAL/*| Mosq["Home Assistant OS\ncore_mosquitto :8883"]
        Mosq <-->|Authenticated :1883| HA["Home Assistant Core\nwhiskerless integration"]
        HA --> Card["Custom Animated SVG Card\n+ Critical Notifications"]
    end
```

---

## Hardware & Firmware Notes

| Component | Notes |
|---|---|
| **Model** | Whisker Litter-Robot 4 (including **LitterHopper** attachment) |
| **ESP Firmware** | Live-verified on `ESP 1.4.4` (and `1.1.65`/`1.1.75`) with `SisyphusMD/whiskerless` `v0.2.0-rc.78` |
| **Mainboard MCU** | Older units use `PIC18F47Q43`; post-Feb 2026 `LR4S*` builds may carry either `PIC` or `STM32` — check `sw_version` (`PIC: ...`) in HA diagnostics before flashing custom firmware |
| **BLE Proxy Provisioning** | Verified with ESPHome `2026.11.x` `bluetooth_proxy` (`active: true`) via `aioesphomeapi` + `bleak-esphome` (`MTU=500`) |
| **Roll Back to Cloud** | Hold `Connect` (3s, blinking yellow) and complete onboarding in the official Whisker app — restores Amazon Root CA, AWS endpoints, and a fresh device cert |

> [!WARNING]
> Holding `Connect` for ~3 seconds clears the robot's saved Wi-Fi credentials until provisioning completes. Only enter pairing mode when your MQTT broker listener is already live and tested.

---

## Repository Layout

| Path | Contents |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Dual-MCU split, HAOS Mosquitto `8883` mTLS, ESPHome BLE proxy provisioning, local multi-cat attribution, notification routing |
| [`docs/protocol.md`](docs/protocol.md) | BLE Protocomm service/endpoints, provisioning sequence, MQTT topics, `0xTTRRVVVV` registers, live verification log |
| [`docs/dashboard-plan.md`](docs/dashboard-plan.md) | Backend-agnostic adapter spec, 12-state status normalizer, 3-column HA `sections` layout, Bubble Card popups |
| [`docs/wireless-ota-re.md`](docs/wireless-ota-re.md) | Reverse-engineering report (`ESP 1.1.84` vs `1.4.4`), 8 MiB partition map, dead ends, zero-disassembly wireless OTA workflow, Wi-Fi hardening, full undocumented mainboard register map & STM32 bootloader notes |
| [`docs/stm32h563-re.md`](docs/stm32h563-re.md) | Read-only `LR4S` **STM32H563** (`Chip ID 0x0484`) firmware dump & analysis: I2C1 VL53L0X laser architecture, exact 11-channel ADC scaling, full 83-read / 26-write UART register map, switchable USB-A port (`0x38`), manual LitterHopper dispense (`0x0C = 0x01XX`), scale tare (`0x03`), and custom night-light thresholds (`0x2C`) |
| [`docs/esphome-flashing.md`](docs/esphome-flashing.md) | Phase 2 flashing guide: Option A (zero-disassembly wireless OTA) & Option B (wired `ESP-Prog-2` serial flashing, `VPROG` power safety, `esptool` backup, WasteSense + BLE collar tags) |
| [`www/poobot-card.js`](www/poobot-card.js) & [`dist/poobot-card.js`](dist/poobot-card.js) | Drop-in animated SVG Lovelace card (`custom:poobot-card`) supporting `whiskerless`, `esphome-litter-robot`, and `litterrobot` |
| [`examples/`](examples/) | Ready-to-use 3-column Home Assistant dashboard YAML examples (`whiskerless`, `esphome-litter-robot`, `litterrobot`) |
| [`scripts/provision_via_proxy.py`](scripts/provision_via_proxy.py) | CLI helper using `aioesphomeapi`, `habluetooth`, `bleak-esphome`, and `whiskerless` to provision over an existing ESPHome BLE Proxy |

---

## Installation & Quick Start

### Card Installation (Home Assistant Marketplace / HACS)

Add `https://github.com/nphil/poobots` as a **Dashboard / Plugin (Lovelace)** custom repository in Home Assistant Marketplace (or HACS), install **Poobots Card** (`poobot-card.js`), and add `/local/poobots/poobot-card.js` (or `/local/community/poobots/poobot-card.js`) as a Lovelace module resource.

*(Note: this repository ships the custom frontend card, dashboard templates, proxy provisioning script, and documentation; the backend Home Assistant Python integration is [`SisyphusMD/whiskerless`](https://github.com/SisyphusMD/whiskerless) added as an **Integration** repository in Marketplace/HACS.)*

### Phase 1 Quick Start

1. **Prepare local PKI with `whiskerless` (`0.2.0rc78`+):**
   ```bash
   python3 -m venv ~/whiskerless-env
   ~/whiskerless-env/bin/pip install "whiskerless[ble]==0.2.0rc78" "aiomqtt<3" aioesphomeapi bleak-esphome
   WHISKERLESS_HOME=~/whiskerless ~/whiskerless-env/bin/whiskerless setup --host 192.0.2.10
   ```
   *(Pin `"aiomqtt<3"` if avoiding `aiomqtt 3.0` prereleases that depend on Rust-compiled `mqtt5`.)*

2. **Add mTLS port `8883` to HAOS `core_mosquitto`:**
   - Copy `ca/ca.crt`, `broker/server.crt`, `broker/server.key` (never `ca.key`!) to `/ssl/whiskerless/` on Home Assistant OS.
   - Add `/share/mosquitto/whiskerless.conf` (see [`docs/architecture.md`](docs/architecture.md)) and enable `customize.active: true` in the Mosquitto app options while preserving existing `logins`.
   - Restart `core_mosquitto` and verify TLS without a client cert fails while mTLS publish + subscribe succeed.

3. **Install `SisyphusMD/whiskerless` (`v0.2.0-rc.78`+)** via Home Assistant Marketplace (enable beta/prerelease if using `-rc.78`) and restart Home Assistant.

4. **One-time BLE provisioning via ESPHome Proxy (or local Bluetooth):**
   - Temporarily disable the target proxy's HA ESPHome integration entry for ~60 seconds so the proxy's single BLE subscriber slot is free (see [`docs/architecture.md`](docs/architecture.md#esphome-bluetooth-proxy-provisioning)).
   - Hold `Connect` on the Litter-Robot 4 for ~3 seconds until blinking yellow.
   - Run `scripts/provision_via_proxy.py` with `--whiskerless-home ~/whiskerless`, `--proxy-host ...`, `--serial LR4C123456`, and `--wifi-ssid ...`.
   - Re-enable the proxy integration entry in HA, then click **Add** on the discovered **Whiskerless** device under **Settings → Devices & Services** (and **Ignore** once on the legacy mDNS **Whisker** discovery card).

---

## Credits & License

- **MIT License** — see [`LICENSE`](LICENSE).
- Core protocol reverse engineering, PKI tooling, BLE Protocomm library, and Home Assistant integration by [`SisyphusMD/whiskerless`](https://github.com/SisyphusMD/whiskerless) (MIT License, Copyright (c) 2026 Cody Bryant).
- Custom ESPHome LR4 firmware schema & entity conventions aligned with Joseph DiGiovanni's `esphome-litter-robot` ([Codeberg](https://codeberg.org/Joseph-DiGiovanni/esphome-litter-robot)) and the [`davidcoulson/esphome-litter-robot`](https://github.com/davidcoulson/esphome-litter-robot) fork.
- Dashboard visual language & card patterns inspired by our sister project [`nphil/opengarden`](https://github.com/nphil/opengarden).
