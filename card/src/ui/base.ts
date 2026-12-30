/** What every part of the card shares: following the controller, and a few looks the toolkit does not have. */
import { LitElement, css, html, nothing } from "lit";
import type { PropertyValues, TemplateResult } from "lit";
import { renderIcon } from "lucent-ha";
import type { Controller } from "./controller.ts";

/** A part of the screen that redraws, at most once a frame, whenever the controller says something changed. */
export abstract class Part extends LitElement {
  static properties = { c: { attribute: false } };
  declare c: Controller;
  private stop: (() => void) | null = null;
  private frame = 0;

  connectedCallback(): void {
    super.connectedCallback();
    this.follow();
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this.stop?.();
    this.stop = null;
    cancelAnimationFrame(this.frame);
    this.frame = 0;
  }

  protected willUpdate(changed: PropertyValues): void {
    if (changed.has("c")) this.follow();
  }

  private follow(): void {
    this.stop?.();
    this.stop = this.c && this.isConnected ? this.c.subscribe(() => (this.frame ||= requestAnimationFrame(() => {
      this.frame = 0;
      this.requestUpdate();
    }))) : null;
  }

  /** What became of an action, under the button that started it. Nothing when there is nothing to say. */
  protected problem(...keys: string[]): TemplateResult | typeof nothing {
    const message = keys.map((key) => this.c.ops.error(key)).find(Boolean);
    return message ? html`<p class="problem" role="alert">${renderIcon("mdi:alert-circle-outline")}<span>${message}</span></p>` : nothing;
  }
}

/** The colours of the robot's plastic, for everything drawn of it. */
export const shell = css`
  :host { --shell: #eef1f5; --shell-high: #fff; --shell-low: #c9d2dc; --edge: #9aa6b3; --seam: #b3bdc8; }
  :host([dark]) { --shell: #e4e8ed; --shell-high: #f7f9fa; --shell-low: #b9c3ce; --edge: #8995a2; }
  :host([shell="black"]) { --shell: #2b3038; --shell-high: #3d444e; --shell-low: #171b20; --edge: #0d1013; --seam: #4a525d; }
  :host([shell="black"][dark]) { --edge: #59626e; }
`;

export const shared = css`
  /* Its address is still being fetched: no sign of a broken picture meanwhile. */
  img:not([src]) { visibility: hidden; }
  :host { display: block; min-width: 0; color: var(--lu-ink); font: 400 var(--lu-type-body)/1.4 var(--lu-font); }
  [hidden] { display: none !important; }
  *, *::before, *::after { box-sizing: border-box; }
  h2, h3, p, ol, dl, dd { margin: 0; padding: 0; }
  h3 { font: 600 var(--lu-type-body)/1.3 var(--lu-font); }
  button { font: inherit; color: inherit; border: 0; background: none; text-align: start; cursor: pointer; -webkit-tap-highlight-color: transparent; }
  button:focus-visible { outline: 2px solid var(--lu-focus); outline-offset: 2px; }
  .icon { --lu-icon: 20px; --mdc-icon-size: var(--lu-icon); flex: none; }
  .quiet { color: var(--lu-ink-2); font-size: var(--lu-type-label); line-height: 1.4; }
  .answer { display: grid; gap: 2px; min-height: 52px; align-content: start; }
  .answer strong { display: flex; align-items: center; gap: 8px; font-size: 20px; font-weight: 600; line-height: 1.25; letter-spacing: -0.01em; overflow-wrap: anywhere; }
  .answer .icon { --lu-icon: 22px; color: var(--tone, var(--lu-warning)); }
  .problem { display: flex; gap: 8px; align-items: flex-start; font-size: var(--lu-type-label); line-height: 1.4; overflow-wrap: anywhere; }
  .problem .icon { color: var(--lu-danger); }
  .bar { position: relative; display: block; height: 7px; border-radius: 999px; background: var(--lu-track-off); }
  .bar i { position: absolute; inset: 0 auto 0 0; min-width: 8px; border-radius: inherit; background: var(--tone, var(--lu-positive)); transition: width 400ms var(--lu-ease); }
  .ok { --tone: var(--lu-positive); }
  .warn { --tone: var(--lu-warning); }
  .bad { --tone: var(--lu-danger); }
  .face { flex: none; display: grid; place-items: center; width: var(--face, 40px); aspect-ratio: 1; border-radius: 50%; overflow: hidden; background: color-mix(in srgb, var(--cat) 22%, transparent); color: color-mix(in srgb, var(--cat) 75%, var(--lu-ink)); box-shadow: 0 0 0 2px var(--cat); }
  .face img { width: 100%; height: 100%; object-fit: cover; }
  /* A glass sheet lets the page through. Three layers of it do not, so nothing is read through the tabs. */
  .tabs { --veil: linear-gradient(var(--lu-sheet) 80%, transparent); position: sticky; top: 0; z-index: 1; padding: 0 4px 12px; background: var(--veil), var(--veil), var(--veil); }
  .sheet { display: flex; flex-direction: column; gap: 24px; padding: 10px 0 8px; }
  .sheet section { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
  @media (prefers-reduced-motion: reduce) { .bar i { transition: none; } }
`;
