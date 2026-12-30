/** The card's face: the robot, what it does now, the one thing to press, the levels, and the last 24 hours. */
import { css, html, nothing } from "lit";
import type { TemplateResult } from "lit";
import { renderIcon } from "lucent-ha";
import { toNumber } from "../core/hass.ts";
import { acts, levels, notices, say } from "../core/words.ts";
import type { Act } from "../core/words.ts";
import { Part, shared } from "./base.ts";

export class PoobotHub extends Part {
  static styles = [
    shared,
    css`
      .hub { display: grid; grid-template: "head" "picture" "main" "day" / minmax(0, 1fr); gap: 16px; padding: 8px 16px 18px; }
      .main { grid-area: main; display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; min-width: 0; }
      .head { grid-area: head; display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 48px; margin-inline-end: -8px; }
      h2 { min-width: 0; font: 500 var(--lu-type-body)/1.3 var(--lu-font); color: var(--lu-ink-2); overflow-wrap: anywhere; }
      .head > div { display: flex; }
      /* It reaches up between the name and the buttons, and must not take their taps. */
      .stage { grid-area: picture; position: relative; display: grid; justify-items: center; margin-top: -52px; pointer-events: none; }
      /* The robot is round, so a short name fits in the corner beside it. */
      .head.long + .stage { margin-top: -8px; }
      poobot-picture { width: min(100%, 236px); aspect-ratio: 260 / 338; transition: opacity 260ms ease; }
      /* The camera takes the drawing's place, so nothing below it moves. */
      .watching poobot-picture { opacity: 0; visibility: hidden; transition: opacity 260ms ease, visibility 0s 260ms; }
      poobot-live { position: absolute; inset: 60px 0 0; pointer-events: auto; }
      .head.long + .stage poobot-live { inset-block-start: 0; }
      .now { display: grid; gap: 4px; }
      .headline { font: 600 24px/1.2 var(--lu-font); letter-spacing: -0.01em; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; text-wrap: balance; }
      .detail { min-height: 1.4em; color: var(--lu-ink-2); font-size: var(--lu-type-body); line-height: 1.4; overflow-wrap: anywhere; }
      .act { display: flex; align-items: center; gap: 10px; min-height: 48px; }
      .act > poobot-lu-button, .act > poobot-lu-hold-button { flex: 1 1 0; min-width: 0; }
      .act > poobot-lu-button:first-child { flex-grow: 1.5; }
      .act .bar { flex: 1; height: 12px; --tone: var(--lu-accent); }
      .act .bar i { transition: width 1s linear; }
      .levels { display: grid; gap: 2px; }
      .level { display: grid; grid-template-columns: auto minmax(0, 1fr) auto 18px; align-items: center; gap: 8px 10px; width: calc(100% + 20px); min-height: 56px; margin-inline: -10px; padding: 8px 6px 10px 10px; border-radius: var(--lu-radius-control); }
      .level .note { color: var(--lu-ink-2); font-size: var(--lu-type-label); line-height: 1.3; text-align: end; }
      .level.loud .note { color: var(--lu-ink); font-weight: 500; }
      .level strong { min-width: 2.8em; font-weight: 600; text-align: end; font-variant-numeric: tabular-nums; }
      .level > .icon { --lu-icon: 18px; color: var(--lu-ink-3); }
      .level .bar { grid-column: 1 / 4; }
      /* On a very small phone two buttons would lie on the robot. */
      @container (max-width: 359px) { .stage.filmed { margin-top: -8px; } .filmed poobot-live { inset-block-start: 16px; } }
      .notices { display: grid; gap: 6px; }
      .notice { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 48px; padding: 6px 8px 6px 14px; border-radius: var(--lu-radius-control); background: var(--lu-tile); font-size: var(--lu-type-label); line-height: 1.35; }
      .notice span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
      .notice .icon:first-child { color: var(--tone, var(--lu-ink-2)); }
      .notice .icon:last-child { --lu-icon: 18px; color: var(--lu-ink-3); }
      .quietly { --tone: var(--lu-ink-2); }
      poobot-day:not([hidden]) { grid-area: day; padding-top: 12px; border-top: 1px solid var(--lu-track-off); }
      @media (hover: hover) and (pointer: fine) { .level:hover, .notice:hover { background: var(--lu-glass-raised); } }
      @media (prefers-reduced-motion: reduce) { .act .bar i, poobot-picture, .watching poobot-picture { transition: none; } }

      @container (min-width: 600px) {
        .hub { grid-template: "picture head" auto "picture main" 1fr "day day" auto / minmax(200px, 0.82fr) minmax(0, 1.18fr); gap: 4px 28px; padding: 14px 24px 22px; }
        .stage, .head.long + .stage { align-self: center; margin: 0; }
        poobot-picture { width: min(100%, 300px); }
        poobot-live, .head.long + .stage poobot-live { inset: 0; }
        .headline { font-size: 28px; }
        poobot-day:not([hidden]) { margin-top: 14px; }
      }
      @container (min-width: 980px) {
        .hub { grid-template: "picture head day" auto "picture main day" 1fr / minmax(230px, 0.8fr) minmax(0, 1.2fr) minmax(0, 1.15fr); gap: 4px 32px; padding: 18px 28px 24px; }
        poobot-day:not([hidden]) { align-self: center; margin: 0; padding: 0 0 0 32px; border-top: 0; border-inline-start: 1px solid var(--lu-track-off); }
      }
    `,
  ];

