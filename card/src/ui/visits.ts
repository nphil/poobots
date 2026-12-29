/** Everything about who used the box: one plain answer, the week as a map, and the visits of the chosen day, for everybody or for one cat. */
import { css, html, nothing } from "lit";
import type { PropertyValues, TemplateResult } from "lit";
import { live } from "lit/directives/live.js";
import { until } from "lit/directives/until.js";
import { renderIcon, showToast } from "lucent-ha";
import type { Cat, NamedBy, Visit } from "../core/diary.ts";
import { dayAfter, dayWeights, lastWeek, weightTrend } from "../core/habits.ts";
import { clock, compare, duration } from "../core/words.ts";
import { shared } from "./base.ts";
import { Sheet } from "./sheets.ts";
import type { Picked } from "./week.ts";

const BY: Readonly<Record<NamedBy, string>> = {
  camera: "Recognised by the camera",
  entity: "Recognised by a sensor",
  automation: "Named by an automation",
  person: "Named by hand",
  weight: "Going by the weight",
};
const DAY_MS = 86_400_000;

export class PoobotVisitsSheet extends Sheet {
  static properties = { ...Sheet.properties, _day: { state: true }, _visit: { state: true } };
  static styles = [
    shared,
    css`
      .tabs { margin: -10px -4px -12px; padding-top: 10px; }
      .answer { display: grid; gap: 2px; min-height: 52px; align-content: start; }
      .answer strong { display: flex; align-items: center; gap: 8px; font-size: 20px; font-weight: 600; line-height: 1.25; letter-spacing: -0.01em; overflow-wrap: anywhere; }
      .answer .icon { --lu-icon: 22px; color: var(--lu-warning); }
      .sheet { gap: 20px; }
      .visits { display: grid; gap: 6px; }
      .visit { border-radius: var(--lu-radius-row); background: var(--lu-tile); }
      .row { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 12px; width: 100%; min-height: 60px; padding: 8px 12px; border-radius: inherit; }
      .row strong { display: block; font-weight: 600; line-height: 1.3; font-variant-numeric: tabular-nums; }
      .turn { display: grid; --lu-icon: 20px; color: var(--lu-ink-3); transition: rotate 180ms ease; }
      [aria-expanded="true"] .turn { rotate: 90deg; }
      .thumb { position: relative; display: grid; place-items: center; width: 44px; height: 44px; overflow: hidden; border-radius: 12px; background: #0e1116; color: #fff; --lu-icon: 22px; }
      .thumb img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
      .thumb .icon { position: relative; filter: drop-shadow(0 0 3px rgb(0 0 0 / 0.8)); }
      .end { display: flex; align-items: center; gap: 8px; }
      .more { display: grid; gap: 10px; padding: 0 12px 12px; }
      .facts { display: grid; gap: 0; }
      .fact { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; min-height: 40px; padding: 8px 0; }
      .fact + .fact { border-top: 1px solid var(--lu-track-off); }
      .fact dd { text-align: end; font-variant-numeric: tabular-nums; }
      @media (hover: hover) and (pointer: fine) { button.row:hover { background: var(--lu-material-hover-wash); } }
      @media (prefers-reduced-motion: reduce) { .turn { transition: none; } }
    `,
  ];
  protected readonly page = "visits";
  /** The chosen day, or null for today. */
  declare _day: number | null;
  /** The visit that is unfolded. */
  declare _visit: string | null;
  private was = false;

  constructor() {
    super();
    this._day = null;
    this._visit = null;
  }

  protected willUpdate(changed: PropertyValues): void {
    super.willUpdate(changed);
    // It always opens on today.
    if (this.open !== this.was) {
      this.was = this.open;
      this._day = this._visit = null;
    }
  }

