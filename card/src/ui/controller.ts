/** The card's one place for state and actions. The parts of the screen read from it, call it, and redraw when it says something changed. */
import { Ops } from "lucent-ha";
import { colourOf, lastCounted, told } from "../core/diary.ts";
import type { Cat, Diary, DiaryMessage, Visit } from "../core/diary.ts";
import { LB_PER_KG, isKnown, toNumber } from "../core/hass.ts";
import type { Hass, HassState } from "../core/hass.ts";
import { readRobot } from "../core/robot.ts";
import type { Robot } from "../core/robot.ts";
import { findRobot } from "../core/roles.ts";
import type { Found, RobotConfig, Role } from "../core/roles.ts";
import { fetchHistory, lookBack } from "../core/visits.ts";
import type { CatConfig } from "../core/visits.ts";
import { useOf } from "../core/habits.ts";
import type { Use } from "../core/habits.ts";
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
  /** Only for robots whose visits the Poobots integration does not keep. */
  cats?: CatConfig[];
  /** A camera that sees the robot, instead of the one in the integration's settings. */
  camera?: string;
}

const DAY_MS = 86_400_000;
const WEEK_MS = 7 * DAY_MS;
/** The recorder writes a few seconds after the change. */
const RECORDED_MS = 6_000;
/** Between the presses on Reset after emptying the drawer: one says so, one zeroes the scale. With weight on the scale the robot takes them the other way round. */
const NEXT_RESET_MS = 4_000;

/** When the history does not answer, it is asked again after this. */
const ASK_AGAIN_MS = 15_000;

/** A signed address works this long. */
const SIGNED_S = 3600;
const LINK = "poobot-visit";

export class Controller {
  config: PoobotConfig = {};
  hass: Hass | null = null;
  found: Found = { preset: "esphome", map: {} };
  robot: Robot | null = null;
  now = Date.now();
  /** Null until it has arrived: then nobody knows how many visits there were, which is not the same as none. */
  diary: Diary | null = null;
  /** The sheet that is open. */
  page: Page | null = null;
  /** The cat the visits sheet is about, or everybody. */
  cat: string | null = null;
  /** The visit the visits sheet is to show first, until it does. */
  wanted: Visit | null = null;
  /** The camera stands where the robot is drawn. */
  watching = false;

