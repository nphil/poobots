/** Everything that is set once and then forgotten, on four pages. A control appears when the robot has it. */
import { css, html, nothing } from "lit";
import type { TemplateResult } from "lit";
import { live } from "lit/directives/live.js";
import { renderIcon } from "lucent-ha";
import { isKnown, toNumber } from "../core/hass.ts";
import type { Role } from "../core/roles.ts";
import { health } from "../core/words.ts";
import type { Page } from "../core/words.ts";
import { Part, shared } from "./base.ts";

const PAGES = [
  { value: "cleaning", label: "Cleaning" },
  { value: "night", label: "Lights" },
  { value: "care", label: "Care" },
  { value: "robot", label: "Robot" },
] as const satisfies ReadonlyArray<{ value: Page; label: string }>;
type SettingsPage = (typeof PAGES)[number]["value"];
const STAND_STILL = "The robot has to stand still, with nobody near";

export class PoobotSettings extends Part {
  static styles = [
    shared,
    css`
      .tabs { margin: 0 -4px; }
      /* Every page fills the sheet to its limit, so the tabs stay under the finger. */
      .list { display: flex; flex-direction: column; gap: 8px; min-height: calc(90dvh - 180px); }
      @media (min-width: 680px) { .list { min-height: calc(min(90dvh, 820px) - 180px); } }
      .tile { display: flex; flex-direction: column; gap: 4px; padding: 10px 16px; border-radius: var(--lu-radius-row); background: var(--lu-tile); }
      .times { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 9em), 1fr)); gap: 10px; padding-bottom: 4px; }
      .times label { display: grid; gap: 4px; min-width: 0; }
      input[type="time"] { width: 100%; min-height: 48px; min-width: 0; padding: 0 12px; border: 1px solid var(--lu-edge); border-radius: var(--lu-radius-control); background: var(--lu-tile); color: var(--lu-ink); font: inherit; }
      input:focus-visible { outline: 2px solid var(--lu-focus); outline-offset: 2px; }
      .verdict { display: flex; align-items: center; gap: 10px; padding: 4px 4px 8px; font-weight: 600; }
      .verdict .icon { color: var(--tone); --lu-icon: 24px; }
      .fact { display: flex; align-items: center; justify-content: space-between; gap: 16px; width: 100%; min-height: 48px; padding: 6px 4px; border-bottom: 1px solid var(--lu-track-off); }
      .fact span:last-child { display: inline-flex; align-items: center; gap: 6px; text-align: end; color: var(--lu-ink-2); font-size: var(--lu-type-label); line-height: 1.35; font-variant-numeric: tabular-nums; }
      .fact .icon { color: var(--lu-ink-3); --lu-icon: 18px; }
      .fact .warns { color: var(--lu-warning); --lu-icon: 20px; }
      @media (hover: hover) and (pointer: fine) { .fact:hover { background: var(--lu-material-hover-wash); } }
    `,
  ];

  protected render(): TemplateResult {
    const { c } = this;
    const page = PAGES.find(({ value }) => value === c.page)?.value;
    return html`<poobot-lu-sheet engine="native" .history=${false} ?open=${page !== undefined} heading="Settings" @lu-close=${(event: Event) => { event.stopPropagation(); if (page) c.close(); }}>
      ${page && c.robot
        ? html`<div class="tabs"><poobot-lu-choice as="tab" label="Settings" .options=${[...PAGES]} .value=${live(page)} @lu-change=${(e: CustomEvent<{ value: SettingsPage }>) => c.open(e.detail.value)}></poobot-lu-choice></div>
            <div class="list" role="tabpanel">${this[page]()}</div>`
        : nothing}
    </poobot-lu-sheet>`;
  }

  // ---- Pages --------------------------------------------------------------------------------------------------------------------------------

  protected cleaning(): unknown {
    return [
      this.slider("waitTime", "Wait after a visit", "Gives the litter time to clump"),
      this.toggle("autoCycle", "Clean by itself", "Off: only when you say so"),
      this.toggle("smartDetection", "Ignore false alarms", "A cat only counts when the scale and the entrance both see one"),
      this.toggle("odorControl", "Clean sooner after a smelly visit"),
      this.toggle("buttonLock", "Lock the buttons on the robot"),
      this.c.config.links?.map(({ name, detail = "", path }) => html`<poobot-lu-setting heading=${name} detail=${detail}><poobot-lu-button label="Open" @click=${() => this.c.leave(path)}></poobot-lu-button></poobot-lu-setting>`),
    ];
  }

