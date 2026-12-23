/** The LitterHopper: behind the robot's shoulder in the picture, and whole on the litter page. It shows litter, a last layer or nothing, because more than that the
 *  robot cannot tell. */
import { LitElement, css, html } from "lit";
import type { TemplateResult } from "lit";
import { unsafeHTML } from "lit/directives/unsafe-html.js";
import type { Robot } from "../core/robot.ts";
import { hopperWords } from "../core/words.ts";
import { HOPPER_ART } from "./art.ts";
import { shell } from "./base.ts";

/** Puts the hopper's state on a drawing that contains it; `tank` does the rest. */
export function showHopper(svg: SVGElement, r: Robot): void {
  svg.dataset["hopper"] = r.hopper ? (r.hopper.fill ?? "unknown") : "gone";
  svg.dataset["hopperTone"] = hopperWords(r).tone;
}

export const tank = css`
  .fill { transition: transform 700ms ease; }
  [data-hopper="low"] .fill { transform: translateY(15px); }
  [data-hopper="empty"] .fill { transform: translateY(24px); }
  [data-hopper="unknown"] .fill { opacity: 0.4; }
  [data-hopper-tone="warn"] .glass { stroke: var(--lu-warning); stroke-width: 2px; }
  [data-hopper-tone="bad"] .glass { stroke: var(--lu-danger); stroke-width: 2px; }
  @media (prefers-reduced-motion: reduce) { .fill { transition: none; } }
`;

export class PoobotHopper extends LitElement {
  static properties = {
    robot: { attribute: false },
    shell: { type: String, reflect: true },
    dark: { type: Boolean, reflect: true },
  };
  static styles = [
    shell,
    tank,
    css`
      :host { display: block; flex: none; width: 56px; aspect-ratio: 43 / 49; }
      svg { display: block; width: 100%; height: 100%; overflow: visible; }
      path, rect { vector-effect: non-scaling-stroke; }
      [data-hopper="gone"] { opacity: 0.5; }
      [data-hopper="gone"] .fill { visibility: hidden; }
    `,
  ];
  declare robot: Robot | null;
  declare shell: "white" | "black";
  declare dark: boolean;

  constructor() {
    super();
    this.robot = null;
    this.shell = "white";
    this.dark = false;
  }

  protected render(): TemplateResult {
    return html`${unsafeHTML(HOPPER_ART)}`;
  }

  protected updated(): void {
    if (this.robot) showHopper(this.renderRoot.querySelector("svg")!, this.robot);
  }
}
