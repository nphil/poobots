/** The sheets behind the levels and the last 24 hours: emptying the drawer, the litter, and who was there. */
import { css, html, nothing } from "lit";
import type { TemplateResult } from "lit";
import { live } from "lit/directives/live.js";
import { renderIcon } from "lucent-ha";
import { toNumber } from "../core/hass.ts";
import type { Role } from "../core/roles.ts";
import type { CatConfig, Visit } from "../core/visits.ts";
import { ago, clock, duration, hopperWords, levels, plural } from "../core/words.ts";
import type { Page } from "../core/words.ts";
import { Part, shared } from "./base.ts";
import type { Point } from "./trend.ts";

/** A sheet that belongs to one page of the controller. */
abstract class Sheet extends Part {
  protected abstract readonly page: Page;

  protected get open(): boolean {
    return this.c.page === this.page;
  }

  protected sheet(heading: string, subheading: string, body: () => TemplateResult, footer?: () => TemplateResult): TemplateResult {
    return html`<poobot-lu-sheet engine="native" .history=${false} ?open=${this.open} heading=${heading} subheading=${subheading} @lu-close=${(event: Event) => { event.stopPropagation(); if (this.open) this.c.close(); }}>
      ${this.open && this.c.robot ? html`<div class="sheet">${body()}</div>` : nothing}
      ${this.open && this.c.robot && footer ? html`<div slot="footer" class="footer">${footer()}</div>` : nothing}
    </poobot-lu-sheet>`;
  }
}

/** A sheet with the past week of one level. */
abstract class LevelSheet extends Sheet {
  static properties = { ...Part.properties, _week: { state: true } };
  declare _week: Point[] | null;
  protected abstract readonly level: Role;
  private asked = false;

  constructor() {
    super();
    this._week = null;
  }

  protected updated(): void {
    if (!this.open) this.asked = false;
    else if (!this.asked) {
      this.asked = true;
      void this.c.trend(this.level).then((points) => (this._week = points), () => (this._week = []));
    }
  }

  protected week(label: string): TemplateResult | typeof nothing {
    if (this._week?.length === 0) return nothing;
    return html`<section><h3>Last 7 days</h3><poobot-trend .points=${this._week} .hass=${this.c.hass} label=${label}></poobot-trend></section>`;
  }
}

const footer = css`
  .footer { display: flex; flex-direction: column; gap: 10px; }
  .gauge { display: flex; flex-direction: column; gap: 10px; }
  .gauge > div { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
  .gauge strong { font-size: 34px; font-weight: 600; line-height: 1.1; font-variant-numeric: tabular-nums; }
`;

export class PoobotDrawerSheet extends LevelSheet {
  static styles = [
    shared,
    footer,
    css`
      ol { display: flex; flex-direction: column; gap: 4px; list-style: none; counter-reset: step; }
      li { display: flex; align-items: center; gap: 14px; min-height: 52px; padding: 8px 14px; border-radius: var(--lu-radius-row); background: var(--lu-tile); counter-increment: step; line-height: 1.35; }
      li::before { content: counter(step); flex: none; display: grid; place-items: center; width: 30px; height: 30px; border-radius: 50%; background: var(--lu-glass-raised); font-weight: 600; }
    `,
  ];
  protected readonly page = "drawer";
  protected readonly level = "wasteDrawer";

  protected render(): TemplateResult {
    const { c } = this;
    const { drawer } = c.robot ?? {};
    const level = c.robot && levels(c.robot)[0]!;
    const note = level?.note ? level.note.replace(/^./, (letter) => letter.toUpperCase()) : "";
    return this.sheet("Waste drawer", note, () => {
      const facts = [drawer!.top - (drawer!.percent ?? 0) >= 5 ? `Highest pile ${Math.round(drawer!.top)}%` : "", drawer!.cycles === null ? "" : `${plural(Math.round(drawer!.cycles), "clean")} since it was emptied`].filter(Boolean);
      return html`
        <section class="gauge ${drawer!.tone}">
          <div><strong>${drawer!.percent === null ? "Not known" : `${Math.round(drawer!.percent)}%`}</strong><span class="quiet">${facts.join(", ")}</span></div>
          <span class="bar"><i style=${`width:${drawer!.percent ?? 0}%`}></i>${level!.mark === null ? nothing : html`<b style=${`left:${level!.mark}%`}></b>`}</span>
        </section>
        <section><h3>Emptying it</h3><ol>
          <li>Pull the drawer out and change the bag</li>
          <li>Slide it back in, all the way</li>
          <li>Press the button below, so the robot knows</li>
        </ol></section>
        ${this.week("The drawer's level over the last week")}
      `;
    }, () => {
      const { ops, robot, found } = c;
      const busy = ops.pending("drawer");
      const cloud = found.preset === "litterrobot";
      return html`${this.problem("drawer")}
        ${robot!.canReset || busy ? (cloud ? html`<p class="quiet">Through the cloud this may start a clean.</p>` : nothing) : html`<p class="quiet">The robot has to stand still, with nobody near.</p>`}
        <poobot-lu-button fill kind="primary" icon="mdi:check" label=${busy ? "Telling the robot" : "Done, it is empty"} ?loading=${busy} ?disabled=${!robot!.canReset && !busy} @click=${() => void c.emptied()}></poobot-lu-button>`;
    });
  }
}

