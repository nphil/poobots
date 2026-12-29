/** How a value went over time. A finger on it reads a moment. */
import { LitElement, css, html, svg } from "lit";
import type { TemplateResult } from "lit";
import type { Hass } from "../core/hass.ts";
import { clock } from "../core/words.ts";
import { shared } from "./base.ts";

export interface Point {
  at: number;
  value: number;
}

const WEEK_MS = 7 * 86_400_000;
const percent = (value: number): string => `${Math.round(value)}%`;

export class PoobotTrend extends LitElement {
  static properties = { points: { attribute: false }, hass: { attribute: false }, label: { type: String }, days: { type: Number }, range: { attribute: false }, says: { attribute: false }, _at: { state: true } };
  static styles = [
    shared,
    css`
      .plot { position: relative; height: 72px; touch-action: pan-y; cursor: crosshair; user-select: none; -webkit-user-select: none; }
      svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; }
      .line { fill: none; stroke: var(--lu-ink); stroke-opacity: 0.7; stroke-width: 2; vector-effect: non-scaling-stroke; stroke-linejoin: round; }
      .area { fill: var(--lu-ink); fill-opacity: 0.07; }
      .grid { stroke: var(--lu-track-off); vector-effect: non-scaling-stroke; }
      .mark { position: absolute; top: 0; bottom: 0; width: 2px; margin-left: -1px; border-radius: 1px; background: var(--lu-accent); }
      .foot { display: flex; justify-content: space-between; gap: 12px; min-height: 22px; margin-top: 6px; color: var(--lu-ink-2); font-size: var(--lu-type-label); line-height: 1.4; font-variant-numeric: tabular-nums; }
    `,
  ];
  declare points: Point[] | null;
  declare hass: Hass;
  declare label: string;
  /** Unset, the last week of a level in percent, which stays as it is until it is measured again. Set, that many days of one value a day, as a soft line. */
  declare days: number;
  declare range: readonly [low: number, high: number];
  declare says: (value: number) => string;
  declare _at: number | null;

  constructor() {
    super();
    this.points = null;
    this.label = "";
    this.days = 0;
    this.range = [0, 100];
    this.says = percent;
    this._at = null;
  }

  private look = (event: PointerEvent): void => {
    const plot = event.currentTarget as HTMLElement;
    if (event.type === "pointerdown") plot.setPointerCapture(event.pointerId);
    else if (!plot.hasPointerCapture(event.pointerId)) return;
    const { left, width } = plot.getBoundingClientRect();
    this._at = Date.now() - this.span + Math.max(0, Math.min(1, (event.clientX - left) / width)) * this.span;
  };

  private get span(): number {
    return this.days ? this.days * 86_400_000 : WEEK_MS;
  }

  protected render(): TemplateResult {
    const now = Date.now();
    const { span, days, range: [low, high] } = this;
    const from = now - span;
    const points = this.points ?? [];
    const x = (at: number): string => Math.max(0, ((at - from) / span) * 700).toFixed(1);
    const y = (value: number): string => (100 - (Math.max(low, Math.min(high, value)) - low) / (high - low) * 100).toFixed(1);
    // Through the middles between the points: soft, and never higher or lower than what was measured.
    const soft = (i: number): string => {
      const [a, b] = [points[i]!, points[i + 1]];
      return b ? `Q${x(a.at)} ${y(a.value)} ${x((a.at + b.at) / 2)} ${y((a.value + b.value) / 2)}` : `L${x(a.at)} ${y(a.value)}`;
    };
    const path = points.map(({ at, value }, i) => (i === 0 ? `M${x(at)} ${y(value)}` : days ? soft(i) : `H${x(at)}V${y(value)}`)).join("");
    const chosen = this._at === null ? undefined : points.findLast((point) => point.at <= this._at!) ?? (days ? points[0] : undefined);
    const language = this.hass?.locale?.language ?? this.hass?.language;
    const said = this._at === null ? "" : days ? new Intl.DateTimeFormat(language, { weekday: "short", day: "numeric", month: "short" }).format(chosen?.at) : `${new Intl.DateTimeFormat(language, { weekday: "long" }).format(this._at)}, ${clock(this._at, this.hass)}`;
    return html`<div class="plot" role="img" aria-label=${this.label} @pointerdown=${this.look} @pointermove=${this.look} @pointerup=${() => (this._at = null)} @pointercancel=${() => (this._at = null)}>
        <svg viewBox="0 0 700 100" preserveAspectRatio="none" aria-hidden="true">
          <path class="grid" d="M0 0H700M0 50H700M0 100H700" />
          ${path ? svg`<path class="area" d=${`${path}H700V100H${x(points[0]!.at)}Z`} /><path class="line" d=${`${path}H700`} />` : ""}
        </svg>
        ${this._at === null ? "" : html`<span class="mark" style=${`left:${(((this._at - from) / span) * 100).toFixed(2)}%`}></span>`}
      </div>
      <div class="foot">${this._at === null ? html`<span>${days ? new Intl.DateTimeFormat(language, { day: "numeric", month: "short" }).format(from) : "A week ago"}</span><span>Now</span>` : html`<span>${said}</span><span>${chosen ? this.says(chosen.value) : "Not known"}</span>`}</div>`;
  }
}
