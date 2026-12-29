/** What the card says. Every state gets one headline and one short line, and at most one button that makes sense now. */
import { isKnown, toNumber, toTime } from "./hass.ts";
import type { Habit } from "./habits.ts";
import type { Hass, States } from "./hass.ts";
import type { Robot, Status, Tone } from "./robot.ts";
import type { Found, Role } from "./roles.ts";

export type Locale = Pick<Hass, "locale" | "language">;

export function clock(time: number | Date, { locale, language }: Locale): string {
  const format = locale?.time_format;
  const hour12 = format === "12" ? true : format === "24" ? false : undefined;
  return new Intl.DateTimeFormat(format === "system" ? undefined : (locale?.language ?? language), { hour: "numeric", minute: "2-digit", ...(hour12 === undefined ? {} : { hour12 }) }).format(time);
}

/** "07:00" the way this person reads times. */
function clockOf(hhmm: string, locale: Locale): string {
  const [hours = 0, minutes = 0] = hhmm.split(":").map(Number);
  return clock(new Date(2000, 0, 1, hours, minutes), locale);
}

export function countdown(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  // A number never parts from its unit.
  const of = (value: number, unit: string): string => `${value}\u00a0${unit}`;
  if (s < 60) return of(s, "s");
  const m = Math.floor(s / 60);
  if (m < 60) return s % 60 && m < 5 ? `${of(m, "min")} ${of(s % 60, "s")}` : of(m, "min");
  const h = Math.floor(m / 60);
  if (h < 48) return m % 60 && h < 10 ? `${of(h, "h")} ${of(m % 60, "min")}` : of(h, "h");
  return of(Math.floor(h / 24), "days");
}

