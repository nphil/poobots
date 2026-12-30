/** Everything about who used the box: one plain answer, the week as a map, and the visits of the chosen day, for everybody or for one cat. */
import { css, html, nothing } from "lit";
import type { PropertyValues, TemplateResult } from "lit";
import { live } from "lit/directives/live.js";
import { until } from "lit/directives/until.js";
import { renderIcon, showToast } from "lucent-ha";
import type { Cat, NamedBy, Visit } from "../core/diary.ts";
import { dayAfter, dayWeights, lastWeek, usualStay, weightTrend } from "../core/habits.ts";
import { clock, compare, duration, when } from "../core/words.ts";
import { shared } from "./base.ts";
import { WeekSheet } from "./sheets.ts";
import type { Mark } from "./week.ts";

const BY: Readonly<Record<NamedBy, string>> = {
  camera: "Recognised by the camera",
  entity: "Recognised by a sensor",
  automation: "Named by an automation",
  person: "Named by hand",
  weight: "Going by the weight",
};
const DAY_MS = 86_400_000;

export class PoobotVisitsSheet extends WeekSheet {
  static styles = [
    shared,
    css`
      .tabs { margin: -10px -4px -12px; padding-top: 10px; }
      .vet { margin-top: 6px; font-weight: 500; text-wrap: balance; }
      .sheet { gap: 20px; }
      .visits { display: grid; gap: 6px; }
      .visit { scroll-margin-top: 72px; border-radius: var(--lu-radius-row); background: var(--lu-tile); }
      .row { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 12px; width: 100%; min-height: 60px; padding: 8px 12px; border-radius: inherit; }
      .row strong { display: block; font-weight: 600; line-height: 1.3; font-variant-numeric: tabular-nums; }
      .turn { display: grid; color: var(--lu-ink-3); transition: rotate 180ms ease; }
      [aria-expanded="true"] .turn { rotate: 90deg; }
      .thumb { position: relative; display: grid; place-items: center; width: 44px; height: 44px; overflow: hidden; border-radius: 12px; background: #0e1116; color: #fff; }
      .thumb img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
      .thumb .icon { --lu-icon: 24px; position: relative; filter: drop-shadow(0 0 3px rgb(0 0 0 / 0.8)); }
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
  /** The visit to bring into view, once it is drawn. */
  private leadsTo = "";

  protected willUpdate(changed: PropertyValues): void {
    super.willUpdate(changed);
    const { wanted } = this.c;
    if (!this.open || !wanted) return;
    this.c.wanted = null;
    this._day = lastWeek(this.c.now).findLast((day) => day <= wanted.at) ?? null;
    this._picked = this.leadsTo = wanted.id;
  }

  protected updated(): void {
    const id = this.leadsTo;
    if (!id) return;
    this.leadsTo = "";
    // The sheet itself opens after this, and before that nothing in it can be scrolled.
    requestAnimationFrame(() => this.renderRoot.querySelector(`[data-visit="${id}"]`)?.scrollIntoView({ block: "start" }));
  }

  protected render(): TemplateResult {
    return this.sheet("Visits", "", () => {
      const { c } = this;
      const { cats, diary } = c;
      const cat = cats.find(({ id }) => id === c.cat);
      const visits = (diary?.visits ?? []).filter((visit) => !cat || visit.cat === cat.id);
      const tabs = [{ value: "", label: cats.length === 2 ? "Both" : "All" }, ...cats.map((one) => ({ value: one.id, label: one.name, color: one.color, icon: "mdi:cat", ...(c.picture(one) ? { picture: c.picture(one) } : {}) }))];
      return html`
        ${cats.length ? html`<div class="tabs"><poobot-lu-choice as="tab" label="Whose visits" .options=${tabs} .value=${live(cat?.id ?? "")} @lu-change=${(event: CustomEvent<{ value: string }>) => { this._picked = null; c.openVisits(event.detail.value || null); }}></poobot-lu-choice></div>` : nothing}
        ${this.answer(cat, visits)}
        ${this.map("visit", diary?.since, (diary?.visits ?? []).map((visit) => this.mark(visit, cat)))}
        ${this.list(this._day ?? this.today, visits, cat)}
        ${cat ? this.body(cat, visits) : nothing}
        ${diary && !diary.kept && c.canReport ? html`<poobot-lu-setting heading="Let a camera tell the cats apart"><poobot-lu-button label="Set up" @click=${() => c.setUpCats()}></poobot-lu-button></poobot-lu-setting>` : nothing}
      `;
    });
  }

  /** Taller for a longer stay, hollow until it was cleaned up. Any visit without a name may have been this cat's. */
  private mark(visit: Visit, one: Cat | undefined): Mark {
    const { c } = this;
    const look = `${visit.cleaned === null && c.robot!.used !== false ? "open" : ""} ${!one || visit.cat === one.id ? "" : visit.cat === null ? "maybe" : "other"}`;
    return { id: visit.id, at: visit.at, tall: (visit.seconds ?? 60) / 240, color: c.catOf(visit)?.color ?? "var(--lu-ink-2)", look };
  }

  // ---- One plain answer ---------------------------------------------------------------------------------------------------------------------

  private answer(cat: Cat | undefined, visits: readonly Visit[]): TemplateResult {
    const { c } = this;
    const { diary, cats } = c;
    if (!diary) return html`<section class="answer" aria-busy="true"><strong>Looking up the visits</strong></section>`;
    const { headline, detail, odd, vet } = compare((cat ? [cat] : cats).map(({ id, name }) => ({ name, use: c.use(id)! })), cat ? null : c.use()!, c.now);
    const last = visits.at(-1);
    return html`<section class="answer ${vet ? "bad" : "warn"}" role="status"><strong>${odd ? renderIcon("mdi:alert-circle-outline") : nothing}<span>${headline}</span></strong><span class="quiet">${detail || (last ? `Last one ${when(last.at, c.now, c.hass!)}` : "They appear here as soon as a cat was there")}</span>${vet ? html`<span class="vet">${vet}</span>` : nothing}</section>`;
  }

  // ---- The chosen day -----------------------------------------------------------------------------------------------------------------------

  private list(day: number, visits: readonly Visit[], cat: Cat | undefined): TemplateResult {
    const end = dayAfter(day);
    const those = visits.filter((visit) => visit.at >= day && visit.at < end).toReversed();
    const { diary } = this.c;
    const nobody = !diary ? "" : diary.since === null || day < diary.since ? "Nothing was recorded that day" : cat ? `${cat.name} was not there` : "Nobody was there";
    return html`<section><h3>${this.dayName(day)}</h3>${those.length ? html`<div class="visits">${those.map((visit) => this.visit(visit, cat))}</div>` : html`<p class="quiet">${nobody}</p>`}</section>`;
  }

  private visit(visit: Visit, one: Cat | undefined): TemplateResult {
    const { c } = this;
    const cat = c.catOf(visit);
    const kept = c.diary!.kept;
    // Nobody can say who it was days ago when there is nothing to look at.
    const asks = kept && !cat && c.cats.length > 0 && (visit.picture || visit.video || visit.at > c.now - DAY_MS);
    const open = asks || visit.id === this._picked;
    const face = cat && c.picture(cat);
    const facts = [one ? "" : cat?.name ?? (c.cats.length && !asks ? "Not sure who" : ""), visit.seconds ? duration(visit.seconds) : "", c.weighs(visit.weight)].filter(Boolean).join(", ");
    const inside = html`
      <span class="face" style=${`--cat:${cat?.color ?? "var(--lu-ink-3)"}`}>${face ? html`<img src=${face} alt="">` : renderIcon(cat ? "mdi:cat" : "mdi:help")}</span>
      <span><strong>${clock(visit.at, c.hass!)}</strong><span class="quiet">${facts}</span></span>
      <span class="end">${(visit.picture || visit.video) && !open ? html`<span class="thumb">${visit.picture ? html`<img alt="" src=${until(c.kept(visit, "picture").catch(() => nothing), nothing)}>` : nothing}${visit.video ? renderIcon("mdi:play") : nothing}</span>` : nothing}${kept && !asks ? html`<span class="turn">${renderIcon("mdi:chevron-right")}</span>` : nothing}</span>`;
    return html`<div class="visit" data-visit=${visit.id}>
      ${kept && !asks ? html`<button class="row" aria-expanded=${open ? "true" : "false"} @click=${() => (this._picked = open ? null : visit.id)}>${inside}</button>` : html`<div class="row">${inside}</div>`}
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
    const stay = usualStay(visits, now);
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
