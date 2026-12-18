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

100% local Home Assistant **Integration** + animated Lovelace card (`custom:poobot-card`), guided Bluetooth onboarding, anti-brick wireless ESPHome upgrade wizard, privacy-redacted GitHub support reports, and full `LR4S` ESP32 + `STM32H563` reverse-engineering docs for the **Whisker Litter-Robot 4** (including **LitterHopper**) — **no Whisker cloud, no external MQTT broker, and no screwdriver**.

> [!TIP]
> **Need help or testing an unverified hardware revision?** Use **Copy Support Report for GitHub** in Home Assistant (**Poobots → Configure → Copy Support Report for GitHub**, or inside the card's Settings menu). All serials, MACs, LAN IPs, Wi-Fi names/passwords, keys, and hostnames are scrubbed automatically before you paste into a [new issue](https://github.com/nphil/poobots/issues/new?template=bug_report.yml).

Protocol credit to [`SisyphusMD/whiskerless`](https://github.com/SisyphusMD/whiskerless) (MIT License) for BLE Protocomm / local MQTT framing, [`esphome-litter-robot`](https://codeberg.org/Joseph-DiGiovanni/esphome-litter-robot) for custom ESPHome firmware, and the Openix / OpenThings local HA integration architecture.

---

## Choose Your Mode (One Guided Wizard in Home Assistant)

| Mode | What You Get | Flashing? |
|---|---|---|
| **Option A — Local Stock (`poobots` integration)** | Zero-dependency in-process TLS 1.2 mTLS MQTT broker, 3-mode Amazon Root CA 1 cert setup (`poobots.15ch.uk` Quick Setup / AWS ACME / Manual Cert), guided HA Bluetooth pairing via your existing BLE proxies, full local sensors/controls, and auto-registered `poobot-card` (`v0.3.0`) | **None** — instant rollback via Whisker app |
| **Option B — Wireless ESPHome (`esphome-litter-robot` + STM32 telemetry)** | Zero-disassembly wireless Stage 1 → Stage 2 upgrade with **6 anti-brick guards** (strict `LR4S` + `ESP 1.4.4` allowlist, idle/cat/bonnet check, SHA-256 + `0xE9` magic validation, Stage 1 `/info` audit with automatic `/boot-stock` revert on mismatch, mandatory double-verified 8 MiB stock flash backup, resumable checkpoints), Wi-Fi hardening, optional active 3-slot BLE proxy (`11 h+` soak, `0` drops, `102 KB` free heap), and real-time STM32 globe animations | **Wireless OTA** — mandatory 8 MiB backup + `/boot-stock` escape hatch |

---

## Features & Dashboard

- **Unified Home Assistant Integration (`custom_components/poobots` `v0.3.2`):** Zero external PyPI dependencies (`requirements: []`), built-in TLS 1.2 mTLS MQTT broker, 3-mode Amazon Root CA 1 cert wizard + automatic renewal (plus **ESPHome Only** mode to auto-register `poobot-card.js` and support reports with zero MQTT broker overhead), guided HA Bluetooth pairing (no CLI, no disabling BLE proxies), resumable Option B wireless ESPHome wizard with hard-gated 8 MiB backup download, and one-click redacted **Copy Support Report for GitHub**.
- **Auto-Registered Animated SVG Card (`custom:poobot-card` `v0.3.2`):** Backend-agnostic (`poobots`, `esphome-litter-robot`, `whiskerless`, and stock `litterrobot`), **live STM32-driven globe position & pause choreography** (`0x4E` cycle phase, `0x4F` sub-status, `0x53` Hall magnets, `0x54`/`0x55` motor currents with automatic CSS fallback), live LitterHopper dispensing animation, USB/Tare/Dispense controls, **one-tap ESPHome firmware updates** (with idle/cat safety check, supporting both ESPHome Device Builder and `poobot-improv-manifest.json` HTTP OTA), and built-in **Copy for GitHub** support report button.
- **Pop-up Controls & Multi-Cat Attribution:** Bubble Card popups (`#poobot-schedule`, `#poobot-settings`, `#poobot-notifications`), iOS Critical Alerts for drawer full / lockout, and local weight attribution templates under [`examples/`](examples/).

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
| [`custom_components/poobots/`](custom_components/poobots/) | Unified Home Assistant integration (`v0.3.0`): 3-mode Amazon Root CA 1 cert/relay/ACME, in-process TLS 1.2 mTLS MQTT broker, native HA Bluetooth pairing, anti-brick Option B OTA/backup wizard, redacted GitHub support reports, Option A entities, and auto-registered `poobot-card.js` |
| [`esphome/`](esphome/) | Clean open-source Stage 1 bootstrap/backup component (`lr4_stage1`) and Stage 2 hardened LR4S + optional active BLE proxy + Improv YAML packages |
| [`tests/`](tests/) | Automated pytest suite covering cert/ACME validation, mTLS MQTT broker, unsafe-opcode blocklist, BLE Protocomm codec, all 6 Option B anti-brick guards, and support-report redaction |
| [`docs/architecture.md`](docs/architecture.md) | Dual-MCU split, local mTLS architecture, ESPHome BLE proxy provisioning, local multi-cat attribution, notification routing |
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

### Home Assistant Marketplace / HACS (Integration + Bundled Card)

1. Open **Home Assistant Marketplace** (or **HACS**) → **Integrations** → `⋮` → **Custom repositories**.
2. Add `https://github.com/nphil/poobots` with category **Integration** *(if you previously added `poobots` as a Lovelace plugin only, remove the old card-only entry first — the integration now serves and auto-registers `poobot-card.js` automatically)*.
3. Download **Poobots (Litter-Robot 4)** and restart Home Assistant.
4. Go to **Settings → Devices & Services → Add Integration → Poobots**:
   - Choose **Quick Setup (`poobots.15ch.uk`)**, **Your Own Domain (AWS ACME)**, or **Manual Cert**.
   - Add the one local DNS A record on your router (`<hostname> → <Home Assistant IP>`) and verify it live in the wizard.
5. Open **Poobots → Configure**:
   - Tap **Pair a Litter-Robot 4 over Bluetooth** → hold **Connect** 3 s on your robot → done (**Option A** live immediately!).
   - *(Optional)* Tap **Wireless ESPHome Upgrade** for guided **Option B** migration with automatic 8 MiB stock backup and anti-brick guards.

> **Never shipped:** This repository contains zero Whisker proprietary firmware binaries, keys, or personal telemetry. Users back up their own robot's stock flash locally during Option B before Stage 2 unlocks.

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
