/**
 * Poobot card for the Litter-Robot 4. Zero-dependency ES module for Home Assistant.
 *
 * Works with the Poobots ESPHome firmware, the Poobots / whiskerless local integrations and the
 * stock cloud integration. Shows a live picture of the robot, and a settings sheet with every
 * control the connected firmware offers.
 */

const CARD_VERSION = "0.4.0";

// Role -> [domain, entity id ending] candidates, best first.
const ROLE_CANDIDATES = {
  whiskerless: {
    status: [["sensor", "status"]],
    litterLevel: [["sensor", "litter_level"]],
    wasteDrawer: [["sensor", "waste_drawer_level"]],
    catWeight: [["sensor", "last_cat_weight"], ["sensor", "pet_weight"]],
    totalCycles: [["sensor", "clean_cycles"], ["sensor", "clean_cycle_count"]],
    lastVisit: [["sensor", "last_cat_visit"]],
    visitDuration: [["sensor", "last_visit_duration"]],
    cleanCycle: [["button", "clean_cycle"], ["button", "start_clean_cycle"]],
    reset: [["button", "reset"], ["button", "panel_reset"]],
    refresh: [["button", "refresh_telemetry"], ["button", "refresh"]],
    emptyCycle: [["button", "empty_cycle_danger"], ["button", "empty_cycle"], ["button", "start_empty_cycle"]],
    catDetected: [["binary_sensor", "cat_detected"]],
    drawerFull: [["binary_sensor", "waste_drawer_full"], ["binary_sensor", "drawer_full"], ["binary_sensor", "drawer_full_lockout"]],
    bonnetRemoved: [["binary_sensor", "bonnet_removed"]],
    fault: [["binary_sensor", "globe_motor_fault"]],
    sleeping: [["binary_sensor", "sleep_mode"], ["binary_sensor", "panel_sleep_mode"]],
    laserDirty: [["binary_sensor", "laser_dirty"]],
    hopperEnabled: [["switch", "litter_hopper"], ["binary_sensor", "hopper_connected"], ["binary_sensor", "hopper"]],
    hopperEmpty: [["binary_sensor", "hopper_empty"], ["binary_sensor", "hopper_out_of_litter"]],
    hopperStatus: [["sensor", "hopper_status"]],
    hopperLevel: [["sensor", "hopper_level"]],
    nightLightMode: [["select", "night_light_mode"], ["select", "night_light"]],
    nightLightBrightness: [["number", "night_light_brightness"]],
    panelBright: [["number", "panel_brightness_bright_room"], ["number", "panel_brightness"]],
    panelDark: [["number", "panel_brightness_dark_room"]],
    waitTime: [["number", "clean_cycle_wait_time"], ["number", "clean_cycle_wait"]],
    buttonLock: [["switch", "control_lock"], ["switch", "keypad_lockout"]],
    sleepSchedule: [["switch", "sleep_mode"], ["switch", "weekday_sleep_schedule"], ["switch", "weekday_sleep"]],
    sleepStart: [["time", "panel_sleep_time"]],
    sleepEnd: [["time", "panel_wake_time"]],
    usbPower: [["switch", "usb_port_power"]],
    wifiSignal: [["sensor", "wi_fi_signal"], ["sensor", "wifi_signal"]],
  },
  esphome: {
    status: [["sensor", "status"], ["sensor", "robot_status"]],
    litterLevel: [["sensor", "litter_level"]],
    wasteDrawer: [["sensor", "waste_drawer_level"], ["sensor", "waste_drawer"]],
    catWeight: [["sensor", "last_visit_weight"], ["sensor", "last_cat_weight"], ["sensor", "cat_weight"]],
    totalCycles: [["sensor", "clean_cycles"], ["sensor", "clean_cycle_count"]],
    lastVisit: [["sensor", "last_visit"], ["sensor", "last_cat_visit"]],
    visitDuration: [["sensor", "last_visit_duration"]],
    cleanCycle: [["button", "manual_cycle"], ["button", "clean_cycle"], ["button", "cycle"]],
    reset: [["button", "reset"]],
    power: [["switch", "power"]],
    emptyCycle: [["button", "empty_litter"], ["button", "empty_cycle"]],
    replaceFilter: [["button", "replace_filter"]],
    catDetected: [["binary_sensor", "weight_detected"], ["binary_sensor", "cat_detected"]],
    curtainDetected: [["binary_sensor", "curtain_detected"]],
    drawerFull: [["binary_sensor", "waste_drawer_full"], ["binary_sensor", "drawer_full"]],
    bonnetRemoved: [["binary_sensor", "bonnet_removed"]],
    bonnetSeated: [["binary_sensor", "bonnet"]],
    fault: [["sensor", "fault"], ["binary_sensor", "fault"]],
    sleeping: [["binary_sensor", "sleeping"], ["binary_sensor", "sleep_mode"]],
    laserDirty: [["binary_sensor", "laser_dirty"]],
    hopperEnabled: [["switch", "hopper"], ["switch", "litter_hopper"]],
    hopperEmpty: [["binary_sensor", "hopper_empty"]],
    hopperStatus: [["sensor", "hopper_status"]],
    hopperLevel: [["sensor", "hopper_level"]],
    nightLightMode: [["select", "night_light_mode"]],
    nightLightBrightness: [["number", "night_light_brightness"], ["select", "night_light_brightness"]],
    panelBright: [["number", "panel_brightness_bright_room"], ["select", "panel_brightness"], ["number", "panel_brightness"]],
    panelDark: [["number", "panel_brightness_dark_room"]],
    panelDimsBelow: [["number", "panel_dims_below"]],
    panelBrightensAbove: [["number", "panel_brightens_above"]],
    waitTime: [["number", "clean_cycle_delay"], ["select", "clean_cycle_delay"]],
    buttonLock: [["switch", "control_panel_lockout"], ["switch", "panel_lockout"]],
    sleepSchedule: [["switch", "sleep_schedule"]],
    sleepStart: [["time", "sleep_start"]],
    sleepEnd: [["time", "sleep_end"]],
    autoCycle: [["switch", "auto_cycle"]],
    smartDetection: [["switch", "smart_cat_detection"]],
    odorControl: [["switch", "odor_control"]],
    lastWaste: [["sensor", "last_waste"], ["sensor", "waste_type"]],
    cleaningOverdue: [["binary_sensor", "cleaning_overdue"]],
    mainboardLink: [["binary_sensor", "mainboard_link"]],
    daysUntilFull: [["sensor", "days_until_drawer_full"]],
    cyclesUntilFull: [["sensor", "drawer_cycles_until_full"]],
    cyclesSinceFull: [["sensor", "cycles_since_drawer_full"]],
    zoneLeft: [["sensor", "drawer_zone_left"]],
    zoneCenter: [["sensor", "drawer_zone_center"]],
    zoneRight: [["sensor", "drawer_zone_right"]],
    cyclePhase: [["sensor", "cycle_phase"]],
    cycleSubStatus: [["sensor", "cycle_sub_status"]],
    hallSensor: [["sensor", "hall_sensor"]],
    globeCurrent: [["sensor", "globe_motor_current"]],
    hopperCurrent: [["sensor", "hopper_motor_current"]],
    liveWeight: [["sensor", "live_scale_weight"]],
    lastCycle: [["sensor", "last_cycle"]],
    lastCycleResult: [["sensor", "last_cycle_result"]],
    lastCycleDuration: [["sensor", "last_cycle_duration"]],
    lastCyclePeak: [["sensor", "last_cycle_peak_current"]],
    supplyVoltage: [["sensor", "supply_voltage"]],
    scaleReady: [["binary_sensor", "scale_ready"]],
    usbPower: [["switch", "usb_port_power"]],
    usbFault: [["binary_sensor", "usb_port_fault"]],
    tareScale: [["button", "tare_scale"]],
    dispenseLitter: [["button", "dispense_litter"], ["button", "dispense_litter_3s"]],
    dispenseTime: [["number", "dispense_time"]],
    wifiSignal: [["sensor", "wi_fi_signal"], ["sensor", "wifi_signal"]],
    lastRestart: [["sensor", "last_restart"]],
    resetReason: [["sensor", "reset_reason"]],
    mainboard: [["sensor", "mainboard_mcu_info"]],
    restartModule: [["button", "restart_esp32"]],
    firmwareUpdate: [["update", "firmware"]],
  },
  litterrobot: {
    status: [["sensor", "status_code"]],
    litterLevel: [["sensor", "litter_level"]],
    wasteDrawer: [["sensor", "waste_drawer"]],
    catWeight: [["sensor", "pet_weight"]],
    totalCycles: [["sensor", "total_cycles"]],
    cleanCycle: [["vacuum", "litter_box"]],
    reset: [["button", "reset"]],
    laserDirty: [["binary_sensor", "laser_dirty"]],
    hopperEnabled: [["binary_sensor", "hopper_connected"]],
    hopperStatus: [["sensor", "hopper_status"]],
    nightLightMode: [["select", "globe_light"]],
    nightLightBrightness: [["select", "globe_brightness"]],
    panelBright: [["select", "panel_brightness"]],
    waitTime: [["select", "clean_cycle_wait_time_minutes"]],
    buttonLock: [["switch", "panel_lockout"]],
    sleepSchedule: [["switch", "sleep_mode"]],
  },
};

const PRESETS = ["whiskerless", "esphome", "litterrobot"];
const ALL_ROLES = [...new Set(PRESETS.flatMap((preset) => Object.keys(ROLE_CANDIDATES[preset])))];

// Endings the card never uses but must recognise, so "factory_reset" can never pass for "reset".
const RESERVED_ENDINGS = ["factory_reset", "tracker_reset", "restart_safe_mode", "wifi_status"];
const KNOWN_ENDINGS = new Set([
  ...RESERVED_ENDINGS,
  ...PRESETS.flatMap((preset) => Object.values(ROLE_CANDIDATES[preset]).flat().map(([, ending]) => ending)),
]);

const PLATFORM_PRESET = { poobots: "whiskerless", whiskerless: "whiskerless", esphome: "esphome", litterrobot: "litterrobot" };

const EXACT_STATUS = {
  // ESPHome firmware
  "powered off": "off",
  "powering off": "off",
  "powering on": "starting",
  "power-up cycle": "cleaning",
  ready: "ready",
  "bonnet removed": "bonnet_removed",
  "cat detected": "cat_detected",
  "waiting to cycle": "waiting",
  "cycle interrupted": "paused",
  "clean cycle in progress": "cleaning",
  "emptying litter": "emptying",
  "filter replacement in progress": "filter",
  "starting calibration": "calibrating",
  "calibration in progress": "calibrating",
  "fault detected": "fault",
  "on battery": "battery",
  "wifi disabled": "offline",
  sleeping: "sleep",
  // Poobots and whiskerless local integrations
  cat_detected: "cat_detected",
  cat_sensor_timing: "waiting",
  clean_cycle: "cleaning",
  power_up_cycle: "cleaning",
  empty_cycle: "emptying",
  changing_filter: "filter",
  powering_up: "starting",
  powering_down: "off",
  off: "off",
  bonnet_removed: "bonnet_removed",
  drawer_full: "drawer_full",
  drawer_full_lockout: "drawer_full",
  paused: "paused",
  fault: "fault",
  offline: "offline",
  // Stock cloud integration
  rdy: "ready",
  csi: "paused",
  cd: "cat_detected",
  cst: "waiting",
  ccp: "cleaning",
  ccc: "ready",
  pwru: "starting",
  ec: "emptying",
  p: "paused",
  df1: "drawer_full",
  df2: "drawer_full",
  dfs: "drawer_full",
  br: "bonnet_removed",
  pwrd: "off",
  ot: "fault",
  otf: "fault",
  spf: "fault",
  pd: "fault",
  scf: "fault",
  csf: "fault",
  hpf: "fault",
  dhf: "fault",
  dpf: "fault",
  sdf: "drawer_full",
};

