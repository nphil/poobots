/** A pretend robot for the tests and the test page, shaped like the Poobots firmware. The numbers come from recordings of a real one. */
import type { Clean, Diary, DiaryMessage, Fault, Habit, Trouble, Visit } from "../src/core/diary.ts";
import type { Hass, HassState } from "../src/core/hass.ts";
import type { CatConfig } from "../src/core/visits.ts";

export const DEVICE = "device-1";
export const P = "plant_room_box";

/** A state; a state with attributes and the seconds since it changed; or a moment, so many seconds ago. */
type Entry = string | readonly [state: string, attributes?: Record<string, unknown>, age?: number] | { readonly ago: number };

const percent = { unit_of_measurement: "%" };
const slider = (min: number, max: number, step: number, unit = "%"): Record<string, unknown> => ({ min, max, step, unit_of_measurement: unit });

const BASE: Readonly<Record<string, Entry>> = {
  [`sensor.${P}_status`]: "Ready",
  [`sensor.${P}_waste_drawer_level`]: ["46", percent],
  [`sensor.${P}_litter_level`]: ["62", percent],
  [`sensor.${P}_last_cat_weight`]: ["7.79", { unit_of_measurement: "lb" }],
  [`sensor.${P}_last_visit_weight`]: ["7.79", { unit_of_measurement: "lb" }],
  [`sensor.${P}_last_visit`]: { ago: 80 * 60 },
  [`sensor.${P}_last_visit_duration`]: ["47", { unit_of_measurement: "s" }],
  [`sensor.${P}_clean_cycles`]: "1263",
  [`sensor.${P}_days_until_drawer_full`]: "2.4",
  [`sensor.${P}_drawer_cycles_until_full`]: "12",
  [`sensor.${P}_cycles_since_drawer_full`]: "0",
  [`sensor.${P}_waste_drawer_cycles`]: "21",
  [`sensor.${P}_drawer_highest_pile`]: "56.4",
  [`sensor.${P}_waste_pile_left`]: ["47", percent],
  [`sensor.${P}_waste_pile_middle`]: ["56", percent],
  [`sensor.${P}_waste_pile_right`]: ["35", percent],
  [`sensor.${P}_globe_position`]: ["0", { unit_of_measurement: "°" }],
  [`sensor.${P}_cycle_phase`]: "1",
  [`sensor.${P}_cycle_sub_status`]: "1",
  [`sensor.${P}_globe_motor_current`]: "0",
  [`sensor.${P}_hopper_motor_current`]: "0",
  [`sensor.${P}_live_scale_weight`]: ["0.0", { unit_of_measurement: "lb" }],
  [`sensor.${P}_supply_voltage`]: "14.7",
  [`sensor.${P}_last_cycle`]: { ago: 71 * 60 },
  [`sensor.${P}_last_cycle_result`]: "Completed",
  [`sensor.${P}_last_cycle_duration`]: "126",
  [`sensor.${P}_last_cycle_peak_current`]: "329",
  [`sensor.${P}_wi_fi_signal`]: "-60",
  [`sensor.${P}_last_restart`]: { ago: 21 * 3600 },
  [`sensor.${P}_mainboard_mcu_info`]: "10535.2560.4.4",
  [`sensor.${P}_fault`]: "None",
  [`sensor.${P}_hopper_status`]: "Ready",
  [`sensor.${P}_hopper_level`]: ["85", percent],
  [`binary_sensor.${P}_waste_drawer_full`]: "off",
  [`binary_sensor.${P}_bonnet`]: "on",
  [`binary_sensor.${P}_sleeping`]: "off",
  [`binary_sensor.${P}_weight_detected`]: "off",
  [`binary_sensor.${P}_curtain_detected`]: "off",
  [`binary_sensor.${P}_laser_dirty`]: "off",
  [`binary_sensor.${P}_scale_ready`]: "on",
  [`binary_sensor.${P}_usb_port_fault`]: "off",
  [`binary_sensor.${P}_hopper_empty`]: "off",
  [`binary_sensor.${P}_needs_cleaning`]: "off",
  [`binary_sensor.${P}_cleaning_overdue`]: "off",
  [`binary_sensor.${P}_mainboard_link`]: "on",
  [`switch.${P}_hopper`]: "on",
  [`switch.${P}_power`]: "on",
  [`switch.${P}_auto_cycle`]: "on",
  [`switch.${P}_smart_cat_detection`]: "on",
  [`switch.${P}_control_panel_lockout`]: "off",
  [`switch.${P}_sleep_schedule`]: "on",
  [`switch.${P}_usb_port_power`]: "off",
  [`time.${P}_sleep_start`]: "22:00:00",
  [`time.${P}_sleep_end`]: "07:00:00",
  [`number.${P}_clean_cycle_delay`]: ["7", slider(3, 30, 1, "min")],
  [`number.${P}_night_light_brightness`]: ["25", slider(0, 100, 5)],
  [`number.${P}_panel_brightness_bright_room`]: ["50", slider(0, 100, 5)],
  [`number.${P}_panel_brightness_dark_room`]: ["40", slider(0, 100, 5)],
  [`number.${P}_panel_dims_below`]: ["40", slider(1, 95, 1)],
  [`number.${P}_panel_brightens_above`]: ["70", slider(6, 100, 1)],
  [`number.${P}_dispense_time`]: ["3", slider(1, 20, 1, "s")],
  [`select.${P}_night_light_mode`]: ["Auto", { options: ["Off", "On", "Auto"] }],
  [`button.${P}_manual_cycle`]: "unknown",
  [`button.${P}_reset`]: "unknown",
  [`button.${P}_factory_reset`]: "unknown",
  [`button.${P}_cat_1_tracker_reset`]: "unknown",
  [`button.${P}_empty_litter`]: "unknown",
  [`button.${P}_replace_filter`]: "unknown",
  [`button.${P}_tare_scale`]: "unknown",
  [`button.${P}_dispense_litter`]: "unknown",
  [`button.${P}_restart_esp32`]: "unknown",
  [`update.${P}_firmware`]: ["off", { installed_version: "0.5.0", latest_version: "0.5.0" }],
};

