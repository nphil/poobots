/** Everything the card knows about the robot, worked out from entity states. Pure, so it can be tested. */
import { CYCLE_SECONDS, PHASE_FILTER_PARKED, SPEED, angleByTime, direction, phaseByTime, secondsLeft } from "./globe.ts";
import { LB_PER_KG, isKnown, toNumber, toTime } from "./hass.ts";
import type { States } from "./hass.ts";
import type { Found, Preset, Role } from "./roles.ts";

export type Status =
  | "ready" | "cat_detected" | "entrance" | "loaded" | "waiting" | "cleaning" | "emptying" | "paused" | "drawer_full" | "bonnet_removed" | "fault"
  | "battery" | "sleep" | "starting" | "filter" | "calibrating" | "off" | "offline" | "other";

const STATUS: Readonly<Record<string, Status>> = {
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

/** The globe is home, nothing moves and no cat is around. */
const RESTING: Partial<Record<Status, true>> = { ready: true, sleep: true, drawer_full: true };
/** States that end with a press on Reset. */
const STOPPED: Partial<Record<Status, true>> = { fault: true, paused: true, bonnet_removed: true, filter: true };
/** The robot refuses to clean until the drawer is emptied and Reset is pressed. */
const LOCKED: Record<string, true | undefined> = { drawer_full_lockout: true, dfs: true, sdf: true };
/** Levelling helps when the highest pile is so much above the average. */
const UNEVEN = 10;
/** The globe goes on within two seconds after over-torque, or not at all. */
const RETRY_SECONDS = 30;
/** The cycle that finds the drawer full and two more; then the robot ignores cats until Reset. */
const LOCKOUT_CYCLES = 3;
const SMALLEST_CAT_LB = 1.5;
/** A cat breaks the entrance beam from 3 seconds before until 15 seconds after the scale feels it. Weight without that is the drawer going back in or new litter. */
const BEAM_SECONDS = 20;

export type Tone = "ok" | "warn" | "bad";

export interface Hopper {
  /** Whether there is litter in it, never how much: the robot only feels how hard the feeder works. Null while it has not fed any since it was refilled. */
  fill: "some" | "low" | "empty" | null;
  stuck: boolean;
  running: boolean;
}

/** The firmware's hopper level, in percent, says how hard the feeder works. From here on it is sure of litter; lower comes with the last top-ups before the end. */
const FEEDS_WELL = 40;

export interface Robot {
  /** False when the card's settings point at no robot. */
  found: boolean;
  preset: Preset;
  status: Status;
  /** The robot's own words for a state the card does not know. */
  words: string;
  /** The Wi-Fi module works but the robot's mainboard does not answer it. */
  silent: boolean;
  /** What is wrong, in the robot's words. */
  fault: string;
  catInside: boolean;
  /** What is on the scale right now, in the owner's unit. */
  onScale: { value: number; unit: string } | null;
  /** Every sensor says that nobody is there. Unknown is not clear. */
  clear: boolean;
  /** Nothing moves and nobody is near: the moment for anything that turns the globe or adds litter. */
  resting: boolean;
  canClean: boolean;
  canResume: boolean;
  canReset: boolean;
  /** Something lies on the scale that did not come in through the entrance. A beam that was missed looks the same, so only a person may say that nobody is inside. */
  canZero: boolean;
  canTurnOn: boolean;
  canDispense: boolean;
  /** Somebody used the box since the globe last emptied. Null when nobody knows. */
  used: boolean | null;
  /** It was used and not cleaned in time, or the robot is stuck. */
  overdue: boolean;
  automatic: boolean;
  /** When the sleeping robot wakes up, "07:00". */
  wakesAt: string;
  waitMinutes: number | null;
  /** Until the automatic cycle starts, or until the running one is over. */
  secondsLeft: number | null;
  /** 0 to 1 of a running cycle. */
  progress: number | null;
  globe: { phase: number | null; angle: number; velocity: number; moving: boolean };
  /** The globe was too hard to turn. It backs up and tries again. */
  retrying: boolean;
  /** The globe stands still so the filter can be reached. */
  parked: boolean;
  drawer: {
    percent: number | null;
    /** The highest pile. It decides when the robot calls the drawer full. */
    top: number;
    /** How high the waste lies at the left, in the middle and at the right, seen from the front. */
    heights: readonly [left: number, middle: number, right: number];
    /** The robot measured these heights. Otherwise they are only drawn to fit the level. */
    measured: boolean;
    full: boolean;
    /** Right now the highest pile is above the line, so every clean brings the stop nearer. Below it the robot stays "full" but goes on. */
    over: boolean;
    /** About how many more cleans fit once the pile was levelled, when that is worth it. */
    levelled: number | null;
    tone: Tone;
    /** It has stopped cleaning because of the drawer. */
    stopped: boolean;
    /** Clean cycles until it stops. */
    beforeStop: number | null;
    cyclesLeft: number | null;
    daysLeft: number | null;
    cycles: number | null;
  };
  litter: { percent: number | null; low: boolean };
  hopper: Hopper | null;
  /** A hopper that is wanted but not there. */
  hopperMissing: boolean;
  visit: { at: number | null; weight: number | null; unit: string; seconds: number | null };
  cleanedAt: number | null;
  dirtyLasers: boolean;
  usbOverloaded: boolean;
  locked: boolean;
}

const clamp = (value: number, low: number, high: number): number => Math.max(low, Math.min(high, value));

export function readRobot(states: States, { preset, map }: Found, now: number): Robot {
  const entity = (role: Role) => (map[role] ? states[map[role]] : undefined);
  const get = (role: Role): string | undefined => entity(role)?.state;
  const num = (role: Role): number | null => toNumber(get(role));
  const on = (role: Role): boolean => get(role) === "on";
  const since = (role: Role): number => Math.max(0, (now - (toTime(entity(role)?.last_changed) ?? now)) / 1000);
  const unit = (role: Role): string => String(entity(role)?.attributes["unit_of_measurement"] ?? "lb");

  const raw = get("status");
  const code = String(raw ?? "").trim().toLowerCase();
  const faultText = isKnown(get("fault")) ? get("fault")! : "";
  const hasFault = faultText !== "" && !["off", "none", "ok", "0", "false"].includes(faultText.toLowerCase());
  const drawerFull = on("drawerFull");
  const cat = on("catDetected");

  // Only what the sensors report as clear is clear. "Unknown" is not, and neither is a sensor that Home Assistant has not restored yet.
  const presence = (["catDetected", "curtainDetected"] as const).filter((role) => map[role]).map(get);
  const live = num("liveWeight");
  const liveUnit = unit("liveWeight");
  const loaded = live !== null && live * (liveUnit === "kg" ? LB_PER_KG : 1) >= SMALLEST_CAT_LB;
  const clear = presence.every((state) => state === "off") && !loaded;

  // Sub-status 3: the motor runs. 4: a cat came in. 100 and up: other interruptions.
  const sub = num("cycleSubStatus");
  const paused = sub === 4 || (sub !== null && sub >= 100 && sub <= 255);
  const phase = num("cyclePhase");
  const moving = sub === 3 || (num("globeCurrent") ?? 0) > 15;
  const silent = get("mainboardLink") === "off";
  // Over-torque stops the globe for two seconds, then it goes on, up to three times. Only one that lasts needs a person.
  const turnsNow = (phase !== null && phase >= 2 && phase <= 5) || moving;
  const retrying = /torque/i.test(faultText) && phase !== null && phase >= 2 && phase <= 5 && since("fault") < RETRY_SECONDS;
  const lies = since(cat ? "catDetected" : "liveWeight");
  const dropped = (cat || loaded) && !turnsNow && !paused && get("curtainDetected") === "off" && lies > BEAM_SECONDS && since("curtainDetected") - lies > BEAM_SECONDS;

  let status: Status = "offline";
  if (isKnown(raw) && !silent) {
    status = STATUS[code] ?? "other";
    if (retrying && status === "fault") status = "cleaning";
    if (status !== "off" && status !== "offline") {
      if (on("bonnetRemoved") || get("bonnetSeated") === "off") status = "bonnet_removed";
      else if (hasFault && !retrying) status = "fault";
      else if (RESTING[status]) {
        // The globe itself knows best: a message about the start of a cycle can get lost.
        if (paused) status = "paused";
        else if (turnsNow) status = "cleaning";
        else if (cat) status = dropped ? "loaded" : "cat_detected";
        else if (on("curtainDetected")) status = "entrance";
        else if (loaded) status = "loaded";
        else if (drawerFull) status = "drawer_full";
        else if (on("sleeping")) status = "sleep";
      } else if (status === "cat_detected" && dropped) status = "loaded";
      else if (status === "waiting" && cat) status = "cat_detected";
      // The robot keeps saying "cleaning" while the globe stands still for a cat.
      else if (status === "cleaning" && paused) status = "paused";
    }
  }

  const sinceFull = num("cyclesSinceFull");
  const stopped = LOCKED[code] === true || (drawerFull && sinceFull !== null && sinceFull >= LOCKOUT_CYCLES);
  const resting = RESTING[status] === true && clear;
  // Without phase data nobody knows where the globe is, but the owner still needs Reset to finish.
  const parked = phase === null ? !moving : phase === PHASE_FILTER_PARKED;

  // Where the globe is: the robot says so, or its timetable does.
  const turns = status === "cleaning" || status === "emptying" || status === "paused" || status === "filter";
  const [step, stepSeconds] = phase !== null ? [phase, since("cyclePhase")] : status === "cleaning" ? phaseByTime(since("status")) : status === "emptying" ? [6, since("status")] : [null, 0];
  const turning = turns && status !== "paused" && (sub === null ? status !== "filter" : sub === 3);
  const told = num("globePosition");
  const byTime = turns ? angleByTime(step, stepSeconds) : 0;
  const angle = told ?? byTime;
  const atEnd = told === null && turning && byTime === angleByTime(step, stepSeconds + 0.2);

  const wait = num("waitTime");
  let left: number | null = null;
  let progress: number | null = null;
  if (status === "waiting" && get("autoCycle") !== "off" && wait !== null) {
    const rest = wait * 60 - since("status");
    if (rest > 0) left = rest;
  } else if (status === "cleaning" && step !== null) {
    left = secondsLeft(step, angle);
    if (left !== null) progress = clamp(1 - left / CYCLE_SECONDS, 0.02, 1);
  }

  const drawer = num("wasteDrawer");
  const percent = drawer === null ? null : clamp(drawer, 0, 100);
  // The level is the average of three piles, but the drawer counts as full as soon as the highest one is. Reset empties the level at once, the piles only with the next clean.
  const highest = num("highestPile");
  const top = percent === 0 ? 0 : Math.max(percent ?? 0, Math.min(100, highest ?? 0));
  const piles = [num("wasteLeft"), num("wasteMiddle"), num("wasteRight")];
  const measured = percent !== null && piles.every((pile) => pile !== null) && Math.abs(piles.reduce<number>((sum, pile) => sum + pile!, 0) / 3 - percent) <= 3;
  const sides = Math.max(0, (3 * (percent ?? 0) - top) / 2);
  const over = drawerFull && (highest === null || highest > 100 || (percent ?? 0) >= 100);
  // Levelled, the highest pile is as high as the average and grows on at the pace it had.
  const drawerCycles = num("drawerCycles");
  const room = percent && drawerCycles ? Math.floor(((100 - percent) * drawerCycles) / top) : 0;
  const litter = num("litterLevel");

  const hopperState = get("hopperEnabled");
  const hopperText = isKnown(get("hopperStatus")) ? get("hopperStatus")!.toLowerCase().replace(/_/g, " ") : "";
  // The stock integration hides its "connected" sensor by default, but its status says enough.
  const hopperHere = (isKnown(hopperState) ? hopperState !== "off" : hopperText !== "") && !["not connected", "disabled", "motor disconnected"].includes(hopperText);
  const hopperEmpty = on("hopperEmpty") || ["needs refill", "empty"].includes(hopperText);
  const feeds = preset === "esphome" && map.hopperLevel ? num("hopperLevel") : 100;
  const hopperFill = hopperEmpty ? "empty" : feeds === null ? null : feeds < FEEDS_WELL || ["low", "litter low"].includes(hopperText) ? "low" : "some";
  const hopperRuns = hopperText === "running" || hopperText.includes("dispens") || (num("hopperCurrent") ?? 0) > 20;

  const lastVisit = toTime(get("lastVisit"));
  const result = get("lastCycleResult");
  const cleanedAt = isKnown(result) && result !== "Stopped early" ? toTime(get("lastCycle")) : null;
  const weight = num("catWeight");
  const used = isKnown(get("needsCleaning")) ? on("needsCleaning") : lastVisit !== null && cleanedAt !== null ? lastVisit > cleanedAt : null;

  return {
    found: Boolean(map.status),
    preset,
    status,
    words: status === "other" ? String(raw).replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()) : "",
    silent,
    fault: hasFault && faultText !== "on" ? faultText : "",
    catInside: status === "cat_detected" || (status === "paused" && cat),
    onScale: live !== null && live > 1 && (cat || loaded) ? { value: live, unit: liveUnit } : null,
    clear,
    resting,
    canClean: resting && !stopped && Boolean(map.cleanCycle),
    canResume: status === "paused" && clear && presence.length > 0 && Boolean(map.cleanCycle),
    canReset: (RESTING[status] || STOPPED[status]) === true && clear && !(status === "paused" && !presence.length) && !(status === "filter" && !parked) && Boolean(map.reset),
    canZero: status === "loaded" && dropped && preset === "esphome" && Boolean(map.reset),
    canTurnOn: status === "off" && clear && Boolean(map.power), // it starts with a cycle
    canDispense: resting && hopperHere && !hopperRuns,
    used,
    overdue: on("cleaningOverdue"),
    automatic: get("autoCycle") !== "off",
    wakesAt: status === "sleep" && isKnown(get("sleepEnd")) && get("sleepStart") !== get("sleepEnd") ? get("sleepEnd")!.slice(0, 5) : "",
    waitMinutes: wait,
    secondsLeft: left,
    progress,
    retrying,
    globe: { phase: step, angle, velocity: turning && !atEnd ? direction(step) * SPEED : 0, moving: turning && !atEnd },
    parked: status === "filter" && parked,
    drawer: {
      percent,
      top,
      heights: measured ? (piles as [number, number, number]) : [sides, top, sides],
      measured,
      full: drawerFull,
      over,
      levelled: !stopped && top >= 85 && top - (percent ?? 0) >= UNEVEN && room >= 3 ? room : null,
      tone: over || stopped || (percent ?? 0) >= 85 ? "bad" : drawerFull || (percent ?? 0) >= 65 ? "warn" : "ok",
      stopped,
      beforeStop: drawerFull && sinceFull !== null ? Math.max(0, LOCKOUT_CYCLES - sinceFull) : null,
      cyclesLeft: num("cyclesUntilFull"),
      daysLeft: num("daysUntilFull"),
      cycles: drawerCycles,
    },
    litter: { percent: litter === null ? null : clamp(litter, 0, 100), low: litter !== null && litter <= 25 },
    hopper: hopperHere ? { fill: hopperFill, stuck: /jam|fault|ot amps/.test(hopperText), running: hopperRuns } : null,
    hopperMissing: !hopperHere && ["not connected", "motor disconnected"].includes(hopperText) && hopperState !== "off",
    visit: { at: lastVisit, weight: weight !== null && weight > 1 ? weight : null, unit: unit("catWeight"), seconds: num("visitDuration") },
    cleanedAt,
    dirtyLasers: on("laserDirty"),
    usbOverloaded: on("usbFault"),
    locked: on("buttonLock"),
  };
}
