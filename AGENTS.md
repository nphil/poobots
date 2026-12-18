# AGENTS.md — `nphil/poobots`

Public repository for the Home Assistant Litter-Robot 4 dashboard card (`custom:poobot-card`), dashboard/automation templates, and complete `LR4S` ESP32 + `STM32H563` reverse-engineering documentation.

## STRICT PUBLIC REPOSITORY PRIVACY RULE

This repo is **public on GitHub** (`https://github.com/nphil/poobots`).
**NEVER commit or push:**
- Real robot serial numbers (`LR4S...`), LAN IPs (`192.168.*`), MAC/BSSID addresses, or personal domains/hostnames
- Wi-Fi SSIDs/passwords, ESPHome API keys, OTA/AP passwords, TLS private keys/certs, or HA tokens
- Real person, phone, or pet names

Run a `git grep` check before every commit and push. Keep live device configs, secrets, and raw firmware dumps in private local directories outside this repository.

## Repository Layout

- `www/poobot-card.js` & `dist/poobot-card.js` — Zero-dependency ES module Lovelace card (`custom:poobot-card`, currently `v0.2.0`). **Always keep both files byte-identical** (`cp www/poobot-card.js dist/poobot-card.js`).
  - Supports `esphome` (`esphome-litter-robot` `LR4/2026.11.0+`), `whiskerless`, and stock `litterrobot` presets via `device_id` + shortest-suffix entity resolution (resilient to area-prefix renaming).
  - Drives real-time SVG globe rotation (`~3.4°/s`, closed-loop Hall magnet sync, instant freeze on dwell/cat/bonnet pauses) from STM32H563 registers `0x4E` (`cycle_phase`), `0x4F` (`cycle_sub_status`), `0x53` (`hall_sensor`), `0x54` (`globe_motor_current`), and `0x55` (`hopper_motor_current`), with automatic CSS fallback when those entities are absent.
- `hacs.json` — HACS / HA Marketplace manifest pointing at `poobot-card.js`.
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
