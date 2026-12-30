/** How the robot's cleans went: one plain answer, what helps when a fault keeps coming back, the week as a map, and the cleans of the chosen day. */
import { css, html, nothing } from "lit";
import type { TemplateResult } from "lit";
import { renderIcon } from "lucent-ha";
import { besides, effort, hardToTurn, tellClean } from "../core/cleans.ts";
import type { Trouble } from "../core/diary.ts";
import { dayAfter } from "../core/habits.ts";
import { cleansSaid, clock, duration } from "../core/words.ts";
import { shared } from "./base.ts";
import { WeekSheet } from "./sheets.ts";

const INK = { ok: "var(--lu-ink-2)", warn: "var(--lu-warning)", bad: "var(--lu-danger)" };
/** The maker's steps against over-torque, with pictures of the parts. */
const GUIDE = "https://www.litter-robot.com/support/article/litter-robot-4-red-with-partial-yellow-flashing-over-torque-fault";

export class PoobotCleansSheet extends WeekSheet {
  static properties = { ...WeekSheet.properties, _help: { state: true } };
  static styles = [
    shared,
    css`
      .sheet { gap: 20px; }
      .help { border-radius: var(--lu-radius-row); background: var(--lu-tile); }
      .help > button { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; min-height: 52px; padding: 8px 12px 8px 16px; border-radius: inherit; font-weight: 600; }
      .help .icon { color: var(--lu-ink-3); transition: rotate 180ms ease; }
      [aria-expanded="true"] .icon { rotate: 90deg; }
      .steps { display: grid; gap: 14px; padding: 2px 16px 16px; }
      ol { display: grid; gap: 10px; padding-inline-start: 1.4em; line-height: 1.4; }
      li::marker { color: var(--lu-ink-2); font-variant-numeric: tabular-nums; }
      .ways { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 20px; }
      a { display: inline-flex; align-items: center; gap: 6px; min-height: 44px; border-radius: var(--lu-radius-control); color: var(--lu-ink); text-decoration-color: var(--lu-ink-3); text-underline-offset: 3px; }
      a .icon { --lu-icon: 16px; color: var(--lu-ink-2); }
      a:focus-visible { outline: 2px solid var(--lu-focus); outline-offset: 2px; }
      .week { display: grid; gap: 8px; }
      dl { display: grid; }
      .clean { display: grid; grid-template-columns: 5em minmax(0, 1fr) auto; align-items: center; gap: 12px; min-height: 44px; margin-inline: -10px; padding: 8px 10px; border-radius: var(--lu-radius-control); font-variant-numeric: tabular-nums; }
      .clean dt { color: var(--lu-ink-2); }
      .clean dd:nth-of-type(1) { display: flex; align-items: baseline; gap: 8px; min-width: 0; overflow-wrap: anywhere; }
      .clean dd:nth-of-type(1)::before { content: ""; flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--dot); }
      .clean.picked { background: var(--lu-glass-raised); box-shadow: inset 0 0 0 1px var(--lu-edge); }
      @media (hover: hover) and (pointer: fine) { .help > button:hover { background: var(--lu-material-hover-wash); } }
      @media (prefers-reduced-motion: reduce) { .help .icon { transition: none; } }
    `,
  ];
  protected readonly page = "cleans";
  /** What helps is unfolded. */
  declare _help: boolean;

  constructor() {
    super();
    this._help = false;
  }

  protected render(): TemplateResult {
    return this.sheet("Cleans", "", () => {
      const { c } = this;
      const { cleans = [], trouble = null } = c.diary ?? {};
      const { headline, detail, tone } = cleansSaid(cleans, trouble, c.now, c.hass!);
      return html`
        <section class="answer ${tone}" role="status"><strong>${tone === "ok" ? nothing : renderIcon("mdi:alert-circle-outline")}<span>${headline}</span></strong><span class="quiet">${detail}</span></section>
        ${trouble && hardToTurn(trouble.kind) ? this.help(trouble) : nothing}
        <div class="week">
          ${this.map("clean", cleans[0]?.at, cleans.map((clean) => ({ id: String(clean.at), at: clean.at, tall: clean.peak === null ? 0.3 : (clean.peak - 300) / 200, color: INK[tellClean(clean).tone] })))}
          ${cleans.some(({ peak }) => peak !== null) ? html`<p class="quiet">Taller: the motor had to pull harder</p>` : nothing}
        </div>
        ${this.list(this._day ?? this.today)}
      `;
    });
  }

  private help({ spot }: Trouble): TemplateResult {
    const { c } = this;
    const power = c.state("power");
    const on = power?.state === "on";
    return html`<section class="help">
      <button aria-expanded=${this._help ? "true" : "false"} @click=${() => (this._help = !this._help)}><span>What helps</span>${renderIcon("mdi:chevron-right")}</button>
      ${this._help ? html`<div class="steps">
        <ol>
          <li>The litter must not be above the MAX line in the globe</li>
          <li>Switch the robot off, then lift off the bonnet and the globe</li>
          <li>Clean the gear ring on the globe and the gear of the motor, and see whether both glider buttons are still there</li>
        </ol>
        ${spot === null ? nothing : html`<p class="quiet">It is always about ${duration(spot)} after the start, so look for one spot. The next cleans show here whether it helped.</p>`}
        <div class="ways">
          ${power ? html`<poobot-lu-button label=${on ? "Switch it off" : "Turn it on"} icon="mdi:power" ?loading=${c.ops.pending("power")} ?disabled=${!on && !c.robot!.canTurnOn} @click=${() => (on ? c.setSwitch("power", false) : c.press("power"))}></poobot-lu-button>` : nothing}
          <a href=${GUIDE} target="_blank" rel="noopener noreferrer">The maker's guide${renderIcon("mdi:open-in-new")}</a>
        </div>
        ${this.problem("power")}
      </div>` : nothing}
    </section>`;
  }

  private list(day: number): TemplateResult {
    const { c } = this;
    const { cleans = [], faults = [] } = c.diary ?? {};
    const end = dayAfter(day);
    const rows = [
      ...cleans.map((clean) => ({ id: String(clean.at), at: clean.at, ...tellClean(clean), more: clean.peak === null ? "" : `Motor ${effort(clean.peak)}%` })),
      ...besides(faults, cleans).map(({ at, kind, seconds }) => ({ id: "", at, text: kind, tone: "warn" as const, more: seconds === null ? "" : duration(seconds) })),
    ].filter(({ at }) => at >= day && at < end).sort((a, b) => b.at - a.at);
    const known = cleans[0] !== undefined && cleans[0].at < end;
    return html`<section><h3>${this.dayName(day)}</h3>${rows.length
      ? html`<dl>${rows.map(({ id, at, text, tone, more }) => html`<div class="clean ${id && id === this._picked ? "picked" : ""}" style=${`--dot:${INK[tone]}`}><dt>${clock(at, c.hass!)}</dt><dd>${text}</dd><dd class="quiet">${more}</dd></div>`)}</dl>`
      : html`<p class="quiet">${known ? "Nothing was cleaned" : "Nothing was recorded that day"}</p>`}</section>`;
  }
}
