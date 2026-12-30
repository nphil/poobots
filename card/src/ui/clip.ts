/** What the camera kept of a visit: its picture, which becomes the video at a tap. */
import { css, html, nothing } from "lit";
import type { PropertyValues, TemplateResult } from "lit";
import { until } from "lit/directives/until.js";
import { renderIcon } from "lucent-ha";
import type { Visit } from "../core/diary.ts";
import { Part, shared } from "./base.ts";

export class PoobotClip extends Part {
  static properties = { ...Part.properties, visit: { attribute: false }, label: { type: String }, _video: { state: true }, _failed: { state: true } };
  static styles = [
    shared,
    css`
      /* The box's own shape, so nothing moves when the picture arrives or the video starts. */
      :host { position: relative; display: grid; place-items: center; max-height: 52dvh; overflow: hidden; border-radius: 14px; background: #0e1116; }
      img, video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
      video { object-fit: contain; }
      button { position: absolute; inset: 0; display: grid; place-items: center; width: 100%; height: 100%; }
      button span { display: grid; place-items: center; width: 64px; height: 64px; border-radius: 50%; background: rgb(0 0 0 / 0.55); color: #fff; transition: scale 120ms ease; }
      button .icon { --lu-icon: 38px; }
      button:active span { scale: 0.94; }
      .failed { position: absolute; inset: auto 10px 10px auto; max-width: calc(100% - 20px); padding: 5px 12px; border-radius: 14px; background: rgb(0 0 0 / 0.65); color: #fff; font-size: var(--lu-type-label); line-height: 1.35; }
      @media (hover: hover) and (pointer: fine) { button:hover span { background: rgb(0 0 0 / 0.75); } }
      @media (prefers-reduced-motion: reduce) { button span { transition: none; } }
    `,
  ];
  declare visit: Visit;
  /** Says what is on it, for a screen reader. */
  declare label: string;
  /** The video's address once somebody wants to see it. */
  declare _video: string;
  declare _failed: boolean;

  constructor() {
    super();
    this.label = "";
    this._video = "";
    this._failed = false;
  }

  protected willUpdate(changed: PropertyValues<this>): void {
    super.willUpdate(changed);
    const before = changed.get("visit");
    if (before && before.id !== this.visit.id) {
      this._video = "";
      this._failed = false;
    }
    const area = this.c.diary?.camera?.area;
    this.style.aspectRatio = String(((area ? area.width / area.height : 1) * 16) / 9);
  }

  private async play(): Promise<void> {
    const { id } = this.visit;
    this._failed = false;
    try {
      const address = await this.c.kept(this.visit, "video");
      if (this.visit.id === id) this._video = address;
    } catch {
      this._failed = true;
    }
  }

  private gone(): void {
    this._video = "";
    this._failed = true;
  }

  protected render(): TemplateResult {
    const { c, visit } = this;
    const picture = visit.picture ? until(c.kept(visit, "picture").catch(() => nothing), nothing) : nothing;
    // Without a word of sound in it, every browser lets it start by itself after the tap.
    if (this._video) return html`<video controls autoplay playsinline .muted=${true} aria-label=${this.label} poster=${picture} src=${this._video} @error=${this.gone}></video>`;
    return html`${visit.picture ? html`<img alt=${this.label} src=${picture}>` : nothing}
      ${visit.video ? html`<button aria-label="Play the video" @click=${this.play}><span>${renderIcon("mdi:play")}</span></button>` : nothing}
      ${this._failed ? html`<span class="failed" role="status">The video cannot be played</span>` : nothing}`;
  }
}
