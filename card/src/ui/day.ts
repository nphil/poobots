/** The last 24 hours: every visit as a mark in the cat's colour, taller for a longer stay, hollow until it was cleaned up. A finger on it looks a visit up. */
import { css, html, nothing } from "lit";
import type { TemplateResult } from "lit";
import { renderIcon } from "lucent-ha";
import type { Visit } from "../core/diary.ts";
import { clock, duration, plural, unusual } from "../core/words.ts";
import { Part, shared } from "./base.ts";

const DAY_MS = 86_400_000;
const SIX_HOURS_MS = DAY_MS / 4;
/** After looking a visit up, the line below goes back to the latest one. */
const LOOK_MS = 8_000;

export class PoobotDay extends Part {
  static properties = { ...Part.properties, _chosen: { state: true } };
  static styles = [
    shared,
    css`
      :host { display: flex; flex-direction: column; gap: 10px; }
      header { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 40px; }
      header button { display: inline-flex; align-items: center; gap: 2px; min-height: 40px; margin-inline-end: -6px; padding: 0 6px; border-radius: var(--lu-radius-control); color: var(--lu-ink-2); font-size: var(--lu-type-label); }
      .track { position: relative; height: 66px; margin-inline: 4px; touch-action: pan-y; cursor: pointer; user-select: none; -webkit-user-select: none; }
      .track:focus-visible { outline: 2px solid var(--lu-focus); outline-offset: 6px; border-radius: 8px; }
      .axis { position: absolute; inset: 42px 0 auto; height: 2px; border-radius: 1px; background: var(--lu-track-off); }
      .hour { position: absolute; top: 47px; translate: -50% 0; color: var(--lu-ink-2); font-size: var(--lu-type-caption); line-height: 18px; white-space: nowrap; }
      .hour::before { content: ""; position: absolute; left: 50%; top: -9px; width: 2px; height: 8px; margin-left: -1px; border-radius: 1px; background: var(--lu-track-off); }
      .visit { position: absolute; bottom: 25px; width: 10px; margin-left: -5px; border-radius: 5px; background: var(--cat); transition: opacity 160ms ease; }
      .visit.open { background: color-mix(in srgb, var(--cat) 16%, transparent); box-shadow: inset 0 0 0 2px var(--cat); }
      .looking .visit:not(.chosen) { opacity: 0.35; }
      .chosen::after { content: ""; position: absolute; left: 50%; bottom: -6px; width: 6px; height: 6px; margin-left: -3px; border-radius: 50%; background: var(--lu-ink); }
      .told { display: flex; align-items: center; gap: 8px; min-height: 24px; font-size: var(--lu-type-label); line-height: 1.4; font-variant-numeric: tabular-nums; }
      .told span { min-width: 0; overflow-wrap: anywhere; }
      .told i { flex: none; width: 10px; height: 10px; border-radius: 50%; background: var(--cat); }
      .cats { display: grid; grid-template-columns: repeat(auto-fit, minmax(156px, 1fr)); gap: 8px; }
      .cat { display: flex; align-items: center; gap: 12px; min-width: 0; min-height: 60px; padding: 8px 12px; border-radius: var(--lu-radius-row); background: var(--lu-tile); }
      .cat div { min-width: 0; overflow-wrap: anywhere; }
      .cat strong { display: flex; align-items: center; gap: 6px; font-weight: 600; line-height: 1.3; }
      .odd { --lu-icon: 18px; color: var(--lu-warning); }
      .odd.bad { color: var(--lu-danger); }
      @media (hover: hover) and (pointer: fine) { header button:hover, .cat:hover { background: var(--lu-material-hover-wash); } .cat:hover { background: var(--lu-glass-raised); } }
    `,
  ];
  declare _chosen: number | null;
  private back = 0;

  constructor() {
    super();
    this._chosen = null;
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    clearTimeout(this.back);
  }

  private get visits(): Visit[] {
    return (this.c.diary?.visits ?? []).filter((visit) => visit.at > this.c.now - DAY_MS && visit.at <= this.c.now);
  }

  private look = (event: PointerEvent): void => {
    const track = event.currentTarget as HTMLElement;
    if (event.type === "pointerdown") track.setPointerCapture(event.pointerId);
    else if (!track.hasPointerCapture(event.pointerId)) return;
    const { left, width } = track.getBoundingClientRect();
    const at = this.c.now - DAY_MS + ((event.clientX - left) / width) * DAY_MS;
    const near = this.visits.reduce<Visit | null>((best, visit) => (best && Math.abs(best.at - at) <= Math.abs(visit.at - at) ? best : visit), null);
    this.choose(near?.at ?? null);
  };

  private choose(at: number | null): void {
    this._chosen = at;
    clearTimeout(this.back);
    this.back = window.setTimeout(() => (this._chosen = null), LOOK_MS);
  }

