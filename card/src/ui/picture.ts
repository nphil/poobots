/** The robot, moving as the real one does. It costs nothing while nothing moves or while nobody can see it. */
import { LitElement, css, html } from "lit";
import type { PropertyValues, TemplateResult } from "lit";
import { unsafeHTML } from "lit/directives/unsafe-html.js";
import { furOf } from "../core/diary.ts";
import { GlobeFollower } from "../core/globe.ts";
import { CX, CY, RADIUS, bed, clumpsAt, layClumps, settle } from "../core/litter.ts";
import type { Clump } from "../core/litter.ts";
import type { Robot } from "../core/robot.ts";
import { lightOf } from "../core/words.ts";
import { ART, WINDOW, crest } from "./art.ts";
import { shell } from "./base.ts";
import { waste } from "./drawer.ts";
import { showHopper, tank } from "./hopper.ts";

/** The globe turns so slowly that more pictures a second than this cannot be told apart. */
const FRAME_MS = 38;

export class PoobotPicture extends LitElement {
  static properties = {
    robot: { attribute: false },
    clumps: { type: Number },
    night: { type: Number },
    shell: { type: String, reflect: true },
    dark: { type: Boolean, reflect: true },
    active: { type: Boolean },
    looks: { type: String },
  };
  static styles = [shell, tank, waste, css`
    :host { display: block; min-width: 0; --clump: #857b6c; --clump-light: #a89d8c; --fur: #d2c9bd; --fur-low: #a69c8f; --fur-high: #efe9e0; --eyes: #20262e; --light: transparent; }
    svg { display: block; width: 100%; height: 100%; overflow: visible; transition: opacity var(--lu-motion-layer, 220ms) ease; }
    svg[data-asleep] { opacity: 0.55; }
    [data-part="globe"] { visibility: hidden; }
    [data-open] [data-part="globe"] { visibility: visible; }
    [data-part="bonnet"] { transform-origin: 60px 190px; transition: transform 420ms cubic-bezier(0.3, 0, 0.2, 1); }
    [data-open] [data-part="bonnet"] { transform: rotate(5deg) translateY(-7px); }
    [data-part="hopper"] > * { vector-effect: non-scaling-stroke; }
    [data-hopper="gone"] [data-part="hopper"] { visibility: hidden; }
    [data-part="cat"] { opacity: 0; transition: opacity 260ms ease; }
    [data-cat] [data-part="cat"] { opacity: 1; }
    .pupils, .stripes { visibility: hidden; }
    [data-coat="light-eyed"] .pupils, [data-stripes] .stripes { visibility: visible; }
    [data-part="light"] { transition: stroke 260ms ease; }
    [data-part="drops"], [data-part="pour"] { visibility: hidden; }
    [data-pouring] [data-part="pour"] { visibility: visible; }
    @media (prefers-reduced-motion: no-preference) {
      [data-blink] [data-part="light"] { animation: blink 2.4s ease-in-out infinite; }
      [data-pouring] [data-part="pour"] circle { animation: pour 640ms cubic-bezier(0.5, 0, 0.9, 0.6) calc(var(--i) * -80ms) infinite; }
    }
    @keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0.25; } }
    @keyframes pour { to { transform: translateY(var(--fall, 126px)); } }
  `];

  declare robot: Robot | null;
  /** Visits that have not been cleaned up yet. */
  declare clumps: number;
  /** The night light, 0 to 1. */
  declare night: number;
  declare shell: "white" | "black";
  declare dark: boolean;
  /** On screen. */
  declare active: boolean;
  /** What the cat inside looks like, in its owner's words. */
  declare looks: string;

  private readonly globe = new GlobeFollower();
  private lying: Clump[] = [];
  private seen = "";
  private wears = "";
  private raf = 0;
  private drawnAt = 0;
  private parts: Record<string, SVGElement[]> = {};

