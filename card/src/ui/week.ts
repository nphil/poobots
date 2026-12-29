/** The week as a map: a line for each day, a mark for each visit where it happened, taller for a longer stay, hollow until it was cleaned up. A tap picks a day or a
 *  visit, a finger along a day goes through its visits. Another cat's marks fade, those of nobody knows whom stay pale, nothing moves. */
import { css, html, nothing } from "lit";
import type { TemplateResult } from "lit";
import type { Visit } from "../core/diary.ts";
import { dayAfter, lastWeek } from "../core/habits.ts";
import { plural } from "../core/words.ts";
import { Part, shared } from "./base.ts";

export interface Picked {
  day: number;
  visit: string | null;
}

/** Marks closer than this, in percent of a day, are drawn side by side. */
const APART = 1.7;
/** Where the first and the last mark of a day may stand, in percent. */
const FIRST = 1.5;
const LAST = 98.5;
/** A tap further from every mark than this means the day. */
const NEAR_PX = 26;
/** A finger that moved this far sideways goes through the visits. */
const SLOP_PX = 8;

/** Where the marks of a day stand, in percent: where they belong, and visits within minutes side by side around their middle. None stands after `last`. */
export function spread(at: readonly number[], last = LAST): number[] {
  // Each mark minus the room of those before it must never go back. Those that do share their mean (pool adjacent violators).
  const groups: Array<{ sum: number; n: number }> = [];
  at.forEach((place, i) => {
    let group = { sum: place - i * APART, n: 1 };
    for (let before = groups.at(-1); before && before.sum / before.n > group.sum / group.n; before = groups.at(-1)) {
      group = { sum: before.sum + group.sum, n: before.n + group.n };
      groups.pop();
    }
    groups.push(group);
  });
  const out = groups.flatMap(({ sum, n }) => Array.from({ length: n }, () => sum / n)).map((place, i) => Math.max(place + i * APART, FIRST + i * APART));
  for (let i = out.length - 1, limit = Math.max(last, FIRST + i * APART); i >= 0; i--, limit -= APART) out[i] = Math.min(out[i]!, limit);
  return out;
}

export class PoobotWeek extends Part {
  static properties = { ...Part.properties, cat: { type: String }, day: { type: Number }, visit: { type: String } };
  static styles = [
    shared,
    css`
      /* The ring keeps marks apart that overlap on a busy day. */
      :host { --ring: 0 0 0 1px var(--lu-reading); user-select: none; -webkit-user-select: none; }
      .day { display: grid; grid-template-columns: max(46px, 3.2em) minmax(0, 1fr) max(30px, 2em); align-items: center; width: calc(100% + 16px); min-height: 40px; margin-inline: -8px; padding: 0 8px; border-radius: var(--lu-radius-control); touch-action: pan-y; font-size: var(--lu-type-label); font-variant-numeric: tabular-nums; }
      .day[aria-pressed="true"] { background: var(--lu-glass-raised); box-shadow: inset 0 0 0 1px var(--lu-edge); font-weight: 600; }
      .day > span:first-child, .day > span:last-child { color: var(--lu-ink-2); }
      .day[aria-pressed="true"] > span { color: var(--lu-ink); }
      .day > span:last-child { text-align: end; }
      .track { position: relative; height: 26px; }
      .line { position: absolute; inset: 12px 0 auto; height: 2px; border-radius: 1px; background: var(--lu-track-off); }
      .unknown .line { opacity: 0.35; }
      .mark { position: absolute; top: 50%; width: 6px; margin-left: -3px; translate: 0 -50%; border-radius: 3px; background: var(--cat); box-shadow: var(--ring); transition: opacity 200ms ease; }
      .mark.open { background: color-mix(in srgb, var(--cat) 16%, transparent); box-shadow: inset 0 0 0 2px var(--cat), var(--ring); }
      .mark.other { opacity: 0; }
      .mark.maybe { opacity: 0.35; }
      .mark.picked { outline: 2px solid var(--lu-ink); outline-offset: 2px; }
      .hours { position: relative; height: 18px; margin: 2px max(30px, 2em) 0 max(46px, 3.2em); color: var(--lu-ink-2); font-size: var(--lu-type-label); line-height: 18px; }
      .hours span { position: absolute; translate: -50% 0; font-size: var(--lu-type-caption); white-space: nowrap; }
      @media (hover: hover) and (pointer: fine) { .day:not([aria-pressed="true"]):hover { background: var(--lu-material-hover-wash); } }
      @media (prefers-reduced-motion: reduce) { .mark { transition: none; } }
    `,
  ];
  /** Only this cat's visits, or everybody's. */
  declare cat: string | null;
  declare day: number;
  declare visit: string | null;
  private from: number | null = null;
  private dragged = false;

  constructor() {
    super();
    this.cat = null;
    this.day = 0;
    this.visit = null;
  }