  private step = (event: KeyboardEvent): void => {
    const by = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    const { visits } = this;
    if (!by || !visits.length) return;
    event.preventDefault();
    const now = this._chosen === null ? visits.length - 1 : visits.findIndex((visit) => visit.at === this._chosen);
    this.choose(visits[Math.max(0, Math.min(visits.length - 1, this._chosen === null ? now : now + by))]!.at);
  };

  private tell(visit: Visit): string {
    const { c } = this;
    const cat = c.catOf(visit);
    return [clock(visit.at, c.hass!), cat?.name ?? (c.cats.length ? "not sure who" : ""), c.weighs(visit.weight), visit.seconds ? duration(visit.seconds) : ""].filter(Boolean).join(", ");
  }

  protected render(): TemplateResult | typeof nothing {
    const { c, visits } = this;
    if (!c.countsVisits || !c.robot) return nothing;
    const { cats } = c;
    const left = (at: number): number => ((at - (c.now - DAY_MS)) / DAY_MS) * 100;
    const shown = visits.find((visit) => visit.at === this._chosen) ?? visits.at(-1);
    const told = shown ? this.tell(shown) : c.diary ? "Nobody in the last 24 hours" : "";
    const midnight = new Date(c.now).setHours(0, 0, 0, 0);
    const hours = [-3, -2, -1, 0, 1, 2, 3].map((i) => midnight + i * SIX_HOURS_MS).filter((at) => left(at) > 5 && left(at) < 95);
    const alert = (bad = false): unknown => renderIcon("mdi:alert-circle-outline", `icon odd ${bad ? "bad" : ""}`);
    const uses = new Map(cats.map((cat) => [cat.id, c.use(cat.id)]));
    const odd = new Map(cats.map((cat) => [cat.id, unusual(uses.get(cat.id), c.now)]));
    // Where nobody knows whose visits they were, all of them together may still be unusual.
    const together = [...odd.values()].some(Boolean) ? "" : unusual(c.use(), c.now);
    return html`
      <header><h3>Last 24 hours</h3><button aria-label=${c.diary ? together || nothing : "Visits"} @click=${() => c.openVisits(null)}>${together ? alert() : nothing}${c.diary ? plural(visits.length, "visit") : nothing}${renderIcon("mdi:chevron-right")}</button></header>
      <div class="track ${this._chosen === null ? "" : "looking"}" role="slider" tabindex="0" aria-label="Visits in the last 24 hours" aria-valuemin="0" aria-valuemax=${visits.length} aria-valuenow=${shown ? visits.indexOf(shown) + 1 : 0} aria-valuetext=${told}
        @pointerdown=${this.look} @pointermove=${this.look} @keydown=${this.step}>
        <span class="axis"></span>
        ${hours.map((at) => html`<span class="hour" style=${`left:${left(at).toFixed(2)}%`}>${new Intl.DateTimeFormat(c.hass!.locale?.language ?? c.hass!.language, { hour: "numeric", ...(c.hass!.locale?.time_format === "24" ? { hour12: false } : {}) }).format(at)}</span>`)}
        ${visits.map((visit) => {
          const height = 13 + 17 * Math.min(1, (visit.seconds ?? 60) / 240);
          const open = c.robot!.used !== false && visit.cleaned === null;
          return html`<span class="visit ${open ? "open" : ""} ${visit === shown && this._chosen !== null ? "chosen" : ""}" style=${`left:${left(visit.at).toFixed(2)}%;height:${height.toFixed(0)}px;--cat:${c.catOf(visit)?.color ?? "var(--lu-ink-2)"}`}></span>`;
        })}
      </div>
      <p class="told" style=${`--cat:${(shown && c.catOf(shown)?.color) ?? "var(--lu-ink-2)"}`}>${shown ? html`<i></i>` : nothing}<span>${told}</span></p>
      ${cats.length
        ? html`<div class="cats">
            ${cats.map((cat) => {
              const count = visits.filter((visit) => visit.cat === cat.id).length;
              const picture = c.picture(cat);
              return html`<button class="cat" style=${`--cat:${cat.color}`} @click=${() => c.openVisits(cat.id)}>
                <span class="face">${picture ? html`<img src=${picture} alt="" loading="lazy">` : renderIcon("mdi:cat")}</span>
                <div><strong>${cat.name}${odd.get(cat.id) ? alert(uses.get(cat.id)?.alarm != null) : nothing}</strong><span class="quiet">${odd.get(cat.id) || [c.diary ? plural(count, "visit") : "", c.weighs(cat.weight)].filter(Boolean).join(", ")}</span></div>
              </button>`;
            })}
          </div>`
        : nothing}
    `;
  }
}