export class PoobotLitterSheet extends LevelSheet {
  static styles = [
    shared,
    footer,
    css`
      .tile { padding: 10px 16px; border-radius: var(--lu-radius-row); background: var(--lu-tile); }
      .hopper { display: flex; align-items: center; gap: 16px; padding-bottom: 6px; }
    `,
  ];
  protected readonly page = "litter";
  protected readonly level = "litterLevel";

  protected render(): TemplateResult {
    const { c } = this;
    const { litter, hopper } = c.robot ?? {};
    const says = !litter ? "" : litter.low ? "Low. Fill up to the line inside the globe" : "";
    return this.sheet("Litter", says, () => {
      const enabled = c.state("hopperEnabled");
      const isSwitch = enabled?.entity_id.startsWith("switch.");
      const amount = c.state("dispenseTime");
      const seconds = toNumber(amount?.state);
      return html`
        <section class="gauge ${litter!.low ? "warn" : "ok"}">
          <div><strong>${litter!.percent === null ? "Not known" : `${Math.round(litter!.percent)}%`}</strong><span class="quiet">in the globe</span></div>
          <span class="bar"><i style=${`width:${litter!.percent ?? 0}%`}></i></span>
        </section>
        ${enabled || c.state("hopperStatus")
          ? html`<section>
              <div class="hopper"><poobot-hopper .robot=${c.robot} .shell=${c.config.shell ?? "white"} .dark=${c.hass!.themes?.darkMode === true}></poobot-hopper><div><h3>LitterHopper</h3><p class="quiet">${isSwitch && enabled!.state === "off" ? "Switched off" : hopperWords(c.robot!).state}</p></div></div>
              <poobot-lu-setting heading="Top up by itself" detail="During a clean, when the globe runs low" ?busy=${c.ops.busy("hopperEnabled")} error=${c.ops.error("hopperEnabled")}>
                ${isSwitch ? html`<poobot-lu-switch label="Top up by itself" .checked=${live(c.ops.shown("hopperEnabled", enabled!.state) === "on")} ?disabled=${!c.known("hopperEnabled")} @lu-change=${(e: CustomEvent<{ value: boolean }>) => c.setSwitch("hopperEnabled", e.detail.value)}></poobot-lu-switch>` : nothing}
              </poobot-lu-setting>
              ${amount && seconds !== null
                ? html`<div class="tile"><poobot-lu-slider stack label="Amount to add by hand" unit="s" min=${Number(amount.attributes["min"] ?? 1)} max=${Number(amount.attributes["max"] ?? 20)} step=${Number(amount.attributes["step"] ?? 1)} .value=${live(c.ops.shown("dispenseTime", seconds))} @lu-change=${(e: CustomEvent<{ value: number }>) => c.setNumber("dispenseTime", e.detail.value)}></poobot-lu-slider></div>`
                : nothing}
            </section>`
          : nothing}
        ${this.week("The litter's level over the last week")}
      `;
    }, c.state("dispenseLitter") ? () => {
      const busy = c.ops.pending("dispense");
      return html`${this.problem("dispense", "dispenseTime")}
        ${c.robot!.canDispense || busy ? nothing : html`<p class="quiet">${hopper ? "The robot has to stand still, with nobody near." : "The hopper is not there."}</p>`}
        <poobot-lu-button fill icon="mdi:tray-arrow-down" label="Add litter now" ?loading=${busy} ?disabled=${!c.robot!.canDispense && !busy} @click=${() => c.addLitter()}></poobot-lu-button>`;
    } : undefined);
  }
}

const DAY_MS = 86_400_000;

