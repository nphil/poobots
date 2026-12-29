/** The card's one place for state and actions. The parts of the screen read from it, call it, and redraw when it says something changed. */
import { Ops } from "lucent-ha";
import { LB_PER_KG, isKnown, toNumber } from "../core/hass.ts";
import type { Hass, HassState } from "../core/hass.ts";
import { readRobot } from "../core/robot.ts";
import type { Robot } from "../core/robot.ts";
import { findRobot } from "../core/roles.ts";
import type { Found, RobotConfig, Role } from "../core/roles.ts";
import { DIARY_ROLES, fetchHistory, nameVisits, readDiary, whose } from "../core/visits.ts";
import type { CatConfig, Diary, Visit } from "../core/visits.ts";
import { weighs } from "../core/words.ts";
import type { Page, Press } from "../core/words.ts";

export interface PoobotConfig extends RobotConfig {
  type?: string;
  /** Opens the owner's own pop-up instead of the built-in settings, for example `#my-settings`. */
  settings_hash?: string;
  /** The owner's own places, at the end of the first settings page: a pop-up of this dashboard (`#my-alerts`) or a path in Home Assistant. */
  links?: Array<{ name: string; detail?: string; path: string }>;
  /** The colour of the robot in the picture. */
  shell?: "white" | "black";
  cats?: CatConfig[];
}

const DAY_MS = 86_400_000;
const WEEK_MS = 7 * DAY_MS;
/** The recorder writes a few seconds after the change. */
const RECORDED_MS = 6_000;
/** Between the presses on Reset after emptying the drawer: one says so, one zeroes the scale. With weight on the scale the robot takes them the other way round. */
const NEXT_RESET_MS = 4_000;

/** When the history does not answer, it is asked again after this. */
const ASK_AGAIN_MS = 15_000;

const CAT_COLOURS = ["#3fa7a0", "#9a5b9e", "#d08a3c", "#4b7fc4", "#b8566b"];

export class Controller {
  config: PoobotConfig = {};
  hass: Hass | null = null;
  found: Found = { preset: "esphome", map: {} };
  robot: Robot | null = null;
  now = Date.now();
  /** Null until the history has answered: then nobody knows how many visits there were, which is not the same as none. */
  diary: Diary | null = null;
  /** The sheet that is open. */
  page: Page | null = null;

  readonly ops = new Ops({ changed: () => this.changed(), echoMs: 8_000, refused: "The robot did not react. Try again." });
  private readonly listeners = new Set<() => void>();
  private readonly toaster: (message: string) => void;
  private active = false;
  private clock = 0;
  private reading = 0;
  private diaryFor = "";
  private hopperRanAt = 0;