  readonly ops = new Ops({ changed: () => this.changed(), echoMs: 8_000, refused: "The robot did not react. Try again." });
  private readonly listeners = new Set<() => void>();
  private readonly toaster: (message: string) => void;
  private active = false;
  private clock = 0;
  private reading = 0;
  private diaryFor = "";
  /** Ends the integration's diary messages. Null while it is not asked, or does not keep one. */
  private leaveDiary: Promise<(() => unknown) | null> | null = null;
  private diaryOf = "";
  private readonly signed = new Map<string, { path: string; until: number }>();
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
    this.unfollow();
    this.diary = null;
    this.look();
  }

  private unfollow(): void {
    void this.leaveDiary?.then((leave) => leave?.());
    this.leaveDiary = null;
    this.diaryFor = "";
    clearTimeout(this.reading);
  }

  /** Home Assistant hands over a new object several times a second. There is only something to do when the robot, a cat or the look changed. */
  setHass(hass: Hass): void {
    const before = this.hass;
    this.hass = hass;
    if (!before || before.entities !== hass.entities || !this.found.map.status) this.found = findRobot(hass, this.config);
    else {
      const ids = [...Object.values(this.found.map), ...this.cats.map((cat) => cat.picture), ...(this.config.cats ?? []).flatMap((cat) => [cat.weight, cat.visits]), this.camera];
      if (before.themes === hass.themes && before.locale === hass.locale && before.config === hass.config && ids.every((id) => !id || before.states[id] === hass.states[id])) return;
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
    this.watching = false;
    clearTimeout(this.clock);
    this.unfollow();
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
    this.keepDiary();
  }

  /** The integration tells about every visit as it happens. Where it keeps no diary, the recorder is asked after every change. */
  private keepDiary(): void {
    const { connection, config } = this.hass!;
    // While Home Assistant starts, the integration may not be there to answer yet: ask again when it is up.
    const asks = `${this.deviceId} ${config?.state ?? ""} ${config?.components?.includes("poobots") === true}`;
    if (!this.leaveDiary || this.diaryOf !== asks) {
      this.unfollow();
      this.diaryOf = asks;
      const mine: Promise<(() => unknown) | null> = connection && this.found.map.status && asks.endsWith("true")
        ? connection.subscribeMessage<DiaryMessage>((message) => {
            if (this.leaveDiary !== mine) return;
            this.diary = told(this.diary, message);
            this.followLink();
            this.changed();
          }, { type: "poobots/diary", ...(this.deviceId ? { device_id: this.deviceId } : {}) }).catch(() => null)
        : Promise.resolve(null);
      this.leaveDiary = mine;
    }
    void this.leaveDiary.then((leave) => leave ?? this.recall());
  }

  private recall(): void {
    const marker = [this.state("lastVisit"), this.state("lastCycle"), ...(this.config.cats ?? []).map((cat) => this.hass!.states[cat.visits ?? ""])].map((one) => one?.state).join();
    if (!this.active || !this.found.map.lastVisit || marker === this.diaryFor) return;
    clearTimeout(this.reading);
    this.reading = window.setTimeout(() => void this.readBack(), this.diaryFor ? RECORDED_MS : 0);
    this.diaryFor = marker;
  }

  private async readBack(): Promise<void> {
    try {
      this.diary = await lookBack(this.hass!, this.found.map, (this.config.cats ?? []).filter((cat) => cat.name));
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

  /** Before the diary has arrived the owner's own list already says who lives here. */
  get cats(): Cat[] {
    return this.diary?.cats ?? (this.config.cats ?? []).filter((cat) => cat.name).map((cat, i) => ({ id: cat.name, name: cat.name, color: colourOf(cat.color, i), picture: cat.picture ?? null, weight: null, looks: null }));
  }

  /** The address of a cat's picture, or nothing. */
  picture({ picture }: Cat): string {
    if (!picture) return "";
    if (/^(https?:|\/)/.test(picture)) return picture;
    return String(this.hass?.states[picture]?.attributes["entity_picture"] ?? "");
  }

  catOf(visit: Visit): Cat | undefined {
    return this.cats.find(({ id }) => id === visit.cat);
  }

  /** A weight in pounds, in the owner's unit, or nothing. */
  weighs(pounds: number | null): string {
    const { unit } = this.robot!.visit;
    return pounds === null ? "" : weighs(unit === "kg" ? pounds / LB_PER_KG : pounds, unit);
  }

  /** Somebody keeps count of the visits: the integration, or the robot. */
  get countsVisits(): boolean {
    return this.diary?.kept === true || this.found.map.lastVisit !== undefined;
  }

  /** How a cat uses the box, or everybody together. */
  use(cat = ""): Use | undefined {
    return this.diary ? useOf(this.diary.visits.filter((visit) => !cat || visit.cat === cat), this.diary.habits[cat], this.now) : undefined;
  }

  get lastVisit(): Robot["visit"] {
    return lastCounted(this.robot!.visit, this.diary);
  }

  /** The name of whoever was there last, when that is clear. */
  get lastGuest(): string {
    const last = this.diary?.visits.at(-1);
    return (last && Math.abs(last.at - (this.lastVisit.at ?? last.at)) < 1500 && this.catOf(last)?.name) || "";
  }

  /** Who is in there now, when the camera has seen it. */
  get guest(): Cat | undefined {
    return this.robot?.catInside ? this.cats.find(({ id }) => id === this.diary?.inside?.cat) : undefined;
  }

  /** Visits the globe has not emptied after, for the picture. */
  get uncleaned(): number {
    if (!this.robot?.used) return 0;
    return Math.max(1, Math.min(4, this.diary?.visits.filter((visit) => visit.cleaned === null && visit.at > this.now - DAY_MS).length ?? 1));
  }

  /** The address of what the camera kept of a visit. */
  async kept(visit: Visit, what: "picture" | "video"): Promise<string> {
    const plain = `/api/poobots/${what === "picture" ? "visit" : "video"}/${this.diary!.box}/${visit.id}`;
    const known = this.signed.get(plain);
    if (known && known.until > Date.now()) return known.path;
    const { path } = await this.hass!.callWS<{ path: string }>({ type: "auth/sign_path", path: plain, expires: SIGNED_S });
    this.signed.set(plain, { path, until: Date.now() + (SIGNED_S - 60) * 1000 });
    return path;
  }

  /** A person says who it was: a cat, "nobody", or null for unknown after all. */
  async nameVisit(visit: Visit, cat: string | null): Promise<void> {
    await this.ops.run(`name ${visit.id}`, cat, () => this.hass!.callWS({ type: "poobots/visit/name", visit: visit.id, cat, ...(this.deviceId ? { device_id: this.deviceId } : {}) }), () => {
      const now = this.diary?.visits.find(({ id }) => id === visit.id);
      return now ? now.cat : "nobody";
    });
  }

  /** Where the integration's cats and cameras are set up. */
  setUpCats(): void {
    this.leave("/config/integrations/integration/poobots");
  }

  // ---- The camera ---------------------------------------------------------------------------------------------------------------------------

  /** The camera that sees the robot, when Home Assistant still has it. */
  get camera(): string {
    const id = this.config.camera ?? this.diary?.camera?.entity_id ?? "";
    return this.hass?.states[id] ? id : "";
  }

  watch(on: boolean): void {
    this.watching = on;
    this.changed();
  }

  get update(): "none" | "ready" | "running" {
    const update = this.state("firmwareUpdate");
    return update?.attributes["in_progress"] ? "running" : update?.state === "on" ? "ready" : "none";
  }

  open(page: Page): void {
    const hash = this.config.settings_hash;
    if (hash && !["drawer", "litter", "visits", "cleans"].includes(page)) {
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

  /** `?poobot-visit=<id>` on the card's page opens that visit, so a phone message can lead to it. Once is enough: neither a reload nor the way back opens it
   *  again. An id that is not in this robot's diary may be for another card. */
  followLink(): void {
    const address = new URL(location.href);
    const id = address.searchParams.get(LINK);
    const visit = id && this.diary?.visits.find((one) => one.id === id);
    if (!visit) return;
    address.searchParams.delete(LINK);
    history.replaceState(history.state, "", address);
    this.wanted = visit;
    this.openVisits(this.catOf(visit)?.id ?? null);
  }

  /** Everybody's visits, or one cat's. */
  openVisits(cat: string | null): void {
    this.cat = cat;
    this.open("visits");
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
