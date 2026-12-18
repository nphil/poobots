# AGENTS.md — `nphil/poobots`

Public repository for the unified Home Assistant Litter-Robot 4 integration (`custom_components/poobots`, `v0.3.0`), bundled animated dashboard card (`custom:poobot-card`), public ESPHome Stage 1/2 packages, and complete `LR4S` ESP32 + `STM32H563` reverse-engineering documentation.

## STRICT PUBLIC REPOSITORY PRIVACY RULE

This repo is **public on GitHub** (`https://github.com/nphil/poobots`).
**NEVER commit or push:**
- Real robot serial numbers (`LR4S...`), LAN IPs (`192.168.*`), MAC/BSSID addresses, or personal domains/hostnames
- Wi-Fi SSIDs/passwords, ESPHome API keys, OTA/AP passwords, TLS private keys/certs, or HA tokens
- Real person, phone, or pet names

Run a `git grep` check before every commit and push. Keep live device configs, secrets, and raw firmware dumps in private local directories outside this repository.

## Repository Layout

- `custom_components/poobots/` — Zero-dependency (`requirements: []`) HA Integration (`v0.3.0`):
  - `acme.py` & `certs.py` — 3-mode Amazon Root CA 1 cert provisioning (`poobots.15ch.uk` Quick Setup relay, AWS ACM Public ACME, Manual Cert) + local 25-year Device CA + mTLS & OTA HTTPS SSL contexts.
  - `protocol.py` & `mqtt_server.py` — Pure-Python TLS 1.2 mTLS MQTT 3.1.1 broker (`:8883`), unsafe-opcode blocklist (`0xA3`/`0xA4`/`0xAC`/`0xAD`), Option A telemetry/commands, and AWS IoT Jobs OTA dispatch.
  - `ble_provisioning.py` — Pure-Python Protocomm protobuf codec + native HA Bluetooth / BLE proxy guided pairing (`b7ee1c20-dcfd-4208-8813-14845cac5212`).
  - `ota_manager.py` — Option B anti-brick wireless ESPHome orchestrator (strict `LR4S` + `ESP 1.4.4` allowlist, idle/cat/bonnet/fault gate, SHA-256 + `0xE9` magic validation, Stage 1 `/info` audit with auto `/boot-stock` revert, mandatory double-verified 8 MiB backup gate, resumable checkpoints, Stage 2 YAML generator).
  - `support_report.py` & `diagnostics.py` — 400-line ring buffer + strict `Redactor` for privacy-scrubbed "Copy report for GitHub" (also exposed via `poobots/support_report` WS and card Settings menu).
  - `hub.py`, `config_flow.py`, `websocket_api.py`, `__init__.py`, `entity.py`, `sensor.py`, `binary_sensor.py`, `button.py`, `switch.py`, `select.py`, `number.py`.
- `www/poobot-card.js`, `dist/poobot-card.js`, & `custom_components/poobots/www/poobot-card.js` — Zero-dependency ES module Lovelace card (`custom:poobot-card`, currently `v0.3.2`, including one-tap ESPHome firmware updates with idle/cat safety guard). **Always keep all three copies byte-identical.**
- `esphome/` — Clean public Stage 1 (`poobot-stage1.yaml`, zero-secret `poobot-stage1-improv.yaml` with hardware-RNG per-boot backup token, `lr4_stage1` `/info`, `/flash.bin`, `/boot-stock`) and Stage 2 (`poobot-base.yaml`, `poobot-ble-proxy.yaml`, `poobot-improv.yaml` with `http_request` OTA self-updater via `poobot-improv-manifest.json`) packages.
- `tests/` — Pytest suite covering cert/ACME, mTLS MQTT broker, BLE Protocomm, all 6 Option B anti-brick guards, support-report redaction, and HA integration imports. Run with `/data/home/.cache/therafree-venv/bin/pytest -v tests/`.
- `hacs.json` — HACS / HA Marketplace **Integration** manifest (auto-registers bundled `poobot-card.js`).
- `docs/wireless-ota-re.md` — Zero-disassembly wireless OTA migration from stock `ESP 1.4.4` → `esphome-litter-robot`, verified 8 MiB stock flash backup procedure, Wi-Fi hardening, and active 3-slot BLE proxy benchmarks (`11 h+` soak, `0` Wi-Fi drops, `102 KB` free heap).
- `docs/stm32h563-re.md` — Strictly read-only AN3155 dump & 100% disassembly of the `LR4S` `STM32H563` mainboard MCU (83 read / 26 write UART registers, ADC scaling, I2C1 `3× VL53L0X` curtain ToF sensors, 5-segment LED arch driver, unclamped DFI drawer math, verified 128.2 s live cycle kinematics, and zero-solder USB-A `WasteSense` path).
- `docs/protocol.md` — BLE onboarding, local TLS MQTT (`whiskerless`), and UART register summary.
- `docs/esphome-flashing.md` — Wireless OTA (Option A) and physical UART pad flashing (Option B) guides.
- `docs/architecture.md` & `docs/dashboard-plan.md` — Dashboard, notification, and multi-cat attribution architecture.
- `examples/` — Sanitized dashboard, notification, and cat-attribution YAML templates.

## Testing & Releasing `poobot-card.js`

1. Edit `www/poobot-card.js`, bump `CARD_VERSION`, and copy to `dist/poobot-card.js`:
   ```bash
   cp www/poobot-card.js dist/poobot-card.js
   ```
2. Syntax check as an ES module (`node --check` requires `.mjs`):
   ```bash
   cp www/poobot-card.js /tmp/check_poobot.mjs && node --check /tmp/check_poobot.mjs && rm -f /tmp/check_poobot.mjs
   ```
3. Smoke-test `PoobotCard._render()` against live or mocked Home Assistant states in Node before tagging (catches `this._map` typos and entity-suffix collisions).
4. Release to GitHub (`vX.Y.Z` annotated tag + `gh release create vX.Y.Z`), then refresh HA Marketplace and install via `update.install` on `update.poobots_card`.

## Hardware Safety Boundary

- **Never** send STM32 flash erase/write/unprotect commands (`0x44`, `0x31`, `0x73`, `0x92`) over the AN3155 bootloader. The `STM32H563` enforces all physical cat-safety interlocks (anti-pinch, weight/curtain pause, motor current limits). All hardware monitoring and controls (`0x38` USB power, `0x03` scale tare, `0x0C` manual hopper dispense, `0x4E`/`0x4F` cycle telemetry) use the standard UART register protocol.
