/** `custom:poobot-card`. This element only hosts the screen: it passes on the card's settings and Home Assistant's state, says when it is on screen and shows the
 *  toasts. */
import { LitElement, css, html } from "lit";
import type { TemplateResult } from "lit";
import { showToast } from "lucent-ha";
import type { Hass } from "./core/hass.ts";
import { Controller } from "./ui/controller.ts";
import type { PoobotConfig } from "./ui/controller.ts";

export class PoobotCard extends LitElement {
  static styles = css`
    :host { display: block; }
    ha-card { display: block; overflow: hidden; }
    poobot-lu-root { display: block; container-type: inline-size; }
  `;

  static getStubConfig(): PoobotConfig {
    return {};
  }

  static getConfigElement(): HTMLElement {
    return document.createElement("poobot-card-editor");
  }

  /** Public so the test page can put the screen in a state. */
  readonly controller = new Controller((message) => showToast(this.renderRoot.querySelector("poobot-hub") ?? this, { message, kind: "success" }));
  private seen: IntersectionObserver | null = null;
  private readonly moved = (): void => this.controller.followLink();

  setConfig(config: PoobotConfig): void {
    this.controller.setConfig(config);
  }

  set hass(hass: Hass) {
    this.controller.setHass(hass);
  }

  getCardSize(): number {
    return 10;
  }

  getGridOptions(): Record<string, number | string> {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  connectedCallback(): void {
    super.connectedCallback();
    this.seen = new IntersectionObserver((entries) => this.controller.setActive(entries.at(-1)?.isIntersecting === true));
    this.seen.observe(this);
    // Home Assistant says so when it goes to another address without loading the page again.
    window.addEventListener("location-changed", this.moved);
    this.moved();
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this.seen?.disconnect();
    window.removeEventListener("location-changed", this.moved);
    this.controller.dispose();
  }

  protected render(): TemplateResult {
    return html`<ha-card><poobot-lu-root mode="card"><poobot-hub .c=${this.controller}></poobot-hub></poobot-lu-root></ha-card>`;
  }
}
