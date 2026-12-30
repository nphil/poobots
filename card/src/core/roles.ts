/** Which entity plays which part. The card works with the Poobots firmware, the Poobots and whiskerless local integrations and the stock cloud one, so
 *  everything it shows is a role with a list of entity id endings, best first. Everything is optional. */
import type { Hass } from "./hass.ts";

type Candidates = ReadonlyArray<readonly [domain: string, ending: string]>;

const LOCAL = {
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
} as const satisfies Record<string, Candidates>;

const ESPHOME = {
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
  needsCleaning: [["binary_sensor", "needs_cleaning"]],
  cleaningOverdue: [["binary_sensor", "cleaning_overdue"]],
  mainboardLink: [["binary_sensor", "mainboard_link"]],
  daysUntilFull: [["sensor", "days_until_drawer_full"]],
  cyclesUntilFull: [["sensor", "drawer_cycles_until_full"]],
  cyclesSinceFull: [["sensor", "cycles_since_drawer_full"]],
  drawerCycles: [["sensor", "waste_drawer_cycles"]],
  highestPile: [["sensor", "drawer_highest_pile"]],
  wasteLeft: [["sensor", "waste_pile_left"]],
  wasteMiddle: [["sensor", "waste_pile_middle"]],
  wasteRight: [["sensor", "waste_pile_right"]],
  globePosition: [["sensor", "globe_position"]],
  cyclePhase: [["sensor", "cycle_phase"]],
  cycleSubStatus: [["sensor", "cycle_sub_status"]],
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
  mainboard: [["sensor", "mainboard_mcu_info"]],
  restartModule: [["button", "restart_esp32"]],
  firmwareUpdate: [["update", "firmware"]],
} as const satisfies Record<string, Candidates>;

const CLOUD = {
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
} as const satisfies Record<string, Candidates>;

export type Preset = "whiskerless" | "esphome" | "litterrobot";
export type Role = keyof typeof LOCAL | keyof typeof ESPHOME | keyof typeof CLOUD;
export type Entities = Partial<Record<Role, string>>;

const CANDIDATES: Record<Preset, Partial<Record<Role, Candidates>>> = { whiskerless: LOCAL, esphome: ESPHOME, litterrobot: CLOUD };
const PRESETS = Object.keys(CANDIDATES) as Preset[];
const ROLES = [...new Set(PRESETS.flatMap((preset) => Object.keys(CANDIDATES[preset])))] as Role[];
const PLATFORM_PRESET: Record<string, Preset> = { poobots: "whiskerless", whiskerless: "whiskerless", esphome: "esphome", litterrobot: "litterrobot" };

/** Endings the card never uses but must recognise, so "factory_reset" can never pass for "reset". */
const RESERVED = ["factory_reset", "tracker_reset", "restart_safe_mode", "wifi_status", "recurring_fault"];
const KNOWN = new Set<string>([...RESERVED, ...PRESETS.flatMap((preset) => Object.values(CANDIDATES[preset]).flatMap((list) => list!.map(([, ending]) => ending)))]);

export interface RobotConfig {
  device_id?: string;
  name?: string;
  prefix?: string;
  preset?: string;
  entities?: Entities;
}

export interface Found {
  preset: Preset;
  map: Entities;
}

function slugify(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

/** The longest known ending of an entity id: "x_factory_reset" is a factory_reset, never a reset. */
export function knownEnding(entityId: string): string {
  let rest = entityId.slice(entityId.indexOf(".") + 1);
  for (;;) {
    if (KNOWN.has(rest)) return rest;
    const cut = rest.indexOf("_");
    if (cut < 0) return "";
    rest = rest.slice(cut + 1);
  }
}

/** The robot's entities and the integration they come from. A card that was told which robot to show never falls back to another one: its buttons would
 *  clean the wrong box. */
function entitiesOfRobot(hass: Hass, config: RobotConfig): { preset: Preset; ids: string[] } {
  const registry = hass.entities ?? {};
  const wanted = PRESETS.find((preset) => preset === config.preset);
  const ofDevice = (deviceId: string): string[] => Object.keys(registry).filter((id) => registry[id]?.device_id === deviceId);
  const robot = (ids: string[]): { preset: Preset; ids: string[] } => {
    const platform = ids.map((id) => PLATFORM_PRESET[registry[id]?.platform ?? ""]).find(Boolean);
    const guess = ids.some((id) => id.endsWith("_status_code")) ? "litterrobot" : ids.some((id) => id.endsWith("_manual_cycle")) || !ids.length ? "esphome" : "whiskerless";
    return { preset: wanted ?? platform ?? guess, ids };
  };
  // "box_status" belongs to the prefix "box", but "box_2_status" is another robot.
  const byPrefix = (prefix: string): string[] => {
    const ids = [...new Set([...Object.keys(registry), ...Object.keys(hass.states)])].filter((id) => {
      const ending = knownEnding(id);
      return ending && id.slice(id.indexOf(".") + 1) === `${prefix}_${ending}`;
    });
    const devices = new Map<string, number>();
    for (const id of ids) {
      const device = registry[id]?.device_id;
      if (device) devices.set(device, (devices.get(device) ?? 0) + 1);
    }
    const [device] = [...devices].sort((a, b) => b[1] - a[1])[0] ?? [];
    return device ? [...ofDevice(device), ...ids.filter((id) => !registry[id]?.device_id)] : ids;
  };

  if (config.device_id) return robot(ofDevice(config.device_id));
  if (config.prefix) return robot(byPrefix(slugify(config.prefix)));
  // The first versions used the card's name to pick the robot.
  const named = config.name ? byPrefix(slugify(config.name)) : [];
  if (named.length) return robot(named);

  // Nothing configured: a device with a waste drawer from a supported integration is a robot.
  const found = new Set<string>();
  for (const [id, entry] of Object.entries(registry)) {
    const preset = PLATFORM_PRESET[entry?.platform ?? ""];
    if (!preset || !entry?.device_id || (wanted && preset !== wanted)) continue;
    if (["waste_drawer_level", "waste_drawer"].includes(knownEnding(id))) found.add(entry.device_id);
  }
  // With several robots, a name that fits none of them must not end up on the first.
  const [first] = found;
  if (!first || (found.size > 1 && config.name)) return robot([]);
  return robot(ofDevice(first));
}

export function findRobot(hass: Hass, config: RobotConfig): Found {
  const { preset, ids } = entitiesOfRobot(hass, config);
  const byEnding = new Map<string, string>();
  for (const id of ids) {
    const ending = knownEnding(id);
    if (!ending) continue;
    const key = `${id.slice(0, id.indexOf("."))}.${ending}`;
    const current = byEnding.get(key);
    if (!current || id.length < current.length) byEnding.set(key, id);
  }
  const map: Entities = {};
  for (const role of ROLES) {
    const own = config.entities?.[role];
    const id =
      own ??
      [preset, ...PRESETS.filter((p) => p !== preset)]
        .flatMap((p) => (CANDIDATES[p][role] ?? []).map(([domain, ending]) => byEnding.get(`${domain}.${ending}`)))
        .find(Boolean);
    if (id) map[role] = id;
  }
  return { preset, map };
}
