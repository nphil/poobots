/** The waste drawer cut open, as the robot measured it: how high the waste lies at three spots, and the line at which the robot calls it full. */
import { LitElement, css, html, svg } from "lit";
import type { TemplateResult } from "lit";
import type { Robot } from "../core/robot.ts";
import { crest } from "./art.ts";
import { shell } from "./base.ts";

/** The colour of the waste, for `data-full` on a drawing of it. */
export const waste = css`
  svg { --waste: #8f8878; --waste-light: #b9b1a0; }
  [data-full="warn"] { --waste: #a08a55; --waste-light: #cdb679; }
  [data-full="bad"] { --waste: #a5604f; --waste-light: #d58d7a; }
`;

const FLOOR = 92;
const FULL = 70;
const INSIDE = "M10 6L19 84Q20 92 28 92H292Q300 92 301 84L310 6Z";
const height = (percent: number): number => FLOOR - (Math.min(120, percent) / 100) * FULL;

export class PoobotDrawer extends LitElement {
  static properties = {
    robot: { attribute: false },
    shell: { type: String, reflect: true },
    dark: { type: Boolean, reflect: true },
  };
  static styles = [
    shell,
    waste,
    css`
      :host { display: block; min-width: 0; }
      svg { display: block; width: 100%; height: auto; }
      .inside { fill: #14181e; }
      .wall { fill: none; stroke: var(--shell); stroke-width: 8; stroke-linecap: round; stroke-linejoin: round; }
      .edge { fill: none; stroke: var(--edge); stroke-width: 10; stroke-linecap: round; stroke-linejoin: round; }
      .crest { fill: none; stroke: var(--waste-light); stroke-width: 2; }
      .line { stroke: #fff; stroke-opacity: 0.6; stroke-width: 1.5; stroke-dasharray: 5 5; }
      p { display: grid; grid-template-columns: repeat(3, 1fr); margin: 6px 0 0; padding: 0 5%; color: var(--lu-ink-2); font: 400 var(--lu-type-label)/1.4 var(--lu-font); font-variant-numeric: tabular-nums; text-align: center; }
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
    const { heights, tone } = this.robot!.drawer;
    const [left, middle, right] = heights.map((percent) => `${Math.round(percent)}%`);
    const top = crest(heights.map(height), 0, 320);
    return html`<svg viewBox="0 0 320 100" data-full=${tone} role="img" aria-label=${`Waste on the left ${left}, in the middle ${middle}, on the right ${right} of the way to full`}>
        ${svg`<clipPath id="inside"><path d=${INSIDE}/></clipPath>
        <path class="inside" d=${INSIDE}/>
        <g clip-path="url(#inside)"><path fill="var(--waste)" d=${`${top}V100H0Z`}/><path class="crest" d=${top}/><path class="line" d=${`M0 ${FLOOR - FULL}H320`}/></g>
        <path class="edge" d=${INSIDE.slice(0, -1)}/><path class="wall" d=${INSIDE.slice(0, -1)}/>`}
      </svg>
      <p aria-hidden="true"><span>${left}</span><span>${middle}</span><span>${right}</span></p>`;
  }
}