const s = (name: string): string => `sensor.${P}_${name}`;
const b = (name: string): string => `binary_sensor.${P}_${name}`;

const FULL: Readonly<Record<string, Entry>> = {
  [b("waste_drawer_full")]: "on",
  [s("waste_drawer_level")]: ["88", percent],
  [s("cycles_since_drawer_full")]: "1",
  [s("waste_drawer_cycles")]: "35",
  [s("days_until_drawer_full")]: "0",
  [s("drawer_cycles_until_full")]: "0",
  [s("drawer_highest_pile")]: "107.1",
  [s("waste_pile_left")]: "91",
  [s("waste_pile_middle")]: "107",
  [s("waste_pile_right")]: "66",
};

export const SCENARIOS = {
  ready: {},
  used: { [b("needs_cleaning")]: "on", [s("last_visit")]: { ago: 4 * 60 } },
  cat: {
    [s("status")]: "Cat detected", [b("weight_detected")]: "on", [b("curtain_detected")]: "on",
    [s("live_scale_weight")]: ["7.8", { unit_of_measurement: "lb" }], [s("last_visit")]: { ago: 5 * 3600 },
  },
  waiting: { [s("status")]: ["Waiting to cycle", {}, 171], [s("last_visit")]: { ago: 171 }, [b("needs_cleaning")]: "on" },
  cleaning: {
    [s("status")]: ["Clean cycle in progress", {}, 25], [s("cycle_phase")]: ["2", {}, 25], [s("cycle_sub_status")]: "3", [s("globe_position")]: ["-88", {}, 0],
    [s("globe_motor_current")]: "225", [b("needs_cleaning")]: "on", [s("last_visit")]: { ago: 8 * 60 },
  },
  dispensing: {
    [s("status")]: ["Clean cycle in progress", {}, 100], [s("cycle_phase")]: ["4", {}, 40], [s("cycle_sub_status")]: "3", [s("globe_position")]: ["-25", {}, 0],
    [s("globe_motor_current")]: "225", [s("hopper_status")]: "Running", [s("hopper_motor_current")]: "88",
  },
  paused: {
    [s("status")]: "Cycle interrupted", [s("cycle_phase")]: ["4", {}, 42], [s("cycle_sub_status")]: "4", [s("globe_position")]: "14",
    [b("curtain_detected")]: "on", [b("weight_detected")]: "on", [s("live_scale_weight")]: ["9.1", { unit_of_measurement: "lb" }],
  },
  drawerFull: FULL,
  // As measured on a real one: called full, but the highest pile has sunk below the line again.
  drawerUneven: {
    ...FULL, [s("waste_drawer_level")]: ["77", percent], [s("waste_drawer_cycles")]: "39", [s("drawer_highest_pile")]: "95.7",
    [s("waste_pile_left")]: "91", [s("waste_pile_middle")]: "95", [s("waste_pile_right")]: "47",
  },
  // As measured on a real one: the scale zeroed itself while the drawer was out, so the drawer now counts as weight. Nobody came in.
  drawerBack: {
    ...FULL, [b("weight_detected")]: ["on", {}, 60], [b("curtain_detected")]: ["off", {}, 250], [s("live_scale_weight")]: ["2.9", { unit_of_measurement: "lb" }, 61],
  },
  stopped: { ...FULL, [s("cycles_since_drawer_full")]: "3", [b("needs_cleaning")]: "on", [s("last_visit")]: { ago: 20 * 60 } },
  problems: {
    [b("cleaning_overdue")]: "on", [b("needs_cleaning")]: "on", [b("hopper_empty")]: "on", [s("hopper_status")]: "Needs refill", [s("hopper_level")]: "0",
    [b("laser_dirty")]: "on", [s("litter_level")]: ["18", percent], [`switch.${P}_auto_cycle`]: "off", [s("last_cycle_peak_current")]: "718",
    [s("last_cycle_result")]: "Stopped early", [`update.${P}_firmware`]: ["on", { installed_version: "0.5.0", latest_version: "0.6.0" }],
  },
  hopperLow: { [s("hopper_level")]: "20" },
  hopperEmpty: { [b("hopper_empty")]: "on", [s("hopper_status")]: "Needs refill", [s("hopper_level")]: "0" },
  hopperGone: { [s("hopper_status")]: "Not connected", [s("hopper_level")]: "unknown" },
  bonnet: { [s("status")]: "Bonnet removed", [b("bonnet")]: "off", [s("fault")]: "Bonnet removed" },
  fault: { [s("status")]: "Fault detected", [s("fault")]: "Globe motor over-torque" },
  retrying: {
    [s("status")]: ["Fault detected", {}, 1], [s("fault")]: ["Globe motor over-torque", {}, 1], [s("cycle_phase")]: ["2", {}, 11], [s("cycle_sub_status")]: "11",
    [s("globe_position")]: "-5", [b("needs_cleaning")]: "on", [s("last_visit")]: { ago: 8 * 60 },
  },
  filter: { [s("status")]: "Filter replacement in progress", [s("cycle_phase")]: "15", [s("globe_position")]: "-180" },
  sleeping: { [s("status")]: "Sleeping", [b("sleeping")]: "on" },
  off: { [s("status")]: "Powered off", [`switch.${P}_power`]: "off" },
  offline: Object.fromEntries(Object.keys(BASE).map((id) => [id, "unavailable"])),
} satisfies Record<string, Readonly<Record<string, Entry>>>;
export type Scenario = keyof typeof SCENARIOS;

