/** The camera in the robot's place: zoomed to the litter box, or the whole room. */
import { css, html, nothing } from "lit";
import type { TemplateResult } from "lit";
import { renderIcon } from "lucent-ha";
import type { LuLiveStateDetail } from "lucent-ha/live";
import { Part, shared } from "./base.ts";

export class PoobotLive extends Part {
  static properties = { ...Part.properties, _room: { state: true }, _sound: { state: true }, _full: { state: true }, _state: { state: true } };
  static styles = [
    shared,
    css`
      :host { position: relative; overflow: hidden; border-radius: var(--lu-radius-tile); background: #0e1116; cursor: pointer; }
      :host(:fullscreen) { border-radius: 0; }
      poobot-lu-live { position: absolute; inset: 0; }
      .buttons { position: absolute; inset: auto 8px 8px auto; display: flex; gap: 8px; }
      .buttons button { display: grid; place-items: center; width: 44px; height: 44px; border-radius: 50%; background: rgb(0 0 0 / 0.55); color: #fff; }
      .buttons .icon { --lu-icon: 22px; }
      .failed { position: absolute; inset: 10px auto auto 10px; max-width: calc(100% - 20px); padding: 5px 12px; border-radius: 14px; background: rgb(0 0 0 / 0.65); color: #fff; font-size: var(--lu-type-label); line-height: 1.35; }
      @media (hover: hover) and (pointer: fine) { .buttons button:hover { background: rgb(0 0 0 / 0.75); } }
    `,
  ];
  /** The whole room instead of the box. */
  declare _room: boolean;
  declare _sound: boolean;
  declare _full: boolean;
  declare _state: LuLiveStateDetail | null;

  constructor() {
    super();
    this._room = false;
    this._sound = false;
    this._full = false;
    this._state = null;
    this.addEventListener("fullscreenchange", () => (this._full = document.fullscreenElement !== null));
  }

  private fill = (event: Event): void => {
    event.stopPropagation();
    if (this._full) void document.exitFullscreen();
    else if (this.requestFullscreen) void this.requestFullscreen().catch(() => undefined);
    // An iPhone only lets the video itself fill the screen.
    else this.renderRoot.querySelector("poobot-lu-live")?.shadowRoot?.querySelector<HTMLVideoElement & { webkitEnterFullscreen?(): void }>("video")?.webkitEnterFullscreen?.();
  };

  protected render(): TemplateResult | typeof nothing {
    const { c } = this;
    const { camera } = c;
    if (!c.hass || !camera) return nothing;
    const area = c.diary?.camera?.entity_id === camera ? c.diary.camera.area : null;
    const button = (icon: string, label: string, act: (event: Event) => void): TemplateResult => html`<button aria-label=${label} title=${label} @click=${act}>${renderIcon(icon)}</button>`;
    return html`<poobot-lu-live .hass=${c.hass} .entity=${camera} .area=${this._room ? null : area} .sound=${this._sound} .active=${c.visible} label="The litter box, live" @lu-live-state=${(event: CustomEvent<LuLiveStateDetail>) => (this._state = event.detail)} @click=${() => { if (area) this._room = !this._room; }}></poobot-lu-live>
      ${this._state?.state === "error" ? html`<span class="failed" role="status">The camera does not answer</span>` : nothing}
      <div class="buttons">
        ${area ? button(this._room ? "mdi:magnify-plus-outline" : "mdi:magnify-minus-outline", this._room ? "Only the box" : "The whole room", (event) => { event.stopPropagation(); this._room = !this._room; }) : nothing}
        ${this._state?.hasSound ? button(this._sound ? "mdi:volume-high" : "mdi:volume-off", this._sound ? "Sound off" : "Sound on", (event) => { event.stopPropagation(); this._sound = !this._sound; }) : nothing}
        ${button(this._full ? "mdi:fullscreen-exit" : "mdi:fullscreen", this._full ? "Back to the card" : "Full screen", this.fill)}
      </div>`;
  }
}