export class PoobotVisitsSheet extends Sheet {
  static properties = { ...Part.properties, _all: { state: true } };
  static styles = [
    shared,
    css`
      .cat { display: flex; align-items: center; gap: 14px; --face: 48px; }
      .cat div { min-width: 0; }
      .cat strong { display: block; font-size: var(--lu-type-title); font-weight: 600; line-height: 1.25; overflow-wrap: anywhere; }
      .days { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 6px; }
      .day { display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 5px; height: 104px; font-size: var(--lu-type-caption); color: var(--lu-ink-2); font-variant-numeric: tabular-nums; }
      .day i { width: 100%; max-width: 34px; min-height: 3px; border-radius: 6px; background: var(--cat); }
      .day.now { color: var(--lu-ink); font-weight: 600; }
      .day:not(.now) i { opacity: 0.55; }
      .day.before { opacity: 0.6; }
      .day.before i { visibility: hidden; }
      .list { display: flex; flex-direction: column; }
      .row { display: grid; grid-template-columns: 12px minmax(0, 1fr) auto; align-items: center; gap: 12px; min-height: 48px; padding: 6px 4px; border-bottom: 1px solid var(--lu-track-off); }
      .row:last-of-type { border-bottom: 0; }
      .row i { width: 12px; height: 12px; border-radius: 50%; background: var(--cat); }
      .row span { font-variant-numeric: tabular-nums; }
      .row .quiet { text-align: end; }
    `,
  ];
  declare _all: boolean;
  protected readonly page = "visits";

  constructor() {
    super();
    this._all = false;
  }

  /** One cat's week: the visits of each day, and how the weight went. */
  private week(visits: Visit[], cat: CatConfig | null): TemplateResult {
    const { c } = this;
    const midnight = new Date(c.now).setHours(0, 0, 0, 0);
    const days = Array.from({ length: 7 }, (_, i) => {
      const from = new Date(midnight).setDate(new Date(midnight).getDate() - 6 + i);
      return { from, count: visits.filter((visit) => visit.at >= from && visit.at < from + DAY_MS).length, before: from + DAY_MS <= (c.diary?.since ?? Infinity) };
    });
    const most = Math.max(4, ...days.map((day) => day.count));
    const weekday = new Intl.DateTimeFormat(c.hass!.locale?.language ?? c.hass!.language, { weekday: "short" });
    const stays = visits.map((visit) => visit.seconds).filter((seconds) => seconds !== null).sort((a, b) => a - b);
    const usual = stays[Math.floor(stays.length / 2)];
    const picture = cat ? c.picture(cat) : "";
    const facts = [cat ? c.usualWeight(cat) : "", usual ? `usually stays ${duration(usual)}` : ""].filter(Boolean).join(", ");
    return html`<section style=${`--cat:${cat?.color ?? "var(--lu-ink-2)"}`}>
      ${cat ? html`<div class="cat"><span class="face">${picture ? html`<img src=${picture} alt="">` : renderIcon("mdi:cat")}</span><div><strong>${cat.name}</strong><span class="quiet">${facts}</span></div></div>` : html`<h3>Visits a day</h3>`}
      <div class="days">${days.map(({ from, count, before }) => html`<div class="day ${from === midnight ? "now" : ""} ${before ? "before" : ""}"><span>${count || ""}</span><i style=${`height:${(count / most) * 58}px`}></i><span>${weekday.format(from)}</span></div>`)}</div>
    </section>`;
  }

  protected render(): TemplateResult {
    const { c } = this;
    const visits = c.diary?.visits ?? [];
    const cats = c.cats;
    const last = visits.at(-1);
    const since = c.diary && c.now - c.diary.since < 6 * DAY_MS ? `counted since ${new Intl.DateTimeFormat(c.hass?.locale?.language ?? c.hass?.language, { weekday: "long" }).format(c.diary.since)}` : "";
    return this.sheet("Visits", last ? [`Last one ${ago(last.at, c.now)}`, since].filter(Boolean).join(", ") : "", () => {
      const latest = visits.toReversed().slice(0, this._all ? 100 : 8);
      const language = c.hass!.locale?.language ?? c.hass!.language;
      return html`
        ${cats.length ? cats.map((cat) => this.week(visits.filter((visit) => c.catOf(visit)?.name === cat.name), cat)) : this.week(visits, null)}
        ${latest.length
          ? html`<section><h3>Latest</h3><div class="list">
              ${latest.map((visit) => {
                const cat = c.catOf(visit);
                const today = c.now - visit.at < DAY_MS && new Date(visit.at).getDate() === new Date(c.now).getDate();
                return html`<div class="row" style=${`--cat:${cat?.color ?? "var(--lu-ink-3)"}`}><i></i><span>${today ? "" : `${new Intl.DateTimeFormat(language, { weekday: "short" }).format(visit.at)} `}${clock(visit.at, c.hass!)}${cat ? `, ${cat.name}` : cats.length ? ", not sure who" : ""}</span><span class="quiet">${[c.weightOf(visit), visit.seconds ? duration(visit.seconds) : ""].filter(Boolean).join(", ")}</span></div>`;
              })}
            </div>
            ${visits.length > latest.length ? html`<poobot-lu-button fill label=${`All ${visits.length} of this week`} @click=${() => (this._all = true)}></poobot-lu-button>` : nothing}</section>`
          : html`<p class="quiet">${c.diary ? "No visits yet. They appear here as soon as a cat was there." : "Looking up the last visits…"}</p>`}
      `;
    });
  }
}
