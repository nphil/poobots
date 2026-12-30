/** What the card says. Every state gets one headline and one short line, and at most one button that makes sense now. */
import { hardToTurn, strains, tellClean, troubleSays } from "./cleans.ts";
import type { Alarm, Clean, Trouble } from "./diary.ts";
import { isKnown, toNumber, toTime } from "./hass.ts";
import type { Use } from "./habits.ts";
import type { Hass, States } from "./hass.ts";
import type { Robot, Status, Tone } from "./robot.ts";
import type { Found, Role } from "./roles.ts";

export type Locale = Pick<Hass, "locale" | "language">;

export function clock(time: number | Date, { locale, language }: Locale): string {
  const format = locale?.time_format;
  const hour12 = format === "12" ? true : format === "24" ? false : undefined;
  return new Intl.DateTimeFormat(format === "system" ? undefined : (locale?.language ?? language), { hour: "numeric", minute: "2-digit", ...(hour12 === undefined ? {} : { hour12 }) }).format(time);
}

/** "3:37 PM", or with the day when it was not today. */
export function when(at: number, now: number, locale: Locale): string {
  const midnight = new Date(now).setHours(0, 0, 0, 0);
  if (at >= midnight) return clock(at, locale);
  const day = new Intl.DateTimeFormat(locale.locale?.language ?? locale.language, at > midnight - 6 * 86_400_000 ? { weekday: "long" } : { day: "numeric", month: "long" }).format(at);
  return `${day}, ${clock(at, locale)}`;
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

const usually = ({ usual }: Use): string => (usual ? `, usually ${usual[0] === usual[1] ? usual[0] : `${usual[0]} to ${usual[1]}`}` : "");

const missed = ({ last }: Use, now: number): string => duration((now - last!.at) / 1000);

const burst = ({ visits, hours }: Alarm): string => `${visits} times in ${hours} hours`;

/** What is unusual about somebody, in a few words, or nothing. */
export function unusual(use: Use | undefined, now: number): string {
  if (use?.alarm?.reason === "often") return `${use.alarm.visits} times in ${duration(use.alarm.hours * 3600)}`;
  if (use?.alarm || use?.verdict === "absent") return `Not for ${missed(use, now)}`;
  return use?.verdict && use.verdict !== "usual" ? `${plural(use.count, "visit")}${usually(use)}` : "";
}

/** One plain sentence that compares each cat with itself. Where the cats are not told apart well enough for that, it compares everybody together (`all`; null when only one cat is asked about).
 *  `vet` is a second one for what cannot wait. */
export function compare(cats: ReadonlyArray<{ name: string; use: Use }>, all: Use | null, now: number): Said & { odd: boolean; vet: string } {
  const counted = (use: Use): string => `${plural(use.count, "visit")} in 24 hours${usually(use)}`;
  const one = cats.length === 1;
  const odd = cats.find(({ use }) => use.alarm) ?? cats.find(({ use }) => unusual(use, now));
  if (odd) {
    const { name, use } = odd;
    const { alarm } = use;
    const of = one ? "" : `${name}: `;
    if (alarm?.reason === "often") return { odd: true, headline: `${name} goes far too often`, detail: `${of}${burst(alarm)}${alarm.hours < 24 ? `, ${use.count} in 24 hours` : ""}${usually(use)}`, vet: `If ${name} strains or only drops come, call a vet today` };
    if (alarm || use.verdict === "absent") return { odd: true, headline: `${name} has not been for ${missed(use, now)}`, detail: `${of}${counted(use)}`, vet: alarm ? `If ${name} has not peed anywhere else, call a vet today` : "" };
    return { odd: true, headline: `${name} goes ${use.verdict} often than usual`, detail: `${of}${counted(use)}`, vet: "" };
  }
  const said = (headline: string, detail = "", isOdd = false) => ({ odd: isOdd, headline, detail, vet: "" });
  if (cats.length && cats.every(({ use }) => use.verdict)) {
    return said(`${one ? `${cats[0]!.name} goes` : cats.length === 2 ? "Both go" : "All cats go"} as usual`, one ? counted(cats[0]!.use) : `${cats.map(({ name, use }) => `${name} ${use.count}`).join(", ")} in 24 hours`);
  }
  if (!all?.verdict) return said(`${plural((all ?? cats[0]!.use).count, "visit")} in 24 hours`);
  if (all.verdict === "absent") return said(`Nobody has been there for ${missed(all, now)}`, counted(all), true);
  return said({ usual: "As many visits as usual", more: "More visits than usual", less: "Fewer visits than usual" }[all.verdict], counted(all), all.verdict !== "usual");
}

/** One plain sentence about the robot's cleans: the trouble that keeps coming back, else the last day. */
export function cleansSaid(cleans: readonly Clean[], trouble: Trouble | null, now: number, locale: Locale): Said & { tone: Tone } {
  if (trouble) {
    const { kind, since, cleans: rough, of, tries, stopped } = trouble;
    const ended = stopped ? ` ${stopped} did not finish.` : tries > 1 ? ` Up to ${tries} new tries in one clean.` : hardToTurn(kind) ? " It tried again and finished." : "";
    return { tone: trouble.level > 1 ? "bad" : "warn", headline: hardToTurn(kind) ? "The globe is hard to turn" : `${kind}, again and again`, detail: `${rough === of ? "Every clean" : `${rough} of ${of} cleans`} since ${when(since, now, locale)}.${ended}` };
  }
  const day = cleans.filter(({ at }) => at > now - 86_400_000);
  const rough = day.filter((clean) => tellClean(clean).tone !== "ok");
  const last = cleans.at(-1);
  if (rough.length) return { tone: "warn", headline: rough.length === 1 ? "One clean was not smooth" : `${rough.length} cleans were not smooth`, detail: `Of ${day.length} in 24 hours` };
  if (day.length) return { tone: "ok", headline: day.length === 1 ? "The last clean went smoothly" : "Every clean went smoothly", detail: `${plural(day.length, "clean")} in 24 hours` };
  return { tone: "ok", headline: "No clean in 24 hours", detail: last ? `Last one ${when(last.at, now, locale)}` : "They appear here from the next one on" };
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

export type Page = "drawer" | "litter" | "visits" | "cleans" | "cleaning" | "night" | "care" | "robot";
export interface Notice {
  icon: string;
  text: string;
  tone: "warn" | "bad" | "quiet";
  /** Where to do something about it. */
  page: Page;
  /** Whose visits. */
  cat?: string;
}

/** Things to do or know that are not already in the headline or next to a level. The first two are what the phones are told as well. */
export function notices(r: Robot, update: "none" | "ready" | "running", cats: ReadonlyArray<{ id: string; name: string; use: Use }>, trouble: Trouble | null, now: number): Notice[] {
  const list: Notice[] = cats.flatMap(({ id, name, use }) => (use.alarm ? { icon: "mdi:cat", text: use.alarm.reason === "often" ? `${name} went ${burst(use.alarm)}` : `${name} has not been for ${missed(use, now)}`, tone: "bad" as const, page: "visits" as const, cat: id } : []));
  const add = (text: string, tone: Notice["tone"], page: Page, icon: string): void => void list.push({ text, tone, page, icon });
  if (trouble) add(troubleSays(trouble), trouble.level > 1 ? "bad" : "warn", "cleans", "mdi:sync-alert");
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

/** How the robot itself is doing, for the settings. `clean` is the last one, where the integration keeps them. */
export function health(states: States, { map }: Found, r: Robot, now: number, trouble: Trouble | null = null, clean?: Clean): Fact[] {
  const get = (role: Role): string | undefined => (map[role] ? states[map[role]]?.state : undefined);
  const facts: Fact[] = [];
  const add = (role: Role, label: string, value: string, warn = false): void => void facts.push({ role, label, value, warn });

  if (["fault", "bonnet_removed", "battery", "offline"].includes(r.status)) add("status", "Robot", say(r, now, {}).headline, true);
  const result = get("lastCycleResult");
  if (isKnown(result)) {
    const seconds = toNumber(get("lastCycleDuration"));
    const at = toTime(get("lastCycle"));
    const broke = result === "Stopped early";
    add("lastCycleResult", "Last clean", `${result}${seconds !== null && !broke ? ` in ${duration(seconds)}` : ""}${at === null ? "" : `, ${ago(at, now)}`}`, broke);
  }
  const peak = toNumber(get("lastCyclePeak"));
  if (trouble && hardToTurn(trouble.kind)) add("lastCyclePeak", "Globe motor", "Hard to turn", true);
  else if (clean?.faults.some(hardToTurn)) add("lastCyclePeak", "Globe motor", "Hard to turn last time", true);
  else if (peak !== null && peak > 0) add("lastCyclePeak", "Globe motor", `${strains(peak) ? "Works hard" : "Turns easily"}, ${Math.round(peak)}\u00a0mA`, strains(peak));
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