const STATUS_INFO = {
  ready: { label: "Ready", tone: "teal" },
  cat_detected: { label: "Cat inside", tone: "amber" },
  entrance: { label: "Something at the entrance", tone: "amber" },
  loaded: { label: "Weight on the scale", tone: "amber" },
  waiting: { label: "Waiting to clean", tone: "amber" },
  cleaning: { label: "Cleaning", tone: "blue" },
  emptying: { label: "Emptying the globe", tone: "blue" },
  paused: { label: "Paused, something is in the way", tone: "amber" },
  drawer_full: { label: "Drawer full", tone: "coral" },
  bonnet_removed: { label: "Bonnet is off", tone: "coral" },
  fault: { label: "Needs attention", tone: "coral" },
  battery: { label: "Running on battery", tone: "amber" },
  sleep: { label: "Sleeping", tone: "indigo" },
  starting: { label: "Starting up", tone: "blue" },
  filter: { label: "Changing the filter", tone: "blue" },
  calibrating: { label: "Calibrating", tone: "blue" },
  off: { label: "Off", tone: "muted" },
  offline: { label: "Offline", tone: "muted" },
  other: { label: "", tone: "muted" },
};

// States in which the globe is home, nothing moves and no cat is around.
const RESTING = new Set(["ready", "sleep", "drawer_full"]);
// States that end with a press on Reset, and states an owner has to do something about.
const STOPPED = new Set(["fault", "paused", "bonnet_removed", "filter"]);
const TROUBLE = new Set(["fault", "bonnet_removed", "battery", "offline"]);
// Statuses in which the robot refuses to clean until the drawer is emptied and Reset is pressed.
const LOCKED_STATUSES = new Set(["drawer_full_lockout", "dfs", "sdf"]);

// Globe movement measured on a real LR4S: a constant 3.4 degrees a second with two short pauses.
// dur drives the animation; time is how long the phase lasts including pauses and dispensing.
const CYCLE_PHASES = {
  1: { start: 0, end: 0, dur: 0.6, time: 0 },
  2: { start: 0, end: -180, dur: 53.5, time: 55.5 },
  3: { start: -180, end: -162, dur: 5.4, time: 5.5 },
  4: { start: -162, end: 32, dur: 55.6, time: 67 },
  5: { start: 32, end: 0, dur: 7.7, time: 10 },
};
const CYCLE_SECONDS = 138;

const MOTOR_EFFORT_HIGH_MA = 600; // a normal cycle peaks at 300 to 360 mA
const LOCKOUT_CYCLES = 3; // cycles the robot still runs after it reports a full drawer
const SMALLEST_CAT_LB = 1.5;
// Cycle phases: 2 turning over, 3 waste dropped, 4 turning back, 5 settling. For a new filter the
// globe turns in phase 14 and waits upside down in phase 15 until Reset is pressed.
const PHASE_FILTER_PARKED = 15;

// Cycle sub-status 4: a cat came in. 100 and up: other interruptions.
function isPauseCode(code) {
  return code === 4 || (code >= 100 && code <= 255);
}

function isKnown(state) {
  return state !== undefined && state !== null && state !== "" && state !== "unknown" && state !== "unavailable";
}

function toNumber(value) {
  return isKnown(value) && Number.isFinite(Number(value)) ? Number(value) : null;
}

function formatNum(value, decimals = 0) {
  const n = toNumber(value);
  return n === null ? null : n.toFixed(decimals);
}

function formatClock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function formatDuration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return s % 60 ? `${m} min ${s % 60} s` : `${m} min`;
  const h = Math.floor(m / 60);
  if (h < 48) return m % 60 && h < 10 ? `${h} h ${m % 60} min` : `${h} h`;
  return `${Math.floor(h / 24)} days`;
}