  protected render(): TemplateResult {
    const { c } = this;
    const r = c.robot;
    if (!c.hass || !r) return html`<div class="hub"></div>`;
    const { headline, detail } = say({ ...r, visit: c.lastVisit }, c.now, c.hass, c.lastGuest, c.guest?.name);
    const mode = String(c.state("nightLightMode")?.state ?? "").toLowerCase();
    const bright = c.state("nightLightBrightness")?.state;
    const night = mode === "off" ? 0 : (toNumber(bright) ?? { low: 25, medium: 50, high: 100 }[String(bright).toLowerCase()] ?? 50) / 100;
    return html`<div class="hub">
      <header class="head ${c.name.length > 13 ? "long" : ""}"><h2>${c.name}</h2><div>
        ${c.camera ? html`<poobot-lu-button icon-only kind="quiet" icon=${c.watching ? "mdi:video-off-outline" : "mdi:video-outline"} label=${c.watching ? "Back to the robot" : "Live camera"} @click=${() => c.watch(!c.watching)}></poobot-lu-button>` : nothing}
        <poobot-lu-button icon-only kind="quiet" icon="mdi:cog-outline" label="Settings" @click=${() => c.open("cleaning")}></poobot-lu-button>
      </div></header>
      <div class="stage ${c.camera ? "filmed" : ""} ${c.watching ? "watching" : ""}">
        <poobot-picture role="img" aria-label=${headline} .robot=${r} .clumps=${c.uncleaned} .night=${mode === "auto" ? night * 0.6 : night} .shell=${c.config.shell ?? "white"} .dark=${c.hass.themes?.darkMode === true} .looks=${c.guest?.looks ?? ""} .active=${c.visible && !c.watching}></poobot-picture>
        ${c.watching ? html`<poobot-live .c=${c}></poobot-live>` : nothing}
      </div>
      <div class="main">
        <div class="now" role="status"><p class="headline">${headline}</p><p class="detail">${detail}</p></div>
        <div class="act">${this.act()}</div>
        ${this.problem("clean", "reset", "power")}
        <div class="levels">
          ${levels(r).map((level) => html`<button class="level ${level.tone} ${level.loud ? "loud" : ""}" @click=${() => c.open(level.page)}>
            <span>${level.label}</span><span class="note">${level.note}</span><strong>${level.percent === null ? "" : `${Math.round(level.percent)}%`}</strong>${renderIcon("mdi:chevron-right")}
            <span class="bar"><i style=${level.percent ? `width:${level.percent}%` : "width:0;min-width:0"}></i></span>
          </button>`)}
        </div>
        ${this.notices()}
      </div>
      <poobot-day .c=${c} ?hidden=${!c.countsVisits}></poobot-day>
    </div>
    <poobot-drawer-sheet .c=${c}></poobot-drawer-sheet>
    <poobot-litter-sheet .c=${c}></poobot-litter-sheet>
    <poobot-visits-sheet .c=${c}></poobot-visits-sheet>
    <poobot-cleans-sheet .c=${c}></poobot-cleans-sheet>
    <poobot-settings .c=${c}></poobot-settings>`;
  }

  /** The one thing to press, or how far it is while there is nothing to press. */
  private act(): unknown {
    const { c } = this;
    const r = c.robot!;
    const buttons = acts(r);
    if (buttons.length) {
      return buttons.map((act: Act, i) => act.hold ? html`<poobot-lu-hold-button icon=${act.icon} label=${act.label} confirm-label="Nobody is inside" ?busy=${c.ops.pending(act.press)} @lu-confirm=${() => c.press(act.press)}></poobot-lu-hold-button>` : html`<poobot-lu-button fill kind=${act.bright ? "primary" : "secondary"} icon=${i ? "" : act.icon} label=${act.label} ?loading=${c.ops.pending(act.press)} ?disabled=${!act.enabled && !c.ops.pending(act.press)} @click=${() => c.press(act.press)}></poobot-lu-button>`);
    }
    const share = r.progress ?? (r.secondsLeft !== null && r.waitMinutes ? 1 - r.secondsLeft / (r.waitMinutes * 60) : null);
    if (share === null) return nothing;
    return html`<span class="bar" role="progressbar" aria-label="Progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow=${Math.round(share * 100)}><i style=${`width:${Math.max(3, share * 100).toFixed(1)}%`}></i></span>`;
  }

  private notices(): TemplateResult | typeof nothing {
    const { c } = this;
    const cats = c.cats.flatMap(({ id, name }) => { const use = c.use(id); return use ? [{ id, name, use }] : []; });
    const list = notices(c.robot!, c.update, cats, c.diary?.trouble ?? null, c.now);
    if (!list.length) return nothing;
    return html`<div class="notices">${list.map(({ icon, text, tone, page, cat }) => html`<button class="notice ${tone === "quiet" ? "quietly" : tone}" @click=${() => (cat ? c.openVisits(cat) : c.open(page))}>${renderIcon(icon)}<span>${text}</span>${renderIcon("mdi:chevron-right")}</button>`)}</div>`;
  }
}
