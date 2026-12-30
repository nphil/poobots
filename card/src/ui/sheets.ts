/** The sheets behind the levels: emptying the drawer, and the litter. */
import { css, html, nothing } from "lit";
import type { PropertyValues, TemplateResult } from "lit";
import { live } from "lit/directives/live.js";
import { lastWeek } from "../core/habits.ts";
import { toNumber } from "../core/hass.ts";
import type { Role } from "../core/roles.ts";
import { hopperWords, levels, plural } from "../core/words.ts";
import type { Page } from "../core/words.ts";
import { Part, shared } from "./base.ts";
import type { Point } from "./trend.ts";
import type { Mark, Picked } from "./week.ts";

/** A sheet that belongs to one page of the controller. */
export abstract class Sheet extends Part {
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

/** A sheet about the week, one day of it and one thing that happened. */
export abstract class WeekSheet extends Sheet {
  static properties = { ...Sheet.properties, _day: { state: true }, _picked: { state: true } };
  /** The chosen day, or null for today. */
  declare _day: number | null;
  /** The one that stands out in the map and in the list. */
  declare _picked: string | null;
  private was = false;

  constructor() {
    super();
    this._day = null;
    this._picked = null;
  }

  protected willUpdate(changed: PropertyValues): void {
    super.willUpdate(changed);
    // It always opens on today.
    if (this.open !== this.was) {
      this.was = this.open;
      this._day = this._picked = null;
    }
  }

  protected get today(): number {
    return lastWeek(this.c.now).at(-1)!;
  }

  protected map(noun: string, since: number | null | undefined, marks: readonly Mark[]): TemplateResult {
    return html`<poobot-week .c=${this.c} .noun=${noun} .since=${since ?? Infinity} .marks=${marks} .day=${this._day ?? this.today} .picked=${this._picked} @pick=${(event: CustomEvent<Picked>) => { this._day = event.detail.day; this._picked = event.detail.mark; }}></poobot-week>`;
  }

  protected dayName(day: number): string {
    const { hass } = this.c;
    return day === this.today ? "Today" : new Intl.DateTimeFormat(hass!.locale?.language ?? hass!.language, { weekday: "long", day: "numeric", month: "short" }).format(day);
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
  static styles = [shared, footer];
  protected readonly page = "drawer";
  protected readonly level = "wasteDrawer";

  protected render(): TemplateResult {
    const { c } = this;
    const { drawer } = c.robot ?? {};
    const level = c.robot && levels(c.robot)[0]!;
    const note = level?.note ? level.note.replace(/^./, (letter) => letter.toUpperCase()) : "";
    return this.sheet("Waste drawer", note, () => {
      const facts = [!drawer!.measured && drawer!.top - (drawer!.percent ?? 0) >= 5 ? `Highest pile ${Math.round(drawer!.top)}%` : "", drawer!.cycles === null ? "" : `${plural(Math.round(drawer!.cycles), "clean")} since it was emptied`].filter(Boolean);
      return html`
        <section class="gauge ${drawer!.tone}">
          <div><strong>${drawer!.percent === null ? "Not known" : `${Math.round(drawer!.percent)}%`}</strong><span class="quiet">${facts.join(", ")}</span></div>
          ${drawer!.measured && drawer!.percent
            ? html`<poobot-drawer .robot=${c.robot} .shell=${c.config.shell ?? "white"} .dark=${c.hass!.themes?.darkMode === true}></poobot-drawer>`
            : html`<span class="bar"><i style=${`width:${drawer!.percent ?? 0}%`}></i></span>`}
        </section>
        ${this.week("The drawer's level over the last week")}
      `;
    }, () => {
      const { ops, robot, found } = c;
      const busy = ops.pending("drawer");
      const cloud = found.preset === "litterrobot";
      // The drawer that went back in weighs something, and that must not be in the way. But only a person can tell it from a cat.
      if (robot!.canZero && !busy) return html`${this.problem("drawer")}<poobot-lu-hold-button icon="mdi:check" label="Done, nobody is inside" confirm-label="Nobody is inside" @lu-confirm=${() => void c.emptied()}></poobot-lu-hold-button>`;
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