export interface Robot {
  states: Record<string, HassState>;
  entities: Record<string, { entity_id: string; device_id: string; platform: string }>;
}

export function pretend(scenario: Scenario, now = Date.now()): Robot {
  const robot: Robot = { states: {}, entities: {} };
  const own: Readonly<Record<string, Entry>> = SCENARIOS[scenario];
  for (const [id, base] of Object.entries(BASE)) {
    const entry = own[id] ?? base;
    const [state, attributes = {}, age = 3600] = typeof entry === "string" ? [entry] : "ago" in entry ? [new Date(now - entry.ago * 1000).toISOString()] : entry;
    const changed = new Date(now - age * 1000).toISOString();
    robot.states[id] = { entity_id: id, state, attributes: { ...(typeof base === "object" && !("ago" in base) ? base[1] : {}), ...attributes }, last_changed: changed, last_updated: changed };
    robot.entities[id] = { entity_id: id, device_id: DEVICE, platform: "esphome" };
  }
  // Another ESPHome device in the house that must never be picked up.
  robot.states["sensor.lamp_status"] = { entity_id: "sensor.lamp_status", state: "Ready", attributes: {}, last_changed: "" };
  robot.entities["sensor.lamp_status"] = { entity_id: "sensor.lamp_status", device_id: "lamp", platform: "esphome" };
  return robot;
}