  protected render(): TemplateResult {
    return this.sheet("Visits", "", () => {
      const { c } = this;
      const { cats, diary } = c;
      const cat = cats.find(({ id }) => id === c.cat);
      const visits = (diary?.visits ?? []).filter((visit) => !cat || visit.cat === cat.id);
      const tabs = [{ value: "", label: cats.length === 2 ? "Both" : "All" }, ...cats.map((one) => ({ value: one.id, label: one.name, color: one.color, icon: "mdi:cat", ...(c.picture(one) ? { picture: c.picture(one) } : {}) }))];
      const today = lastWeek(c.now).at(-1)!;
      const day = this._day ?? today;
      return html`
        ${cats.length ? html`<div class="tabs"><poobot-lu-choice as="tab" label="Whose visits" .options=${tabs} .value=${live(cat?.id ?? "")} @lu-change=${(event: CustomEvent<{ value: string }>) => { this._visit = null; c.openVisits(event.detail.value || null); }}></poobot-lu-choice></div>` : nothing}
        ${this.answer(cat, visits)}
        <poobot-week .c=${c} .cat=${cat?.id ?? null} .day=${day} .visit=${this._visit} @pick=${(event: CustomEvent<Picked>) => { this._day = event.detail.day; this._visit = event.detail.visit; }}></poobot-week>
        ${this.list(day, today, visits, cat)}
        ${cat ? this.body(cat, visits) : nothing}
        ${diary && !diary.kept && c.canReport ? html`<poobot-lu-setting heading="Let a camera tell the cats apart"><poobot-lu-button label="Set up" @click=${() => c.setUpCats()}></poobot-lu-button></poobot-lu-setting>` : nothing}
      `;
    });
  }

  // ---- One plain answer ---------------------------------------------------------------------------------------------------------------------

  private answer(cat: Cat | undefined, visits: readonly Visit[]): TemplateResult {
    const { c } = this;
    const { diary, cats } = c;
    if (!diary) return html`<section class="answer" aria-busy="true"><strong>Looking up the visits</strong></section>`;
    const habits = c.habits!;
    const { headline, detail, odd } = compare((cat ? [cat] : cats).map(({ id, name }) => ({ name, habit: habits.cats[id]! })), cat ? null : habits.all, c.now);
    const last = visits.at(-1);
    return html`<section class="answer" role="status"><strong>${odd ? renderIcon("mdi:alert-circle-outline") : nothing}<span>${headline}</span></strong><span class="quiet">${detail || (last ? `Last one ${this.when(last.at)}` : "They appear here as soon as a cat was there")}</span></section>`;
  }

  /** "3:37 PM", or with the day when it was not today. */
  private when(at: number): string {
    const { hass, now } = this.c;
    const time = clock(at, hass!);
    return at >= new Date(now).setHours(0, 0, 0, 0) ? time : `${new Intl.DateTimeFormat(hass!.locale?.language ?? hass!.language, { weekday: "long" }).format(at)}, ${time}`;
  }

  // ---- The chosen day -----------------------------------------------------------------------------------------------------------------------

  private list(day: number, today: number, visits: readonly Visit[], cat: Cat | undefined): TemplateResult {
    const { c } = this;
    const end = dayAfter(day);
    const those = visits.filter((visit) => visit.at >= day && visit.at < end).toReversed();
    const heading = day === today ? "Today" : new Intl.DateTimeFormat(c.hass!.locale?.language ?? c.hass!.language, { weekday: "long", day: "numeric", month: "short" }).format(day);
    const { diary } = c;
    const nobody = !diary ? "" : diary.since === null || day < diary.since ? "Nothing was recorded that day" : cat ? `${cat.name} was not there` : "Nobody was there";
    return html`<section><h3>${heading}</h3>${those.length ? html`<div class="visits">${those.map((visit) => this.visit(visit, cat))}</div>` : html`<p class="quiet">${nobody}</p>`}</section>`;
  }

  private visit(visit: Visit, one: Cat | undefined): TemplateResult {
    const { c } = this;
    const cat = c.catOf(visit);
    const kept = c.diary!.kept;
    // Nobody can say who it was days ago when there is nothing to look at.
    const asks = kept && !cat && c.cats.length > 0 && (visit.picture || visit.video || visit.at > c.now - DAY_MS);
    const open = asks || visit.id === this._visit;
    const face = cat && c.picture(cat);
    const facts = [one ? "" : cat?.name ?? (c.cats.length && !asks ? "Not sure who" : ""), visit.seconds ? duration(visit.seconds) : "", c.weighs(visit.weight)].filter(Boolean).join(", ");
    const inside = html`
      <span class="face" style=${`--cat:${cat?.color ?? "var(--lu-ink-3)"}`}>${face ? html`<img src=${face} alt="">` : renderIcon(cat ? "mdi:cat" : "mdi:help")}</span>
      <span><strong>${clock(visit.at, c.hass!)}</strong><span class="quiet">${facts}</span></span>
      <span class="end">${(visit.picture || visit.video) && !open ? html`<span class="thumb">${visit.picture ? html`<img alt="" src=${until(c.kept(visit, "picture").catch(() => nothing), nothing)}>` : nothing}${visit.video ? renderIcon("mdi:play") : nothing}</span>` : nothing}${kept && !asks ? html`<span class="turn">${renderIcon("mdi:chevron-right")}</span>` : nothing}</span>`;
    return html`<div class="visit">
      ${kept && !asks ? html`<button class="row" aria-expanded=${open ? "true" : "false"} @click=${() => (this._visit = open ? null : visit.id)}>${inside}</button>` : html`<div class="row">${inside}</div>`}
      ${open ? html`<div class="more">
        ${visit.picture || visit.video ? html`<poobot-clip .c=${c} .visit=${visit} label=${`${cat?.name ?? "A cat"} in the box`}></poobot-clip>` : nothing}
        ${c.cats.length ? this.who(visit) : nothing}
      </div>` : nothing}
    </div>`;
  }

