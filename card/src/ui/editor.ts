/** The card's settings in the dashboard editor, on Home Assistant's own form. */
import { LitElement, html, nothing } from "lit";
import type { TemplateResult } from "lit";
import type { Hass } from "../core/hass.ts";
import type { PoobotConfig } from "./controller.ts";

const ROBOTS = ["esphome", "poobots", "whiskerless", "litterrobot"].map((integration) => ({ integration }));
const SCHEMA = [
  { name: "device_id", selector: { device: { filter: ROBOTS } } },
  { name: "name", selector: { text: {} } },
  { name: "shell", selector: { select: { mode: "box", options: [{ value: "white", label: "White" }, { value: "black", label: "Black" }] } } },
  {
    name: "cats",
    selector: {
      object: {
        multiple: true,
        label_field: "name",
        fields: {
          name: { label: "Name", required: true, selector: { text: {} } },
          weight: { label: "Usual weight", selector: { entity: { filter: [{ domain: ["input_number", "number", "sensor"] }] } } },
          picture: { label: "Picture", selector: { entity: { filter: [{ domain: ["image", "person", "camera"] }] } } },
          color: { label: "Colour, for example #3fa7a0", selector: { text: {} } },
        },
      },
    },
  },
  {
    name: "links",
    selector: {
      object: {
        multiple: true,
        label_field: "name",
        fields: {
          name: { label: "Name", required: true, selector: { text: {} } },
          detail: { label: "What it is", selector: { text: {} } },
          path: { label: "Address, for example #my-alerts", required: true, selector: { text: {} } },
        },
      },
    },
  },
  { name: "camera", selector: { entity: { filter: [{ domain: "camera" }] } } },
  { name: "settings_hash", selector: { text: {} } },
];
const LABELS: Record<string, string> = { device_id: "Robot", name: "Name", shell: "Colour of the robot", cats: "Cats", links: "My own links in the settings", camera: "Camera", settings_hash: "Open my own pop-up for settings" };
const HELP: Record<string, string> = {
  device_id: "Leave empty to find it automatically",
  cats: "Only needed when the cats are not set up in the Poobots integration. Then the weight decides who it was",
  camera: "Leave empty to use the one from the Poobots integration",
  links: "A pop-up of this dashboard, or a path in Home Assistant",
  settings_hash: "For example #my-settings. Leave empty to use the built-in settings",
};

export class PoobotCardEditor extends LitElement {
  static properties = { hass: { attribute: false }, _config: { state: true } };
  declare hass: Hass | undefined;
  declare _config: PoobotConfig;

  setConfig(config: PoobotConfig): void {
    this._config = config;
  }

  protected render(): TemplateResult | typeof nothing {
    if (!this.hass || !this._config) return nothing;
    return html`<ha-form .hass=${this.hass} .data=${{ shell: "white", ...this._config }} .schema=${SCHEMA} .computeLabel=${(field: { name: string }) => LABELS[field.name]} .computeHelper=${(field: { name: string }) => HELP[field.name]}
      @value-changed=${(event: CustomEvent<{ value: PoobotConfig }>) => {
        event.stopPropagation();
        const config = Object.fromEntries(Object.entries(event.detail.value).filter(([key, value]) => value !== "" && value !== undefined && !(key === "shell" && value === "white") && !(Array.isArray(value) && !value.length)));
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
      }}></ha-form>`;
  }
}