  protected night(): unknown {
    const { c } = this;
    const from = c.state("sleepStart");
    const to = c.state("sleepEnd");
    const asleep = c.ops.shown("sleepSchedule", c.state("sleepSchedule")?.state) === "on";
    const time = (role: "sleepStart" | "sleepEnd", label: string): TemplateResult => html`<label><span class="quiet">${label}</span><input type="time" ?disabled=${!c.known(role) || c.ops.busy(role)} .value=${live(String(c.ops.shown(role, c.state(role)!.state.slice(0, 5))))} @change=${(e: Event) => (e.target as HTMLInputElement).value && c.setTime(role, (e.target as HTMLInputElement).value)}></label>`;
    return [
      this.toggle("sleepSchedule", "Sleep every night", "Lights off, and no cleaning until it wakes"),
      from && to && asleep ? html`<poobot-lu-setting stack heading="Its night" ?busy=${c.ops.pending("sleepStart") || c.ops.pending("sleepEnd")} error=${c.ops.error("sleepStart") || c.ops.error("sleepEnd")}><div class="times">${time("sleepStart", "Asleep at")}${time("sleepEnd", "Awake at")}</div></poobot-lu-setting>` : nothing,
      this.choice("nightLightMode", "Night light in the globe"),
      this.slider("nightLightBrightness", "Night light brightness"),
      this.slider("panelBright", c.state("panelDark") ? "Light bar in a bright room" : "Light bar"),
      this.slider("panelDark", "Light bar in a dark room"),
      this.slider("panelDimsBelow", "The room is dark below"),
      this.slider("panelBrightensAbove", "The room is bright above"),
    ];
  }

  protected care(): unknown {
    const { c } = this;
    const r = c.robot!;
    return [
      this.job("replaceFilter", "Change the filter", "Turns the globe so you can reach it", "Turn", r.resting),
      c.state("emptyCycle")
        ? html`<poobot-lu-setting stack heading="Empty the globe" detail=${r.canClean ? "For a deep clean: all litter goes into the drawer" : r.drawer.stopped ? "Empty the drawer first: all litter goes into it" : STAND_STILL} error=${c.ops.error("emptyCycle")}>
            <poobot-lu-hold-button kind="danger" icon="mdi:delete-sweep-outline" label="Hold to empty" confirm-label="Empty it" ?busy=${c.ops.pending("emptyCycle")} ?disabled=${!r.canClean} @lu-confirm=${() => void c.job("emptyCycle")}></poobot-lu-hold-button>
          </poobot-lu-setting>`
        : nothing,
      this.job("tareScale", "Zero the scale", "When weights look wrong. Nothing may touch the robot", "Zero", r.resting),
      this.job("refresh", "Read the robot again", "", "Refresh", true),
      // Turned on again, it starts with a cycle.
      this.toggle("power", "Robot power", "Off: nothing is cleaned", !r.clear && c.state("power")?.state === "off"),
    ];
  }

  protected robot(): unknown {
    const { c } = this;
    const facts = health(c.hass!.states, c.found, c.robot!, c.now, c.diary?.trouble, c.diary?.cleans.at(-1));
    const odd = facts.filter((fact) => fact.warn).length;
    const update = c.state("firmwareUpdate");
    const { installed_version: installed, latest_version: latest } = (update?.attributes ?? {}) as { installed_version?: string; latest_version?: string };
    const ready = c.update === "ready";
    // An ESPHome dashboard offers new versions of ESPHome, not of the firmware itself.
    const version = c.version ?? installed ?? "It";
    const newer = version === installed ? latest : `ESPHome ${latest}`;
    return [
      facts.length ? html`<div><p class="verdict ${odd ? "warn" : "ok"}">${renderIcon(odd ? "mdi:alert-outline" : "mdi:check-circle-outline")}${odd ? `${odd === 1 ? "One thing" : `${odd} things`} to look at` : "The robot itself is fine"}</p>
        ${facts.map(({ role, label, value, warn }) => html`<button class="fact" @click=${() => (this.aboutCleans(role) ? c.open("cleans") : this.more(role))}><span>${label}</span><span>${warn ? renderIcon("mdi:alert-outline", "icon warns") : nothing}${value}${this.aboutCleans(role) ? renderIcon("mdi:chevron-right") : nothing}</span></button>`)}</div>` : nothing,
      update && isKnown(update.state)
        ? html`<poobot-lu-setting heading="Firmware" detail=${c.update === "running" ? "Updating" : ready ? `${version} can be updated to ${newer}` : `${version} is up to date`} error=${c.ops.error("firmwareUpdate")}>
            ${ready || c.update === "running" ? html`<poobot-lu-button kind="primary" label="Update" ?loading=${c.update === "running" || c.ops.pending("firmwareUpdate")} ?disabled=${!c.robot!.resting} @click=${() => c.installUpdate()}></poobot-lu-button>` : nothing}
          </poobot-lu-setting>`
        : nothing,
      this.toggle("usbPower", "USB port", "The socket under the top cover, 5 V and up to 1 A"),
      this.job("restartModule", "Restart the Wi-Fi module", "About 15 seconds. The robot itself keeps running", "Restart", c.robot!.resting || c.robot!.status === "offline"),
      c.canReport ? html`<poobot-lu-setting heading="Report a problem" detail="Copies a report without private details" error=${c.ops.error("report")}><poobot-lu-button label="Copy" ?loading=${c.ops.pending("report")} @click=${() => void c.report()}></poobot-lu-button></poobot-lu-setting>` : nothing,
    ];
  }