export function pretendHass(scenario: Scenario, now = Date.now()): Hass {
  const { states, entities } = pretend(scenario, now);
  return { states, entities, devices: { [DEVICE]: { name: "Poobot" } }, config: { components: ["poobots"] }, callService: async () => undefined, callWS: async () => { throw new Error("no answer"); } };
}

export const CATS: CatConfig[] = [
  { name: "Luna", weight: "input_number.luna_weight" },
  { name: "Milo", weight: "input_number.milo_weight" },
];
export const CAT_STATES = {
  "input_number.luna_weight": ["7.9", { unit_of_measurement: "lb" }],
  "input_number.milo_weight": ["9.6", { unit_of_measurement: "lb" }],
} as const;

/** A week of visits as the recorder tells them: about five a day, the last one when the robot says so. */
export function pretendWeek(states: Record<string, HassState>, now = Date.now()): Record<string, Array<{ s: string; lu: number }>> {
  const history: Record<string, Array<{ s: string; lu: number }>> = Object.fromEntries(["last_visit", "last_visit_weight", "last_visit_duration", "last_cycle", "last_cycle_result"].map((name) => [s(name), []]));
  const tell = (name: string, value: string, at: number): void => void history[s(name)]!.push({ s: value, lu: at / 1000 });
  const last = Date.parse(states[s("last_visit")]!.state) || now - 4 * 3_600_000;
  const HOURS = [1.2, 3.1, 7.4, 8.1, 13.3, 17.9, 22.6];
  const visits: number[] = [];
  for (let day = 6; day >= 0; day--) for (const [i, hour] of HOURS.entries()) if ((day * 7 + i * 5) % 4) visits.push(now - day * 86_400_000 - (24 - hour) * 3_600_000 + ((day * 37 + i * 11) % 50) * 60_000);
  for (const [i, at] of [...visits.filter((visit) => visit < last - 1_500_000).sort((x, y) => x - y), last].entries()) {
    const heavy = i % 3 === 1;
    tell("last_visit_weight", i % 11 === 7 ? "unknown" : String((heavy ? 9.6 : 7.9) + ((i * 7) % 5) / 20 - 0.1), at + 30_000);
    tell("last_visit_duration", String(40 + ((i * 53) % 190)), at + 30_000);
    tell("last_visit", new Date(at).toISOString(), at + 30_000);
    const cleaned = at + 9 * 60_000;
    if (cleaned < now && states[b("needs_cleaning")]!.state === "off") {
      tell("last_cycle_result", "Completed", cleaned);
      tell("last_cycle", new Date(cleaned).toISOString(), cleaned);
    } else if (at !== last) {
      tell("last_cycle_result", "Completed", cleaned);
      tell("last_cycle", new Date(cleaned).toISOString(), cleaned);
    }
  }
  return history;
}

/** One clean cycle as recorded, second by second: what the mainboard says, and where the firmware says the globe is. */
export const RECORDED: ReadonlyArray<readonly [second: number, phase: number, sub: number, position: number]> = (() => {
  const steps = [[0, 2, 3, 0], [52.7, 2, 12, -186], [54.7, 3, 3, -186], [60.1, 4, 3, -167], [114.6, 4, 12, 26], [116.5, 5, 3, 26], [124.2, 5, 12, -1], [126.2, 1, 1, 0]] as const;
  const out: Array<readonly [number, number, number, number]> = [];
  for (const [i, [from, phase, sub, position]] of steps.entries()) {
    out.push([from, phase, sub, position]);
    const until = steps[i + 1]?.[0] ?? from;
    if (sub === 3) for (let t = from + 1; t < until; t++) out.push([t, phase, sub, Math.round(position + (phase === 2 || phase === 5 ? -1 : 1) * (t - from) * 3.54)]);
  }
  return out;
})();