export function ago(time: number, now: number): string {
  const minutes = Math.floor((now - time) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return hours < 48 ? "yesterday" : `${Math.floor(hours / 24)} days ago`;
}

/** A number that never parts from its unit. */
export function weighs(value: number, unit: string): string {
  return `${value.toFixed(1)}\u00a0${unit}`;
}

export function plural(count: number, word: string): string {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

export interface Said {
  headline: string;
  /** One line below it, or nothing. */
  detail: string;
}

const usually = ({ usual }: Habit): string => (usual ? `, usually ${usual.low === usual.high ? usual.low : `${usual.low} to ${usual.high}`}` : "");

const missed = ({ last }: Habit, now: number): string => duration((now - last!.at) / 1000);

/** What is unusual about somebody, in a few words, or nothing. */
export function unusual(habit: Habit | undefined, now: number): string {
  if (!habit?.verdict || habit.verdict === "usual") return "";
  return habit.verdict === "absent" ? `Not for ${missed(habit, now)}` : `${plural(habit.count, "visit")}${usually(habit)}`;
}

/** One plain sentence that compares each cat with itself. Where the cats are not told apart well enough for that, it compares everybody together (`all`; null when only one cat is asked about). */
export function compare(cats: ReadonlyArray<{ name: string; habit: Habit }>, all: Habit | null, now: number): Said & { odd: boolean } {
  const counted = (habit: Habit): string => `${plural(habit.count, "visit")} in 24 hours${usually(habit)}`;
  const one = cats.length === 1;
  const odd = cats.find(({ habit }) => unusual(habit, now));
  if (odd) {
    const { name, habit } = odd;
    return { odd: true, headline: habit.verdict === "absent" ? `${name} has not been for ${missed(habit, now)}` : `${name} goes ${habit.verdict} often than usual`, detail: `${one ? "" : `${name}: `}${counted(habit)}` };
  }
  if (cats.length && cats.every(({ habit }) => habit.verdict)) {
    return { odd: false, headline: `${one ? `${cats[0]!.name} goes` : cats.length === 2 ? "Both go" : "All cats go"} as usual`, detail: one ? counted(cats[0]!.habit) : `${cats.map(({ name, habit }) => `${name} ${habit.count}`).join(", ")} in 24 hours` };
  }
  if (!all?.verdict) return { odd: false, headline: `${plural((all ?? cats[0]!.habit).count, "visit")} in 24 hours`, detail: "" };
  if (all.verdict === "absent") return { odd: true, headline: `Nobody has been there for ${missed(all, now)}`, detail: counted(all) };
  return { odd: all.verdict !== "usual", headline: { usual: "As many visits as usual", more: "More visits than usual", less: "Fewer visits than usual" }[all.verdict], detail: counted(all) };
}

/** What the globe is doing in a clean cycle, by the mainboard's phase. */
const STEP_WORDS: Readonly<Record<number, string>> = {
  2: "Sifting the litter",
  3: "Dropping the waste",
  4: "Turning back",
  5: "Levelling the litter",
};

/** `who`: whose visit the last one was, and `guest`: who is in there now, when that is clear. */
export function say(r: Robot, now: number, locale: Locale, who = "", guest = ""): Said {
  const visit = r.visit.at === null ? (r.visit.weight === null ? "" : `Last visitor ${weighs(r.visit.weight, r.visit.unit)}`) : `Last visit ${ago(r.visit.at, now)}${who ? `, ${who}` : r.visit.weight === null ? "" : `, ${weighs(r.visit.weight, r.visit.unit)}`}`;
  const scale = r.onScale ? weighs(r.onScale.value, r.onScale.unit) : "";
  if (!r.found) return { headline: "No robot found", detail: "Check which robot this card is set to" };
  if (r.silent) return { headline: "Not responding", detail: "The robot does not answer its Wi-Fi module. Switch it off and on again" };
  // A cat that never leaves is not a cat.
  if (r.overdue && ["cat_detected", "entrance", "waiting", "paused"].includes(r.status)) {
    return { headline: "Waiting for too long", detail: "Check that nothing blocks the entrance" };
  }
  switch (r.status) {
    case "ready":
      if (r.overdue) return { headline: "A visit was not cleaned", detail: "Look inside, then clean now" };
      if (r.used) return { headline: "Used, not cleaned yet", detail: r.automatic ? "Cleans by itself in a few minutes" : "Automatic cleaning is off" };
      return { headline: r.used === false ? "Clean and ready" : "Ready", detail: visit };
    case "sleep":
      if (r.overdue) return { headline: "A visit was not cleaned", detail: "Look inside, then clean now" };
      return { headline: r.wakesAt ? `Sleeping until ${clockOf(r.wakesAt, locale)}` : "Sleeping", detail: r.used ? "Cleans up when it wakes" : visit };
    case "drawer_full":
      if (r.drawer.stopped) return { headline: "Stopped, the drawer is full", detail: "Empty it, then it goes on by itself" };
      if (!r.drawer.over) return { headline: "The drawer is nearly full", detail: r.drawer.levelled ? `Level the pile for about ${r.drawer.levelled} more cleans` : "Empty it soon" };
      return { headline: "The drawer is full", detail: r.drawer.beforeStop ? `Cleans ${r.drawer.beforeStop === 1 ? "once" : `${r.drawer.beforeStop} times`} more, then it stops` : "Empty it soon" };
    case "cat_detected":
      return { headline: guest ? `${guest} is inside` : scale ? `Cat inside, ${scale}` : "Cat inside", detail: r.automatic && r.waitMinutes ? `Cleans ${r.waitMinutes} min after the visit` : "" };
    case "entrance":
      return { headline: "Something at the entrance", detail: "The robot waits until it is gone" };
    case "loaded":
      return { headline: "Something on the scale", detail: scale };
    case "waiting":
      return { headline: r.secondsLeft === null ? "Waiting to clean" : `Cleaning in ${countdown(r.secondsLeft)}`, detail: "Gives the litter time to clump" };
    case "cleaning":
      return { headline: r.secondsLeft === null ? "Cleaning" : `Cleaning, ${countdown(r.secondsLeft)} left`, detail: r.retrying ? "Hard to turn, trying again" : r.hopper?.running ? "Adding litter" : (STEP_WORDS[r.globe.phase ?? 0] ?? "") };
    case "paused":
      if (r.catInside) return { headline: guest ? `Paused, ${guest} is inside` : scale ? `Paused, cat inside, ${scale}` : "Paused, cat inside", detail: "Goes on when the cat has left" };
      return r.canResume ? { headline: "Paused", detail: "Goes on by itself in a moment" } : { headline: "Paused", detail: "Something is in the way" };
    case "emptying":
      return { headline: "Emptying the globe", detail: "All litter goes into the drawer" };
    case "filter":
      return r.parked ? { headline: "Ready for a new filter", detail: "Swap it, then press Done" } : { headline: "Turning the globe", detail: "So you can reach the filter" };
    case "fault":
      return { headline: r.fault || "Needs attention", detail: "Check the robot, then press Reset" };
    case "bonnet_removed":
      return { headline: "The bonnet is off", detail: "Put it back until it clicks, then press Reset" };
    case "battery":
      return { headline: "Running on battery", detail: "Check the power cable" };
    case "off":
      return { headline: "Switched off", detail: "Nothing is cleaned until you turn it on" };
    case "starting":
      return { headline: "Starting up", detail: "" };
    case "calibrating":
      return { headline: "Calibrating", detail: "" };
    case "offline":
      return { headline: "Offline", detail: "Check its power and the Wi-Fi" };
    case "other":
      return { headline: r.words, detail: "" };
  }
}

export type Press = "clean" | "reset" | "power" | "drawer";
export interface Act {
  press: Press;
  label: string;
  icon: string;
  enabled: boolean;
  /** This is the thing to do now. */
  bright: boolean;
  /** Only a long press does it. */
  hold?: boolean;
}

/** The buttons under the headline: the one that makes sense now, and sometimes a second. While something runs there is nothing to press. */
export function acts(r: Robot): Act[] {
  // Bright only when nobody else is going to do it.
  const clean: Act = { press: "clean", label: "Clean now", icon: "mdi:rotate-left", enabled: r.canClean, bright: r.canClean && (r.overdue || (r.used === true && !r.automatic)) };
  const reset: Act = { press: "reset", label: "Reset", icon: "mdi:restart", enabled: r.canReset, bright: true };
  switch (r.status) {
    case "off":
      return [{ press: "power", label: "Turn on", icon: "mdi:power", enabled: r.canTurnOn, bright: true }];
    case "fault":
    case "bonnet_removed":
      return [reset];
    case "filter":
      return r.parked ? [{ ...reset, label: "Done", icon: "mdi:check" }] : [];
    case "paused":
      return [{ ...clean, label: "Carry on", icon: "mdi:play", enabled: r.canResume, bright: r.canResume }, { ...reset, bright: false }];
    case "drawer_full": {
      const drawer: Act = { press: "drawer", label: "Empty the drawer", icon: "mdi:delete-empty-outline", enabled: true, bright: true };
      return r.drawer.stopped ? [drawer] : [drawer, { ...clean, bright: false }];
    }
    case "loaded":
      return r.canZero ? [{ ...reset, label: "Hold if nobody is inside", icon: "mdi:scale-balance", enabled: true, hold: true }] : [clean];
    case "waiting":
    case "cleaning":
    case "emptying":
      return [];
    default:
      return [clean];
  }
}

export type Page = "drawer" | "litter" | "visits" | "cleaning" | "night" | "care" | "robot";
export interface Notice {
  icon: string;
  text: string;
  tone: "warn" | "bad" | "quiet";
  /** Where to do something about it. */
  page: Page;
}

/** Things to do or know that are not already in the headline or next to a level. */
export function notices(r: Robot, update: "none" | "ready" | "running"): Notice[] {
  const list: Notice[] = [];
  const add = (text: string, tone: Notice["tone"], page: Page, icon: string): void => void list.push({ text, tone, page, icon });
  if (r.dirtyLasers) add("Wipe the lasers at the entrance", "warn", "robot", "mdi:creation-outline");
  if (r.usbOverloaded) add("USB port overloaded", "warn", "robot", "mdi:usb-port");
  if (!r.automatic) add("Automatic cleaning is off", "warn", "cleaning", "mdi:timer-off-outline");
  if (update === "running") add("Updating the firmware", "quiet", "robot", "mdi:download-outline");
  else if (update === "ready") add("Firmware update ready", "quiet", "robot", "mdi:download-outline");
  if (r.locked) add("Buttons on the robot are locked", "quiet", "cleaning", "mdi:lock-outline");
  return list;
}

/** The hopper in words: its state, and a `note` for the card's face only when something goes on or needs you. */
export function hopperWords({ hopper, hopperMissing }: Robot): { state: string; note: string; tone: Tone } {
  if (!hopper) return { state: "Not connected", note: hopperMissing ? "hopper not connected" : "", tone: hopperMissing ? "warn" : "ok" };
  if (hopper.stuck) return { state: "Jammed", note: "hopper jammed", tone: "bad" };
  if (hopper.running) return { state: "Adding litter", note: "adding litter", tone: "ok" };
  switch (hopper.fill) {
    case "empty":
      return { state: "Empty", note: "hopper empty", tone: "warn" };
    case "low":
      return { state: "Running low", note: "hopper low", tone: "warn" };
    case "some":
      return { state: "Has litter", note: "", tone: "ok" };
    case null:
      return { state: "Not known until it next adds litter", note: "", tone: "ok" };
  }
}

export interface Level {
  page: "drawer" | "litter";
  label: string;
  percent: number | null;
  note: string;
  /** The note needs you. */
  loud: boolean;
  tone: Tone;
}

export function levels(r: Robot): Level[] {
  const { drawer, litter } = r;
  const hopper = hopperWords(r);
  const forecast =
    drawer.over || drawer.stopped ? "full"
    : drawer.full ? "nearly full"
    : drawer.cyclesLeft !== null && drawer.cyclesLeft <= 2 ? "nearly full"
    : drawer.daysLeft !== null && drawer.daysLeft > 0 ? (drawer.daysLeft < 1.5 ? "about a day left" : `about ${Math.round(drawer.daysLeft)} days left`)
    : drawer.cyclesLeft !== null && drawer.cyclesLeft > 0 ? `about ${plural(drawer.cyclesLeft, "cycle")} left`
    : "";
  return [
    { page: "drawer", label: "Drawer", percent: drawer.percent, note: forecast, loud: drawer.tone !== "ok", tone: drawer.tone },
    { page: "litter", label: "Litter", percent: litter.percent, note: [litter.low ? "low" : "", hopper.note].filter(Boolean).join(", "), loud: litter.low || hopper.tone !== "ok", tone: litter.low ? "warn" : "ok" },
  ];
}

export type Light = { color: "blue" | "red" | "green" | "yellow" | "purple" | "off"; blink: boolean };

/** The light bar, as on the real robot. */
const LIGHTS: Readonly<Record<Status, Light>> = {
  ready: { color: "blue", blink: false },
  drawer_full: { color: "blue", blink: true },
  cat_detected: { color: "red", blink: false },
  entrance: { color: "red", blink: false },
  loaded: { color: "red", blink: false },
  waiting: { color: "red", blink: false },
  cleaning: { color: "green", blink: false },
  calibrating: { color: "green", blink: false },
  emptying: { color: "yellow", blink: false },
  filter: { color: "yellow", blink: false },
  paused: { color: "yellow", blink: false },
  fault: { color: "red", blink: true },
  bonnet_removed: { color: "red", blink: true },
  sleep: { color: "purple", blink: false },
  starting: { color: "blue", blink: false },
  battery: { color: "blue", blink: true },
  other: { color: "blue", blink: false },
  off: { color: "off", blink: false },
  offline: { color: "off", blink: false },
};
/** After the first clean that found the drawer full it does not blink yet. */
export const lightOf = (r: Robot): Light => (r.silent ? LIGHTS.offline : r.status === "drawer_full" && r.drawer.beforeStop === 2 ? LIGHTS.ready : LIGHTS[r.status]);

export interface Fact {
  role: Role;
  label: string;
  value: string;
  /** Out of the ordinary. */
  warn: boolean;
}

/** A normal cycle peaks at 300 to 360 mA. */
const MOTOR_EFFORT_HIGH_MA = 600;

/** How the robot itself is doing, for the settings. */
export function health(states: States, { map }: Found, r: Robot, now: number): Fact[] {
  const get = (role: Role): string | undefined => (map[role] ? states[map[role]]?.state : undefined);
  const facts: Fact[] = [];
  const add = (role: Role, label: string, value: string, warn = false): void => void facts.push({ role, label, value, warn });

  if (["fault", "bonnet_removed", "battery", "offline"].includes(r.status)) add("status", "Robot", say(r, now, {}).headline, true);
  const result = get("lastCycleResult");
  if (isKnown(result)) {
    const seconds = toNumber(get("lastCycleDuration"));
    const at = toTime(get("lastCycle"));
    const broke = result === "Stopped early";
    add("lastCycleResult", "Last clean cycle", `${result}${seconds !== null && !broke ? ` in ${duration(seconds)}` : ""}${at === null ? "" : `, ${ago(at, now)}`}`, broke);
  }
  const peak = toNumber(get("lastCyclePeak"));
  if (peak !== null && peak > 0) add("lastCyclePeak", "Globe motor", `${peak > MOTOR_EFFORT_HIGH_MA ? "Works harder than usual" : "Turns easily"}, ${Math.round(peak)} mA`, peak > MOTOR_EFFORT_HIGH_MA);
  const volts = toNumber(get("supplyVoltage"));
  if (volts !== null) {
    const off = volts < 13.5 || volts > 16.5;
    add("supplyVoltage", "Power supply", `${off ? "Out of range" : "Normal"}, ${volts.toFixed(1)} V`, off);
  }
  if (isKnown(get("scaleReady"))) add("scaleReady", "Scale", get("scaleReady") === "on" ? "Ready" : "Settling");
  if (isKnown(get("laserDirty"))) add("laserDirty", "Entrance lasers", r.dirtyLasers ? "Need wiping" : "Clean", r.dirtyLasers);
  if (r.usbOverloaded) add("usbFault", "USB port", "Overloaded", true);
  const signal = toNumber(get("wifiSignal"));
  if (signal !== null) add("wifiSignal", "Wi-Fi", `${signal >= -60 ? "Strong" : signal >= -72 ? "Good" : "Weak"}, ${Math.round(signal)} dBm`, signal < -80);
  const restart = toTime(get("lastRestart"));
  if (restart !== null) add("lastRestart", "Wi-Fi module running for", duration((now - restart) / 1000));
  const cycles = toNumber(get("totalCycles"));
  if (cycles !== null) add("totalCycles", "Clean cycles so far", Math.round(cycles).toLocaleString());
  if (isKnown(get("mainboard"))) add("mainboard", "Mainboard version", get("mainboard")!.replace(/^.*fw=/, ""));
  return facts;
}