  constructor(toaster: (message: string) => void) {
    this.toaster = toaster;
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private changed(): void {
    for (const fn of this.listeners) fn();
  }

  setConfig(config: PoobotConfig): void {
    this.config = { ...config };
    if (!this.hass) return;
    this.found = findRobot(this.hass, this.config);
    this.diary = null;
    this.diaryFor = "";
    this.look();
  }

  /** Home Assistant hands over a new object several times a second. There is only something to do when the robot, a cat or the look changed. */
  setHass(hass: Hass): void {
    const before = this.hass;
    this.hass = hass;
    if (!before || before.entities !== hass.entities || !this.found.map.status) this.found = findRobot(hass, this.config);
    else {
      const ids = [...Object.values(this.found.map), ...this.cats.flatMap((cat) => [cat.weight, cat.visits, cat.picture])];
      if (before.themes === hass.themes && before.locale === hass.locale && ids.every((id) => !id || before.states[id] === hass.states[id])) return;
    }
    this.look();
  }

  /** Off screen nothing ticks and nothing is fetched. */
  setActive(active: boolean): void {
    if (this.active === active) return;
    this.active = active;
    if (active && this.hass) this.look();
    else clearTimeout(this.clock);
  }

  dispose(): void {
    this.active = false;
    clearTimeout(this.clock);
    clearTimeout(this.reading);
    this.ops.dispose();
  }

  get visible(): boolean {
    return this.active;
  }

  private look(): void {
    this.now = Date.now();
    this.robot = readRobot(this.hass!.states, this.found, this.now);
    if (this.robot.hopper?.running) this.hopperRanAt = this.now;
    this.ops.settle();
    this.changed();
    if (!this.active) return;
    // A countdown moves every second, and weight on the scale turns out to be no cat after a while; "20 min ago" only needs a look now and then.
    clearTimeout(this.clock);
    this.clock = window.setTimeout(() => this.look(), this.robot.secondsLeft !== null ? 1000 : this.robot.onScale && !this.robot.canZero ? 5_000 : 30_000);
    const marker = [this.state("lastVisit"), this.state("lastCycle"), ...this.cats.map((cat) => this.hass!.states[cat.visits ?? ""])].map((one) => one?.state).join();
    if (this.found.map.lastVisit && marker !== this.diaryFor) {
      clearTimeout(this.reading);
      this.reading = window.setTimeout(() => void this.readDiary(), this.diaryFor ? RECORDED_MS : 0);
      this.diaryFor = marker;
    }
  }

  private async readDiary(): Promise<void> {
    const { map } = this.found;
    const { cats, hass } = this;
    const ids = [...DIARY_ROLES.map((role) => map[role]), ...cats.map((cat) => cat.visits)].filter((id): id is string => Boolean(id));
    try {
      const history = await fetchHistory(hass!, ids, Date.now() - WEEK_MS);
      const diary = readDiary(history, map, hass!.states);
      nameVisits(diary.visits, cats, history, hass!.config?.time_zone);
      this.diary = diary;
    } catch (error) {
      console.warn("Poobot: no history", error);
      this.reading = window.setTimeout(() => {
        this.diaryFor = "";
        if (this.active) this.look();
      }, ASK_AGAIN_MS);
      return;
    }
    this.changed();
  }

  /** How a level went over the last week, oldest first. */
  async trend(role: Role): Promise<Array<{ at: number; value: number }>> {
    const id = this.found.map[role];
    if (!id || !this.hass) return [];
    const { [id]: changes = [] } = await fetchHistory(this.hass, [id], Date.now() - WEEK_MS);
    return changes.map(({ value, at }) => ({ value: toNumber(value), at })).filter((point): point is { at: number; value: number } => point.value !== null);
  }

  state(role: Role): HassState | undefined {
    const id = this.found.map[role];
    return id ? this.hass?.states[id] : undefined;
  }

  get name(): string {
    const device = this.hass?.devices?.[this.deviceId];
    return this.config.name || device?.name_by_user || device?.name || "Litter-Robot";
  }

  /** The robot's own firmware, without what it was built with. */
  get version(): string | undefined {
    return this.hass?.devices?.[this.deviceId]?.sw_version?.split(" (")[0];
  }

  get deviceId(): string {
    return this.config.device_id || (this.found.map.status && this.hass?.entities?.[this.found.map.status]?.device_id) || "";
  }

  get cats(): CatConfig[] {
    return (this.config.cats ?? []).filter((cat) => cat.name).map((cat, i) => ({ ...cat, color: cat.color ?? CAT_COLOURS[i % CAT_COLOURS.length]! }));
  }

  /** The address of a cat's picture, or nothing. */
  picture(cat: CatConfig): string {
    if (!cat.picture) return "";
    if (/^(https?:|\/)/.test(cat.picture)) return cat.picture;
    return String(this.hass?.states[cat.picture]?.attributes["entity_picture"] ?? "");
  }

  catOf(visit: Visit): CatConfig | undefined {
    return this.cats[whose(visit, this.cats, this.hass!.states)];
  }

  /** What a visitor weighed, in the owner's unit, or nothing. */
  weightOf({ weight }: Visit): string {
    const { unit } = this.robot!.visit;
    return weight === null ? "" : weighs(unit === "kg" ? weight / LB_PER_KG : weight, unit);
  }

  /** What a cat usually weighs, or nothing. */
  usualWeight(cat: CatConfig): string {
    const entity = cat.weight ? this.hass!.states[cat.weight] : undefined;
    const weight = toNumber(entity?.state);
    return weight === null ? "" : weighs(weight, String(entity!.attributes["unit_of_measurement"] ?? this.robot!.visit.unit));
  }

  /** The name of whoever was there last, when that is clear. */
  get lastGuest(): string {
    const last = this.diary?.visits.at(-1);
    return (last && last.at === this.robot?.visit.at && this.catOf(last)?.name) || "";
  }

  /** Visits the globe has not emptied after, for the picture. */
  get uncleaned(): number {
    if (!this.robot?.used) return 0;
    const cleaned = this.diary?.cleans.findLast((clean) => clean.completed)?.at ?? this.robot.cleanedAt ?? Infinity;
    return Math.max(1, Math.min(4, this.diary?.visits.filter((visit) => visit.at > cleaned).length ?? 1));
  }

  get update(): "none" | "ready" | "running" {
    const update = this.state("firmwareUpdate");
    return update?.attributes["in_progress"] ? "running" : update?.state === "on" ? "ready" : "none";
  }

  open(page: Page): void {
    const hash = this.config.settings_hash;
    if (hash && page !== "drawer" && page !== "litter" && page !== "visits") {
      this.leave(hash);
      return;
    }
    this.page = page;
    this.changed();
  }

  /** Goes somewhere else in Home Assistant, the way its own links do. */
  leave(path: string): void {
    this.close();
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  close(): void {
    this.page = null;
    for (const key of ["drawer", "dispense", "tareScale", "emptyCycle", "replaceFilter", "restartModule", "report"]) if (this.ops.error(key)) this.ops.clear(key);
    this.changed();
  }

  // ---- Actions ------------------------------------------------------------------------------------------------------------------------------

  private async send(role: Role): Promise<void> {
    const id = this.found.map[role]!;
    const domain = id.slice(0, id.indexOf("."));
    if (domain === "vacuum") await this.hass!.callService("vacuum", "start", { entity_id: id });
    else if (domain === "switch") await this.hass!.callService("switch", "turn_on", { entity_id: id });
    else await this.hass!.callService("button", "press", { entity_id: id });
  }

  /** The buttons under the headline. Each waits until the robot shows that it obeyed. */
  press(what: Press): void {
    const status = (): string => this.robot!.status;
    if (what === "drawer") this.open("drawer");
    else if (what === "clean") void this.ops.run("clean", true, () => this.send("cleanCycle"), () => ["cleaning", "waiting"].includes(status()) || this.robot!.globe.moving);
    else if (what === "power") void this.ops.run("power", true, () => this.send("power"), () => status() !== "off");
    else {
      const before = status();
      void this.ops.run("reset", true, () => this.send("reset"), () => status() !== before);
    }
  }

  /** The drawer was emptied: tell the robot until it has noticed, and zero its scale. */
  async emptied(): Promise<void> {
    const told = (): boolean => !this.robot!.drawer.full && !this.robot!.drawer.beforeStop && !(this.found.preset === "esphome" && this.robot!.drawer.percent);
    const wait = (ms: number): Promise<void> => new Promise((done) => setTimeout(done, ms));
    const resets = this.robot!.canZero ? 3 : 1;
    await this.ops.run("drawer", true, async () => {
      await this.send("reset");
      for (let press = 1; press < resets; press++) {
        await wait(NEXT_RESET_MS);
        if (told() || !(this.robot!.canReset || this.robot!.canZero)) return;
        await this.send("reset");
      }
    }, told);
    if (this.found.preset !== "esphome") {
      this.toaster("The robot has been told");
      return;
    }
    const until = Date.now() + 15_000;
    while (this.ops.pending("drawer") && Date.now() < until) await wait(250);
    if (this.ops.error("drawer")) return;
    await wait(NEXT_RESET_MS);
    if (this.robot?.canReset) await this.send("reset").catch((error: unknown) => console.warn("Poobot: the scale was not zeroed", error));
    this.toaster(this.robot?.used ? "Drawer emptied. The robot cleans up in a few minutes" : "Drawer emptied");
    if (this.page === "drawer") this.close();
  }

  addLitter(): void {
    const asked = Date.now();
    void this.ops.run("dispense", true, () => this.send("dispenseLitter"), () => this.hopperRanAt >= asked);
  }

  /** One of the rarer jobs, by its own button. */
  async job(role: "tareScale" | "emptyCycle" | "replaceFilter" | "restartModule" | "refresh"): Promise<void> {
    const shows: Partial<Record<typeof role, () => boolean>> = { emptyCycle: () => this.robot!.status === "emptying", replaceFilter: () => this.robot!.status === "filter" };
    await this.ops.run(role, true, () => this.send(role), shows[role]);
    if (this.ops.error(role)) return;
    if (role === "tareScale") this.toaster("The scale is set to zero");
    else if (role === "restartModule") this.toaster("The Wi-Fi module restarts, about 15 seconds");
    else if (role !== "refresh") this.close();
  }

  setSwitch(role: Role, on: boolean): void {
    void this.ops.run(role, on ? "on" : "off", () => this.hass!.callService("switch", on ? "turn_on" : "turn_off", { entity_id: this.found.map[role] }), () => this.state(role)?.state);
  }

  setChoice(role: Role, option: string): void {
    void this.ops.run(role, option, () => this.hass!.callService("select", "select_option", { entity_id: this.found.map[role], option }), () => this.state(role)?.state);
  }

  setNumber(role: Role, value: number): void {
    void this.ops.run(role, value, () => this.hass!.callService("number", "set_value", { entity_id: this.found.map[role], value }), () => toNumber(this.state(role)?.state));
  }

  setTime(role: Role, time: string): void {
    void this.ops.run(role, time, () => this.hass!.callService("time", "set_value", { entity_id: this.found.map[role], time: `${time}:00` }), () => this.state(role)?.state.slice(0, 5));
  }

  installUpdate(): void {
    void this.ops.run("firmwareUpdate", true, () => this.hass!.callService("update", "install", { entity_id: this.found.map.firmwareUpdate }));
  }

  get canReport(): boolean {
    return this.hass?.config?.components?.includes("poobots") === true;
  }

  /** Copies a problem report without private details. */
  async report(): Promise<void> {
    await this.ops.run("report", true, async () => {
      const { markdown } = await this.hass!.callWS<{ markdown: string }>({ type: "poobots/support_report", ...(this.deviceId ? { device_id: this.deviceId } : {}) });
      await copy(markdown);
    });
    if (!this.ops.error("report")) this.toaster("Report copied");
  }

  known(role: Role): boolean {
    return isKnown(this.state(role)?.state);
  }
}

/** The clipboard needs HTTPS; many people open Home Assistant over plain HTTP at home. */
async function copy(text: string): Promise<void> {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
  const area = document.createElement("textarea");
  area.value = text;
  area.style.cssText = "position:fixed;opacity:0";
  // Inside the open sheet, because everything outside it is switched off.
  const root = document.querySelector("home-assistant")?.shadowRoot ?? document.body;
  root.append(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  if (!ok) throw new Error("This browser does not allow copying here.");
}