const DAY_MS = 86_400_000;
export type Oddity = "none" | "more" | "less" | "absent" | "often" | "gone" | "unsure" | "new" | "unnamed";
export type Rough = "none" | "once" | "again" | "worse" | "pinch" | "new";

/** What the integration makes of Milo then. "often" and "gone" are what a phone is told. */
const HABITS = (odd: Oddity, now: number): Record<string, Habit> => {
  const habit = (low: number, high: number, verdict: Habit["verdict"] = "usual", alarm: Habit["alarm"] = null): Habit => ({ usual: [low, high], verdict, alarm });
  const nobodyKnows: Habit = { usual: null, verdict: null, alarm: null };
  if (odd === "new") return { luna: nobodyKnows, milo: nobodyKnows, "": nobodyKnows };
  if (odd === "unnamed") return { luna: nobodyKnows, milo: nobodyKnows, "": habit(6, 9, "more") };
  const milo = {
    more: habit(4, 5, "more"), less: habit(4, 5, "less"), absent: habit(4, 5, "absent"),
    often: habit(4, 5, "more", { reason: "often", since: now - 8_000_000, level: 2, visits: 11, hours: 3 }), gone: habit(4, 5, "absent", { reason: "absent", since: now - 26 * 3_600_000, level: 1, visits: 0, hours: 24 }),
  }[odd as string] ?? habit(4, 5);
  return { luna: habit(3, 4), milo, "": habit(6, 9, milo.verdict === "more" || milo.verdict === "less" ? milo.verdict : "usual") };
};

/** The cleans after these visits, as a real robot had them: smooth at first, then `rough` since yesterday. */
export function pretendCleans(visits: readonly Visit[], rough: Rough, now = Date.now()): Pick<Diary, "cleans" | "faults" | "trouble"> {
  const TORQUE = "Globe motor over-torque";
  const ends = [...new Set(visits.flatMap(({ cleaned }) => cleaned ?? []))].filter((end, i, all) => i === 0 || end - all[i - 1]! > 1_200_000);
  if (rough === "new") return { cleans: [], faults: [], trouble: null };
  const cleans: Clean[] = ends.map((at, i) => ({ at, seconds: 125 + (i % 3), result: i % 9 === 4 ? "Completed after pause" : "Completed", peak: 330 + ((i * 37) % 46), faults: [] }));
  const kind = rough === "pinch" ? "Pinch detected" : TORQUE;
  const hit = rough === "none" ? [] : rough === "once" ? cleans.slice(-3, -2) : cleans.filter(({ at }) => at > now - 40 * 3_600_000).filter((_, i) => i !== 1);
  for (const [i, clean] of hit.entries()) {
    const times = rough === "worse" && i % 4 === 3 ? 2 : 1;
    Object.assign(clean, { seconds: 126 + 12 * times, peak: 404 + ((i * 53) % 108), faults: Array.from({ length: times }, () => kind), ...(rough === "worse" && i === hit.length - 2 ? { result: "Stopped early" } : {}) });
  }
  const faults: Fault[] = [
    ...hit.flatMap(({ at, seconds, faults: those }) => those.map((_, i) => ({ at: at - seconds! * 1000 + 9_600 + i * 14_000, kind, seconds: 2 }))),
    ...(rough === "pinch" ? [{ at: now - 5 * 3_600_000, kind: "Undervoltage", seconds: 340 }] : []),
  ].sort((a, b) => a.at - b.at);
  const [first] = hit;
  const trouble: Trouble | null = rough === "none" || rough === "once" || !first ? null : {
    kind, since: first.at, cleans: hit.length, of: cleans.filter(({ at }) => at >= first.at).length, tries: rough === "worse" ? 2 : 1, stopped: rough === "worse" ? 1 : 0, spot: rough === "pinch" ? null : 10, level: rough === "worse" ? 2 : 1,
  };
  return { cleans, faults, trouble };
}

/** What the integration's diary says: five weeks of two cats with habits of their own, the last visit when the robot says so. `odd` changes Milo, or the last visit;
 *  "new" is a diary that began yesterday, and with "unnamed" the cats are told apart only since then. */
