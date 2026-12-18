/**
 * Poobot Litter-Robot 4 Card — zero-dependency ES module for Home Assistant.
 *
 * Drop-in across three Home Assistant Litter-Robot 4 backends:
 *   - SisyphusMD/whiskerless (local TLS MQTT)
 *   - esphome-litter-robot / dc fork (custom ESPHome firmware + progressive slots)
 *   - Stock litterrobot (Whisker cloud integration)
 *
 * Features a sculpted dual-theme SVG Litter-Robot 4 silhouette with animated
 * clean-cycle globe rotation, live litter bed depth, base waste drawer gauge,
 * optional rear LitterHopper level gauge, status LED arch, cat-presence indicator,
 * Bubble Card popup integration, and a built-in hardware controls dialog.
 */

const CARD_VERSION = "0.3.2";

const ROLE_CANDIDATES = {
  whiskerless: {
    status: [["sensor", "status"]],
    litterLevel: [["sensor", "litter_level"]],
    wasteDrawer: [["sensor", "waste_drawer_level"]],
    petWeight: [["sensor", "last_cat_weight"], ["sensor", "pet_weight"]],
    totalCycles: [["sensor", "clean_cycles"], ["sensor", "clean_cycle_count"]],
    lastVisit: [["sensor", "last_cat_visit"]],
    cleanCycle: [["button", "clean_cycle"], ["button", "start_clean_cycle"]],
    reset: [["button", "reset"], ["button", "panel_reset"]],
    refresh: [["button", "refresh_telemetry"], ["button", "refresh"]],
    emptyCycle: [["button", "empty_cycle_danger"], ["button", "empty_cycle"], ["button", "start_empty_cycle"]],
    catDetected: [["binary_sensor", "cat_detected"]],
    drawerFull: [["binary_sensor", "waste_drawer_full"], ["binary_sensor", "drawer_full"], ["binary_sensor", "drawer_full_lockout"]],
    bonnetRemoved: [["binary_sensor", "bonnet_removed"]],
    motorFault: [["binary_sensor", "globe_motor_fault"]],
    sleepMode: [["binary_sensor", "sleep_mode"], ["binary_sensor", "panel_sleep_mode"]],
    laserDirty: [["binary_sensor", "laser_dirty"]],
    hopperConnected: [["binary_sensor", "hopper_connected"], ["binary_sensor", "hopper"], ["switch", "litter_hopper"]],
    hopperEmpty: [["binary_sensor", "hopper_empty"], ["binary_sensor", "hopper_out_of_litter"]],
    hopperStatus: [["sensor", "hopper_status"]],
    hopperLevel: [["sensor", "hopper_level"], ["sensor", "hopper_reading"]],
    nightLightMode: [["select", "night_light_mode"], ["select", "night_light"]],
    nightLightBrightness: [["number", "night_light_brightness"]],
    panelBrightness: [["number", "panel_brightness"], ["number", "panel_brightness_bright_room"], ["number", "panel_brightness_high"]],
    waitTime: [["number", "clean_cycle_wait_time"], ["number", "clean_cycle_wait"]],
    keypadLockout: [["switch", "control_lock"], ["switch", "keypad_lockout"]],
    weekdaySleep: [["switch", "sleep_mode"], ["switch", "weekday_sleep_schedule"], ["switch", "weekday_sleep"]],
    usbPortPower: [["switch", "usb_port_power"]],
    sleepTime: [["time", "panel_sleep_time"]],
    wakeTime: [["time", "panel_wake_time"]],
  },
  esphome: {
    status: [["sensor", "robot_status"], ["sensor", "status"]],
    litterLevel: [["sensor", "litter_level"]],
    wasteDrawer: [["sensor", "waste_drawer_level"], ["sensor", "waste_drawer"]],
    petWeight: [["sensor", "last_cat_weight"], ["sensor", "cat_weight"], ["sensor", "pet_weight"]],
    totalCycles: [["sensor", "clean_cycles"], ["sensor", "clean_cycle_count"]],
    lastVisit: [["sensor", "last_visit"], ["sensor", "last_cat_visit"]],
    cleanCycle: [["button", "manual_cycle"], ["button", "clean_cycle"], ["button", "cycle"]],
    reset: [["button", "reset"]],
    emptyCycle: [["button", "empty_litter"], ["button", "empty_cycle"]],
    catDetected: [["binary_sensor", "cat_confirmed"], ["binary_sensor", "cat_detected"], ["binary_sensor", "weight_detected"]],
    drawerFull: [["binary_sensor", "waste_drawer_full"], ["binary_sensor", "drawer_full"]],
    bonnetRemoved: [["binary_sensor", "bonnet_removed"], ["binary_sensor", "bonnet"]],
    motorFault: [["sensor", "fault"], ["binary_sensor", "fault"]],
    sleepMode: [["binary_sensor", "sleeping"], ["binary_sensor", "sleep_mode"]],
    laserDirty: [["binary_sensor", "laser_dirty"]],
    hopperConnected: [["switch", "hopper"], ["switch", "litter_hopper"]],
    hopperEmpty: [["binary_sensor", "hopper_empty"]],
    hopperStatus: [["sensor", "hopper_status"]],
    nightLightMode: [["select", "night_light_mode"]],
    nightLightBrightness: [["select", "night_light_brightness"], ["number", "night_light_brightness"]],
    panelBrightness: [["select", "panel_brightness"], ["number", "panel_brightness"]],
    waitTime: [["select", "clean_cycle_delay"], ["number", "clean_cycle_delay"]],
    keypadLockout: [["switch", "control_panel_lockout"], ["switch", "panel_lockout"]],
    weekdaySleep: [["switch", "sleep_override"], ["switch", "sleep_schedule"]],
    // Progressive enhancement slots
    autoCycle: [["switch", "auto_cycle"]],
    smartCatDetection: [["switch", "smart_cat_detection"]],
    daysUntilFull: [["sensor", "days_until_drawer_full"]],
    drawerCyclesLeft: [["sensor", "drawer_cycles_until_full"]],
    litterLow: [["binary_sensor", "litter_low"]],
    filterDue: [["binary_sensor", "filter_due"]],
    needsAttention: [["sensor", "needs_attention"]],
    wastesenseVerdict: [["sensor", "last_waste"], ["sensor", "wastesense_verdict"], ["sensor", "waste_type"]],
    odorControl: [["switch", "odor_control"]],
    // STM32H563 live-motion & hardware telemetry slots
    cyclePhase: [["sensor", "cycle_phase"]],
    cycleSubStatus: [["sensor", "cycle_sub_status"]],
    hallSensor: [["sensor", "hall_sensor"]],
    globeMotorCurrent: [["sensor", "globe_motor_current"]],
    hopperMotorCurrent: [["sensor", "hopper_motor_current"]],
    liveScaleWeight: [["sensor", "live_scale_weight"]],
    usbPortPower: [["switch", "usb_port_power"]],
    tareScale: [["button", "tare_scale"]],
    dispenseLitter: [["button", "dispense_litter_3s"], ["button", "dispense_litter"]],
    firmwareUpdate: [["update", "firmware"], ["update", "poobot_firmware"]],
  },
  litterrobot: {
    status: [["sensor", "status_code"]],
    litterLevel: [["sensor", "litter_level"]],
    wasteDrawer: [["sensor", "waste_drawer"]],
    petWeight: [["sensor", "pet_weight"]],
    totalCycles: [["sensor", "total_cycles"]],
    lastVisit: [["sensor", "last_seen"]],
    cleanCycle: [["vacuum", "litter_box"]],
    reset: [["button", "reset"]],
    laserDirty: [["binary_sensor", "laser_dirty"]],
    hopperConnected: [["binary_sensor", "hopper_connected"]],
    hopperStatus: [["sensor", "hopper_status"]],
    nightLightMode: [["select", "globe_light"]],
    nightLightBrightness: [["select", "globe_brightness"]],
    panelBrightness: [["select", "panel_brightness"]],
    waitTime: [["select", "clean_cycle_wait_time_minutes"]],
    keypadLockout: [["switch", "panel_lockout"]],
    weekdaySleep: [["switch", "sleep_mode"]],
  },
};

const ALL_PRESETS = ["whiskerless", "esphome", "litterrobot"];

const STOCK_STATUS_MAP = {
  rdy: "ready",
  csi: "cat_detected",
  cd: "cat_detected",
  cst: "cat_timing",
  ccp: "cleaning",
  ccc: "cleaning",
  pwru: "cleaning",
  ec: "empty",
  p: "paused",
  df1: "drawer_full",
  df2: "drawer_full",
  dfs: "drawer_full",
  br: "bonnet_removed",
  scs: "sleep",
  off: "off",
  pwrd: "off",
  offline: "offline",
  ot: "fault",
  otf: "fault",
  spf: "fault",
  pd: "fault",
  scf: "fault",
  csf: "fault",
  hpf: "fault",
  dhf: "fault",
  dpf: "fault",
  sdf: "fault",
};

const STATUS_LABELS = {
  ready: "Ready",
  cat_detected: "Cat detected",
  cat_timing: "Waiting to cycle",
  cleaning: "Clean cycle",
  empty: "Empty cycle",
  paused: "Paused",
  drawer_full: "Drawer full",
  bonnet_removed: "Bonnet removed",
  fault: "Fault",
  sleep: "Sleep mode",
  off: "Off",
  offline: "Offline",
};