  constructor() {
    super();
    this.robot = null;
    this.clumps = 0;
    this.night = 0;
    this.shell = "white";
    this.dark = false;
    this.active = false;
    this.looks = "";
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  protected render(): TemplateResult {
    return html`${unsafeHTML(ART)}`;
  }

  protected firstUpdated(): void {
    for (const part of this.renderRoot.querySelectorAll<SVGElement>("[data-part]")) (this.parts[part.dataset["part"]!] ??= []).push(part);
  }

  protected updated(changed: PropertyValues<this>): void {
    const r = this.robot;
    if (!r) return;
    const svg = this.renderRoot.querySelector("svg")!;
    const light = lightOf(r);
    svg.toggleAttribute("data-cat", r.catInside);
    // Whoever leaves keeps its coat until it has faded.
    if (r.catInside && this.wears !== this.looks) {
      this.wears = this.looks;
      const coat = furOf(this.looks);
      svg.toggleAttribute("data-stripes", coat?.stripes === true);
      svg.dataset["coat"] = coat && coat.eyes !== "#20262e" ? "light-eyed" : "";
      for (const [name, colour] of [["--fur", coat?.fur], ["--fur-low", coat?.low], ["--fur-high", coat?.high], ["--eyes", coat?.eyes]] as const) {
        if (colour) this.style.setProperty(name, colour);
        else this.style.removeProperty(name);
      }
    }
    svg.toggleAttribute("data-asleep", light.color === "off");
    svg.toggleAttribute("data-open", r.status === "bonnet_removed");
    svg.toggleAttribute("data-blink", light.blink);
    svg.toggleAttribute("data-pouring", r.hopper?.running === true);
    svg.dataset["full"] = r.drawer.tone;
    showHopper(svg, r);
    this.style.setProperty("--light", { blue: "#2f6bff", red: "#f0402f", green: "#22c55e", yellow: "#f5b301", purple: "#8b5cf6", off: "transparent" }[light.color]);
    this.parts["night"]![0]!.setAttribute("opacity", light.color === "off" ? "0" : String(this.night));

    const waste = r.drawer.percent ? crest(r.drawer.heights.map((percent) => WINDOW.bottom - (Math.min(108, percent) / 100) * WINDOW.height), WINDOW.left, WINDOW.width) : "";
    this.parts["crest"]![0]!.setAttribute("d", waste);
    this.parts["waste"]![0]!.setAttribute("d", waste && `${waste}V294H${WINDOW.left}Z`);

    // Only a new reading counts as news: an old one seen again would hold the globe back.
    const { angle, velocity } = r.globe;
    const reading = `${angle.toFixed(1)} ${velocity}`;
    const now = performance.now();
    const first = this.seen === "";
    if (reading !== this.seen) {
      this.seen = reading;
      this.globe.read(angle, velocity, now);
    }
    if (first || matchMedia("(prefers-reduced-motion: reduce)").matches) this.globe.jump(now);
    this.layLitter(r, first);
    if (first || changed.has("robot") || changed.has("clumps")) this.draw();
    if (this.active) this.run();
  }

  private layLitter(r: Robot, first: boolean): void {
    const resting = !r.globe.moving && Math.abs(r.globe.angle) < 2 && Math.abs(this.globe.angle) < 2;
    if (resting) {
      if (this.lying.length !== this.clumps || this.lying.some((clump) => clump.gone)) this.lying = layClumps(this.clumps, bed(0, r.litter.percent).front);
    } else if (first && r.globe.angle < 0 && r.globe.velocity <= 0) {
      this.lying = clumpsAt(this.clumps, this.globe.angle, this.globe.lean, r.litter.percent);
    }
  }

  private run(): void {
    if (this.raf || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const frame = (now: number): void => {
      this.raf = 0;
      if (!this.active || !this.isConnected) return;
      if (now - this.drawnAt < FRAME_MS) {
        this.raf = requestAnimationFrame(frame);
        return;
      }
      const steps = Math.min(75, Math.max(1, Math.round((now - this.drawnAt) / 20)));
      this.drawnAt = now;
      const moving = this.globe.step(now);
      const front = bed(this.globe.angle, this.robot?.litter.percent ?? null).front;
      const before = this.lying.map((clump) => ({ ...clump }));
      for (let i = 0; i < steps; i++) settle(this.lying, this.globe.angle, this.globe.lean, front);
      let sliding = false;
      for (const [index, clump] of this.lying.entries()) {
        const { x, y, gone } = before[index]!;
        if (clump.gone && !gone) this.drop(index);
        sliding ||= !clump.gone && Math.abs(clump.x - x) + Math.abs(clump.y - y) > 0.2;
      }
      this.draw();
      if (moving || sliding) this.raf = requestAnimationFrame(frame);
    };
    this.raf = requestAnimationFrame(frame);
  }

  private draw(): void {
    const { angle, lean } = this.globe;
    const surface = bed(angle, this.robot?.litter.percent ?? null);
    const turn = `rotate(${angle.toFixed(2)} ${CX} ${CY})`;
    for (const name of ["front", "back", "drum", "sieve"]) this.parts[name]![0]!.setAttribute("transform", turn);
    for (const [name, depth] of [["frontBed", surface.front], ["backBed", surface.back]] as const) {
      const part = this.parts[name]![0]!;
      part.style.display = depth > RADIUS - 0.5 ? "none" : "";
      part.setAttribute("transform", `translate(${CX} ${CY}) rotate(${lean.toFixed(2)}) translate(0 ${depth.toFixed(2)})`);
    }
    for (const [index, part] of this.parts["clump"]!.entries()) {
      const clump = this.lying[index];
      part.style.display = !clump || clump.gone ? "none" : "";
      if (clump) part.setAttribute("transform", `translate(${clump.x.toFixed(1)} ${clump.y.toFixed(1)})`);
    }
    if (this.robot?.hopper?.running) this.style.setProperty("--fall", `${(CY + surface.front - 48).toFixed(0)}px`);
  }

  /** A clump lands in the drawer. */
  private drop(index: number): void {
    const x = CX + (index % 2 ? 18 : -14) * (index > 1 ? 1.6 : 0.6);
    const top = WINDOW.bottom - (Math.min(100, this.robot?.drawer.heights[1] ?? 0) / 100) * WINDOW.height - 3;
    this.parts["drops"]![0]!.animate(
      [{ transform: `translate(${x}px, 248px)`, visibility: "visible" }, { transform: `translate(${x}px, ${Math.max(266, top)}px)`, visibility: "visible" }],
      { duration: 380, delay: 160, easing: "cubic-bezier(0.5, 0, 0.9, 0.6)", fill: "backwards" },
    );
  }
}