export function pretendDiary(states: Record<string, HassState>, odd: Oddity = "none", now = Date.now(), rough: Rough = "none"): Extract<DiaryMessage, { type: "all" }> {
  const midnight = new Date(now).setHours(0, 0, 0, 0);
  // Luna keeps to her hours, Milo comes when he likes.
  const HOURS = { luna: [0.4, 6.9, 13.2, 19.1], milo: [2.6, 8.8, 11.4, 16.3, 21.7] };
  const wobble = (seed: number): number => (Math.sin(seed * 12.9898) * 43758.5453) % 1;
  const last = Date.parse(states[s("last_visit")]!.state) || now - 4 * 3_600_000;
  const cleanedLast = states[b("needs_cleaning")]!.state === "off";
  const visits: Visit[] = [];
  const add = (at: number, cat: string, seed: number, extra: Partial<Visit> = {}): void => {
    const luna = cat === "luna";
    visits.push({
      id: Math.round(at / 1000).toString(36), at, seconds: Math.round((luna ? 82 : 105) + wobble(seed) * 60), weight: seed % 9 === 4 ? null : (luna ? 7.9 : 9.9 - (now - at) / DAY_MS / 60) + wobble(seed + 7) * 0.12,
      cat, by: seed % 13 === 5 ? "weight" : "camera", cleaned: at + 9 * 60_000, picture: now - at < 14 * DAY_MS && seed % 13 !== 5, video: now - at < 14 * DAY_MS && seed % 5 !== 0, ...extra,
    });
  };
  for (let day = odd === "new" ? 1 : 34; day >= 0; day--) {
    for (const [cat, hours] of Object.entries(HOURS)) {
      for (const [i, hour] of hours.entries()) {
        const seed = day * 17 + i * 5 + (cat === "luna" ? 0 : 3);
        if (seed % 7 === 2 || (cat === "milo" && odd === "less" && day <= 1 && i !== 1)) continue;
        const at = midnight - day * DAY_MS + (hour + wobble(seed + 3) * (cat === "luna" ? 0.7 : 1.6)) * 3_600_000;
        if (at < last - 1_800_000) add(at, cat, seed);
      }
    }
  }
  if (odd === "unnamed") for (const visit of visits) if (visit.at < midnight - DAY_MS) Object.assign(visit, { cat: null, by: null, picture: false, video: false });
  if (odd === "more" || odd === "unnamed") for (let i = 1; i <= 6; i++) add(last - i * 2_400_000, "milo", i * 3, { seconds: 24 });
  if (odd === "often") for (let i = 1; i <= 11; i++) add(last - i * 930_000, "milo", i * 3, { seconds: 17 + ((i * 31) % 70) });
  const away = { absent: 14, gone: 26 }[odd as string];
  if (away) visits.splice(0, visits.length, ...visits.filter((visit) => visit.cat !== "milo" || visit.at < now - away * 3_600_000));
  visits.sort((x, y) => x.at - y.at);
  add(last, "luna", 1, { cleaned: cleanedLast ? Math.min(now, last + 9 * 60_000) : null, picture: true, video: true, ...(odd === "unsure" ? { cat: null, by: null, weight: 8.7 } : {}) });
  const weights: Record<string, Array<[number, number]>> = { luna: [], milo: [] };
  for (const { at, cat, weight } of visits) {
    const day = new Date(at).setHours(0, 0, 0, 0);
    if (cat && weight !== null && weights[cat]!.at(-1)?.[0] !== day) weights[cat]!.push([day, weight]);
  }
  return {
    ...pretendCleans(visits, rough, now), habits: HABITS(odd, now),
    type: "all", box: "box", since: visits[0]!.at - DAY_MS, visits, weights, inside: states[b("weight_detected")]!.state === "on" ? { since: now - 40_000, cat: odd === "unsure" ? null : "milo" } : null,
    camera: { entity_id: "camera.room", area: { left: 26.4, top: 44.7, width: 26, height: 53.9 } },
    cats: [
      { id: "luna", name: "Luna", color: null, picture: "image.luna", weight: 7.9, looks: "grey tabby with stripes" },
      { id: "milo", name: "Milo", color: null, picture: "image.milo", weight: 9.6, looks: "black, short hair" },
    ],
  };
}