  private visitsOf(day: number): Visit[] {
    const until = dayAfter(day);
    return (this.c.diary?.visits ?? []).filter((visit) => visit.at >= day && visit.at < until);
  }

  private pick(picked: Picked): void {
    if (picked.day !== this.day || picked.visit !== this.visit) this.dispatchEvent(new CustomEvent<Picked>("pick", { detail: picked }));
  }

  /** The visit nearest to a place on the line, or none when `within` says how near it must be. */
  private near(row: HTMLElement, x: number, within = Infinity): string | null {
    const [best] = [...row.querySelectorAll<HTMLElement>(".mark:not(.other, .maybe)")].map((mark) => {
      const { left, width } = mark.getBoundingClientRect();
      return { id: mark.dataset["id"]!, off: Math.abs(left + width / 2 - x) };
    }).sort((one, other) => one.off - other.off);
    return best && best.off <= within ? best.id : null;
  }

  private down = (event: PointerEvent): void => {
    this.from = event.clientX;
    this.dragged = false;
  };

  private move(event: PointerEvent, day: number): void {
    if (this.from === null || (!this.dragged && Math.abs(event.clientX - this.from) < SLOP_PX)) return;
    const row = event.currentTarget as HTMLElement;
    if (!this.dragged) row.setPointerCapture(event.pointerId);
    this.dragged = true;
    this.pick({ day, visit: this.near(row, event.clientX) });
  }

  private up = (): void => {
    this.from = null;
  };

  private tap(event: MouseEvent, day: number): void {
    // The click that ends a drag is no tap. A key press has no place.
    if (this.dragged) this.dragged = false;
    else this.pick({ day, visit: event.detail ? this.near(event.currentTarget as HTMLElement, event.clientX, NEAR_PX) : null });
  }

  protected render(): TemplateResult | typeof nothing {
    const { c } = this;
    if (!c.hass) return nothing;
    const language = c.hass.locale?.language ?? c.hass.language;
    const weekday = new Intl.DateTimeFormat(language, { weekday: "short" });
    const long = new Intl.DateTimeFormat(language, { weekday: "long" });
    const hour = new Intl.DateTimeFormat(language, { hour: "numeric", ...(c.hass.locale?.time_format === "24" ? { hour12: false } : {}) });
    const days = lastWeek(c.now);
    const today = days.at(-1)!;
    return html`${days.map((day) => {
        const until = dayAfter(day);
        const visits = this.visitsOf(day);
        const end = day === today ? ((c.now - day) / (until - day)) * 100 : 100;
        const places = spread(visits.map((visit) => ((visit.at - day) / (until - day)) * 100), Math.min(LAST, end));
        const count = visits.filter((visit) => this.cat === null || visit.cat === this.cat).length;
        // Any visit without a name may have been this cat's.
        const maybe = this.cat === null ? 0 : visits.filter((visit) => visit.cat === null).length;
        const since = c.diary?.since ?? Infinity;
        // Nobody knows what happened before the diary began, so a day without a visit is not a day with none.
        const known = count > 0 || (since <= day && maybe === 0);
        return html`<button class="day ${until <= since ? "unknown" : ""}" aria-pressed=${day === this.day ? "true" : "false"} aria-label=${`${long.format(day)}, ${known ? plural(count, "visit") : maybe ? "" : "nothing recorded"}${maybe ? ` ${plural(maybe, "visit")} of a cat nobody recognised` : ""}`}
          @pointerdown=${this.down} @pointermove=${(event: PointerEvent) => this.move(event, day)} @pointerup=${this.up} @pointercancel=${this.up} @click=${(event: MouseEvent) => this.tap(event, day)}>
          <span>${weekday.format(day)}</span>
          <span class="track"><span class="line" style=${`right:${(100 - end).toFixed(1)}%`}></span>
            ${visits.map((visit, i) => html`<i class="mark ${visit.cleaned === null && c.robot?.used !== false ? "open" : ""} ${this.cat === null || visit.cat === this.cat ? "" : visit.cat === null ? "maybe" : "other"} ${visit.id === this.visit ? "picked" : ""}" data-id=${visit.id}
              style=${`left:${places[i]!.toFixed(2)}%;height:${(10 + 14 * Math.min(1, (visit.seconds ?? 60) / 240)).toFixed(0)}px;--cat:${c.catOf(visit)?.color ?? "var(--lu-ink-2)"}`}></i>`)}
          </span>
          <span>${known ? `${count}${maybe ? "+" : ""}` : ""}</span>
        </button>`;
      })}
      <div class="hours" aria-hidden="true">${[0.25, 0.5, 0.75].map((share) => html`<span style=${`left:${share * 100}%`}>${hour.format(today + share * (dayAfter(today) - today))}</span>`)}</div>`;
  }
}