// Verified STM32H563 (0x4E/0x4F/0x53/0x54) physical globe kinematics:
// Constant ~3.4 deg/s angular rate; 2.0 s dump pause & 1.9 s leveling pause (sub_status = 12).
const LIVE_CYCLE_PHASES = {
  1: { start: 0,    end: 0,    dur: 0.6,  label: "" },
  2: { start: 0,    end: -180, dur: 53.5, label: "Sifting to dump",     pausedLabel: "Dumping waste" },
  3: { start: -180, end: -162, dur: 5.4,  label: "Clearing dump" },
  4: { start: -162, end: 32,   dur: 55.6, label: "Returning & leveling", pausedLabel: "Leveling litter" },
  5: { start: 32,   end: 0,    dur: 7.7,  label: "Settling home" },
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatNum(value, decimals = 0) {
  const n = Number(value);
  if (!Number.isFinite(n)) return null;
  return decimals > 0 ? n.toFixed(decimals) : String(Math.round(n));
}

function slugifyPrefix(raw) {
  return String(raw || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

function detectPlatform(hass, config) {
  const preset = String(config?.preset || "auto").toLowerCase();
  if (ALL_PRESETS.includes(preset)) return preset;

  const reg = hass?.entities || {};
  const states = hass?.states || {};

  if (config?.device_id) {
    for (const entry of Object.values(reg)) {
      if (entry?.device_id === config.device_id) {
        if (entry.platform === "poobots") return "whiskerless";
        if (ALL_PRESETS.includes(entry.platform)) return entry.platform;
      }
    }
  }

  const pfx = slugifyPrefix(config?.prefix || config?.name || "");
  if (pfx) {
    if (states[`sensor.${pfx}_status_code`] || states[`vacuum.${pfx}_litter_box`]) return "litterrobot";
    if (states[`sensor.${pfx}_robot_status`] || states[`button.${pfx}_manual_cycle`]) return "esphome";
    if (states[`sensor.${pfx}_status`] || states[`sensor.${pfx}_waste_drawer_level`]) return "whiskerless";
  }

  for (const entry of Object.values(reg)) {
    if (entry?.platform === "poobots" || entry?.platform === "whiskerless") return "whiskerless";
  }
  for (const eid of Object.keys(states)) {
    if (eid.endsWith("_status_code")) return "litterrobot";
    if (eid.endsWith("_robot_status") && eid.startsWith("sensor.")) return "esphome";
  }
  return "whiskerless";
}

function resolvePoobotEntities(hass, config) {
  const platform = detectPlatform(hass, config);
  const reg = hass?.entities || {};
  const states = hass?.states || {};
  const deviceId = config?.device_id || "";
  const prefix = slugifyPrefix(config?.prefix || (!deviceId ? config?.name : "") || "");

  let pool = [];
  if (deviceId) {
    pool = Object.keys(reg).filter((eid) => reg[eid]?.device_id === deviceId);
  }
  if (!pool.length) {
    const matchPlatforms = platform === "whiskerless" ? new Set(["poobots", "whiskerless"]) : new Set([platform]);
    const platEntries = Object.keys(reg).filter((eid) => matchPlatforms.has(reg[eid]?.platform));
    if (prefix) {
      const filtered = platEntries.filter((eid) => {
        const obj = eid.split(".")[1] || "";
        return obj.startsWith(`${prefix}_`);
      });
      pool = filtered.length ? filtered : [];
    } else if (platEntries.length) {
      const firstDev = reg[platEntries[0]]?.device_id;
      pool = firstDev
        ? platEntries.filter((eid) => reg[eid]?.device_id === firstDev)
        : platEntries;
    }
  }
  if (!pool.length) {
    pool = Object.keys(states).filter((eid) => {
      if (!prefix) return /(poobot|litter|robot)/i.test(eid);
      const obj = eid.split(".")[1] || "";
      return obj.startsWith(`${prefix}_`);
    });
  }

  // Build ordered candidate table: chosen platform first, then other presets as fallback
  const orderedPresets = [platform, ...ALL_PRESETS.filter((p) => p !== platform)];
  const map = { platform, deviceId };
  const allRoles = new Set([
    ...Object.keys(ROLE_CANDIDATES.whiskerless),
    ...Object.keys(ROLE_CANDIDATES.esphome),
    ...Object.keys(ROLE_CANDIDATES.litterrobot),
  ]);

  for (const role of allRoles) {
    const override = config?.entities?.[role];
    if (override) {
      map[role] = override;
      continue;
    }
    let found = null;
    for (const p of orderedPresets) {
      const pairs = ROLE_CANDIDATES[p]?.[role];
      if (!pairs) continue;
      for (const [domain, suffix] of pairs) {
        if (prefix) {
          const direct = `${domain}.${prefix}_${suffix}`;
          if (states[direct]) {
            found = direct;
            break;
          }
        }
        const matches = pool.filter(
          (eid) => eid.startsWith(`${domain}.`) && eid.endsWith(`_${suffix}`)
        );
        if (matches.length) {
          matches.sort((a, b) => a.length - b.length);
          found = matches[0];
          break;
        }
      }
      if (found) break;
    }
    if (found) map[role] = found;
  }

  return map;
}

function normalizeStatus(rawStatus, helpers) {
  const {
    bonnetRemoved,
    motorFault,
    drawerFull,
    catDetected,
    sleepMode,
  } = helpers;

  const raw = String(rawStatus ?? "").trim().toLowerCase();
  if (!raw || raw === "unavailable" || raw === "unknown") {
    return "offline";
  }

  if (STOCK_STATUS_MAP[raw]) {
    const mapped = STOCK_STATUS_MAP[raw];
    if (mapped === "ready") {
      if (bonnetRemoved) return "bonnet_removed";
      if (motorFault) return "fault";
      if (drawerFull) return "drawer_full";
      if (catDetected) return "cat_detected";
      if (sleepMode) return "sleep";
    }
    return mapped;
  }

  if (bonnetRemoved || raw.includes("bonnet")) return "bonnet_removed";
  if (motorFault || raw.includes("fault") || raw.includes("pinch") || raw.includes("torque")) return "fault";
  if (raw.includes("empty")) return "empty";
  if (raw.includes("clean") || raw.includes("dump") || raw.includes("level") || raw.includes("power_up_cycle") || raw.includes("power-up cycle")) return "cleaning";
  if (raw.includes("timing") || raw.includes("wait")) return "cat_timing";
  if (catDetected || raw.includes("cat_detected") || raw.includes("cat detected")) return "cat_detected";
  if (drawerFull || raw.includes("drawer_full") || raw.includes("drawer full") || raw.includes("stopped: drawer")) return "drawer_full";
  if (raw.includes("pause")) return "paused";
  if (sleepMode || raw.includes("sleep")) return "sleep";
  if (raw === "off" || raw.includes("powering_down") || raw.includes("powering down")) return "off";
  if (raw.includes("ready") || raw.includes("idle") || raw.includes("docked")) return "ready";
  return "ready";
}

const STYLES = `
:host {
  display: block;
  container-type: inline-size;
  --pb-teal: #2dd4bf;
  --pb-blue: #38bdf8;
  --pb-blue-deep: #0284c7;
  --pb-amber: #f59e0b;
  --pb-amber-glow: #fbbf24;
  --pb-coral: #f87171;
  --pb-green: #34d399;
  --pb-indigo: #818cf8;
  --pb-radius: var(--ha-card-border-radius, 12px);
}
:host([data-theme="light"]) {
  --pb-teal: #0d9488;
  --pb-blue: #0284c7;
  --pb-blue-deep: #0369a1;
  --pb-amber: #d97706;
  --pb-amber-glow: #f59e0b;
  --pb-coral: #dc2626;
  --pb-green: #059669;
  --pb-indigo: #6366f1;
}

ha-card {
  overflow: hidden;
  border-radius: var(--pb-radius);
  font-family: var(--paper-font-body1_-_font-family, Roboto, system-ui, sans-serif);
  background: var(--ha-card-background, var(--card-background-color, #1c1c1e));
  color: var(--primary-text-color);
  transition: border-color 150ms ease;
}

.pb-shell {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  padding: 16px;
}

@container (min-width: 520px) {
  .pb-shell {
    grid-template-columns: minmax(235px, 0.96fr) 1.14fr;
    align-items: center;
    gap: 22px;
    padding: 20px;
  }
}

.pb-stage {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  border-radius: 14px;
  padding: 12px 10px 8px;
  background:
    radial-gradient(
      ellipse 80% 52% at 50% 34%,
      color-mix(in srgb, var(--pb-stage-tint, var(--pb-blue)) 14%, transparent),
      transparent 74%
    ),
    radial-gradient(
      ellipse 68% 30% at 50% 88%,
      color-mix(in srgb, var(--pb-teal) 7%, transparent),
      transparent 76%
    ),
    color-mix(in srgb, var(--primary-text-color) 3.5%, transparent);
  border: 1px solid color-mix(in srgb, var(--primary-text-color) 8%, transparent);
  transition: background 240ms ease;
}

.pb-stage[data-state="ready"] { --pb-stage-tint: var(--pb-teal); }
.pb-stage[data-state="cleaning"],
.pb-stage[data-state="empty"] { --pb-stage-tint: var(--pb-blue); }
.pb-stage[data-state="cat_detected"],
.pb-stage[data-state="cat_timing"],
.pb-stage[data-state="paused"] { --pb-stage-tint: var(--pb-amber); }
.pb-stage[data-state="drawer_full"],
.pb-stage[data-state="bonnet_removed"],
.pb-stage[data-state="fault"] { --pb-stage-tint: var(--pb-coral); }
.pb-stage[data-state="sleep"] { --pb-stage-tint: var(--pb-indigo); }
.pb-stage[data-state="off"],
.pb-stage[data-state="offline"] { --pb-stage-tint: #64748b; }

.pb-svg {
  width: 100%;
  max-width: 292px;
  height: auto;
  display: block;
}

.pb-hopper-group {
  transition: opacity 240ms ease, transform 240ms ease;
}

.pb-globe-drum {
  transform-origin: 150px 124px;
  transition: transform 350ms ease;
}

.pb-stage[data-state="cleaning"] .pb-globe-drum {
  animation: pb-clean-spin 6.5s ease-in-out infinite;
}

.pb-stage[data-state="empty"] .pb-globe-drum {
  animation: pb-empty-spin 4.8s linear infinite;
}

.pb-stage[data-motion="live"] .pb-globe-drum {
  animation: none !important;
  transition: none;
  will-change: transform;
}

.pb-litter-group {
  transform-origin: 150px 168px;
  transition: transform 280ms ease, opacity 280ms ease;
}

.pb-stage[data-motion="live"] .pb-litter-group {
  transition: none;
  will-change: transform, opacity;
}

.pb-stage[data-hopper-dispensing="on"] .pb-hopper-led {
  animation: pb-hopper-pulse 0.75s ease-in-out infinite;
}

.pb-stage[data-hopper-dispensing="on"] .pb-hopper-fill {
  animation: pb-hopper-shimmer 1.1s ease-in-out infinite;
}

.pb-light-bar {
  transition: stroke 240ms ease, opacity 240ms ease;
}

.pb-stage[data-state="cleaning"] .pb-light-bar,
.pb-stage[data-state="empty"] .pb-light-bar,
.pb-stage[data-state="cat_detected"] .pb-light-bar,
.pb-stage[data-state="drawer_full"] .pb-light-bar,
.pb-stage[data-state="fault"] .pb-light-bar,
.pb-stage[data-state="bonnet_removed"] .pb-light-bar {
  animation: pb-arch-pulse 2.2s ease-in-out infinite;
}

.pb-cat-presence {
  opacity: 0;
  transform-origin: 150px 176px;
  transition: opacity 240ms ease;
}

.pb-stage[data-cat="on"] .pb-cat-presence {
  opacity: 0.94;
  animation: pb-cat-breathe 3.2s ease-in-out infinite;
}

.pb-night-wash,
.pb-litter-bed,
.pb-drawer-fill,
.pb-hopper-fill {
  transition: all 280ms ease;
}

.pb-stage[data-state="cleaning"]:not([data-motion="live"]) .pb-litter-bed,
.pb-stage[data-state="empty"]:not([data-motion="live"]) .pb-litter-bed {
  opacity: 0.48;
}

@keyframes pb-clean-spin {
  0% { transform: rotate(0deg); }
  45% { transform: rotate(-145deg); }
  55% { transform: rotate(-145deg); }
  100% { transform: rotate(0deg); }
}

@keyframes pb-empty-spin {
  0% { transform: rotate(0deg); }
  100% { transform: rotate(-360deg); }
}

@keyframes pb-arch-pulse {
  0%, 100% { opacity: 0.72; }
  50% { opacity: 1; }
}

@keyframes pb-cat-breathe {
  0%, 100% { transform: scale(1); }
  50% { transform: scale(1.03); }
}

@keyframes pb-hopper-pulse {
  0%, 100% { opacity: 0.55; }
  50% { opacity: 1; }
}

@keyframes pb-hopper-shimmer {
  0%, 100% { opacity: 0.78; }
  50% { opacity: 1; }
}

.pb-panel {
  display: flex;
  flex-direction: column;
  gap: 13px;
  min-width: 0;
}

.pb-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.pb-title-wrap {
  min-width: 0;
}

.pb-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  line-height: 1.2;
  letter-spacing: -0.01em;
}

.pb-subtitle {
  margin: 4px 0 0;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--secondary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.pb-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: none;
  background: var(--pb-teal);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--pb-teal) 22%, transparent);
}
.pb-dot[data-tone="blue"] {
  background: var(--pb-blue);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--pb-blue) 22%, transparent);
}
.pb-dot[data-tone="amber"] {
  background: var(--pb-amber);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--pb-amber) 24%, transparent);
}
.pb-dot[data-tone="coral"] {
  background: var(--pb-coral);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--pb-coral) 24%, transparent);
}
.pb-dot[data-tone="indigo"] {
  background: var(--pb-indigo);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--pb-indigo) 22%, transparent);
}
.pb-dot[data-tone="muted"] {
  background: #64748b;
  box-shadow: none;
}

.pb-gear {
  appearance: none;
  -webkit-tap-highlight-color: transparent;
  border: 1px solid color-mix(in srgb, var(--primary-text-color) 10%, transparent);
  background: color-mix(in srgb, var(--primary-text-color) 4%, transparent);
  color: var(--secondary-text-color);
  width: 34px;
  height: 34px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  cursor: pointer;
  flex: none;
  transition: background 140ms ease, color 140ms ease;
}

.pb-levels {
  padding: 12px 13px;
  border-radius: 12px;
  background: color-mix(in srgb, var(--primary-text-color) 4%, transparent);
  border: 1px solid color-mix(in srgb, var(--primary-text-color) 7%, transparent);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pb-meter-row {
  -webkit-tap-highlight-color: transparent;
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 3px 4px;
  margin: -3px -4px;
  border-radius: 8px;
  transition: background 140ms ease;
}
.pb-meter-row[data-clickable="true"] {
  cursor: pointer;
}
.pb-btn:focus,
.pb-gear:focus,
button.pb-chip:focus,
.pb-footer:focus,
.pb-meter-row:focus {
  outline: none;
}
@media (hover: hover) and (pointer: fine) {
  .pb-gear:hover {
    background: color-mix(in srgb, var(--primary-text-color) 9%, transparent);
    color: var(--primary-text-color);
  }
  .pb-meter-row[data-clickable="true"]:hover {
    background: color-mix(in srgb, var(--primary-text-color) 5%, transparent);
  }
  .pb-btn:hover {
    background: color-mix(in srgb, var(--primary-text-color) 8%, transparent);
  }
  button.pb-chip:hover {
    background: color-mix(in srgb, var(--primary-text-color) 9%, transparent);
  }
  .pb-footer:hover {
    color: var(--primary-text-color);
  }
  .pb-btn:focus-visible,
  .pb-gear:focus-visible,
  button.pb-chip:focus-visible,
  .pb-footer:focus-visible,
  .pb-meter-row:focus-visible {
    outline: 2px solid var(--pb-blue);
    outline-offset: 2px;
  }
}
.pb-btn:active:not(:disabled) {
  transform: scale(0.985);
}
@media (prefers-reduced-motion: reduce) {
  .pb-stage * {
    animation: none !important;
  }
}

.pb-meter-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}

.pb-meter-label {
  font-weight: 500;
  color: var(--primary-text-color);
}

.pb-meter-val {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  font-size: 13px;
  color: var(--secondary-text-color);
}

.pb-meter-val strong {
  color: var(--primary-text-color);
  font-weight: 600;
}

.pb-track {
  position: relative;
  height: 7px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--primary-text-color) 12%, transparent);
  overflow: hidden;
}

.pb-fill {
  height: 100%;
  border-radius: 999px;
  width: 0%;
  background: var(--pb-teal);
  transition: width 300ms ease, background 220ms ease;
}
.pb-fill[data-tone="ok"] { background: var(--pb-green); }
.pb-fill[data-tone="teal"] { background: var(--pb-teal); }
.pb-fill[data-tone="blue"] { background: var(--pb-blue); }
.pb-fill[data-tone="amber"] { background: var(--pb-amber); }
.pb-fill[data-tone="coral"] { background: var(--pb-coral); }

.pb-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 9px;
}

.pb-btn {
  appearance: none;
  -webkit-tap-highlight-color: transparent;
  border: 1px solid color-mix(in srgb, var(--primary-text-color) 10%, transparent);
  background: color-mix(in srgb, var(--primary-text-color) 4%, transparent);
  color: var(--primary-text-color);
  border-radius: 10px;
  padding: 9px 11px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  transition: background 140ms ease, border-color 140ms ease, color 140ms ease;
}
.pb-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.pb-btn[data-active="cycling"] {
  background: color-mix(in srgb, var(--pb-blue) 16%, transparent);
  border-color: color-mix(in srgb, var(--pb-blue) 45%, transparent);
  color: var(--pb-blue);
}
.pb-btn[data-tone="alert"] {
  background: color-mix(in srgb, var(--pb-coral) 16%, transparent);
  border-color: color-mix(in srgb, var(--pb-coral) 45%, transparent);
  color: var(--pb-coral);
}

.pb-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.pb-chip {
  appearance: none;
  font-family: inherit;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  background: color-mix(in srgb, var(--primary-text-color) 5%, transparent);
  border: 1px solid color-mix(in srgb, var(--primary-text-color) 8%, transparent);
  color: var(--primary-text-color);
  line-height: 1.25;
}
button.pb-chip {
  -webkit-tap-highlight-color: transparent;
  cursor: pointer;
}

.pb-chip-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.9;
}
.pb-chip[data-tone="teal"] {
  color: var(--pb-teal);
  border-color: color-mix(in srgb, var(--pb-teal) 32%, transparent);
}
.pb-chip[data-tone="ok"] {
  color: var(--pb-green);
  border-color: color-mix(in srgb, var(--pb-green) 32%, transparent);
}
.pb-chip[data-tone="blue"] {
  color: var(--pb-blue);
  border-color: color-mix(in srgb, var(--pb-blue) 32%, transparent);
}
.pb-chip[data-tone="amber"] {
  color: var(--pb-amber);
  background: color-mix(in srgb, var(--pb-amber) 12%, transparent);
  border-color: color-mix(in srgb, var(--pb-amber) 35%, transparent);
}
.pb-chip[data-tone="coral"] {
  color: var(--pb-coral);
  background: color-mix(in srgb, var(--pb-coral) 12%, transparent);
  border-color: color-mix(in srgb, var(--pb-coral) 35%, transparent);
}

.pb-footer {
  -webkit-tap-highlight-color: transparent;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 2px;
  font-size: 12px;
  color: var(--secondary-text-color);
  cursor: pointer;
}

dialog.pb-dialog {
  width: min(440px, 92vw);
  border-radius: 16px;
  border: 1px solid color-mix(in srgb, var(--primary-text-color) 12%, transparent);
  background: var(--ha-card-background, var(--card-background-color, #1c1c1e));
  color: var(--primary-text-color);
  padding: 0;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
}
dialog.pb-dialog::backdrop {
  background: rgba(0, 0, 0, 0.55);
  backdrop-filter: blur(4px);
}
.pb-dlg-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 15px 18px;
  border-bottom: 1px solid color-mix(in srgb, var(--primary-text-color) 8%, transparent);
}
.pb-dlg-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}
.pb-dlg-close {
  appearance: none;
  border: none;
  background: transparent;
  color: var(--secondary-text-color);
  font-size: 22px;
  line-height: 1;
  cursor: pointer;
  padding: 2px 6px;
}
.pb-dlg-body {
  padding: 14px 18px 18px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  max-height: 74vh;
  overflow-y: auto;
}
.pb-dlg-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pb-dlg-label {
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--secondary-text-color);
}
.pb-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--primary-text-color) 4%, transparent);
  font-size: 13px;
}
.pb-ctrl {
  font-family: inherit;
  font-size: 13px;
  padding: 5px 8px;
  border-radius: 8px;
  border: 1px solid color-mix(in srgb, var(--primary-text-color) 14%, transparent);
  background: color-mix(in srgb, var(--primary-text-color) 6%, transparent);
  color: var(--primary-text-color);
}
`;

const SVG_MARKUP = `
<svg class="pb-svg" viewBox="0 0 320 302" role="img" aria-label="Litter-Robot 4 illustration">
  <defs>
    <radialGradient id="pb-floor-shadow" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#000000" stop-opacity="0.34"/>
      <stop offset="65%" stop-color="#000000" stop-opacity="0.12"/>
      <stop offset="100%" stop-color="#000000" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="pb-shell-dark" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#2c3747"/>
      <stop offset="55%" stop-color="#1b2330"/>
      <stop offset="100%" stop-color="#111722"/>
    </linearGradient>
    <linearGradient id="pb-shell-light" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#ffffff"/>
      <stop offset="58%" stop-color="#eef2f6"/>
      <stop offset="100%" stop-color="#d8e1eb"/>
    </linearGradient>
    <linearGradient id="pb-cavity-dark" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#0f1724"/>
      <stop offset="100%" stop-color="#172231"/>
    </linearGradient>
    <linearGradient id="pb-rim-metal" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#94a3b8" stop-opacity="0.55"/>
      <stop offset="50%" stop-color="#f8fafc" stop-opacity="0.28"/>
      <stop offset="100%" stop-color="#475569" stop-opacity="0.50"/>
    </linearGradient>
    <radialGradient id="pb-night-grad" cx="50%" cy="18%" r="72%">
      <stop offset="0%" stop-color="#bae6fd" stop-opacity="0.34"/>
      <stop offset="65%" stop-color="#38bdf8" stop-opacity="0.08"/>
      <stop offset="100%" stop-color="#38bdf8" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="pb-litter-grad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#cbd5e1"/>
      <stop offset="100%" stop-color="#7c8a9b"/>
    </linearGradient>
    <linearGradient id="pb-drawer-ok" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#10b981"/>
      <stop offset="100%" stop-color="#34d399"/>
    </linearGradient>
    <linearGradient id="pb-drawer-warn" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#d97706"/>
      <stop offset="100%" stop-color="#fbbf24"/>
    </linearGradient>
    <linearGradient id="pb-drawer-full" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#dc2626"/>
      <stop offset="100%" stop-color="#f87171"/>
    </linearGradient>
    <filter id="pb-glow" x="-25%" y="-25%" width="150%" height="150%">
      <feGaussianBlur stdDeviation="3.4" result="blur"/>
      <feMerge>
        <feMergeNode in="blur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
    <clipPath id="pb-cavity-clip">
      <circle cx="150" cy="124" r="72"/>
    </clipPath>
    <clipPath id="pb-drawer-clip">
      <rect x="80" y="240" width="140" height="22" rx="7"/>
    </clipPath>
    <clipPath id="pb-hopper-clip">
      <rect x="255" y="88" width="11" height="86" rx="5.5"/>
    </clipPath>
  </defs>

  <!-- Grounded ambient shadow -->
  <ellipse cx="156" cy="290" rx="108" ry="8" fill="url(#pb-floor-shadow)"/>

  <!-- Optional rear LitterHopper attachment -->
  <g class="pb-hopper-group" opacity="0">
    <path class="pb-hopper-body"
          d="M208,60 C242,56 268,64 276,86 L280,196 C280,210 268,218 252,218 L220,218 Z"
          fill="url(#pb-shell-dark)" stroke="rgba(255,255,255,0.14)" stroke-width="1.2"/>
    <path d="M222,66 L268,76" stroke="url(#pb-rim-metal)" stroke-width="1.3" stroke-linecap="round" opacity="0.5"/>
    <rect x="255" y="88" width="11" height="86" rx="5.5" fill="#09101a" stroke="rgba(255,255,255,0.14)" stroke-width="1"/>
    <g clip-path="url(#pb-hopper-clip)">
      <rect class="pb-hopper-fill" x="255" y="106" width="11" height="68" fill="url(#pb-litter-grad)"/>
    </g>
    <circle class="pb-hopper-led" cx="260.5" cy="192" r="3" fill="#34d399"/>
  </g>

  <!-- Outer bonnet & curved globe housing -->
  <path class="pb-outer-shell"
        d="M44,148 C44,58 84,12 150,12 C216,12 256,58 256,148 L250,218 L50,218 Z"
        fill="url(#pb-shell-dark)" stroke="rgba(255,255,255,0.16)" stroke-width="1.2"/>

  <!-- Outer sculptural rim highlight & inner dark bevel (cleanly above pedestal seam) -->
  <circle cx="150" cy="124" r="84" fill="none" stroke="url(#pb-rim-metal)" stroke-width="1.6"/>
  <circle cx="150" cy="124" r="78" fill="#0b111c" stroke="rgba(255,255,255,0.08)" stroke-width="1"/>

  <!-- Inner rotating globe cavity -->
  <circle cx="150" cy="124" r="72" fill="url(#pb-cavity-dark)"/>
  <g clip-path="url(#pb-cavity-clip)">
    <!-- Night-light top illumination wash -->
    <circle class="pb-night-wash" cx="150" cy="124" r="72" fill="url(#pb-night-grad)" opacity="0.5"/>

    <!-- Rotating drum assembly (animates during cleaning/empty) -->
    <g class="pb-globe-drum">
      <circle cx="150" cy="124" r="66" fill="none" stroke="rgba(148,163,184,0.14)" stroke-width="1.5" stroke-dasharray="14 8"/>
      <!-- Sifting grate / liner shoulder arcs -->
      <path d="M86,130 C98,104 118,88 150,88 C182,88 202,104 214,130"
            fill="none" stroke="rgba(148,163,184,0.22)" stroke-width="2" stroke-linecap="round"/>
      <!-- Waste drop port pocket at top-back of drum -->
      <rect x="130" y="58" width="40" height="12" rx="6" fill="#070c14" stroke="rgba(148,163,184,0.18)" stroke-width="1"/>
      <line x1="108" y1="72" x2="118" y2="88" stroke="rgba(148,163,184,0.18)" stroke-width="1.6" stroke-linecap="round"/>
      <line x1="192" y1="72" x2="182" y2="88" stroke="rgba(148,163,184,0.18)" stroke-width="1.6" stroke-linecap="round"/>
    </g>

    <!-- Dynamic litter bed -->
    <g class="pb-litter-group">
      <path class="pb-litter-bed"
            d="M72,160 Q150,166 228,160 L228,202 L72,202 Z"
            fill="url(#pb-litter-grad)"/>
      <path class="pb-litter-crest"
            d="M80,161 Q150,167 220,161"
            fill="none" stroke="#f8fafc" stroke-width="1.2" opacity="0.45" stroke-linecap="round"/>
      <g class="pb-litter-specks" fill="#475569" opacity="0.42">
        <circle cx="118" cy="172" r="1.4"/>
        <circle cx="136" cy="179" r="1.1"/>
        <circle cx="152" cy="170" r="1.5"/>
        <circle cx="168" cy="177" r="1.2"/>
        <circle cx="185" cy="172" r="1.3"/>
      </g>
    </g>

    <!-- Minimalist cat silhouette inside arch when cat_detected is active -->
    <g class="pb-cat-presence">
      <path d="M127,174 C126,156 132,141 137,131 L134,118 L143,126 C148,124 152,124 157,126 L166,118 L163,131 C168,141 174,156 173,174 Z"
            fill="#fbbf24" opacity="0.88"/>
      <ellipse cx="150" cy="174" rx="28" ry="6" fill="#f59e0b" opacity="0.30"/>
    </g>
  </g>

  <!-- Curved status LED bezel light bar along upper entry arch -->
  <path d="M79,98 A79,79 0 0,1 221,98" fill="none" stroke="rgba(15,23,42,0.55)" stroke-width="6.5" stroke-linecap="round"/>
  <path class="pb-light-bar" d="M79,98 A79,79 0 0,1 221,98"
        fill="none" stroke="#2dd4bf" stroke-width="4.8" stroke-linecap="round" filter="url(#pb-glow)" opacity="0.92"/>

  <!-- Bezel control button dots (Connect/Cycle/Reset/Empty/Power silhouette) -->
  <g fill="#64748b" opacity="0.65">
    <circle cx="126" cy="27" r="2.2"/>
    <circle cx="138" cy="25.5" r="2.2"/>
    <circle cx="150" cy="25" r="2.5"/>
    <circle cx="162" cy="25.5" r="2.2"/>
    <circle cx="174" cy="27" r="2.2"/>
  </g>

  <!-- Entry step sill lip (between globe rim and pedestal seam) -->
  <rect x="104" y="213" width="92" height="6" rx="3" fill="url(#pb-rim-metal)" opacity="0.72"/>

  <!-- Lower base pedestal + waste drawer skirt (cleanly separated below globe rim) -->
  <path class="pb-base-body"
        d="M50,220 L250,220 L260,268 C261,278 252,284 238,284 L62,284 C48,284 39,278 40,268 Z"
        fill="url(#pb-shell-dark)" stroke="rgba(255,255,255,0.16)" stroke-width="1.2"/>

  <!-- Base waste drawer cutaway fill meter -->
  <rect x="80" y="240" width="140" height="22" rx="7" fill="#09101a" stroke="rgba(255,255,255,0.14)" stroke-width="1"/>
  <g clip-path="url(#pb-drawer-clip)">
    <rect class="pb-drawer-fill" x="80" y="240" width="56" height="22" rx="4" fill="url(#pb-drawer-ok)"/>
    <path d="M80,242 L220,242" stroke="#ffffff" stroke-width="1" opacity="0.16"/>
  </g>
  <!-- Drawer sight ticks -->
  <g stroke="#ffffff" stroke-width="1" opacity="0.22">
    <line x1="115" y1="240" x2="115" y2="246"/>
    <line x1="150" y1="240" x2="150" y2="247"/>
    <line x1="185" y1="240" x2="185" y2="246"/>
  </g>
  <rect x="132" y="269" width="36" height="3.2" rx="1.6" fill="rgba(148,163,184,0.35)"/>
</svg>
`;

class PoobotCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._built = false;
    this._map = {};
    this._motion = {
      phase: 1,
      angle: 0,
      paused: false,
      lastTickMs: 0,
      phaseStartMs: 0,
      rafId: 0,
      homeCrossed: false,
      dumpCrossed: false,
    };
  }

  disconnectedCallback() {
    if (this._motion.rafId) {
      cancelAnimationFrame(this._motion.rafId);
      this._motion.rafId = 0;
    }
  }

  static getStubConfig() {
    return { name: "Poobot", preset: "auto" };
  }

  static getConfigElement() {
    return document.createElement("poobot-card-editor");
  }

  getGridOptions() {
    return {
      columns: 12,
      min_columns: 6,
      rows: "auto",
    };
  }

  getCardSize() {
    return 5;
  }

  setConfig(config) {
    this._config = { ...(config || {}) };
    if (this._hass) this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  _state(role) {
    const eid = this._map?.[role];
    return eid ? this._hass?.states?.[eid] : undefined;
  }

  _buildDom() {
    if (this._built) return;
    this._built = true;
    this.shadowRoot.innerHTML = `
      <style>${STYLES}</style>
      <ha-card>
        <div class="pb-shell">
          <div class="pb-stage" data-state="ready" data-cat="off">
            ${SVG_MARKUP}
          </div>
          <div class="pb-panel">
            <div class="pb-header">
              <div class="pb-title-wrap">
                <h2 class="pb-title">Poobot</h2>
                <p class="pb-subtitle">
                  <span class="pb-dot" data-tone="teal"></span>
                  <span class="pb-subtext">Connecting…</span>
                </p>
              </div>
              <button class="pb-gear" type="button" title="Settings" aria-label="Settings">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
                  <path d="M12,15.5A3.5,3.5 0 0,1 8.5,12A3.5,3.5 0 0,1 12,8.5A3.5,3.5 0 0,1 15.5,12A3.5,3.5 0 0,1 12,15.5M19.43,12.97C19.47,12.65 19.5,12.33 19.5,12C19.5,11.67 19.47,11.34 19.43,11L21.54,9.37C21.73,9.22 21.78,8.95 21.66,8.73L19.66,5.27C19.54,5.05 19.27,4.96 19.05,5.05L16.56,6.05C16.04,5.66 15.5,5.32 14.87,5.07L14.5,2.42C14.46,2.18 14.25,2 14,2H10C9.75,2 9.54,2.18 9.5,2.42L9.13,5.07C8.5,5.32 7.96,5.66 7.44,6.05L4.95,5.05C4.73,4.96 4.46,5.05 4.34,5.27L2.34,8.73C2.21,8.95 2.27,9.22 2.46,9.37L4.57,11C4.53,11.34 4.5,11.67 4.5,12C4.5,12.33 4.53,12.65 4.57,12.97L2.46,14.63C2.27,14.78 2.21,15.05 2.34,15.27L4.34,18.73C4.46,18.95 4.73,19.03 4.95,18.95L7.44,17.94C7.96,18.34 8.5,18.68 9.13,18.93L9.5,21.58C9.54,21.82 9.75,22 10,22H14C14.25,22 14.46,21.82 14.5,21.58L14.87,18.93C15.5,18.67 16.04,18.34 16.56,17.94L19.05,18.95C19.27,19.03 19.54,18.95 19.66,18.73L21.66,15.27C21.78,15.05 21.73,14.78 21.54,14.63L19.43,12.97Z"/>
                </svg>
              </button>
            </div>

            <div class="pb-levels">
              <div class="pb-meter-row pb-drawer-row" role="button" tabindex="0">
                <div class="pb-meter-head">
                  <span class="pb-meter-label">Waste drawer</span>
                  <span class="pb-meter-val pb-drawer-val"><strong>--%</strong></span>
                </div>
                <div class="pb-track"><div class="pb-fill pb-drawer-bar" data-tone="ok"></div></div>
              </div>
              <div class="pb-meter-row pb-litter-row" role="button" tabindex="0">
                <div class="pb-meter-head">
                  <span class="pb-meter-label">Litter bed</span>
                  <span class="pb-meter-val pb-litter-val"><strong>--%</strong></span>
                </div>
                <div class="pb-track"><div class="pb-fill pb-litter-bar" data-tone="blue"></div></div>
              </div>
            </div>

            <div class="pb-actions">
              <button class="pb-btn pb-clean-btn" type="button" data-active="idle">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                  <path d="M12,6V9L16,5L12,1V4A8,8 0 0,0 4,12C4,13.57 4.46,15.03 5.24,16.26L6.7,14.8C6.25,13.97 6,13 6,12A6,6 0 0,1 12,6M18.76,7.74L17.3,9.2C17.74,10.04 18,11 18,12A6,6 0 0,1 12,18V15L8,19L12,23V20A8,8 0 0,0 20,12C20,10.43 19.54,8.97 18.76,7.74Z"/>
                </svg>
                <span class="pb-clean-label">Clean cycle</span>
              </button>
              <button class="pb-btn pb-reset-btn" type="button" data-tone="idle">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                  <path d="M12,4C14.1,4 16.1,4.8 17.6,6.3C20.7,9.4 20.7,14.5 17.6,17.6C15.8,19.5 13.3,20.2 10.9,19.9L11.4,17.9C13.1,18.1 14.9,17.5 16.2,16.2C18.5,13.9 18.5,10.1 16.2,7.7C15.1,6.6 13.5,6 12,6V10.6L7,5.6L12,0.6V4M6.3,17.6C3.7,15 3.3,11 5.1,7.9L6.6,9.4C5.5,11.6 5.9,14.4 7.8,16.2C8.3,16.7 8.9,17.1 9.6,17.4L9,19.4C8,19 7.1,18.4 6.3,17.6Z"/>
                </svg>
                <span>Reset</span>
              </button>
            </div>

            <div class="pb-chips"></div>

            <div class="pb-footer" role="button" tabindex="0">
              <span class="pb-footer-left"></span>
              <span class="pb-footer-right"></span>
            </div>
          </div>
        </div>
      </ha-card>
      <dialog class="pb-dialog">
        <div class="pb-dlg-head">
          <h3 class="pb-dlg-title">Poobot controls</h3>
          <button class="pb-dlg-close" type="button" aria-label="Close">&times;</button>
        </div>
        <div class="pb-dlg-body"></div>
      </dialog>
    `;

    const r = this.shadowRoot;
    this._els = {
      stage: r.querySelector(".pb-stage"),
      outerShell: r.querySelector(".pb-outer-shell"),
      baseBody: r.querySelector(".pb-base-body"),
      hopperGroup: r.querySelector(".pb-hopper-group"),
      hopperBody: r.querySelector(".pb-hopper-body"),
      hopperFill: r.querySelector(".pb-hopper-fill"),
      hopperLed: r.querySelector(".pb-hopper-led"),
      lightBar: r.querySelector(".pb-light-bar"),
      nightWash: r.querySelector(".pb-night-wash"),
      globeDrum: r.querySelector(".pb-globe-drum"),
      litterGroup: r.querySelector(".pb-litter-group"),
      litterBed: r.querySelector(".pb-litter-bed"),
      litterCrest: r.querySelector(".pb-litter-crest"),
      litterSpecks: r.querySelector(".pb-litter-specks"),
      drawerFill: r.querySelector(".pb-drawer-fill"),
      title: r.querySelector(".pb-title"),
      dot: r.querySelector(".pb-dot"),
      subtext: r.querySelector(".pb-subtext"),
      gear: r.querySelector(".pb-gear"),
      drawerRow: r.querySelector(".pb-drawer-row"),
      drawerVal: r.querySelector(".pb-drawer-val"),
      drawerBar: r.querySelector(".pb-drawer-bar"),
      litterRow: r.querySelector(".pb-litter-row"),
      litterVal: r.querySelector(".pb-litter-val"),
      litterBar: r.querySelector(".pb-litter-bar"),
      cleanBtn: r.querySelector(".pb-clean-btn"),
      cleanLabel: r.querySelector(".pb-clean-label"),
      resetBtn: r.querySelector(".pb-reset-btn"),
      resetLabel: r.querySelector(".pb-reset-btn span"),
      chips: r.querySelector(".pb-chips"),
      footer: r.querySelector(".pb-footer"),
      footerLeft: r.querySelector(".pb-footer-left"),
      footerRight: r.querySelector(".pb-footer-right"),
      dialog: r.querySelector(".pb-dialog"),
      dlgTitle: r.querySelector(".pb-dlg-title"),
      dlgBody: r.querySelector(".pb-dlg-body"),
    };

    this._els.cleanBtn.addEventListener("click", (e) => {
      e.currentTarget.blur();
      this._triggerClean();
    });
    this._els.resetBtn.addEventListener("click", (e) => {
      e.currentTarget.blur();
      this._triggerReset();
    });
    this._els.drawerRow.addEventListener("click", (e) => {
      e.currentTarget.blur();
      this._fireMoreInfo(this._map?.wasteDrawer);
    });
    this._els.drawerRow.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        this._fireMoreInfo(this._map?.wasteDrawer);
      }
    });
    this._els.litterRow.addEventListener("click", (e) => {
      e.currentTarget.blur();
      this._fireMoreInfo(this._map?.litterLevel);
    });
    this._els.litterRow.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        this._fireMoreInfo(this._map?.litterLevel);
      }
    });
    this._els.gear.addEventListener("click", (e) => {
      e.currentTarget.blur();
      this._openSettings();
    });
    this._els.footer.addEventListener("click", (e) => {
      e.currentTarget.blur();
      this._openSchedule();
    });
    this._els.footer.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        this._openSchedule();
      }
    });
    r.querySelector(".pb-dlg-close").addEventListener("click", () => this._els.dialog.close());
    this._els.dialog.addEventListener("click", (e) => {
      if (e.target === this._els.dialog) this._els.dialog.close();
    });
  }

  _fireMoreInfo(entityId) {
    if (!entityId) return;
    this.dispatchEvent(
      new CustomEvent("hass-more-info", {
        detail: { entityId },
        bubbles: true,
        composed: true,
      })
    );
  }

  _flashAction(role, busyText, restText) {
    const labelEl = role === "clean" ? this._els.cleanLabel : this._els.resetLabel;
    if (!labelEl) return;
    this[`_busy_${role}`] = true;
    labelEl.textContent = busyText;
    window.clearTimeout(this[`_timer_${role}`]);
    this[`_timer_${role}`] = window.setTimeout(() => {
      this[`_busy_${role}`] = false;
      this._render();
      if (labelEl && labelEl.textContent === busyText) labelEl.textContent = restText;
    }, 1200);
  }

  _triggerClean() {
    const eid = this._map?.cleanCycle;
    if (!eid || !this._hass) return;
    this._flashAction("clean", "Sending…", "Clean cycle");
    if (eid.startsWith("vacuum.")) {
      this._hass.callService("vacuum", "start", { entity_id: eid });
    } else {
      this._hass.callService("button", "press", { entity_id: eid });
    }
  }

  _triggerFirmwareUpdate() {
    const fwUpd = this._state("firmwareUpdate");
    if (!fwUpd || !this._hass) return;
    const stageState = this._els?.stage?.dataset?.state || "ready";
    if (["cleaning", "empty", "cat_detected", "bonnet_removed"].includes(stageState)) {
      window.alert(
        "Poobot is currently active or a cat is inside. Wait until Poobot is idle (Ready) before installing a firmware update."
      );
      return;
    }
    const inst = fwUpd.attributes?.installed_version || "current";
    const latest = fwUpd.attributes?.latest_version || "latest";
    if (!window.confirm(`Install ESPHome firmware update (${inst} → ${latest}) on Poobot over Wi-Fi?`)) {
      return;
    }
    this._hass.callService("update", "install", { entity_id: fwUpd.entity_id });
    if (this._els?.dialog?.open) this._els.dialog.close();
  }

  _triggerReset() {
    if (!this._map?.reset || !this._hass) return;
    this._flashAction("reset", "Sending…", "Reset");
    this._pressButton("reset");
  }

  _pressButton(role, confirmText = "") {
    const eid = this._map?.[role];
    if (!eid || !this._hass) return;
    if (confirmText && !window.confirm(confirmText)) return;
    this._hass.callService("button", "press", { entity_id: eid });
  }

  _openHash(hash) {
    if (!hash) return false;
    window.history.pushState(null, "", hash);
    window.dispatchEvent(new Event("location-changed"));
    return true;
  }

  _openSettings() {
    if (this._config.settings_hash && this._openHash(this._config.settings_hash)) return;
    this._populateDialog();
    this._els.dialog.showModal();
  }

  _openSchedule() {
    if (this._config.schedule_hash && this._openHash(this._config.schedule_hash)) return;
    this._openSettings();
  }

  _populateDialog() {
    const body = this._els.dlgBody;
    body.innerHTML = "";
    this._els.dlgTitle.textContent = `${this._config.name || "Poobot"} controls`;

    const addGroup = (title) => {
      const grp = document.createElement("div");
      grp.className = "pb-dlg-group";
      const lbl = document.createElement("div");
      lbl.className = "pb-dlg-label";
      lbl.textContent = title;
      grp.appendChild(lbl);
      body.appendChild(grp);
      return grp;
    };

    const addAutoCtrl = (grp, label, role) => {
      const st = this._state(role);
      if (!st) return;
      const eid = st.entity_id;
      const row = document.createElement("div");
      row.className = "pb-row";
      const unit = st.attributes?.unit_of_measurement || "";
      row.innerHTML = `<span>${escapeHtml(label)}${unit ? ` (${escapeHtml(unit)})` : ""}</span>`;

      if (eid.startsWith("select.")) {
        const sel = document.createElement("select");
        sel.className = "pb-ctrl";
        for (const opt of st.attributes?.options || []) {
          const o = document.createElement("option");
          o.value = opt;
          o.textContent = opt;
          o.selected = opt === st.state;
          sel.appendChild(o);
        }
        sel.addEventListener("change", () => {
          this._hass.callService("select", "select_option", { entity_id: eid, option: sel.value });
        });
        row.appendChild(sel);
      } else if (eid.startsWith("number.")) {
        const inp = document.createElement("input");
        inp.type = "number";
        inp.className = "pb-ctrl";
        inp.style.width = "84px";
        inp.min = st.attributes?.min ?? 0;
        inp.max = st.attributes?.max ?? 100;
        inp.step = st.attributes?.step ?? 1;
        inp.value = st.state;
        inp.addEventListener("change", () => {
          this._hass.callService("number", "set_value", { entity_id: eid, value: Number(inp.value) });
        });
        row.appendChild(inp);
      } else if (eid.startsWith("time.")) {
        const inp = document.createElement("input");
        inp.type = "time";
        inp.className = "pb-ctrl";
        inp.value = String(st.state || "22:00").slice(0, 5);
        inp.addEventListener("change", () => {
          this._hass.callService("time", "set_value", { entity_id: eid, time: `${inp.value}:00` });
        });
        row.appendChild(inp);
      } else if (eid.startsWith("switch.")) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "pb-ctrl";
        btn.style.cursor = "pointer";
        const sync = (on) => {
          btn.textContent = on ? "On" : "Off";
          btn.style.background = on ? "var(--pb-teal)" : "";
          btn.style.color = on ? "#042f2e" : "";
        };
        sync(st.state === "on");
        btn.addEventListener("click", () => {
          const next = btn.textContent !== "On";
          sync(next);
          this._hass.callService("switch", next ? "turn_on" : "turn_off", { entity_id: eid });
        });
        row.appendChild(btn);
      } else if (eid.startsWith("button.")) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "pb-ctrl";
        btn.textContent = "Run";
        btn.style.cursor = "pointer";
        btn.addEventListener("click", () => this._pressButton(role));
        row.appendChild(btn);
      } else {
        const val = document.createElement("span");
        val.style.color = "var(--secondary-text-color)";
        val.textContent = st.state;
        row.appendChild(val);
      }
      grp.appendChild(row);
    };

    const addButton = (grp, label, role, confirmText = "") => {
      const st = this._state(role);
      if (!st) return;
      const row = document.createElement("div");
      row.className = "pb-row";
      row.innerHTML = `<span>${escapeHtml(label)}</span>`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pb-ctrl";
      btn.textContent = "Run";
      btn.style.cursor = "pointer";
      btn.addEventListener("click", () => this._pressButton(role, confirmText));
      row.appendChild(btn);
      grp.appendChild(row);
    };

    const gCycle = addGroup("Cycle & automation");
    addAutoCtrl(gCycle, "Clean cycle wait", "waitTime");
    addAutoCtrl(gCycle, "Control lock", "keypadLockout");
    addAutoCtrl(gCycle, "Auto-cycle (ESPHome)", "autoCycle");
    addAutoCtrl(gCycle, "Smart cat detect (ESPHome)", "smartCatDetection");
    addAutoCtrl(gCycle, "Odor control (WasteSense)", "odorControl");
    addAutoCtrl(gCycle, "Refresh telemetry", "refresh");
    if (this._state("emptyCycle")) {
      addButton(gCycle, "Empty cycle", "emptyCycle", "Start a full empty cycle? This dumps all litter into the waste drawer.");
    }

    const gLight = addGroup("Lighting & sleep");
    addAutoCtrl(gLight, "Night light mode", "nightLightMode");
    addAutoCtrl(gLight, "Night light brightness", "nightLightBrightness");
    addAutoCtrl(gLight, "Panel brightness", "panelBrightness");
    addAutoCtrl(gLight, "Weekday sleep", "weekdaySleep");
    addAutoCtrl(gLight, "Sleep time", "sleepTime");
    addAutoCtrl(gLight, "Wake time", "wakeTime");

    if (this._state("hopperConnected")) {
      const gHopper = addGroup("LitterHopper");
      addAutoCtrl(gHopper, "Hopper active", "hopperConnected");
      addAutoCtrl(gHopper, "Hopper status", "hopperStatus");
      addAutoCtrl(gHopper, "Hopper level", "hopperLevel");
      if (this._state("dispenseLitter")) {
        addButton(gHopper, "Dispense litter (3s)", "dispenseLitter");
      }
    }

    if (this._state("usbPortPower") || this._state("tareScale")) {
      const gHw = addGroup("Hardware");
      addAutoCtrl(gHw, "USB port power", "usbPortPower");
      if (this._state("tareScale")) {
        addButton(gHw, "Tare scale", "tareScale");
      }
    }

    const fwUpd = this._state("firmwareUpdate");
    if (fwUpd) {
      const gFw = addGroup("ESPHome firmware");
      const inst = fwUpd.attributes?.installed_version || "unknown";
      const latest = fwUpd.attributes?.latest_version || inst;
      const inProg = Boolean(fwUpd.attributes?.in_progress);
      const hasUpd = fwUpd.state === "on";
      const row = document.createElement("div");
      row.className = "pb-row";
      row.innerHTML = `<span>${
        hasUpd
          ? `Update available (${escapeHtml(inst)} → ${escapeHtml(latest)})`
          : `Up to date (${escapeHtml(inst)})`
      }</span>`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pb-ctrl";
      btn.style.cursor = hasUpd && !inProg ? "pointer" : "default";
      btn.disabled = !hasUpd || inProg;
      btn.textContent = inProg ? "Updating…" : hasUpd ? "Update" : "Current";
      if (hasUpd && !inProg) {
        btn.style.background = "var(--pb-blue)";
        btn.style.color = "#042f2e";
        btn.addEventListener("click", () => this._triggerFirmwareUpdate());
      }
      row.appendChild(btn);
      gFw.appendChild(row);
    }

    if (typeof this._hass?.callWS === "function") {
      const gSupport = addGroup("Diagnostics & support");
      const row = document.createElement("div");
      row.className = "pb-row";
      row.innerHTML = `<span>Report a problem (redacted logs)</span>`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pb-ctrl";
      btn.textContent = "Copy for GitHub";
      btn.style.cursor = "pointer";
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        btn.textContent = "Building…";
        try {
          const rep = await this._hass.callWS({ type: "poobots/support_report" });
          const text = String(rep?.markdown || "");
          if (navigator.clipboard?.writeText && text) {
            await navigator.clipboard.writeText(text);
            btn.textContent = "Copied!";
          } else {
            btn.textContent = "Ready";
          }
          if (rep?.issue_url) {
            window.open(rep.issue_url, "_blank", "noopener,noreferrer");
          }
        } catch (_err) {
          btn.textContent = "Open Issues";
          window.open("https://github.com/nphil/poobots/issues/new?template=bug_report.yml", "_blank", "noopener,noreferrer");
        } finally {
          setTimeout(() => {
            btn.disabled = false;
            btn.textContent = "Copy for GitHub";
          }, 2200);
        }
      });
      row.appendChild(btn);
      gSupport.appendChild(row);
    }

    if (!body.querySelector(".pb-row")) {
      body.innerHTML = `<div class="pb-row"><span>No writable controls found yet for preset "${escapeHtml(this._map.platform)}".</span></div>`;
    }
  }

  _renderChips(entries) {
    const host = this._els.chips;
    host.innerHTML = "";
    for (const item of entries) {
      const el = document.createElement(item.onClick ? "button" : "span");
      if (item.onClick) {
        el.type = "button";
        el.addEventListener("click", (e) => {
          e.currentTarget.blur();
          item.onClick(e);
        });
      }
      el.className = "pb-chip";
      if (item.tone) el.dataset.tone = item.tone;
      el.innerHTML = `<span class="pb-chip-dot"></span><span>${escapeHtml(item.text)}</span>`;
      host.appendChild(el);
    }
  }

  _applyGlobeAngle(angle) {
    if (!this._els?.globeDrum) return;
    const clamped = Math.max(-185, Math.min(45, angle));
    this._els.globeDrum.style.transform = `rotate(${clamped.toFixed(2)}deg)`;
    if (this._els.litterGroup) {
      // Litter shifts slightly with rotation and tucks behind sifting grate as drum inverts
      const absA = Math.abs(clamped);
      const tilt = Math.max(-18, Math.min(18, clamped * 0.28));
      const opacity = absA <= 25 ? 1 : Math.max(0.16, 1 - ((absA - 25) / 145) * 0.84);
      this._els.litterGroup.style.transform = `rotate(${tilt.toFixed(1)}deg)`;
      this._els.litterGroup.style.opacity = opacity.toFixed(2);
    }
  }

  _stopMotionLoop() {
    if (this._motion.rafId) {
      cancelAnimationFrame(this._motion.rafId);
      this._motion.rafId = 0;
    }
  }

  _syncGlobeMotion(canon) {
    const phaseObj = this._state("cyclePhase");
    const phaseRaw = Number(phaseObj?.state);
    const hasLiveMotion = Boolean(phaseObj) && Number.isFinite(phaseRaw) && canon !== "empty";

    if (!hasLiveMotion) {
      this._stopMotionLoop();
      this._els.stage.dataset.motion = "css";
      if (this._els.globeDrum) this._els.globeDrum.style.transform = "";
      if (this._els.litterGroup) {
        this._els.litterGroup.style.transform = "";
        this._els.litterGroup.style.opacity = "";
      }
      return { live: false, label: "" };
    }

    this._els.stage.dataset.motion = "live";
    const phase = LIVE_CYCLE_PHASES[phaseRaw] ? phaseRaw : phaseRaw >= 2 ? 2 : 1;
    const spec = LIVE_CYCLE_PHASES[phase];
    const subStatus = Number(this._state("cycleSubStatus")?.state);
    const hallVal = Number(this._state("hallSensor")?.state);
    const motorMa = Number(this._state("globeMotorCurrent")?.state);
    const now = Date.now();
    const changedMs = phaseObj?.last_changed ? Date.parse(phaseObj.last_changed) : now;
    const elapsedSec = Number.isFinite(changedMs) ? Math.max(0, (now - changedMs) / 1000) : 0;

    const m = this._motion;
    if (phase !== m.phase) {
      m.phase = phase;
      m.phaseStartMs = Number.isFinite(changedMs) ? changedMs : now;
      m.lastTickMs = now;
      m.homeCrossed = false;
      m.dumpCrossed = false;
      if (phase === 1) {
        // Keep current angle so it glides smoothly home if slightly off 0
        if (Math.abs(m.angle) < 1) m.angle = 0;
      } else {
        // Joining mid-phase (e.g. opening app mid-cycle): jump straight to real elapsed angle
        const frac = Math.max(0, Math.min(1, elapsedSec / spec.dur));
        m.angle = spec.start + (spec.end - spec.start) * frac;
      }
    } else if (!m.rafId && phase >= 2 && m.lastTickMs === 0) {
      // First render mid-cycle
      const frac = Math.max(0, Math.min(1, elapsedSec / spec.dur));
      m.angle = spec.start + (spec.end - spec.start) * frac;
      m.lastTickMs = now;
    }

    // Closed-loop Hall magnet landmark corrections
    if (Number.isFinite(hallVal)) {
      if (phase === 2 && hallVal >= 60 && !m.dumpCrossed) {
        m.dumpCrossed = true;
        m.angle = -176;
      } else if (phase === 4 && hallVal <= 32 && m.angle < 5 && !m.homeCrossed) {
        m.homeCrossed = true;
        m.angle = 0;
      } else if ((phase === 5 || phase === 1) && hallVal <= 28 && Math.abs(m.angle) < 16) {
        m.angle = 0;
      }
    }

    const isPaused =
      phase >= 2 &&
      (subStatus === 12 ||
        subStatus >= 100 ||
        canon === "paused" ||
        canon === "cat_detected" ||
        canon === "bonnet_removed" ||
        (Number.isFinite(motorMa) && motorMa < 15 && elapsedSec > 1.5));
    m.paused = isPaused;
    m.lastTickMs = now;

    this._applyGlobeAngle(m.angle);

    const reducedMotion =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const needsTick =
      !reducedMotion &&
      ((phase >= 2 && !isPaused && Math.abs(m.angle - spec.end) > 0.25) ||
        (phase === 1 && Math.abs(m.angle) > 0.25));

    if (needsTick && !m.rafId && typeof requestAnimationFrame === "function") {
      const tick = () => {
        m.rafId = 0;
        const curSpec = LIVE_CYCLE_PHASES[m.phase] || LIVE_CYCLE_PHASES[1];
        const t = Date.now();
        const dt = Math.min(0.25, Math.max(0, (t - m.lastTickMs) / 1000));
        m.lastTickMs = t;

        if (m.phase === 1) {
          const step = 45 * dt;
          if (Math.abs(m.angle) <= step) {
            m.angle = 0;
            this._applyGlobeAngle(0);
            return;
          }
          m.angle += m.angle > 0 ? -step : step;
          this._applyGlobeAngle(m.angle);
          m.rafId = requestAnimationFrame(tick);
          return;
        }

        if (m.paused) return;

        const vel = (curSpec.end - curSpec.start) / curSpec.dur;
        const next = m.angle + vel * dt;
        const reached = vel < 0 ? next <= curSpec.end : next >= curSpec.end;
        m.angle = reached ? curSpec.end : next;
        this._applyGlobeAngle(m.angle);
        if (!reached) {
          m.rafId = requestAnimationFrame(tick);
        }
      };
      m.rafId = requestAnimationFrame(tick);
    } else if (!needsTick) {
      this._stopMotionLoop();
    }

    let phaseLabel = "";
    if (phase >= 2) {
      if (canon === "paused" || subStatus >= 100) {
        phaseLabel = "Paused";
      } else if (subStatus === 12 && spec.pausedLabel) {
        phaseLabel = spec.pausedLabel;
      } else {
        phaseLabel = spec.label;
      }
    }
    return { live: true, label: phaseLabel, phase, angle: m.angle, paused: isPaused };
  }

  _render() {
    if (!this._hass) return;
    this._buildDom();
    this._map = resolvePoobotEntities(this._hass, this._config);

    const isDark = Boolean(this._hass.themes?.darkMode);
    this.setAttribute("data-theme", isDark ? "dark" : "light");
    const shellGrad = isDark ? "url(#pb-shell-dark)" : "url(#pb-shell-light)";
    const rim = isDark ? "rgba(255,255,255,0.16)" : "rgba(15,23,42,0.14)";
    this._els.outerShell.setAttribute("fill", shellGrad);
    this._els.outerShell.setAttribute("stroke", rim);
    this._els.baseBody.setAttribute("fill", shellGrad);
    this._els.baseBody.setAttribute("stroke", rim);
    this._els.hopperBody.setAttribute("fill", shellGrad);
    this._els.hopperBody.setAttribute("stroke", rim);

    const bonnetId = this._map?.bonnetRemoved || "";
    const bonnetState = this._state("bonnetRemoved")?.state;
    const bonnetInverted = bonnetId.endsWith("_bonnet");
    const bonnetRemoved = bonnetInverted ? bonnetState === "off" : bonnetState === "on";
    const motorFaultState = this._state("motorFault")?.state;
    const motorFaultLower = String(motorFaultState ?? "").trim().toLowerCase();
    const motorFault =
      motorFaultLower === "on" ||
      (Boolean(motorFaultLower) &&
        !["off", "none", "ok", "0", "unknown", "unavailable"].includes(motorFaultLower) &&
        !(Number.isFinite(Number(motorFaultLower)) && Number(motorFaultLower) === 0));
    const drawerFull = this._state("drawerFull")?.state === "on";
    const catDetected = this._state("catDetected")?.state === "on";
    const sleepMode = this._state("sleepMode")?.state === "on";

    const stRaw = this._state("status")?.state;
    const canon = normalizeStatus(stRaw, {
      bonnetRemoved,
      motorFault,
      drawerFull,
      catDetected,
      sleepMode,
    });

    this._els.stage.dataset.state = canon;
    this._els.stage.dataset.cat =
      canon === "cat_detected" || canon === "cat_timing" || catDetected ? "on" : "off";

    const motionInfo = this._syncGlobeMotion(canon);

    // Arch light bar color & header dot tone
    let archColor = "#2dd4bf";
    let dotTone = "teal";
    if (canon === "cleaning" || canon === "empty") {
      archColor = "#38bdf8";
      dotTone = "blue";
    } else if (canon === "cat_detected" || canon === "cat_timing" || canon === "paused") {
      archColor = "#f59e0b";
      dotTone = "amber";
    } else if (canon === "drawer_full" || canon === "bonnet_removed" || canon === "fault") {
      archColor = "#f87171";
      dotTone = "coral";
    } else if (canon === "sleep") {
      archColor = "#818cf8";
      dotTone = "indigo";
    } else if (canon === "off" || canon === "offline") {
      archColor = "#64748b";
      dotTone = "muted";
    }

    this._els.lightBar.setAttribute("stroke", archColor);
    this._els.lightBar.setAttribute("opacity", canon === "off" || canon === "offline" ? "0.28" : "0.94");
    this._els.dot.dataset.tone = dotTone;

    // Night-light wash inside globe
    const nlMode = String(this._state("nightLightMode")?.state || "auto").toLowerCase();
    const nlBriRaw = this._state("nightLightBrightness")?.state;
    const briWords = { low: 0.35, medium: 0.62, high: 0.95 };
    let washOpacity = nlMode === "off" ? 0 : nlMode === "on" ? 0.85 : 0.45;
    if (nlMode !== "off" && nlBriRaw !== undefined) {
      const briStr = String(nlBriRaw).toLowerCase();
      if (briWords[briStr] !== undefined) {
        washOpacity = briWords[briStr];
      } else if (Number.isFinite(Number(nlBriRaw))) {
        washOpacity = Math.max(0.15, Math.min(1, Number(nlBriRaw) / 100));
      }
    }
    this._els.nightWash.setAttribute("opacity", washOpacity.toFixed(2));

    // Title & Subtitle
    this._els.title.textContent = this._config.name || "Poobot";
    const statusLabel = motionInfo.label || STATUS_LABELS[canon] || "Ready";
    const weightState = this._state("petWeight");
    const liveWeightNum = formatNum(this._state("liveScaleWeight")?.state, 1);
    const weightNum = formatNum(weightState?.state, 1);
    const weightUnit = weightState?.attributes?.unit_of_measurement || "lb";
    const attention = this._state("needsAttention")?.state;

    const subParts = [statusLabel];
    if (attention && !["ok", "none", "unknown", "unavailable"].includes(attention.toLowerCase())) {
      subParts.push(attention);
    } else if (canon === "cat_detected" && liveWeightNum && Number(liveWeightNum) > 0.5) {
      subParts.push(`${liveWeightNum} ${weightUnit} live`);
    } else if (weightNum && Number(weightNum) > 0.5 && !motionInfo.label) {
      subParts.push(`${weightNum} ${weightUnit} last visit`);
    }
    this._els.subtext.textContent = subParts.join(" · ");

    // Waste Drawer Level (SVG cutaway + right bar)
    const drawerPctRaw = Number(this._state("wasteDrawer")?.state);
    const drawerValid = Number.isFinite(drawerPctRaw);
    const drawerPct = drawerValid ? Math.max(0, Math.min(100, drawerPctRaw)) : 0;
    const daysFull = formatNum(this._state("daysUntilFull")?.state, 0);
    const drawerTone = drawerPct >= 85 || drawerFull ? "coral" : drawerPct >= 65 ? "amber" : "ok";
    const drawerGrad =
      drawerTone === "coral"
        ? "url(#pb-drawer-full)"
        : drawerTone === "amber"
          ? "url(#pb-drawer-warn)"
          : "url(#pb-drawer-ok)";

    this._els.drawerFill.setAttribute("width", String(Math.round((140 * drawerPct) / 100)));
    this._els.drawerFill.setAttribute("fill", drawerGrad);
    this._els.drawerBar.style.width = `${drawerPct}%`;
    this._els.drawerBar.dataset.tone = drawerTone;
    this._els.drawerVal.innerHTML = drawerValid
      ? `<strong>${Math.round(drawerPct)}%</strong>${daysFull ? ` · ~${escapeHtml(daysFull)}d left` : ""}`
      : `<strong>--%</strong>`;

    // Litter Bed Level (SVG height + right bar)
    const litterRaw = Number(this._state("litterLevel")?.state);
    const litterValid = Number.isFinite(litterRaw);
    const litterPct = litterValid ? Math.max(0, Math.min(100, litterRaw)) : 75;
    const bedY = Math.round(186 - (litterPct / 100) * 38); // 148 (full) .. 186 (empty)
    this._els.litterBed.setAttribute(
      "d",
      `M72,${bedY} Q150,${bedY + 6} 228,${bedY} L228,202 L72,202 Z`
    );
    this._els.litterCrest.setAttribute("d", `M80,${bedY + 1} Q150,${bedY + 7} 220,${bedY + 1}`);
    this._els.litterSpecks.setAttribute("transform", `translate(0, ${bedY - 160})`);
    const litterLow = this._state("litterLow")?.state === "on" || (litterValid && litterPct <= 25);
    this._els.litterBar.style.width = `${litterValid ? litterPct : 0}%`;
    this._els.litterBar.dataset.tone = litterLow ? "amber" : "blue";
    this._els.litterVal.innerHTML = litterValid
      ? `<strong>${Math.round(litterPct)}%</strong>${litterLow ? " · Low" : ""}`
      : `<strong>${canon === "cleaning" || canon === "empty" ? "Cycling" : "--%"}</strong>`;

    // Rear LitterHopper SVG + state
    const hopperConn = this._state("hopperConnected");
    const hasHopper = hopperConn && hopperConn.state !== "off" && hopperConn.state !== "unavailable";
    this._els.hopperGroup.setAttribute("opacity", hasHopper ? "1" : "0");
    const hopperStatusStr = String(this._state("hopperStatus")?.state || "").toLowerCase();
    const hopperMa = Number(this._state("hopperMotorCurrent")?.state);
    const hopperDispensing =
      hopperStatusStr.includes("dispens") || (Number.isFinite(hopperMa) && hopperMa > 20);
    this._els.stage.dataset.hopperDispensing = hasHopper && hopperDispensing ? "on" : "off";
    const hopperEmpty =
      this._state("hopperEmpty")?.state === "on" || hopperStatusStr.includes("empty");
    const hopperPctNum = Number(this._state("hopperLevel")?.state);
    const hopperPct = hopperEmpty
      ? 12
      : Number.isFinite(hopperPctNum)
        ? Math.max(8, Math.min(100, hopperPctNum))
        : 78;
    const hFillHeight = Math.round((86 * hopperPct) / 100);
    this._els.hopperFill.setAttribute("y", String(174 - hFillHeight));
    this._els.hopperFill.setAttribute("height", String(hFillHeight));
    this._els.hopperFill.setAttribute(
      "fill",
      hopperEmpty ? "url(#pb-drawer-warn)" : "url(#pb-litter-grad)"
    );
    this._els.hopperLed.setAttribute(
      "fill",
      hopperDispensing ? "#38bdf8" : hopperEmpty ? "#f59e0b" : "#34d399"
    );

    this._els.drawerRow.dataset.clickable = this._map.wasteDrawer ? "true" : "false";
    this._els.litterRow.dataset.clickable = this._map.litterLevel ? "true" : "false";

    // Primary buttons
    const isCycling = canon === "cleaning" || canon === "empty";
    this._els.cleanBtn.dataset.active = isCycling ? "cycling" : "idle";
    this._els.cleanBtn.disabled = !this._map.cleanCycle;
    if (!this._busy_clean) {
      this._els.cleanLabel.textContent = isCycling ? "Cycling…" : "Clean cycle";
    }

    const needsReset = drawerFull || canon === "drawer_full" || canon === "fault" || canon === "paused";
    this._els.resetBtn.dataset.tone = needsReset ? "alert" : "idle";
    this._els.resetBtn.disabled = !this._map.reset;
    if (!this._busy_reset && this._els.resetLabel) {
      this._els.resetLabel.textContent = "Reset";
    }

    // Progressive Chips
    const chipItems = [];
    if (hasHopper) {
      const hText = hopperDispensing
        ? "Hopper dispensing…"
        : hopperEmpty
          ? "Hopper empty"
          : Number.isFinite(hopperPctNum)
            ? `Hopper ${Math.round(hopperPctNum)}%`
            : "Hopper ok";
      chipItems.push({
        text: hText,
        tone: hopperDispensing ? "blue" : hopperEmpty ? "amber" : "ok",
        onClick: () => this._fireMoreInfo(this._map.hopperStatus || this._map.hopperConnected),
      });
    }
    if (this._state("laserDirty")?.state === "on") {
      chipItems.push({
        text: "Clean laser",
        tone: "amber",
        onClick: () => this._fireMoreInfo(this._map.laserDirty),
      });
    }
    if (this._state("keypadLockout")?.state === "on") {
      chipItems.push({
        text: "Panel locked",
        tone: "amber",
        onClick: () => this._openSettings(),
      });
    }
    const nl = this._state("nightLightMode")?.state;
    if (nl && nl !== "unknown" && nl !== "unavailable") {
      chipItems.push({
        text: `Light: ${nl}`,
        tone: nl === "on" ? "blue" : "teal",
        onClick: () => this._openSettings(),
      });
    }
    const autoCycle = this._state("autoCycle");
    if (autoCycle) {
      chipItems.push({
        text: `Auto-cycle: ${autoCycle.state === "on" ? "On" : "Off"}`,
        tone: autoCycle.state === "on" ? "ok" : "amber",
        onClick: () =>
          this._hass.callService("switch", "toggle", { entity_id: autoCycle.entity_id }),
      });
    }
    if (this._state("smartCatDetection")?.state === "on") {
      chipItems.push({ text: "Smart detect", tone: "teal" });
    }
    const wsVerdict = this._state("wastesenseVerdict")?.state;
    if (wsVerdict && !["unknown", "unavailable", "none"].includes(wsVerdict.toLowerCase())) {
      chipItems.push({ text: `WasteSense: ${wsVerdict}`, tone: "blue" });
    }
    const fwUpd = this._state("firmwareUpdate");
    if (fwUpd && (fwUpd.state === "on" || fwUpd.attributes?.in_progress)) {
      const inProg = Boolean(fwUpd.attributes?.in_progress);
      const latest = fwUpd.attributes?.latest_version || "";
      chipItems.push({
        text: inProg ? "Updating firmware…" : latest ? `Update ${latest}` : "Firmware update",
        tone: "blue",
        onClick: inProg ? () => this._fireMoreInfo(fwUpd.entity_id) : () => this._triggerFirmwareUpdate(),
      });
    }
    if (this._state("filterDue")?.state === "on") {
      chipItems.push({ text: "Filter due", tone: "amber" });
    }
    this._renderChips(chipItems);

    // Footer summary (clickable to #poobot-schedule)
    const waitVal = formatNum(this._state("waitTime")?.state, 0);
    const totalCycles = formatNum(this._state("totalCycles")?.state, 0);
    const leftParts = [];
    if (waitVal) leftParts.push(`${waitVal} min wait`);
    if (sleepMode || this._state("weekdaySleep")?.state === "on") leftParts.push("Sleep active");
    if (!leftParts.length) leftParts.push("Tap for schedule");
    this._els.footerLeft.textContent = leftParts.join(" · ");
    this._els.footerRight.textContent = totalCycles
      ? `${Number(totalCycles).toLocaleString()} cycles`
      : this._map.platform;
  }
}

class PoobotCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = { ...(config || {}) };
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
  }

  _emit(next) {
    this._config = next;
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config: next },
        bubbles: true,
        composed: true,
      })
    );
  }

  _render() {
    if (!this.innerHTML) {
      this.innerHTML = `
        <div style="display:flex;flex-direction:column;gap:12px;padding:8px 0;">
          <label style="display:flex;flex-direction:column;gap:4px;font-size:13px;">
            <span>Title</span>
            <input data-k="name" type="text" placeholder="Poobot" style="padding:8px;border-radius:6px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:13px;">
            <span>Backend preset</span>
            <select data-k="preset" style="padding:8px;border-radius:6px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);">
              <option value="auto">Auto-detect</option>
              <option value="whiskerless">Whiskerless (Local TLS MQTT)</option>
              <option value="esphome">ESPHome Custom Firmware</option>
              <option value="litterrobot">Stock Litter-Robot (Cloud)</option>
            </select>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:13px;">
            <span>Entity prefix (optional, e.g. poobot)</span>
            <input data-k="prefix" type="text" placeholder="poobot" style="padding:8px;border-radius:6px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:13px;">
            <span>Settings popup hash (optional)</span>
            <input data-k="settings_hash" type="text" placeholder="#poobot-settings" style="padding:8px;border-radius:6px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:13px;">
            <span>Schedule popup hash (optional)</span>
            <input data-k="schedule_hash" type="text" placeholder="#poobot-schedule" style="padding:8px;border-radius:6px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);" />
          </label>
        </div>
      `;
      this.querySelectorAll("input, select").forEach((inp) => {
        inp.addEventListener("change", () => {
          const next = { ...this._config };
          const k = inp.dataset.k;
          const v = inp.value.trim();
          if (v && !(k === "preset" && v === "auto")) next[k] = v;
          else delete next[k];
          this._emit(next);
        });
      });
    }
    this.querySelectorAll("input, select").forEach((inp) => {
      const k = inp.dataset.k;
      inp.value = this._config?.[k] || (k === "preset" ? "auto" : "");
    });
  }
}

if (!customElements.get("poobot-card")) {
  customElements.define("poobot-card", PoobotCard);
}
if (!customElements.get("poobot-card-editor")) {
  customElements.define("poobot-card-editor", PoobotCardEditor);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "poobot-card")) {
  window.customCards.push({
    type: "poobot-card",
    name: "Poobot Litter-Robot 4 Card",
    preview: true,
    description: `Backend-agnostic animated Litter-Robot 4 card (v${CARD_VERSION})`,
  });
}
