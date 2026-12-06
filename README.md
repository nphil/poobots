# Poobots — 100% Local Litter-Robot 4 Control & Custom Dashboard

Documentation, an ESPHome Bluetooth Proxy provisioning wrapper, and a custom animated Home Assistant dashboard for running a **Whisker Litter-Robot 4** (including **LitterHopper**) completely locally — **no Whisker cloud**, **no DNS spoofing**, **no custom firmware flash**, and **full rollback** to the stock app at any time.

Built directly on top of [`SisyphusMD/whiskerless`](https://github.com/SisyphusMD/whiskerless) (MIT License, Copyright (c) 2026 Cody Bryant).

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
        HA --> Card["Custom Animated SVG Card\n+ Poobots Dashboard"]
    end
```

---

## Hardware & Firmware Notes

| Component | Notes |
|---|---|
| **Model** | Whisker Litter-Robot 4 (including **LitterHopper** attachment) |
| **ESP Firmware** | Protocol confirmed across `ESP 1.1.65`, `1.1.75`, and `1.4.4` (LitterHopper) in `SisyphusMD/whiskerless` `v0.2.0-rc.78` |
| **Mainboard MCU** | Older units use `PIC18F47Q43`; post-Feb 2026 `LR4S*` builds may carry either `PIC` or `STM32` — check `sw_version` (`PIC: ...`) in HA diagnostics before flashing/probing |
| **BLE Proxy Provisioning** | Tested with an ESP32/C6 `bluetooth_proxy` (`active: true`) running ESPHome `2026.11.x` via `aioesphomeapi` + `bleak-esphome` |
| **Roll Back to Cloud** | Hold `Connect` (3s, blinking yellow) and complete onboarding in the official Whisker app — restores Amazon Root CA, AWS endpoints, and a fresh device cert |

> [!WARNING]
> Holding `Connect` for ~3 seconds clears the robot's saved Wi-Fi credentials until provisioning completes. Only enter pairing mode when your MQTT broker listener is already live and tested.

---

## Repository Layout

| Path | Contents |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Dual-MCU architecture, HAOS Mosquitto `8883` mTLS setup + `go-auth.so` verification, ESPHome BLE proxy single-subscriber caveat, local multi-cat attribution |
| [`docs/protocol.md`](docs/protocol.md) | BLE Protocomm service/endpoints, exact provisioning sequence, MQTT topics, `0xTTRRVVVV` register frames, safe vs never-send macros, live verification checklist |
| [`docs/dashboard-plan.md`](docs/dashboard-plan.md) | Backend-agnostic adapter spec, 12-state status normalizer, 3-column HA `sections` layout, and Bubble Card schedule/settings popups |
| [`www/poobot-card.js`](www/poobot-card.js) | Drop-in animated SVG Lovelace card (`custom:poobot-card`) supporting `whiskerless`, `esphome-litter-robot`, and `litterrobot` |
| [`examples/`](examples/) | Ready-to-use 3-column Home Assistant dashboard configs for `whiskerless`, `esphome-litter-robot`, and `litterrobot` |
| [`scripts/provision_via_proxy.py`](scripts/provision_via_proxy.py) | CLI helper using `aioesphomeapi`, `habluetooth`, `bleak-esphome`, and `whiskerless` to run BLE provisioning cleanly through an existing ESPHome Bluetooth Proxy |

---

## Quick Start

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
