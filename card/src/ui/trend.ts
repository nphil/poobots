/** How a level went over the last week. A finger on it reads a moment. */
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

export class PoobotTrend extends LitElement {
  static properties = { points: { attribute: false }, hass: { attribute: false }, label: { type: String }, _at: { state: true } };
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
  declare _at: number | null;

  constructor() {
    super();
    this.points = null;
    this.label = "";
    this._at = null;
  }

  private look = (event: PointerEvent): void => {
    const plot = event.currentTarget as HTMLElement;
    if (event.type === "pointerdown") plot.setPointerCapture(event.pointerId);
    else if (!plot.hasPointerCapture(event.pointerId)) return;
    const { left, width } = plot.getBoundingClientRect();
    this._at = Date.now() - WEEK_MS + Math.max(0, Math.min(1, (event.clientX - left) / width)) * WEEK_MS;
  };

  protected render(): TemplateResult {
    const now = Date.now();
    const from = now - WEEK_MS;
    const points = this.points ?? [];
    const x = (at: number): number => Math.max(0, ((at - from) / WEEK_MS) * 700);
    // A level stays as it is until the robot measures again, so the line has steps.
    const path = points.map(({ at, value }, i) => `${i ? `H${x(at).toFixed(1)}V` : `M${x(at).toFixed(1)} `}${(100 - Math.max(0, Math.min(100, value))).toFixed(1)}`).join("");
    const chosen = this._at === null ? undefined : points.findLast((point) => point.at <= this._at!);
    const language = this.hass?.locale?.language ?? this.hass?.language;
    const said = this._at === null ? "" : `${new Intl.DateTimeFormat(language, { weekday: "long" }).format(this._at)}, ${clock(this._at, this.hass)}`;
    return html`<div class="plot" role="img" aria-label=${this.label} @pointerdown=${this.look} @pointermove=${this.look} @pointerup=${() => (this._at = null)} @pointercancel=${() => (this._at = null)}>
        <svg viewBox="0 0 700 100" preserveAspectRatio="none" aria-hidden="true">
          <path class="grid" d="M0 0H700M0 50H700M0 100H700" />
          ${path ? svg`<path class="area" d=${`${path}H700V100H${x(points[0]!.at).toFixed(1)}Z`} /><path class="line" d=${`${path}H700`} />` : ""}
        </svg>
        ${this._at === null ? "" : html`<span class="mark" style=${`left:${(((this._at - from) / WEEK_MS) * 100).toFixed(2)}%`}></span>`}
      </div>
      <div class="foot">${this._at === null ? html`<span>A week ago</span><span>Now</span>` : html`<span>${said}</span><span>${chosen ? `${Math.round(chosen.value)}%` : "Not known"}</span>`}</div>`;
  }
}