function formatAgo(timestamp, now) {
  const then = Date.parse(timestamp);
  if (!Number.isFinite(then)) return null;
  const minutes = Math.floor((now - then) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "yesterday" : `${days} days ago`;
}

function plural(count, word) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

function slugifyPrefix(raw) {
  return String(raw || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

// The longest known ending of an entity id: "x_factory_reset" is a factory_reset, never a reset.
function knownEnding(entityId) {
  let rest = entityId.slice(entityId.indexOf(".") + 1);
  for (;;) {
    if (KNOWN_ENDINGS.has(rest)) return rest;
    const cut = rest.indexOf("_");
    if (cut < 0) return "";
    rest = rest.slice(cut + 1);
  }
}

// Finds the robot's entities and which preset they belong to. A card that was told which robot to
// show never falls back to another one: its buttons would clean the wrong box.
function findRobot(hass, config) {
  const registry = hass?.entities || {};
  const wanted = PRESETS.includes(config?.preset) ? config.preset : "";
  const ofDevice = (deviceId) => Object.keys(registry).filter((id) => registry[id]?.device_id === deviceId);
  const robot = (ids) => {
    const platform = ids.map((id) => PLATFORM_PRESET[registry[id]?.platform]).find(Boolean);
    const guess = ids.some((id) => id.endsWith("_status_code")) ? "litterrobot"
      : ids.some((id) => id.endsWith("_manual_cycle")) || !ids.length ? "esphome" : "whiskerless";
    return { preset: wanted || platform || guess, ids };
  };
  // "box_status" belongs to the prefix "box", but "box_2_status" is another robot.
  const byPrefix = (prefix) => {
    const ids = [...new Set([...Object.keys(registry), ...Object.keys(hass?.states || {})])].filter((id) => {
      const ending = knownEnding(id);
      return ending && id.slice(id.indexOf(".") + 1) === `${prefix}_${ending}`;
    });
    const devices = new Map();
    for (const id of ids) {
      const device = registry[id]?.device_id;
      if (device) devices.set(device, (devices.get(device) || 0) + 1);
    }
    const [device] = [...devices].sort((a, b) => b[1] - a[1])[0] || [];
    return device ? [...ofDevice(device), ...ids.filter((id) => !registry[id]?.device_id)] : ids;
  };

  if (config?.device_id) return robot(ofDevice(config.device_id));
  if (config?.prefix) return robot(byPrefix(slugifyPrefix(config.prefix)));

  // Earlier versions also used the card's name to pick the robot.
  const named = config?.name ? byPrefix(slugifyPrefix(config.name)) : [];
  if (named.length) return robot(named);

  // Nothing configured: a device with a waste drawer from a supported integration is a robot.
  const found = new Set();
  for (const [id, entry] of Object.entries(registry)) {
    const preset = PLATFORM_PRESET[entry?.platform];
    if (!preset || !entry.device_id || (wanted && preset !== wanted)) continue;
    if (["waste_drawer_level", "waste_drawer"].includes(knownEnding(id))) found.add(entry.device_id);
  }
  // With several robots, a name that fits none of them must not end up on the first.
  if (found.size > 1 && config?.name) return robot([]);
  return robot(found.size ? ofDevice([...found][0]) : []);
}

function resolvePoobotEntities(hass, config) {
  const { preset, ids } = findRobot(hass, config);
  const byEnding = new Map();
  for (const id of ids) {
    const ending = knownEnding(id);
    if (!ending) continue;
    const key = `${id.slice(0, id.indexOf("."))}.${ending}`;
    const current = byEnding.get(key);
    if (!current || id.length < current.length) byEnding.set(key, id);
  }
  const map = { preset };
  for (const role of ALL_ROLES) {
    const override = config?.entities?.[role];
    if (override) {
      map[role] = override;
      continue;
    }
    for (const candidate of [preset, ...PRESETS.filter((p) => p !== preset)]) {
      const hit = (ROLE_CANDIDATES[candidate][role] || []).map(([d, e]) => byEnding.get(`${d}.${e}`)).find(Boolean);
      if (hit) {
        map[role] = hit;
        break;
      }
    }
  }
  return map;
}

// Everything the card shows, worked out from entity states. Pure, so it can be tested.
function describeRobot(states, map, now) {
  const get = (role) => (map[role] ? states[map[role]]?.state : undefined);
  const num = (role) => toNumber(get(role));
  const on = (role) => get(role) === "on";

  const faultText = isKnown(get("fault")) ? String(get("fault")) : "";
  const hasFault = faultText !== "" && !["off", "none", "ok", "0", "false"].includes(faultText.toLowerCase());
  const bonnetOff = on("bonnetRemoved") || get("bonnetSeated") === "off";
  const drawerFull = on("drawerFull");
  const catInside = on("catDetected");
  // Only what the sensors report as clear is clear. "Unknown" is not, and neither is a sensor that
  // Home Assistant has not restored yet.
  const presence = ["catDetected", "curtainDetected"].filter((role) => map[role]).map(get);
  const live = num("liveWeight");
  const unit = states[map.liveWeight]?.attributes?.unit_of_measurement || "lb";
  const loaded = live !== null && live * (unit === "kg" ? 2.20462 : 1) >= SMALLEST_CAT_LB;
  const clear = presence.every((state) => state === "off") && !loaded;
  const sub = num("cycleSubStatus");
  const phase = num("cyclePhase");
  const turning = sub === 3 || (num("globeCurrent") ?? 0) > 15;
  const silent = get("mainboardLink") === "off";

  const raw = get("status");
  let status = "offline";
  let otherLabel = "";
  if (isKnown(raw) && !silent) {
    status = EXACT_STATUS[String(raw).trim().toLowerCase()] || "other";
    if (status === "other") otherLabel = String(raw).replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
    if (!["off", "offline"].includes(status)) {
      if (bonnetOff) status = "bonnet_removed";
      else if (hasFault) status = "fault";
      else if (RESTING.has(status)) {
        // The globe itself knows best: a message about the start of a cycle can get lost.
        if (isPauseCode(sub)) status = "paused";
        else if ((phase >= 2 && phase <= 5) || turning) status = "cleaning";
        else if (catInside) status = "cat_detected";
        else if (on("curtainDetected")) status = "entrance";
        else if (loaded) status = "loaded";
        else if (drawerFull) status = "drawer_full";
        else if (on("sleeping")) status = "sleep";
      } else if (status === "waiting" && catInside) status = "cat_detected";
      // The robot keeps saying "cleaning" while the globe stands still for a cat.
      else if (status === "cleaning" && isPauseCode(sub)) status = "paused";
    }
  }

  const sinceFull = num("cyclesSinceFull");
  const lockedOut = LOCKED_STATUSES.has(String(raw).toLowerCase()) || (drawerFull && sinceFull !== null && sinceFull >= LOCKOUT_CYCLES);
  // Without phase data nobody knows where the globe is, but the owner still needs Reset to finish.
  const parked = phase === null ? !turning : phase === PHASE_FILTER_PARKED;
  const view = {
    status,
    tone: STATUS_INFO[status].tone,
    label: STATUS_INFO[status].label || otherLabel,
    catInside: status === "cat_detected" || (status === "paused" && catInside),
    clear,
    // Nothing moves and nobody is near: the moment for anything that turns the globe or adds litter.
    resting: RESTING.has(status) && clear,
    canClean: RESTING.has(status) && clear && !lockedOut,
    canResume: status === "paused" && clear && presence.length > 0,
    canReset: (RESTING.has(status) || STOPPED.has(status)) && clear && !(status === "paused" && !presence.length) &&
      !(status === "filter" && !parked),
    canTurnOn: status === "off" && clear, // it starts with a cycle
    lockedOut,
    secondsLeft: null,
    alerts: [],
  };
  if (!map.status) view.label = "Robot not found, check the card's settings";
  else if (silent) view.label = "Not responding";
  if (status === "filter" && phase !== null) view.label = parked ? "Ready for a new filter" : "Turning the globe for the filter";
  if (status === "paused" && view.canResume) view.label = "Paused, goes on by itself";
  if (status === "fault" && hasFault && faultText !== "on") view.label = faultText;

  if ((view.catInside || status === "loaded") && live !== null && live > 1) view.label = `${view.label}, ${live.toFixed(1)} ${unit}`;

  // Countdown to the automatic cycle, counted from when the cat left.
  const wait = num("waitTime");
  const since = Date.parse(states[map.status]?.last_changed);
  if (status === "waiting" && get("autoCycle") !== "off" && wait !== null && Number.isFinite(since)) {
    const left = wait * 60 - (now - since) / 1000;
    if (left > 0) {
      view.secondsLeft = left;
      view.label = `Cleaning in ${formatClock(left)}`;
    }
  }

  // Time left in a running cycle, from the globe's measured timetable.
  if (status === "cleaning" && phase >= 2 && CYCLE_PHASES[phase]) {
    const entered = Date.parse(states[map.cyclePhase]?.last_changed);
    const elapsed = Number.isFinite(entered) ? Math.max(0, (now - entered) / 1000) : 0;
    let left = Math.max(0, CYCLE_PHASES[phase].time - elapsed);
    for (let next = phase + 1; next <= 5; next++) left += CYCLE_PHASES[next].time;
    view.secondsLeft = left;
    view.progress = Math.max(0.03, Math.min(1, 1 - left / CYCLE_SECONDS));
  }

  const drawer = num("wasteDrawer");
  const cyclesLeft = num("cyclesUntilFull");
  const daysLeft = num("daysUntilFull");
  view.drawer = {
    percent: drawer === null ? null : Math.max(0, Math.min(100, drawer)),
    full: drawerFull,
    note: "",
    zones: null,
  };
  if (drawerFull) view.drawer.note = "empty it soon";
  else if (daysLeft !== null && daysLeft > 0) view.drawer.note = daysLeft < 1.5 ? "about a day left" : `about ${Math.round(daysLeft)} days left`;
  else if (cyclesLeft !== null && cyclesLeft > 0) view.drawer.note = `about ${plural(cyclesLeft, "cycle")} left`;
  const zones = [num("zoneLeft"), num("zoneCenter"), num("zoneRight")];
  if (drawer !== null && drawer > 0 && zones.every((z) => z !== null) && zones[1] > 0) {
    // The lasers read the raw pile; the drawer percentage follows the centre one.
    view.drawer.zones = zones.map((z) => Math.max(0, Math.min(100, (z * drawer) / zones[1])));
  }

  const litter = num("litterLevel");
  view.litter = {
    percent: litter === null ? null : Math.max(0, Math.min(100, litter)),
    low: litter !== null && litter <= 25,
  };

  const hopperState = get("hopperEnabled");
  const hopperText = isKnown(get("hopperStatus")) ? String(get("hopperStatus")).toLowerCase().replace(/_/g, " ") : "";
  const hopperGone = ["not connected", "disabled", "motor disconnected"].includes(hopperText);
  // The stock integration hides its "connected" sensor by default, but its status says enough.
  const hopperHere = isKnown(hopperState) ? hopperState !== "off" : hopperText !== "";
  if (hopperHere && !hopperGone) {
    const current = num("hopperCurrent");
    const empty = on("hopperEmpty") || ["needs refill", "empty"].includes(hopperText);
    view.hopper = {
      empty,
      low: !empty && ["low", "litter low"].includes(hopperText),
      stuck: /jam|fault|ot amps/.test(hopperText),
      running: hopperText === "running" || hopperText.includes("dispens") || (current !== null && current > 20),
      percent: empty ? 0 : num("hopperLevel"),
    };
  } else {
    view.hopper = null;
  }
  view.canDispense = view.resting && Boolean(view.hopper) && !view.hopper.running;

  const alert = (text, tone, ...roles) => view.alerts.push({ text, tone, role: roles.find((role) => map[role]) || "" });
  if (silent) alert("The robot's mainboard does not answer", "coral", "mainboardLink");
  if (on("cleaningOverdue")) alert("A visit was not cleaned", "coral", "cleaningOverdue");
  if (drawerFull && sinceFull !== null) {
    alert(lockedOut ? "Cleaning has stopped" : `Stops cleaning after ${plural(LOCKOUT_CYCLES - sinceFull, "more cycle")}`, "coral", "drawerFull");
  }
  if (view.hopper?.empty) alert("Hopper needs litter", "amber", "hopperEmpty", "hopperStatus");
  else if (view.hopper?.low) alert("Hopper is running low", "amber", "hopperStatus");
  if (view.hopper?.stuck) alert("Hopper is jammed or faulty", "coral", "hopperStatus");
  if (!view.hopper && ["not connected", "motor disconnected"].includes(hopperText) && hopperState !== "off") alert("Hopper not connected", "amber", "hopperStatus");
  if (view.litter.low && status !== "cleaning" && status !== "emptying") alert("Litter is low", "amber", "litterLevel");
  if (on("laserDirty")) alert("Wipe the lasers", "amber", "laserDirty");
  if (on("usbFault")) alert("USB port overloaded", "amber", "usbFault");
  if (get("autoCycle") === "off") alert("Automatic cleaning is off", "amber", "");
  if (on("buttonLock")) alert("Buttons locked", "muted", "");

  const visit = get("lastVisit");
  const ago = isKnown(visit) ? formatAgo(visit, now) : null;
  const weight = num("catWeight");
  const weightUnit = states[map.catWeight]?.attributes?.unit_of_measurement || "lb";
  const parts = [];
  if (ago) parts.push(`Last visit ${ago}`);
  if (weight !== null && weight > 1) parts.push(`${ago ? "" : "Last visitor "}${weight.toFixed(1)} ${weightUnit}`);
  view.visit = parts.join(", ");
  return view;
}

// What the two big buttons say and do. ask: the text for a second tap, when one must be sure.
function describeButtons(view, map) {
  const { status } = view;
  const clean = { label: "Clean now", role: "cleanCycle", icon: "cycle", enabled: view.canClean };
  if (status === "off" && map.power) Object.assign(clean, { label: "Turn on", role: "power", icon: "power", enabled: view.canTurnOn });
  else if (status === "cleaning") clean.label = view.secondsLeft === null ? "Cleaning" : `${formatClock(view.secondsLeft)} left`;
  else if (status === "emptying") clean.label = "Emptying";
  else if (status === "waiting") clean.label = view.secondsLeft === null ? "Waiting" : "Cleans by itself";
  else if (status === "paused") Object.assign(clean, { label: "Carry on", enabled: view.canResume });
  clean.enabled = clean.enabled && Boolean(map[clean.role]);

  // Reset does two jobs on this robot: it clears a stop, and after emptying it reads the drawer anew.
  // Through the cloud it is a different command, which may start a cycle.
  const drawer = !STOPPED.has(status) && map.preset !== "litterrobot";
  const reset = {
    label: drawer ? "Drawer emptied" : "Reset",
    role: "reset",
    icon: drawer ? "drawer" : "reset",
    enabled: view.canReset && Boolean(map.reset),
    ask: map.preset === "litterrobot" ? "May start a cycle. Sure?" : "",
  };
  return { clean, reset };
}

// The health list in the settings sheet. Each entry: label, value and whether it needs attention.
function describeHealth(states, map, now) {
  const get = (role) => (map[role] ? states[map[role]]?.state : undefined);
  const items = [];
  const add = (role, label, value, warn = false) => items.push({ role, label, value, warn });

  const { status, label } = describeRobot(states, map, now);
  if (TROUBLE.has(status)) add("status", "Robot", label, true);
  const stay = toNumber(get("visitDuration"));
  if (stay) add("visitDuration", "Last visit lasted", formatDuration(stay));
  const result = get("lastCycleResult");
  if (isKnown(result)) {
    const seconds = toNumber(get("lastCycleDuration"));
    const ago = isKnown(get("lastCycle")) ? formatAgo(get("lastCycle"), now) : null;
    const took = seconds !== null && result !== "Stopped early" ? ` in ${formatDuration(seconds)}` : "";
    add("lastCycleResult", "Last clean cycle", `${result}${took}${ago ? `, ${ago}` : ""}`, result === "Stopped early");
  }
  const peak = toNumber(get("lastCyclePeak"));
  if (peak !== null && peak > 0) {
    const hard = peak > MOTOR_EFFORT_HIGH_MA;
    add("lastCyclePeak", "Globe motor effort", `${Math.round(peak)} mA, ${hard ? "higher than usual" : "normal"}`, hard);
  }
  const volts = toNumber(get("supplyVoltage"));
  if (volts !== null) {
    const bad = volts < 13.5 || volts > 16.5;
    add("supplyVoltage", "Power supply", `${volts.toFixed(1)} V, ${bad ? "out of range" : "normal"}`, bad);
  }
  if (isKnown(get("scaleReady"))) add("scaleReady", "Scale", get("scaleReady") === "on" ? "Ready" : "Settling");
  if (isKnown(get("laserDirty"))) {
    add("laserDirty", "Lasers", get("laserDirty") === "on" ? "Need wiping" : "Clean", get("laserDirty") === "on");
  }
  if (isKnown(get("usbFault")) && get("usbFault") === "on") add("usbFault", "USB port", "Overloaded", true);
  const signal = toNumber(get("wifiSignal"));
  if (signal !== null) {
    const word = signal >= -60 ? "strong" : signal >= -72 ? "good" : "weak";
    add("wifiSignal", "Wi-Fi", `${Math.round(signal)} dBm, ${word}`, signal < -80);
  }
  const restart = get("lastRestart");
  if (isKnown(restart) && Number.isFinite(Date.parse(restart))) {
    add("lastRestart", "Wi-Fi module running for", formatDuration((now - Date.parse(restart)) / 1000));
  }
  if (isKnown(get("mainboard"))) add("mainboard", "Mainboard version", String(get("mainboard")).replace(/^.*fw=/, ""));
  return items;
}

const STYLES = `
:host {
  display: block;
  container-type: inline-size;
  --pb-teal: #2dd4bf;
  --pb-blue: #38bdf8;
  --pb-amber: #fbbf24;
  --pb-coral: #f87171;
  --pb-green: #34d399;
  --pb-indigo: #a5b4fc;
  --pb-muted: #94a3b8;
  --pb-line: color-mix(in srgb, var(--primary-text-color) 10%, transparent);
  --pb-soft: color-mix(in srgb, var(--primary-text-color) 5%, transparent);
  --pb-accent: var(--pb-teal);
  --pb-on-accent: #042f2e;
}
:host([data-theme="light"]) {
  --pb-teal: #0f766e;
  --pb-blue: #0369a1;
  --pb-amber: #b45309;
  --pb-coral: #c62828;
  --pb-green: #047857;
  --pb-indigo: #4f46e5;
  --pb-muted: #64748b;
  --pb-on-accent: #ffffff;
}
[data-tone="teal"] { --pb-tone: var(--pb-teal); }
[data-tone="ok"] { --pb-tone: var(--pb-green); }
[data-tone="blue"] { --pb-tone: var(--pb-blue); }
[data-tone="amber"] { --pb-tone: var(--pb-amber); }
[data-tone="coral"], [data-tone="alert"] { --pb-tone: var(--pb-coral); }
[data-tone="indigo"] { --pb-tone: var(--pb-indigo); }
[data-tone="muted"] { --pb-tone: var(--pb-muted); }

* { box-sizing: border-box; }
[hidden] { display: none !important; }
button, input, summary {
  font: inherit;
  color: inherit;
  -webkit-tap-highlight-color: transparent;
}
button {
  appearance: none;
  border: 0;
  background: none;
  cursor: pointer;
}
button:disabled { cursor: default; }
:focus { outline: none; }
:focus-visible {
  outline: 2px solid var(--pb-accent);
  outline-offset: 2px;
}

ha-card {
  overflow: hidden;
  color: var(--primary-text-color);
}
.pb-shell {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  padding: 16px;
}
@container (min-width: 520px) {
  .pb-shell {
    grid-template-columns: minmax(220px, 0.92fr) minmax(0, 1.1fr);
    align-items: center;
    gap: 22px;
    padding: 20px;
  }
}

/* Picture */
.pb-stage {
  display: grid;
  place-items: center;
  border-radius: 14px;
  padding: 12px 10px 8px;
  background:
    radial-gradient(ellipse 80% 52% at 50% 34%, color-mix(in srgb, var(--pb-tone) 14%, transparent), transparent 74%),
    var(--pb-soft);
}
.pb-svg {
  width: 100%;
  max-width: 292px;
  height: auto;
  display: block;
}
.pb-stage[data-tone="muted"] .pb-svg { opacity: 0.62; }
.pb-hopper-group { transition: opacity 240ms ease; }
.pb-globe-drum { transform-origin: 150px 124px; }
.pb-litter-group { transform-origin: 150px 168px; }
.pb-stage[data-motion="css"] .pb-globe-drum { transition: transform 350ms ease; }
.pb-stage[data-motion="css"][data-state="cleaning"] .pb-globe-drum { animation: pb-clean 6.5s ease-in-out infinite; }
.pb-stage[data-motion="css"][data-state="emptying"] .pb-globe-drum { animation: pb-empty 6s linear infinite; }
.pb-stage[data-motion="css"]:is([data-state="cleaning"], [data-state="emptying"], [data-state="filter"]) .pb-litter-group { opacity: 0.4; }
.pb-stage[data-dispensing="on"] :is(.pb-hopper-led, .pb-hopper-fill) { animation: pb-pulse 1s ease-in-out infinite; }
.pb-light-bar {
  stroke: var(--pb-tone);
  transition: stroke 240ms ease;
}
.pb-stage[data-tone="muted"] .pb-light-bar { opacity: 0.3; }
.pb-stage:is([data-tone="blue"], [data-tone="amber"], [data-tone="coral"]) .pb-light-bar { animation: pb-pulse 2.2s ease-in-out infinite; }
.pb-cat-presence {
  opacity: 0;
  transition: opacity 240ms ease;
}
.pb-stage[data-cat="on"] .pb-cat-presence { opacity: 0.94; }
.pb-night-wash, .pb-litter-bed, .pb-drawer-fill, .pb-hopper-fill { transition: all 280ms ease; }
@keyframes pb-clean {
  0%, 100% { transform: rotate(0deg); }
  45%, 55% { transform: rotate(-145deg); }
}
@keyframes pb-empty { to { transform: rotate(-360deg); } }
@keyframes pb-pulse {
  0%, 100% { opacity: 0.6; }
  50% { opacity: 1; }
}

/* Panel */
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
.pb-title-wrap { min-width: 0; }
.pb-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  line-height: 1.25;
  overflow-wrap: anywhere;
}
.pb-subtitle {
  margin: 4px 0 0;
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 14px;
  line-height: 1.35;
  color: var(--secondary-text-color);
  font-variant-numeric: tabular-nums;
}
.pb-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: none;
  background: var(--pb-tone);
}
.pb-gear, .pb-dlg-close {
  width: 44px;
  height: 44px;
  margin: -6px -8px 0 0;
  border-radius: 50%;
  display: grid;
  place-items: center;
  flex: none;
  color: var(--secondary-text-color);
}
.pb-levels {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.pb-meter {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
  padding: 7px 8px;
  margin: 0 -8px;
  width: calc(100% + 16px);
  border-radius: 10px;
  text-align: start;
}
.pb-meter-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  font-size: 14px;
}
.pb-meter-label { font-weight: 500; }
.pb-meter-note {
  flex: 1;
  min-width: 0;
  text-align: end;
  font-size: 13px;
  color: var(--secondary-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pb-meter-value {
  min-width: 2.6em;
  text-align: end;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.pb-track {
  display: block;
  width: 100%;
  height: 7px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--primary-text-color) 12%, transparent);
  overflow: hidden;
}
.pb-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--pb-tone);
  transition: width 300ms ease, background 220ms ease;
}
.pb-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.pb-chip {
  min-height: 36px;
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 500;
  text-align: start;
  color: var(--pb-tone);
  background: color-mix(in srgb, var(--pb-tone) 13%, transparent);
}
.pb-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.pb-btn {
  position: relative;
  overflow: hidden;
  min-height: 44px;
  padding: 9px 8px;
  border-radius: 12px;
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: color-mix(in srgb, var(--primary-text-color) 7%, transparent);
  font-variant-numeric: tabular-nums;
  transition: background 140ms ease, color 140ms ease;
}
.pb-btn > * { position: relative; }
.pb-btn svg { flex: none; }
.pb-btn:disabled { color: color-mix(in srgb, var(--primary-text-color) 48%, transparent); }
.pb-clean:not(:disabled) {
  background: var(--pb-accent);
  color: var(--pb-on-accent);
}
.pb-clean[data-busy="true"] { color: var(--primary-text-color); }
.pb-clean[data-busy="true"]::before {
  content: "";
  position: absolute;
  inset: 0 auto 0 0;
  width: var(--pb-progress, 0%);
  background: color-mix(in srgb, var(--pb-blue) 30%, transparent);
  transition: width 900ms linear;
}
.pb-reset[data-tone="alert"]:not(:disabled) {
  color: var(--pb-tone);
  background: color-mix(in srgb, var(--pb-tone) 15%, transparent);
}
.pb-footer {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  width: calc(100% + 16px);
  min-height: 36px;
  margin: -4px -8px;
  padding: 6px 8px;
  border-radius: 10px;
  text-align: start;
  font-size: 13px;
  line-height: 1.35;
  color: var(--secondary-text-color);
}
.pb-cycles {
  flex: none;
  font-variant-numeric: tabular-nums;
}
@media (hover: hover) and (pointer: fine) {
  :is(.pb-gear, .pb-dlg-close, .pb-meter, .pb-footer, .pb-health button):not(:disabled):hover { background: var(--pb-soft); }
  .pb-btn:not(.pb-clean):not(:disabled):hover, .pb-small-btn:not(:disabled):hover { background: color-mix(in srgb, var(--primary-text-color) 12%, transparent); }
}

/* Settings sheet */
.pb-dialog {
  width: min(480px, calc(100vw - 32px));
  max-width: none;
  max-height: min(820px, calc(100dvh - 48px));
  padding: 0;
  border: 0;
  border-radius: 20px;
  overflow: hidden;
  flex-direction: column;
  background: var(--card-background-color, var(--ha-card-background, #1c1c1e));
  color: var(--primary-text-color);
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.4);
}
.pb-dialog[open] { display: flex; }
.pb-dialog::backdrop { background: rgba(0, 0, 0, 0.55); }
.pb-dlg-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: calc(8px + env(safe-area-inset-top, 0px) * var(--pb-full, 0)) 16px 4px 20px;
}
.pb-dlg-close { margin: 0 -8px 0 0; }
.pb-dlg-title {
  outline: none;
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}
.pb-dlg-body {
  flex: 1;
  min-height: 0;
  overflow: hidden auto;
  overscroll-behavior: contain;
  padding: 4px 20px calc(24px + env(safe-area-inset-bottom, 0px));
}
@media (max-width: 680px) {
  .pb-dialog {
    --pb-full: 1;
    width: 100%;
    height: 100dvh;
    max-height: none;
    margin: 0;
    border-radius: 0;
  }
}
.pb-group { padding: 14px 0 6px; }
.pb-group h4 {
  margin: 0 0 2px;
  font-size: 15px;
  font-weight: 600;
  color: var(--pb-accent);
}
.pb-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: 52px;
  padding: 8px 0;
  font-size: 15px;
}
.pb-row + .pb-row { border-top: 1px solid var(--pb-line); }
.pb-stacked {
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
}
.pb-row-text {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 2px 12px;
  min-width: 0;
}
.pb-row small {
  grid-column: 1 / -1;
  font-size: 13px;
  line-height: 1.35;
  color: var(--secondary-text-color);
}
output {
  color: var(--secondary-text-color);
  text-align: end;
  font-variant-numeric: tabular-nums;
}
.pb-hint { color: var(--secondary-text-color); }
.pb-switch {
  position: relative;
  flex: none;
  width: 52px;
  height: 44px;
  padding: 0;
}
.pb-switch::before, .pb-switch::after {
  content: "";
  position: absolute;
  border-radius: 999px;
  transition: background 160ms ease, transform 160ms ease;
}
.pb-switch::before {
  inset: 7px 0;
  background: color-mix(in srgb, var(--primary-text-color) 24%, transparent);
}
.pb-switch::after {
  top: 10px;
  left: 3px;
  width: 24px;
  height: 24px;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
}
.pb-switch[aria-checked="true"]::before { background: var(--pb-accent); }
.pb-switch[aria-checked="true"]::after { transform: translateX(22px); }
.pb-switch:disabled { opacity: 0.45; }
.pb-choice {
  display: flex;
  padding: 3px;
  border-radius: 12px;
  background: color-mix(in srgb, var(--primary-text-color) 8%, transparent);
}
.pb-choice button {
  flex: 1;
  min-width: 52px;
  min-height: 38px;
  padding: 4px 10px;
  border-radius: 9px;
  font-size: 14px;
}
.pb-choice [aria-checked="true"] {
  background: var(--pb-accent);
  color: var(--pb-on-accent);
  font-weight: 600;
}
input[type="range"] {
  appearance: none;
  width: 100%;
  height: 40px;
  margin: 0;
  background: none;
  cursor: pointer;
  touch-action: pan-y;
}
input[type="range"]::-webkit-slider-runnable-track {
  height: 6px;
  border-radius: 999px;
  background: linear-gradient(to right, var(--pb-accent) var(--pb-range, 0%), color-mix(in srgb, var(--primary-text-color) 16%, transparent) var(--pb-range, 0%));
}
input[type="range"]::-moz-range-track {
  height: 6px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--primary-text-color) 16%, transparent);
}
input[type="range"]::-moz-range-progress {
  height: 6px;
  border-radius: 999px;
  background: var(--pb-accent);
}
input[type="range"]::-webkit-slider-thumb {
  appearance: none;
  width: 26px;
  height: 26px;
  margin-top: -10px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.4);
}
input[type="range"]::-moz-range-thumb {
  width: 26px;
  height: 26px;
  border: 0;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.4);
}
input[type="range"]:disabled { opacity: 0.45; }
.pb-times {
  display: flex;
  gap: 8px;
}
input[type="time"] {
  min-height: 44px;
  padding: 4px 10px;
  border: 0;
  border-radius: 10px;
  background: color-mix(in srgb, var(--primary-text-color) 8%, transparent);
  color-scheme: dark;
}
:host([data-theme="light"]) input[type="time"] { color-scheme: light; }
.pb-small-btn {
  flex: none;
  min-height: 44px;
  padding: 8px 16px;
  border-radius: 12px;
  font-size: 14px;
  font-weight: 500;
  background: color-mix(in srgb, var(--primary-text-color) 8%, transparent);
}
.pb-small-btn:disabled { color: color-mix(in srgb, var(--primary-text-color) 48%, transparent); }
.pb-small-btn[data-armed="true"] {
  background: var(--pb-coral);
  color: #1a0505;
}
:host([data-theme="light"]) .pb-small-btn[data-armed="true"] { color: #fff; }
.pb-verdict {
  margin: 6px 0;
  font-size: 15px;
  color: var(--pb-tone);
}
.pb-health button {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  width: calc(100% + 16px);
  min-height: 40px;
  margin: 0 -8px;
  padding: 8px;
  border-radius: 10px;
  font-size: 14px;
  text-align: start;
}
.pb-health strong {
  font-weight: 500;
  text-align: end;
  color: var(--secondary-text-color);
  font-variant-numeric: tabular-nums;
}
.pb-health [data-warn="true"] strong { color: var(--pb-amber); }
.pb-more { margin-top: 12px; }
.pb-more summary {
  display: flex;
  align-items: center;
  min-height: 48px;
  font-size: 15px;
  font-weight: 600;
  color: var(--pb-accent);
  cursor: pointer;
  list-style: none;
}
.pb-more summary::-webkit-details-marker { display: none; }
.pb-more summary::after {
  content: "";
  width: 8px;
  height: 8px;
  margin-left: 10px;
  border: solid currentColor;
  border-width: 0 2px 2px 0;
  transform: translateY(-2px) rotate(45deg);
  transition: transform 160ms ease;
}
.pb-more[open] summary::after { transform: translateY(2px) rotate(-135deg); }
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation: none !important;
    transition: none !important;
  }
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
    <linearGradient id="pb-drawer-ok" x1="0" y1="1" x2="0" y2="0">
      <stop offset="0%" stop-color="#10b981"/>
      <stop offset="100%" stop-color="#34d399"/>
    </linearGradient>
    <linearGradient id="pb-drawer-warn" x1="0" y1="1" x2="0" y2="0">
      <stop offset="0%" stop-color="#d97706"/>
      <stop offset="100%" stop-color="#fbbf24"/>
    </linearGradient>
    <linearGradient id="pb-drawer-full" x1="0" y1="1" x2="0" y2="0">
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
      <rect x="80" y="234" width="140" height="32" rx="7"/>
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
        fill="none" stroke-width="4.8" stroke-linecap="round" filter="url(#pb-glow)" opacity="0.92"/>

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
  <rect x="80" y="234" width="140" height="32" rx="7" fill="#09101a" stroke="rgba(255,255,255,0.14)" stroke-width="1"/>
  <g clip-path="url(#pb-drawer-clip)">
    <path class="pb-drawer-fill" d="M80,268 Z" fill="url(#pb-drawer-ok)"/>
  </g>
  <rect x="132" y="272" width="36" height="3.2" rx="1.6" fill="rgba(148,163,184,0.35)"/>
</svg>
`;

const ICONS = {
  gear: "M12,15.5A3.5,3.5 0 0,1 8.5,12A3.5,3.5 0 0,1 12,8.5A3.5,3.5 0 0,1 15.5,12A3.5,3.5 0 0,1 12,15.5M19.43,12.97C19.47,12.65 19.5,12.33 19.5,12C19.5,11.67 19.47,11.34 19.43,11L21.54,9.37C21.73,9.22 21.78,8.95 21.66,8.73L19.66,5.27C19.54,5.05 19.27,4.96 19.05,5.05L16.56,6.05C16.04,5.66 15.5,5.32 14.87,5.07L14.5,2.42C14.46,2.18 14.25,2 14,2H10C9.75,2 9.54,2.18 9.5,2.42L9.13,5.07C8.5,5.32 7.96,5.66 7.44,6.05L4.95,5.05C4.73,4.96 4.46,5.05 4.34,5.27L2.34,8.73C2.21,8.95 2.27,9.22 2.46,9.37L4.57,11C4.53,11.34 4.5,11.67 4.5,12C4.5,12.33 4.53,12.65 4.57,12.97L2.46,14.63C2.27,14.78 2.21,15.05 2.34,15.27L4.34,18.73C4.46,18.95 4.73,19.03 4.95,18.95L7.44,17.94C7.96,18.34 8.5,18.68 9.13,18.93L9.5,21.58C9.54,21.82 9.75,22 10,22H14C14.25,22 14.46,21.82 14.5,21.58L14.87,18.93C15.5,18.67 16.04,18.34 16.56,17.94L19.05,18.95C19.27,19.03 19.54,18.95 19.66,18.73L21.66,15.27C21.78,15.05 21.73,14.78 21.54,14.63L19.43,12.97Z",
  cycle: "M12,6V9L16,5L12,1V4A8,8 0 0,0 4,12C4,13.57 4.46,15.03 5.24,16.26L6.7,14.8C6.25,13.97 6,13 6,12A6,6 0 0,1 12,6M18.76,7.74L17.3,9.2C17.74,10.04 18,11 18,12A6,6 0 0,1 12,18V15L8,19L12,23V20A8,8 0 0,0 20,12C20,10.43 19.54,8.97 18.76,7.74Z",
  drawer: "M2,10.96C1.5,10.68 1.35,10.07 1.63,9.59L3.13,7C3.24,6.8 3.41,6.66 3.6,6.58L11.43,2.18C11.59,2.06 11.79,2 12,2C12.21,2 12.41,2.06 12.57,2.18L20.47,6.62C20.66,6.72 20.82,6.88 20.91,7.08L22.36,9.6C22.64,10.08 22.47,10.69 22,10.96L21,11.54V16.5C21,16.88 20.79,17.21 20.47,17.38L12.57,21.82C12.41,21.94 12.21,22 12,22C11.79,22 11.59,21.94 11.43,21.82L3.53,17.38C3.21,17.21 3,16.88 3,16.5V10.96C2.7,11.13 2.32,11.14 2,10.96M12,4.15V4.15L12,10.85V10.85L17.96,7.5L12,4.15M5,15.91L11,19.29V12.58L5,9.21V15.91M19,15.91V12.69L14,15.59C13.67,15.77 13.3,15.76 13,15.6V19.29L19,15.91M13.85,13.36L20.13,9.73L19.55,8.72L13.27,12.35L13.85,13.36Z",
  reset: "M12,4C14.1,4 16.1,4.8 17.6,6.3C20.7,9.4 20.7,14.5 17.6,17.6C15.8,19.5 13.3,20.2 10.9,19.9L11.4,17.9C13.1,18.1 14.9,17.5 16.2,16.2C18.5,13.9 18.5,10.1 16.2,7.7C15.1,6.6 13.5,6 12,6V10.6L7,5.6L12,0.6V4M6.3,17.6C3.7,15 3.3,11 5.1,7.9L6.6,9.4C5.5,11.6 5.9,14.4 7.8,16.2C8.3,16.7 8.9,17.1 9.6,17.4L9,19.4C8,19 7.1,18.4 6.3,17.6Z",
  power: "M16.56,5.44L15.11,6.89C16.84,7.94 18,9.83 18,12A6,6 0 0,1 12,18A6,6 0 0,1 6,12C6,9.83 7.16,7.94 8.88,6.88L7.44,5.44C5.36,6.88 4,9.28 4,12A8,8 0 0,0 12,20A8,8 0 0,0 20,12C20,9.28 18.64,6.88 16.56,5.44M13,3H11V13H13",
  close: "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z",
};
const icon = (name, size) =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="${ICONS[name]}"/></svg>`;

const meterMarkup = (key, label, tone) => `
  <button class="pb-meter" data-meter="${key}" type="button">
    <span class="pb-meter-head">
      <span class="pb-meter-label">${label}</span>
      <span class="pb-meter-note"></span>
      <strong class="pb-meter-value">--</strong>
    </span>
    <span class="pb-track"><span class="pb-fill" data-tone="${tone}"></span></span>
  </button>`;

const CARD_MARKUP = `
  <ha-card>
    <div class="pb-shell">
      <div class="pb-stage" data-state="offline" data-cat="off">${SVG_MARKUP}</div>
      <div class="pb-panel">
        <div class="pb-header">
          <div class="pb-title-wrap">
            <h2 class="pb-title"></h2>
            <p class="pb-subtitle"><span class="pb-dot"></span><span class="pb-subtext" role="status"></span></p>
          </div>
          <button class="pb-gear" type="button" aria-label="Settings">${icon("gear", 18)}</button>
        </div>
        <div class="pb-levels">
          ${meterMarkup("drawer", "Waste drawer", "ok")}
          ${meterMarkup("litter", "Litter", "blue")}
          ${meterMarkup("hopper", "Hopper", "teal")}
        </div>
        <div class="pb-chips"></div>
        <div class="pb-actions">
          <button class="pb-btn pb-clean" type="button">${icon("cycle", 16)}<span></span></button>
          <button class="pb-btn pb-reset" type="button">${icon("drawer", 16)}<span></span></button>
        </div>
        <button class="pb-footer" type="button"><span class="pb-visit"></span><span class="pb-cycles"></span></button>
      </div>
    </div>
  </ha-card>
  <dialog class="pb-dialog" aria-labelledby="pb-dlg-title">
    <div class="pb-dlg-head">
      <h3 class="pb-dlg-title" id="pb-dlg-title" tabindex="-1" autofocus></h3>
      <button class="pb-dlg-close" type="button" aria-label="Close">${icon("close", 20)}</button>
    </div>
    <div class="pb-dlg-body"></div>
  </dialog>`;

const CONFIRM_MS = 4000;
const PENDING_MS = 4000;

/** Builds the rows of the settings sheet and keeps them in step with the robot while it is open. */
class SettingsSheet {
  constructor(card, body) {
    this._card = card;
    this._body = body;
    this._updaters = [];
  }

  build() {
    this._updaters = [];
    this._body.replaceChildren();
    const has = (...roles) => roles.some((role) => this._card.state(role));

    if (has("waitTime", "autoCycle", "smartDetection", "buttonLock", "odorControl")) {
      const g = this._group("Cleaning");
      this._range(g, "waitTime", "Wait after a visit", "Time for the litter to clump before cleaning.");
      this._toggle(g, "autoCycle", "Clean automatically", "When off, the robot only cleans when you ask it to.");
      this._toggle(g, "smartDetection", "Ignore false alarms", "Only counts a cat when both the scale and the entrance sensor see one.");
      this._toggle(g, "odorControl", "Clean sooner after a smelly visit");
      this._toggle(g, "buttonLock", "Lock the buttons on the robot");
    }
    if (has("sleepSchedule", "nightLightMode", "nightLightBrightness", "panelBright")) {
      const g = this._group("Night and lights");
      this._toggle(g, "sleepSchedule", "Sleep every night", "Lights off and no automatic cleaning until it wakes up.");
      this._times(g);
      this._choice(g, "nightLightMode", "Night light");
      this._range(g, "nightLightBrightness", "Night light brightness");
      this._range(g, "panelBright", this._card.state("panelDark") ? "Panel in a bright room" : "Panel brightness");
      this._range(g, "panelDark", "Panel in a dark room");
    }
    if (has("hopperEnabled")) {
      const g = this._group("LitterHopper");
      this._toggle(g, "hopperEnabled", "Top up litter automatically");
      this._info(g, "hopperStatus", "Hopper", () => {
        const hopper = this._card.view.hopper;
        if (!hopper) return this._text("hopperStatus");
        if (hopper.running) return "Adding litter now";
        if (hopper.empty) return "Needs litter";
        return hopper.percent === null ? this._text("hopperStatus") : `About ${Math.round(hopper.percent)}% full`;
      });
      this._range(g, "dispenseTime", "Amount to add by hand");
      this._action(g, "dispenseLitter", "Add litter now", "Add litter", {
        ready: (view) => view.canDispense, why: "Available when the hopper is on and the robot is ready.", confirm: "Add it now?",
      });
    }
    if (has("emptyCycle", "replaceFilter", "tareScale", "refresh", "power")) {
      const g = this._group("Care");
      this._action(g, "emptyCycle", "Empty the globe", "Empty", {
        ready: (view) => view.canClean, confirm: "Dump all litter?", hint: "Turns all litter into the drawer, for a deep clean.",
      });
      this._action(g, "replaceFilter", "Change the filter", "Turn globe", {
        ready: (view) => view.resting, confirm: "Turn it now?", hint: "Turns the globe so you can reach the filter. Press Reset when done.",
      });
      this._action(g, "tareScale", "Zero the scale", "Zero", {
        ready: (view) => view.resting, confirm: "No cat on it?", hint: "Do this if weights look wrong, with nothing on the step.",
      });
      this._action(g, "refresh", "Read the robot again", "Refresh");
      this._toggle(g, "power", "Robot power", "When off, nothing is cleaned until you turn it back on.",
        (view, on) => !on || view.clear); // it starts with a cycle
    }
    this._health();
    this._more(has);
    if (!this._body.childElementCount) {
      const empty = document.createElement("p");
      empty.className = "pb-hint";
      empty.textContent = "No controls found. Check which robot this card is set to.";
      this._body.append(empty);
    }
    this.update();
  }

  update() {
    for (const run of this._updaters) run();
  }

  _text(role) {
    const state = this._card.state(role)?.state;
    return isKnown(state) ? state : "Not known yet";
  }

  _group(title, parent = this._body) {
    const section = document.createElement("section");
    section.className = "pb-group";
    const heading = document.createElement("h4");
    heading.textContent = title;
    section.append(heading);
    parent.append(section);
    return section;
  }

  _row(group, label, hint = "", stacked = false) {
    const row = document.createElement("div");
    row.className = stacked ? "pb-row pb-stacked" : "pb-row";
    const text = document.createElement("div");
    text.className = "pb-row-text";
    const name = document.createElement("span");
    name.textContent = label;
    text.append(name);
    let small = null;
    if (hint) {
      small = document.createElement("small");
      small.textContent = hint;
      text.append(small);
    }
    row.append(text);
    group.append(row);
    return { row, text, small };
  }

  // Shows the wished-for value until the robot confirms it, then follows the robot again. Every change
  // gets its own number, so the end of an older one cannot undo a newer one.
  _track(role, apply) {
    let pendingUntil = 0;
    let latest = 0;
    this._updaters.push(() => {
      const state = this._card.state(role);
      if (state && Date.now() >= pendingUntil) apply(state);
    });
    return {
      hold: () => {
        pendingUntil = Date.now() + PENDING_MS;
        return ++latest;
      },
      release: (change) => {
        if (change !== latest) return;
        pendingUntil = 0;
        this.update();
      },
    };
  }

  async _send(track, domain, service, data) {
    const change = track.hold();
    if (!(await this._card.call(domain, service, data))) track.release(change);
    else window.setTimeout(() => track.release(change), PENDING_MS);
  }

  _toggle(group, role, label, hint = "", ready = () => true) {
    const state = this._card.state(role);
    if (!state) return;
    const id = state.entity_id;
    if (!id.startsWith("switch.")) {
      this._info(group, role, label, () => (this._card.state(role)?.state === "on" ? "On" : "Off"));
      return;
    }
    const { row } = this._row(group, label, hint);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pb-switch";
    button.setAttribute("role", "switch");
    button.setAttribute("aria-label", label);
    row.append(button);
    const track = this._track(role, (current) => {
      const on = current.state === "on";
      button.setAttribute("aria-checked", String(on));
      button.disabled = !isKnown(current.state) || !ready(this._card.view, !on);
    });
    button.addEventListener("click", () => {
      const next = button.getAttribute("aria-checked") !== "true";
      // Asked again: a cat may have come since the button was drawn, also between two quick taps.
      if (!ready(this._card.view, next)) return;
      button.setAttribute("aria-checked", String(next));
      this._send(track, "switch", next ? "turn_on" : "turn_off", { entity_id: id });
    });
  }

  _choice(group, role, label) {
    const state = this._card.state(role);
    if (!state) return;
    const id = state.entity_id;
    const options = state.attributes?.options || [];
    const { row } = this._row(group, label, "", options.length > 3);
    const holder = document.createElement("div");
    holder.className = "pb-choice";
    holder.setAttribute("role", "radiogroup");
    holder.setAttribute("aria-label", label);
    row.append(holder);
    const buttons = options.map((option) => {
      const button = document.createElement("button");
      button.type = "button";
      button.setAttribute("role", "radio");
      button.textContent = String(option).replace(/^./, (c) => c.toUpperCase());
      holder.append(button);
      return { button, option };
    });
    const show = (value) => buttons.forEach(({ button, option }) => button.setAttribute("aria-checked", String(option === value)));
    const track = this._track(role, (current) => show(current.state));
    for (const { button, option } of buttons) {
      button.addEventListener("click", () => {
        show(option);
        this._send(track, "select", "select_option", { entity_id: id, option });
      });
    }
  }

  _range(group, role, label, hint = "") {
    const state = this._card.state(role);
    if (!state) return;
    const id = state.entity_id;
    if (id.startsWith("select.")) {
      this._choice(group, role, label);
      return;
    }
    const { min = 0, max = 100, step = 1, unit_of_measurement: unit = "" } = state.attributes || {};
    const { row, text } = this._row(group, label, hint, true);
    const value = document.createElement("output");
    text.firstChild.after(value);
    const input = document.createElement("input");
    input.type = "range";
    input.min = min;
    input.max = max;
    input.step = step;
    input.setAttribute("aria-label", label);
    row.append(input);
    const suffix = unit === "%" ? "%" : unit === "s" ? " seconds" : unit ? ` ${unit}` : "";
    const show = (n) => {
      value.textContent = n === null ? "--" : `${n}${suffix}`;
      const span = Number(max) - Number(min);
      input.style.setProperty("--pb-range", `${n === null || !span ? 0 : ((n - min) / span) * 100}%`);
    };
    const track = this._track(role, (current) => {
      const n = toNumber(current.state);
      input.disabled = n === null;
      if (n !== null) input.value = String(n);
      show(n);
    });
    input.addEventListener("input", () => {
      track.hold();
      show(Number(input.value));
    });
    input.addEventListener("change", () =>
      this._send(track, id.slice(0, id.indexOf(".")), "set_value", { entity_id: id, value: Number(input.value) })
    );
  }

  _times(group) {
    if (!this._card.state("sleepStart") || !this._card.state("sleepEnd")) return;
    const { row } = this._row(group, "Hours");
    const holder = document.createElement("div");
    holder.className = "pb-times";
    row.append(holder);
    for (const [role, label] of [["sleepStart", "Sleep from"], ["sleepEnd", "Wake up at"]]) {
      const id = this._card.state(role).entity_id;
      const input = document.createElement("input");
      input.type = "time";
      input.setAttribute("aria-label", label);
      holder.append(input);
      const track = this._track(role, (current) => {
        input.disabled = !isKnown(current.state);
        if (isKnown(current.state)) input.value = String(current.state).slice(0, 5);
      });
      input.addEventListener("focus", track.hold);
      input.addEventListener("change", () => {
        if (input.value) this._send(track, "time", "set_value", { entity_id: id, time: `${input.value}:00` });
        else track.release(track.hold());
      });
    }
    this._updaters.push(() => { row.hidden = this._card.state("sleepSchedule")?.state === "off"; });
  }

  _info(group, role, label, value) {
    if (!this._card.state(role)) return null;
    const { row } = this._row(group, label);
    const output = document.createElement("output");
    row.append(output);
    this._updaters.push(() => { output.textContent = value(); });
    return row;
  }

  // A button that explains why it is unavailable and asks once before anything that moves litter.
  // It says "Requested": whether the robot obeyed shows in its status.
  _action(group, role, label, action, { ready = () => true, why = "Available when the robot is ready.", confirm = "", hint = "" } = {}) {
    const state = this._card.state(role);
    if (!state) return;
    const { row, text, small } = this._row(group, label, hint);
    const note = small || text.appendChild(document.createElement("small"));
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pb-small-btn";
    button.textContent = action;
    row.append(button);
    let timer = 0;
    let armed = false;
    let busy = false;
    const rest = () => {
      armed = busy = false;
      button.textContent = action;
      delete button.dataset.armed;
      this.update();
    };
    this._updaters.push(() => {
      const current = this._card.state(role)?.state;
      const blocked = current === "unavailable" || !ready(this._card.view);
      button.disabled = busy || blocked;
      note.textContent = blocked ? why : hint;
      note.hidden = !note.textContent;
    });
    button.addEventListener("click", async () => {
      window.clearTimeout(timer);
      if (confirm && !armed) {
        armed = true;
        button.textContent = confirm;
        button.dataset.armed = "true";
        timer = window.setTimeout(rest, CONFIRM_MS);
        return;
      }
      busy = true;
      button.disabled = true;
      delete button.dataset.armed;
      const ok = await this._card.press(role);
      button.textContent = ok ? "Requested" : "Did not work";
      timer = window.setTimeout(rest, 2500);
    });
  }

  _health() {
    const items = () => describeHealth(this._card.hass.states, this._card.map, Date.now());
    if (!items().length) return;
    const group = this._group("Health");
    const verdict = document.createElement("p");
    verdict.className = "pb-verdict";
    const list = document.createElement("div");
    list.className = "pb-health";
    group.append(verdict, list);
    this._updaters.push(() => {
      const current = items();
      const problems = current.filter((item) => item.warn).length + this._card.view.alerts.filter((a) => a.tone === "coral").length;
      verdict.dataset.tone = problems ? "amber" : "ok";
      verdict.textContent = problems ? `${plural(problems, "thing")} to look at` : "Everything looks normal";
      while (list.childElementCount > current.length) list.lastElementChild.remove();
      while (list.childElementCount < current.length) {
        const row = document.createElement("button");
        row.type = "button";
        row.append(document.createElement("span"), document.createElement("strong"));
        row.addEventListener("click", () => this._card.moreInfo(row.dataset.role));
        list.append(row);
      }
      current.forEach((item, index) => {
        const row = list.children[index];
        row.dataset.role = item.role;
        row.dataset.warn = String(item.warn);
        row.firstElementChild.textContent = item.label;
        row.lastElementChild.textContent = item.value;
      });
    });
  }

  _more(has) {
    const canReport = this._card.hass?.config?.components?.includes("poobots");
    if (!canReport && !has("usbPower", "panelDimsBelow", "restartModule", "firmwareUpdate")) return;
    const details = document.createElement("details");
    details.className = "pb-more";
    const summary = document.createElement("summary");
    summary.textContent = "More";
    details.append(summary);
    this._body.append(details);
    this._range(details, "panelDimsBelow", "Dim the panel below this much light");
    this._range(details, "panelBrightensAbove", "Brighten the panel above this much light");
    this._toggle(details, "usbPower", "USB port power", "The hidden USB-A socket under the top cover, 5 V and up to 1 A.");
    this._firmware(details);
    this._action(details, "restartModule", "Restart the Wi-Fi module", "Restart", {
      ready: (view) => view.resting || view.status === "offline", confirm: "Restart now?",
      hint: "Takes about 15 seconds. The robot itself keeps running.",
    });
    if (canReport) this._report(details);
  }

  _firmware(group) {
    const state = this._card.state("firmwareUpdate");
    if (!state) return;
    const { row, small } = this._row(group, "Firmware", " ");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pb-small-btn";
    row.append(button);
    this._updaters.push(() => {
      const current = this._card.state("firmwareUpdate");
      const { installed_version: installed, latest_version: latest, in_progress: running } = current?.attributes || {};
      const available = current?.state === "on";
      small.textContent = available ? `${installed || "Installed"} can be updated to ${latest || "a new version"}` : `${installed || "Installed version"} is up to date`;
      button.hidden = !available && !running;
      button.disabled = Boolean(running) || !this._card.view.resting;
      button.textContent = running ? "Updating" : "Update";
    });
    button.addEventListener("click", () => {
      button.disabled = true;
      this._card.call("update", "install", { entity_id: state.entity_id });
    });
  }

  _report(group) {
    const { row } = this._row(group, "Report a problem", "Copies a report with all private details removed.");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pb-small-btn";
    button.textContent = "Copy report";
    row.append(button);
    button.addEventListener("click", async () => {
      button.disabled = true;
      button.textContent = "Collecting";
      try {
        const deviceId = this._card.deviceId();
        const report = await this._card.hass.callWS({
          type: "poobots/support_report",
          ...(deviceId ? { device_id: deviceId } : {}),
        });
        await copyText(report.markdown);
        button.textContent = "Copied";
      } catch (err) {
        console.warn("Poobot report failed", err);
        button.textContent = "Did not work";
      }
      window.setTimeout(() => {
        button.disabled = false;
        button.textContent = "Copy report";
      }, 2500);
    });
  }
}

// The clipboard API needs HTTPS; many people open Home Assistant over plain HTTP at home.
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.style.cssText = "position:fixed;opacity:0";
  (document.querySelector("home-assistant")?.shadowRoot || document.body).append(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  if (!ok) throw new Error("copy refused");
}

class PoobotCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._els = null;
    this._sheet = null;
    this._ticker = 0;
    this._flash = {};
    this.map = null;
    this.view = null;
    this._motion = { phase: 1, angle: 0, paused: false, lastTick: 0, raf: 0, homeSeen: false, dumpSeen: false };
  }

  static getStubConfig() {
    return {};
  }

  static getConfigElement() {
    return document.createElement("poobot-card-editor");
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  getCardSize() {
    return 5;
  }

  setConfig(config) {
    this._config = { ...(config || {}) };
    this.map = null;
    if (this._hass) this._render();
  }

  connectedCallback() {
    if (this._hass) this._render();
  }

  disconnectedCallback() {
    this._stopMotion();
    window.clearTimeout(this._ticker);
    this._els?.dialog.close();
  }

  // Home Assistant hands over a new state object several times a second. Only do work when the
  // robot itself changed.
  set hass(hass) {
    const previous = this._hass;
    this._hass = hass;
    if (!previous || previous.entities !== hass.entities || !this.map?.status) this.map = null;
    if (this.map && previous.themes === hass.themes && this._watched.every((id) => previous.states[id] === hass.states[id])) return;
    if (this.isConnected) this._render();
  }

  get hass() {
    return this._hass;
  }

  state(role) {
    const id = this.map?.[role];
    return id ? this._hass?.states?.[id] : undefined;
  }

  deviceId() {
    return this._config.device_id || this._hass?.entities?.[this.map?.status]?.device_id || "";
  }

  // Home Assistant already shows its own message when a service fails; the card only has to know.
  async call(domain, service, data) {
    try {
      await this._hass.callService(domain, service, data);
      return true;
    } catch (err) {
      console.warn(`Poobot: ${domain}.${service} failed`, err);
      return false;
    }
  }

  press(role) {
    const id = this.map?.[role];
    if (!id) return Promise.resolve(false);
    const [domain, service] = { vacuum: ["vacuum", "start"], switch: ["switch", "turn_on"] }[id.slice(0, id.indexOf("."))] || ["button", "press"];
    return this.call(domain, service, { entity_id: id });
  }

  moreInfo(role) {
    const entityId = this.map?.[role];
    if (!entityId) return;
    this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
  }

  _build() {
    this.shadowRoot.innerHTML = `<style>${STYLES}</style>${CARD_MARKUP}`;
    const q = (selector) => this.shadowRoot.querySelector(selector);
    const meter = (key) => {
      const root = q(`[data-meter="${key}"]`);
      return { root, value: root.querySelector(".pb-meter-value"), note: root.querySelector(".pb-meter-note"), fill: root.querySelector(".pb-fill") };
    };
    this._els = {
      stage: q(".pb-stage"), outerShell: q(".pb-outer-shell"), baseBody: q(".pb-base-body"),
      hopperGroup: q(".pb-hopper-group"), hopperBody: q(".pb-hopper-body"), hopperFill: q(".pb-hopper-fill"), hopperLed: q(".pb-hopper-led"),
      lightBar: q(".pb-light-bar"), nightWash: q(".pb-night-wash"), globeDrum: q(".pb-globe-drum"),
      litterGroup: q(".pb-litter-group"), litterBed: q(".pb-litter-bed"), litterCrest: q(".pb-litter-crest"), litterSpecks: q(".pb-litter-specks"),
      drawerFill: q(".pb-drawer-fill"),
      title: q(".pb-title"), dot: q(".pb-dot"), subtext: q(".pb-subtext"),
      drawer: meter("drawer"), litter: meter("litter"), hopper: meter("hopper"),
      chips: q(".pb-chips"), clean: q(".pb-clean"), reset: q(".pb-reset"),
      footer: q(".pb-footer"), visit: q(".pb-visit"), cycles: q(".pb-cycles"),
      dialog: q(".pb-dialog"), dialogTitle: q(".pb-dlg-title"),
    };
    const e = this._els;
    e.clean.addEventListener("click", () => this._runButton("clean"));
    e.reset.addEventListener("click", () => this._runButton("reset"));
    e.drawer.root.addEventListener("click", () => this.moreInfo("wasteDrawer"));
    e.litter.root.addEventListener("click", () => this.moreInfo("litterLevel"));
    e.hopper.root.addEventListener("click", () => this.moreInfo(this.map.hopperLevel ? "hopperLevel" : "hopperStatus"));
    e.footer.addEventListener("click", () => this.moreInfo(this.map.lastVisit ? "lastVisit" : "totalCycles"));
    q(".pb-gear").addEventListener("click", () => this._openSettings());
    q(".pb-dlg-close").addEventListener("click", () => e.dialog.close());
    e.dialog.addEventListener("click", (event) => {
      if (event.target === e.dialog) e.dialog.close();
    });
    e.dialog.addEventListener("close", () => { this._sheet = null; });
    this._sheetBody = q(".pb-dlg-body");
  }

  _openSettings() {
    if (this._config.settings_hash) {
      window.history.pushState(null, "", this._config.settings_hash);
      window.dispatchEvent(new Event("location-changed"));
      return;
    }
    this._els.dialogTitle.textContent = `${this._name()} settings`;
    this._sheet = new SettingsSheet(this, this._sheetBody);
    this._sheet.build();
    this._els.dialog.showModal();
    this._sheetBody.scrollTop = 0;
  }

  _name() {
    return this._config.name || this._hass?.devices?.[this.deviceId()]?.name_by_user || this._hass?.devices?.[this.deviceId()]?.name || "Litter-Robot";
  }

  async _runButton(key) {
    const flash = (text, ms, more = {}) => {
      window.clearTimeout(this._flash[key]?.timer);
      this._flash[key] = { text, ...more, timer: window.setTimeout(() => { delete this._flash[key]; this._render(); }, ms) };
      this._render();
    };
    const { role, ask, enabled } = describeButtons(this.view, this.map)[key];
    if (!enabled) return;
    if (ask && !this._flash[key]?.asking) {
      flash(ask, CONFIRM_MS, { asking: true });
      return;
    }
    flash("Sending", 10000);
    flash((await this.press(role)) ? "Requested" : "Did not work", 2500);
  }

  // Countdowns move every second; "20 min ago" only needs a look now and then.
  _scheduleTick() {
    window.clearTimeout(this._ticker);
    if (!this.isConnected) return;
    this._ticker = window.setTimeout(() => this._render(), this.view.secondsLeft !== null ? 1000 : 30000);
  }

  _render() {
    if (!this._hass) return;
    if (!this._els) this._build();
    if (!this.map) {
      this.map = resolvePoobotEntities(this._hass, this._config);
      this._watched = Object.keys(this.map).filter((k) => k !== "preset").map((k) => this.map[k]);
    }
    const now = Date.now();
    this.view = describeRobot(this._hass.states, this.map, now);
    this._renderPicture();
    this._renderPanel();
    this._sheet?.update();
    this._scheduleTick();
  }

  _renderPicture() {
    const { _els: e, view } = this;
    const dark = Boolean(this._hass.themes?.darkMode);
    this.dataset.theme = dark ? "dark" : "light";
    for (const part of [e.outerShell, e.baseBody, e.hopperBody]) {
      part.setAttribute("fill", dark ? "url(#pb-shell-dark)" : "url(#pb-shell-light)");
      part.setAttribute("stroke", dark ? "rgba(255,255,255,0.16)" : "rgba(15,23,42,0.14)");
    }
    e.stage.dataset.state = view.status;
    e.stage.dataset.tone = view.tone;
    e.stage.dataset.cat = view.catInside ? "on" : "off";
    this._syncMotion();

    const mode = String(this.state("nightLightMode")?.state || "").toLowerCase();
    const brightness = this.state("nightLightBrightness")?.state;
    const level = toNumber(brightness) ?? { low: 25, medium: 50, high: 100 }[String(brightness).toLowerCase()] ?? 50;
    e.nightWash.setAttribute("opacity", mode === "off" || view.tone === "muted" ? "0" : String(Math.max(0.15, level / 100).toFixed(2)));

    // Waste in the drawer, heaped the way the three lasers see it.
    const drawer = view.drawer.percent ?? 0;
    const [left, center, right] = (view.drawer.zones || [drawer, drawer, drawer]).map((pct) => 266 - (pct / 100) * 32);
    e.drawerFill.setAttribute(
      "d",
      drawer > 0
        ? `M80,268 L80,${left.toFixed(1)} C108,${left.toFixed(1)} 122,${center.toFixed(1)} 150,${center.toFixed(1)} S192,${right.toFixed(1)} 220,${right.toFixed(1)} L220,268 Z`
        : "M80,268 Z"
    );
    e.drawerFill.setAttribute("fill", { ok: "url(#pb-drawer-ok)", amber: "url(#pb-drawer-warn)", coral: "url(#pb-drawer-full)" }[this._drawerTone()]);

    const bedY = Math.round(186 - ((view.litter.percent ?? 60) / 100) * 38);
    e.litterBed.setAttribute("d", `M72,${bedY} Q150,${bedY + 6} 228,${bedY} L228,202 L72,202 Z`);
    e.litterCrest.setAttribute("d", `M80,${bedY + 1} Q150,${bedY + 7} 220,${bedY + 1}`);
    e.litterSpecks.setAttribute("transform", `translate(0, ${bedY - 160})`);

    const hopper = view.hopper;
    e.hopperGroup.setAttribute("opacity", hopper ? "1" : "0");
    e.stage.dataset.dispensing = hopper?.running ? "on" : "off";
    const fill = Math.round((86 * (hopper?.empty ? 5 : Math.max(8, hopper?.percent ?? 70))) / 100);
    e.hopperFill.setAttribute("y", String(174 - fill));
    e.hopperFill.setAttribute("height", String(fill));
    e.hopperFill.setAttribute("fill", hopper?.empty ? "url(#pb-drawer-warn)" : "url(#pb-litter-grad)");
    e.hopperLed.setAttribute("fill", hopper?.running ? "#38bdf8" : hopper?.empty ? "#f59e0b" : "#34d399");
  }

  _drawerTone() {
    const { percent, full } = this.view.drawer;
    return full || percent >= 85 ? "coral" : percent >= 65 ? "amber" : "ok";
  }

  _renderPanel() {
    const { _els: e, view } = this;
    const set = (el, text) => { if (el.textContent !== text) el.textContent = text; };
    set(e.title, this._name());
    set(e.subtext, view.label);
    e.dot.dataset.tone = view.tone;

    const meter = (part, percent, note, tone, role) => {
      set(part.value, percent === null ? "--" : `${Math.round(percent)}%`);
      set(part.note, note);
      part.fill.style.width = `${percent ?? 0}%`;
      part.fill.dataset.tone = tone;
      part.root.disabled = !this.map[role];
    };
    meter(e.drawer, view.drawer.percent, view.drawer.note, this._drawerTone(), "wasteDrawer");
    meter(e.litter, view.litter.percent, view.litter.low ? "low" : "", view.litter.low ? "amber" : "blue", "litterLevel");
    const hopper = view.hopper;
    e.hopper.root.hidden = !hopper || (hopper.percent === null && !hopper.running);
    if (!e.hopper.root.hidden) {
      meter(e.hopper, hopper.percent, hopper.running ? "adding litter" : hopper.empty ? "needs litter" : "", hopper.empty ? "amber" : "teal", "hopperStatus");
    }

    this._renderAlerts();

    const buttons = describeButtons(view, this.map);
    for (const key of ["clean", "reset"]) {
      const flash = this._flash[key];
      set(e[key].lastElementChild, flash?.text || buttons[key].label);
      this._icon(e[key], buttons[key].icon);
      e[key].disabled = !buttons[key].enabled || Boolean(flash && !flash.asking);
    }
    e.clean.dataset.busy = String(["cleaning", "emptying"].includes(view.status));
    e.clean.style.setProperty("--pb-progress", `${Math.round((view.progress ?? 0) * 100)}%`);
    e.reset.dataset.tone = view.drawer.full || view.status === "fault" ? "alert" : "";

    set(e.visit, view.visit);
    const cycles = toNumber(this.state("totalCycles")?.state);
    set(e.cycles, cycles === null ? "" : `${cycles.toLocaleString()} cycles`);
    e.footer.hidden = !view.visit && cycles === null;
  }

  _icon(button, name) {
    const path = button.querySelector("path");
    if (path.getAttribute("d") !== ICONS[name]) path.setAttribute("d", ICONS[name]);
  }

  // Alerts are updated in place, so a tap is never lost to a redraw.
  _renderAlerts() {
    const { chips } = this._els;
    const { alerts } = this.view;
    const update = this.state("firmwareUpdate");
    const shown = update?.attributes?.in_progress ? [...alerts, { text: "Updating firmware", tone: "blue", role: "firmwareUpdate" }]
      : update?.state === "on" ? [...alerts, { text: "Firmware update ready", tone: "blue", role: "" }] : alerts;
    while (chips.childElementCount > shown.length) chips.lastElementChild.remove();
    while (chips.childElementCount < shown.length) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "pb-chip";
      chip.addEventListener("click", () => (chip.dataset.role ? this.moreInfo(chip.dataset.role) : this._openSettings()));
      chips.append(chip);
    }
    shown.forEach(({ text, tone, role }, index) => {
      const chip = chips.children[index];
      if (chip.textContent !== text) chip.textContent = text;
      chip.dataset.tone = tone;
      chip.dataset.role = role;
    });
    chips.hidden = !shown.length;
  }

  // --- Globe movement -----------------------------------------------------------------------------

  _applyAngle(angle) {
    const { globeDrum, litterGroup } = this._els;
    const clamped = Math.max(-185, Math.min(45, angle));
    globeDrum.style.transform = `rotate(${clamped.toFixed(2)}deg)`;
    // Litter leans with the globe and disappears behind the sifting screen as it turns over.
    const turned = Math.abs(clamped);
    litterGroup.style.transform = `rotate(${Math.max(-18, Math.min(18, clamped * 0.28)).toFixed(1)}deg)`;
    litterGroup.style.opacity = (turned <= 25 ? 1 : Math.max(0.16, 1 - ((turned - 25) / 145) * 0.84)).toFixed(2);
  }

  _stopMotion() {
    cancelAnimationFrame(this._motion.raf);
    this._motion.raf = 0;
  }

  // Follows the real globe: the reported phase sets the pace, the position magnet corrects drift.
  _syncMotion() {
    const { status } = this.view;
    const { stage, globeDrum, litterGroup } = this._els;
    const phaseState = this.state("cyclePhase");
    const reported = toNumber(phaseState?.state);
    if (reported === null || status === "emptying" || status === "filter") {
      this._stopMotion();
      stage.dataset.motion = "css";
      globeDrum.style.transform = "";
      litterGroup.style.transform = "";
      litterGroup.style.opacity = "";
      return;
    }
    stage.dataset.motion = "live";
    const phase = CYCLE_PHASES[reported] ? reported : 1;
    const spec = CYCLE_PHASES[phase];
    const now = Date.now();
    const m = this._motion;
    const entered = Date.parse(phaseState.last_changed);
    const elapsed = Number.isFinite(entered) ? Math.max(0, (now - entered) / 1000) : 0;
    if (phase !== m.phase || !m.lastTick) {
      m.phase = phase;
      m.homeSeen = m.dumpSeen = false;
      if (phase !== 1) m.angle = spec.start + (spec.end - spec.start) * Math.min(1, elapsed / spec.dur);
    }
    const magnet = toNumber(this.state("hallSensor")?.state);
    if (magnet !== null) {
      if (phase === 2 && magnet >= 60 && !m.dumpSeen) {
        m.dumpSeen = true;
        m.angle = -176;
      } else if (phase === 4 && magnet <= 32 && m.angle < 5 && !m.homeSeen) {
        m.homeSeen = true;
        m.angle = 0;
      }
    }
    const sub = toNumber(this.state("cycleSubStatus")?.state);
    const current = toNumber(this.state("globeCurrent")?.state);
    m.paused = phase >= 2 && (sub === 12 || sub === 4 || sub >= 100 || status !== "cleaning" || (current !== null && current < 15 && elapsed > 1.5));
    m.lastTick = now;
    this._applyAngle(m.angle);

    const target = spec.end;
    const moving = !m.paused && Math.abs(m.angle - target) > 0.25;
    if (!moving || !this.isConnected || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      if (phase === 1 && !m.paused) {
        m.angle = 0;
        this._applyAngle(0);
      }
      this._stopMotion();
      return;
    }
    if (!m.raf) m.raf = requestAnimationFrame(() => this._turn());
  }

  _turn() {
    const m = this._motion;
    m.raf = 0;
    const now = Date.now();
    const dt = Math.min(0.25, Math.max(0, (now - m.lastTick) / 1000));
    m.lastTick = now;
    if (m.paused) return;
    const spec = CYCLE_PHASES[m.phase];
    const speed = m.phase === 1 ? 45 : Math.abs(spec.end - spec.start) / spec.dur;
    const step = speed * dt;
    const gap = spec.end - m.angle;
    m.angle = Math.abs(gap) <= step ? spec.end : m.angle + Math.sign(gap) * step;
    this._applyAngle(m.angle);
    if (m.angle !== spec.end) m.raf = requestAnimationFrame(() => this._turn());
  }
}

class PoobotCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = { ...(config || {}) };
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  _render() {
    if (!this._hass) return;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (field) => ({ device_id: "Robot", name: "Name", settings_hash: "Open my own pop-up for settings" }[field.name]);
      this._form.computeHelper = (field) => ({
        device_id: "Leave empty to find it automatically.",
        settings_hash: "Optional, for example #my-settings. Leave empty to use the built-in settings.",
      }[field.name]);
      this._form.addEventListener("value-changed", (event) => {
        event.stopPropagation();
        const config = Object.fromEntries(Object.entries(event.detail.value).filter(([, value]) => value !== "" && value !== undefined));
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
      });
      this.append(this._form);
    }
    const integrations = ["esphome", "poobots", "whiskerless", "litterrobot"];
    this._form.hass = this._hass;
    this._form.schema = [
      { name: "device_id", selector: { device: { filter: integrations.map((integration) => ({ integration })) } } },
      { name: "name", selector: { text: {} } },
      { name: "settings_hash", selector: { text: {} } },
    ];
    this._form.data = this._config || {};
  }
}

if (!customElements.get("poobot-card")) customElements.define("poobot-card", PoobotCard);
if (!customElements.get("poobot-card-editor")) customElements.define("poobot-card-editor", PoobotCardEditor);

window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === "poobot-card")) {
  window.customCards.push({
    type: "poobot-card",
    name: "Poobot Litter-Robot 4",
    description: `Live picture and controls for the Litter-Robot 4 (version ${CARD_VERSION})`,
    documentationURL: "https://github.com/nphil/poobots",
    preview: true,
  });
}

export { CARD_VERSION, describeButtons, describeHealth, describeRobot, knownEnding, resolvePoobotEntities };