  // ---- Rows ---------------------------------------------------------------------------------------------------------------------------------

  private toggle(role: Role, heading: string, detail = "", blocked = false): TemplateResult | typeof nothing {
    const { c } = this;
    const state = c.state(role);
    if (!state) return nothing;
    const on = c.ops.shown(role, state.state) === "on";
    if (!state.entity_id.startsWith("switch.")) return html`<poobot-lu-setting heading=${heading} detail=${detail}><span class="quiet">${on ? "On" : "Off"}</span></poobot-lu-setting>`;
    return html`<poobot-lu-setting heading=${heading} detail=${detail} ?busy=${c.ops.pending(role)} error=${c.ops.error(role)}>
      <poobot-lu-switch label=${heading} .checked=${live(on)} ?disabled=${!isKnown(state.state) || blocked} @lu-change=${(e: CustomEvent<{ value: boolean }>) => c.setSwitch(role, e.detail.value)}></poobot-lu-switch>
    </poobot-lu-setting>`;
  }

  private choice(role: Role, heading: string): TemplateResult | typeof nothing {
    const { c } = this;
    const state = c.state(role);
    if (!state) return nothing;
    const options = ((state.attributes["options"] ?? []) as string[]).map((value) => ({ value, label: value.replace(/^./, (letter) => letter.toUpperCase()) }));
    return html`<poobot-lu-setting stack heading=${heading} error=${c.ops.error(role)}>
      <poobot-lu-choice label=${heading} .options=${options} .value=${live(String(c.ops.shown(role, state.state)))} ?busy=${c.ops.pending(role)} ?disabled=${!isKnown(state.state)} @lu-change=${(e: CustomEvent<{ value: string }>) => c.setChoice(role, e.detail.value)}></poobot-lu-choice>
    </poobot-lu-setting>`;
  }

  private slider(role: Role, heading: string, detail = ""): TemplateResult | typeof nothing {
    const { c } = this;
    const state = c.state(role);
    if (!state) return nothing;
    if (state.entity_id.startsWith("select.")) return this.choice(role, heading);
    const { min = 0, max = 100, step = 1, unit_of_measurement: unit = "" } = state.attributes as { min?: number; max?: number; step?: number; unit_of_measurement?: string };
    const value = toNumber(state.state);
    return html`<div class="tile">
      <poobot-lu-slider stack label=${heading} unit=${unit} min=${min} max=${max} step=${step} .value=${live(c.ops.shown(role, value) ?? min)} ?disabled=${value === null} @lu-change=${(e: CustomEvent<{ value: number }>) => c.setNumber(role, e.detail.value)}></poobot-lu-slider>
      ${detail ? html`<span class="quiet">${detail}</span>` : nothing}${this.problem(role)}
    </div>`;
  }

  private job(role: "replaceFilter" | "tareScale" | "refresh" | "restartModule", heading: string, detail: string, label: string, ready: boolean): TemplateResult | typeof nothing {
    const { c } = this;
    const state = c.state(role);
    if (!state) return nothing;
    const able = ready && state.state !== "unavailable";
    return html`<poobot-lu-setting heading=${heading} detail=${able ? detail : STAND_STILL} error=${c.ops.error(role)}>
      <poobot-lu-button label=${label} ?loading=${c.ops.pending(role)} ?disabled=${!able} @click=${() => void c.job(role)}></poobot-lu-button>
    </poobot-lu-setting>`;
  }

  /** The integration keeps the cleans, so there is a page of our own. */
  private aboutCleans(role: Role): boolean {
    return (role === "lastCycleResult" || role === "lastCyclePeak") && Boolean(this.c.diary?.cleans.length);
  }

  private more(role: Role): void {
    const entityId = this.c.found.map[role];
    if (entityId) this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
  }
}
