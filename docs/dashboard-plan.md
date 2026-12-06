# Custom Dashboard & Backend-Agnostic Card Plan (`custom:poobot-card`)

Visual companion design for Home Assistant — modeled on [`nphil/opengarden`](https://github.com/nphil/opengarden) (`custom:opengarden-card` + Kibble-inspired 3-column `sections` layout), built with a **backend-agnostic entity adapter** so the exact same card and dashboard work out of the box on:

1. **Stock `litterrobot`** (cloud integration — great while evaluating or migrating)
2. **`SisyphusMD/whiskerless`** (local TLS MQTT, zero disassembly, our current setup)
3. **Custom ESPHome firmware (`esphome-litter-robot` / `davidcoulson` fork)** (future hardware flash — drop-in swap with progressive-enhancement slots)

---

## 1. Backend-Agnostic Adapter Architecture

Instead of hardcoding integration-specific entity IDs inside the SVG or UI code, `custom:poobot-card` separates **card configuration** from **backend entity resolution**:

```yaml
type: custom:poobot-card
name: Poobot
preset: auto           # auto | whiskerless | esphome | litterrobot
prefix: poobot         # optional entity slug prefix or device_id
settings_hash: "#poobot-settings"
schedule_hash: "#poobot-schedule"
entities: {}           # optional per-role overrides
```

### How Resolution Works
1. **Explicit override wins:** Any role specified in `config.entities.<role>` is used directly.
2. **Device / Platform Discovery:** With `device_id` (or `preset: auto` + `prefix`), the adapter scans `hass.entities` and `hass.states` to detect the active integration (`whiskerless`, `esphome`, or `litterrobot`) and resolves each canonical role against an ordered list of `[domain, suffix]` candidates.
3. **Service Dispatch Abstraction:** Actions inspect the bound entity's domain:
   - `clean_cycle`: `button.press` (`whiskerless` / `esphome`) or `vacuum.start` (`litterrobot`)
   - `wait_time`: `number.set_value` (`whiskerless`) or `select.select_option` (`esphome` / `litterrobot`)
   - `night_light_brightness`: `number.set_value` (`whiskerless` / `esphome`) or `select.select_option` (`litterrobot`'s `globe_brightness`)
   - `panel_brightness`: `number.set_value` (`whiskerless`) or `select.select_option` (`esphome` / `litterrobot`)
4. **Progressive Enhancement:** Features exclusive to custom ESPHome firmware (`auto_cycle`, `smart_cat_detection`, `days_until_full`, `wastesense`, `odor_control`, `needs_attention`) stay hidden unless bound, and light up automatically after migrating firmware.

---

## 2. Canonical Role Mapping Across All 3 Backends

| Canonical Role | `whiskerless` (`v0.2.0-rc.78`) | `esphome-litter-robot` (`dc` fork) | Stock `litterrobot` |
|---|---|---|---|
| `status` | `sensor.<prefix>_status` | `sensor.<prefix>_robot_status` | `sensor.<prefix>_status_code` |
| `litter_level` | `sensor.<prefix>_litter_level` | `sensor.<prefix>_litter_level` | `sensor.<prefix>_litter_level` |
| `waste_drawer` | `sensor.<prefix>_waste_drawer_level` | `sensor.<prefix>_waste_drawer_level` | `sensor.<prefix>_waste_drawer` |
| `pet_weight` | `sensor.<prefix>_pet_weight` | `sensor.<prefix>_last_cat_weight` | `sensor.<prefix>_pet_weight` |
| `total_cycles` | `sensor.<prefix>_clean_cycle_count` | `sensor.<prefix>_clean_cycles` | `sensor.<prefix>_total_cycles` |
| `last_visit` | `sensor.<prefix>_last_cat_visit` | `sensor.<prefix>_last_visit` *(optional)* | `sensor.<prefix>_last_seen` |
| `clean_cycle` | `button.<prefix>_clean_cycle` | `button.<prefix>_manual_cycle` | `vacuum.<prefix>_litter_box` |
| `reset` | `button.<prefix>_reset` | `button.<prefix>_reset` | `button.<prefix>_reset` |
| `refresh` | `button.<prefix>_refresh` | `—` | `—` |
| `empty_cycle` | `button.<prefix>_empty_cycle` | `button.<prefix>_empty_litter` | `—` |
| `cat_detected` | `binary_sensor.<prefix>_cat_detected` | `binary_sensor.<prefix>_cat_confirmed` | *(derived from `status`)* |
| `drawer_full` | `binary_sensor.<prefix>_waste_drawer_full` | *(derived or `maintenance`)* | *(derived from `status`)* |
| `bonnet_removed` | `binary_sensor.<prefix>_bonnet_removed` | *(derived from `status`)* | *(derived from `status`)* |
| `motor_fault` | `binary_sensor.<prefix>_globe_motor_fault` | `sensor.<prefix>_fault` | *(derived from `status`)* |
| `sleep_mode` | `binary_sensor.<prefix>_panel_sleep_mode` | `binary_sensor.<prefix>_sleeping` | `sensor.<prefix>_sleep_mode_start_time` |
| `hopper_connected` | `binary_sensor.<prefix>_hopper` | `switch.<prefix>_hopper` | `binary_sensor.<prefix>_hopper_connected` |
| `hopper_empty` | `binary_sensor.<prefix>_hopper_out_of_litter` | `binary_sensor.<prefix>_hopper_empty` | *(derived from `hopper_status`)* |
| `hopper_level` | `sensor.<prefix>_hopper_level` | `—` | `—` |
| `hopper_status` | *(derived)* | `sensor.<prefix>_hopper_status` | `sensor.<prefix>_hopper_status` |
| `night_light_mode` | `select.<prefix>_night_light` | `select.<prefix>_night_light_mode` | `select.<prefix>_globe_light` |
| `night_light_brightness` | `number.<prefix>_night_light_brightness` | `number.<prefix>_night_light_brightness` | `select.<prefix>_globe_brightness` |
| `panel_brightness` | `number.<prefix>_panel_brightness_bright_room` | `select.<prefix>_panel_brightness` | `select.<prefix>_panel_brightness` |
| `wait_time` | `number.<prefix>_clean_cycle_wait_time` | `select.<prefix>_clean_cycle_delay` | `select.<prefix>_clean_cycle_wait_time_minutes` |
| `keypad_lockout` | `switch.<prefix>_control_lock` | `switch.<prefix>_control_panel_lockout` | `switch.<prefix>_panel_lockout` |
| `weekday_sleep` | `switch.<prefix>_weekday_sleep_schedule` | `switch.<prefix>_sleep_override` | `switch.<prefix>_sleep_mode` |
| **ESPHome Extras** | | | |
| `auto_cycle` | `—` | `switch.<prefix>_auto_cycle` | `—` |
| `smart_cat_detection` | `—` | `switch.<prefix>_smart_cat_detection` | `—` |
| `days_until_full` | `—` | `sensor.<prefix>_days_until_drawer_full` | `—` |
| `wastesense_verdict` | `—` | `sensor.<prefix>_last_waste` / WasteSense | `—` |
| `odor_control` | `—` | `switch.<prefix>_odor_control` | `—` |
| `needs_attention` | `—` | `sensor.<prefix>_needs_attention` | `—` |

---

## 3. Unified Status State Machine (`normalizeStatus`)

Because stock `litterrobot` uses 2–3 character codes (`rdy`, `ccp`), `whiskerless` uses snake_case enums (`clean_cycle`), and ESPHome uses Title Case strings (`Clean Cycle`), the card normalizes all raw status + binary indicators into **12 canonical visual states**:

| Canonical State | Stock `litterrobot` Codes | `whiskerless` States | `esphome-litter-robot` States | Card Visual Behavior |
|---|---|---|---|---|
| `ready` | `rdy` | `ready` | `Ready`, `Idle` | Teal/cyan glow, settled litter bed |
| `cat_detected` | `csi`, `cd` | `cat_detected` | `Cat Detected` | Amber glow, cat ear silhouette pulse |
| `cat_timing` | `cst` | `cat_sensor_timing` | `Cat Sensor Timing`, `Wait` | Warm amber pulse (`Countdown`) |
| `cleaning` | `ccp`, `ccc` | `clean_cycle`, `power_up_cycle` | `Clean Cycle`, `Cleaning`, `Dumping`, `Leveling` | Flowing blue bezel + smooth rotating inner drum |
| `empty` | `ec` | `empty_cycle` | `Empty Cycle`, `Emptying` | Rotating inner drum + amber-blue accent |
| `paused` | `p` | `paused` | `Paused` | Static drum, amber pause badge |
| `drawer_full` | `df1`, `df2`, `dfs` | `drawer_full_lockout` *(or `drawer_full: on`)* | `Drawer Full`, `Full` | Coral bezel alert, full drawer cutaway, highlighted Reset |
| `bonnet_removed` | `br` | `bonnet_removed` | `Bonnet Removed` | Coral alert badge, highlighted fault state |
| `fault` | `ot`, `spf`, `pd`, `scf`, `hpf` | *(or `globe_motor_fault: on`)* | `Fault`, `Pinch Detect`, `Over Torque` | Coral alert pulse + fault subtitle |
| `sleep` | `scs` | *(or `panel_sleep_mode: on`)* | `Sleeping`, `Sleep Mode` | Dim indigo glow |
| `off` | `off` | `off`, `powering_down` | `Off` | Muted matte bezel |
| `offline` | `unavailable` / `unknown` | `unavailable` / `unknown` | `unavailable` / `unknown` | Gray offline dot |

---

## 4. Hero Card (`custom:poobot-card`) & 3-Column `sections` Layout

- **Bundled Static Resource:** `www/poobot-card.js` (zero-dependency ES module, served at `/local/poobots/poobot-card.js` or `/poobots/poobot-card.js`, with `poobot-card-editor` UI config support).
- **Dashboard Templates (`examples/`):**
  - [`examples/dashboard-litterrobot.yaml`](../examples/dashboard-litterrobot.yaml) — works immediately today on stock cloud HA.
  - [`examples/dashboard-whiskerless.yaml`](../examples/dashboard-whiskerless.yaml) — local TLS MQTT setup with LitterHopper & local multi-cat weight attribution.
  - [`examples/dashboard-esphome.yaml`](../examples/dashboard-esphome.yaml) — full custom firmware drop-in with Auto-Cycle, Smart Cat Detection, WasteSense, Drawer Forecast, and `cat_tracker` BLE/weight sensors.

### Migrating Later Without Rewriting Anything
1. **Cloud (`litterrobot`) → Local (`whiskerless`):** Update `preset: whiskerless` (or keep `preset: auto` and change entity IDs/prefix in your dashboard YAML) + wire local weight-band helpers for multi-cat cards.
2. **`whiskerless` → Custom ESPHome (`esphome-litter-robot`):** Flash ESP32, adopt in ESPHome, set `preset: esphome`, and optionally bind `auto_cycle`, `smart_cat_detection`, `days_until_full`, and `wastesense` entities — zero changes to `www/poobot-card.js` required.
