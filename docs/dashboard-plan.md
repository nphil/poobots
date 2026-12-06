# Custom Dashboard & Animated Card Plan (`poobots` / `custom:poobot-card`)

Visual companion design for Home Assistant — matching the clean layout, dark-card ergonomics, animated inline SVG hero, Mushroom care controls, and Bubble Card popups established in [`nphil/opengarden`](https://github.com/nphil/opengarden) and our Kibble/room dashboards.

---

## 1. Dashboard Overview (`url_path: poobot`, `icon: mdi:cat`)

- **View Type:** Home Assistant `sections` (`max_columns: 3`) — crisp desktop 3-column layout, graceful mobile single-column stack.
- **No Exposed Scripts/Scenes:** All actions map directly to real `whiskerless` device entities or local helpers (respecting Home Assistant domain boundaries).

---

## 2. Hero Card: `custom:poobot-card` (Lovelace Lit/Custom Element)

Served statically via HA `/local/poobots/poobot-card.js` (or bundled under `www/`) and inspired by `custom:opengarden-card`:

### Visual Elements (Animated Inline SVG)
1. **Litter-Robot 4 Silhouette & Bezel:**
   - Outer housing shell with subtle dark brushed finish matching dark HA themes.
   - **Glowing Light Bar Arc:** Reflects live state (`ready` soft teal/cyan, `cat_detected` amber, `clean_cycle` slow pulse blue, `drawer_full` / `bonnet_removed` / `globe_motor_fault` coral/amber warning, `night_light` warm glow at bottom bezel scaled by `night_light_brightness`).
2. **Rotating Inner Globe + Dynamic Litter Bed:**
   - **Idle (`ready`):** Litter bed fill polygon inside the globe scales smoothly to `sensor.*_litter_level` (`0–100%`) with subtle texture flecks.
   - **Active Cycle (`cleaning` / `dumping` / `leveling` / `empty`):** CSS/SVG keyframe animation smoothly rotates the inner globe port & sifting grate matching cycle phase (`CCW` dump → `CW` level), while hiding transient unknown litter-level telemetry cleanly.
   - **Cat Present (`cat_detected`):** Soft animated presence silhouette / pulse inside the entry arch.
3. **Integrated Sub-Gauges & Badges:**
   - **Base Waste Drawer Bar:** Horizontal drawer cutaway at base showing `sensor.*_waste_drawer_level` (`%`) shifting from sage green (`<60%`) → amber (`60–84%`) → red (`≥85%` / `drawer_full`).
   - **Rear LitterHopper Silhouette Gauge:** Attached when `binary_sensor.*_hopper_connected` is `on`, displaying `sensor.*_hopper_level` / `hopper_fill` and pulsing amber on `hopper_empty`.
4. **Header Telemetry Pills + Bottom Action Strip:**
   - Top-left: Title + status badge + Wi-Fi RSSI icon + Bonnet/Fault alert chip (only prominent when faulted).
   - Top-right: Quick Schedule (`#poobot-schedule`) & Settings (`#poobot-settings`) icon buttons.
   - Bottom row: Primary action pill (**Clean Cycle** with confirmation guard if locked out), **Reset** (highlighted when `drawer_full` or faulted), **Refresh** state trigger.

---

## 3. Three-Column `sections` Layout

### Column 1 — **Litter Box** (Hero)
- `custom:poobot-card` (12 grid columns wide inside section)
- Status summary strip: Status (`sensor.*_status`), Last Cat Visit (`relative` time), Total Cycles (`sensor.*_clean_cycle_count`)

### Column 2 — **Care, Cycle & Supplies**
- **Litter & Waste Gauges:** Clean tile/bar cards for Litter Level (`%` / `mm` subtitle), Waste Drawer (`%` + last moved timestamp), LitterHopper Fill & Last Dispensed.
- **Quick Controls:**
  - Wait Time (`number.*_clean_cycle_wait`) stepper / slider
  - Night Light Mode (`select.*_night_light_mode`)
  - Hopper / Bonnet / Fault binary status chips
- **24-Hour Trends (`history-graph`):** Litter Level `%` + Waste Drawer `%` over 24 hours.

### Column 3 — **Cats & Activity**
- **Per-Cat Attribution Cards:**
  - Avatar (`image.*` entity when available in HA) + attributed weight (`lb`), Today's Visits counter, and Last Visit time.
  - Latest undifferentiated `sensor.*_pet_weight` readout + `event.*_cat_visit` / `clean_cycle` timeline.
  - Maintenance chips: Days since Deep Clean / Filter Change / Globe Clean (backed by `whiskerless` `date.*` entities).
- **7-Day Weight History (`history-graph`):** `sensor.*_pet_weight` across recent days to spot weight shifts early.

---

## 4. Bubble Card Popups (`horizontal-stack` / `#poobot-*`)

1. **`#poobot-schedule` — Sleep & Quiet Hours:**
   - Global Weekday Sleep toggle (`switch.*_weekday_sleep`)
   - Panel Sleep Time (`time.*_panel_sleep_time`) & Wake Time (`time.*_panel_wake_time`)
   - Per-day sleep/wake notes or future 7-day schedule editor
2. **`#poobot-settings` — Hardware, Safety & Calibration:**
   - Panel Lockout (`switch.*_keypad_lockout`)
   - Night Light Brightness (`number.*_night_light_brightness`)
   - Panel Brightness High / Low (`number.*_panel_brightness_high`, `_low`)
   - Diagnostics & Maintenance: Calibrate Litter Full/Empty (with double-confirm UI), Record Deep Clean / Filter Change / Globe Clean dates, and cautious Empty Cycle / Wi-Fi / Power controls hidden behind confirmation.

---

## 5. Cutover & Cleanup Sequence (Post-Provisioning)

1. Verify all `whiskerless` entities live & accurate for 1–2 cycles (`Clean`, `Refresh`, `LitterHopper`, `cat_visit`).
2. Update any automations / dashboards pointing from cloud `litterrobot` entities (`poobot_litter_box`, `poobot_waste_drawer`, etc.) to `whiskerless` entities (preserve friendly display names without repeating area name).
3. Build, deploy, and headless-Chromium verify (`1440×900` desktop + `390×844` mobile + popups) `custom:poobot-card` and the `poobot` dashboard.
4. Remove the legacy cloud `litterrobot` config entry (`Ignore` mDNS Whisker discovery once), audit recorder long-term statistics (`disabled_by == null`, zero orphans), and reload Spook cleanly.