  /** Who it was, and the way to put it right. */
  private who(visit: Visit): TemplateResult {
    const { c } = this;
    const key = `name ${visit.id}`;
    const options = [...c.cats.map((cat) => ({ value: cat.id, label: cat.name, color: cat.color, icon: "mdi:cat", ...(c.picture(cat) ? { picture: c.picture(cat) } : {}) })), { value: "nobody", label: "No cat" }];
    return html`<span class="quiet">${visit.cat === null ? "Who was it?" : BY[visit.by ?? "weight"]}</span>
      <poobot-lu-choice label="Who was it?" .options=${options} .value=${live(String(c.ops.shown(key, visit.cat ?? "")))} ?busy=${c.ops.pending(key)} @lu-change=${(event: CustomEvent<{ value: string }>) => void this.name(visit, event.detail.value)}></poobot-lu-choice>
      ${this.problem(key)}`;
  }

  private async name(visit: Visit, cat: string): Promise<void> {
    const { c } = this;
    const before = visit.cat;
    await c.nameVisit(visit, cat);
    if (cat !== "nobody" || c.ops.error(`name ${visit.id}`)) return;
    // From inside the sheet, or the toast lies under it and nobody can press Undo.
    showToast(this.renderRoot.querySelector(".sheet")!, { message: "Not counted as a visit", actionLabel: "Undo", onAction: () => void c.nameVisit(visit, before) });
  }

  // ---- One cat's body -----------------------------------------------------------------------------------------------------------------------

  private body(cat: Cat, visits: readonly Visit[]): TemplateResult | typeof nothing {
    const { c } = this;
    const { diary, now } = c;
    if (!diary) return nothing;
    const { stay } = this.c.habits!.cats[cat.id]!;
    const days = diary.weights[cat.id] ?? dayWeights(visits);
    const trend = weightTrend(days, now);
    const change = !trend?.weeks ? "" : trend.notable ? `${c.weighs(Math.abs(trend.change))} ${trend.change < 0 ? "less" : "more"} than ${trend.weeks} weeks ago` : `steady for ${trend.weeks} weeks`;
    const span = days.length < 5 ? 0 : Math.max(7, Math.min(90, Math.ceil((now - days[0]![0]) / DAY_MS)));
    const drawn = days.filter(([day]) => day >= now - span * DAY_MS).map(([at, value]) => ({ at, value }));
    const middle = drawn.length ? (Math.min(...drawn.map(({ value }) => value)) + Math.max(...drawn.map(({ value }) => value))) / 2 : 0;
    const reach = Math.max(1, ...drawn.map(({ value }) => Math.abs(value - middle) * 1.15));
    if (!stay && !trend) return nothing;
    return html`<section>
      <dl class="facts">
        ${stay ? html`<div class="fact"><dt>Usual stay</dt><dd>${duration(stay)}</dd></div>` : nothing}
        ${trend ? html`<div class="fact"><dt>Weight</dt><dd>${c.weighs(trend.now)}${change ? html`<br><span class="quiet">${change}</span>` : nothing}</dd></div>` : nothing}
      </dl>
      ${span ? html`<poobot-trend .points=${drawn} .hass=${c.hass} .days=${span} .range=${[middle - reach, middle + reach]} .says=${(value: number) => c.weighs(value)} label=${`${cat.name}'s weight`}></poobot-trend>` : nothing}
    </section>`;
  }
}
