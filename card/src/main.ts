/** Loading this module registers `custom:poobot-card` and lists it in Home Assistant's card picker. */
import { LuButton, LuChoice, LuHoldButton, LuRoot, LuSetting, LuSheet, LuSlider, LuSwitch, defineElements } from "lucent-ha";
import { LuLive } from "lucent-ha/live";
import { PoobotCard } from "./card.ts";
import { PoobotCleansSheet } from "./ui/cleans.ts";
import { PoobotClip } from "./ui/clip.ts";
import { PoobotDay } from "./ui/day.ts";
import { PoobotDrawer } from "./ui/drawer.ts";
import { PoobotCardEditor } from "./ui/editor.ts";
import { PoobotHopper } from "./ui/hopper.ts";
import { PoobotHub } from "./ui/hub.ts";
import { PoobotLive } from "./ui/live.ts";
import { PoobotPicture } from "./ui/picture.ts";
import { PoobotSettings } from "./ui/settings.ts";
import { PoobotDrawerSheet, PoobotLitterSheet } from "./ui/sheets.ts";
import { PoobotTrend } from "./ui/trend.ts";
import { PoobotVisitsSheet } from "./ui/visits.ts";
import { PoobotWeek } from "./ui/week.ts";
import { version } from "../package.json";

const ELEMENTS: Record<string, CustomElementConstructor> = {
  "poobot-picture": PoobotPicture,
  "poobot-hopper": PoobotHopper,
  "poobot-drawer": PoobotDrawer,
  "poobot-day": PoobotDay,
  "poobot-week": PoobotWeek,
  "poobot-clip": PoobotClip,
  "poobot-live": PoobotLive,
  "poobot-trend": PoobotTrend,
  "poobot-drawer-sheet": PoobotDrawerSheet,
  "poobot-litter-sheet": PoobotLitterSheet,
  "poobot-visits-sheet": PoobotVisitsSheet,
  "poobot-cleans-sheet": PoobotCleansSheet,
  "poobot-settings": PoobotSettings,
  "poobot-hub": PoobotHub,
  "poobot-card-editor": PoobotCardEditor,
  "poobot-card": PoobotCard,
};

// Scrypted's own client is as large as half this card, so it is only fetched when its camera is opened. It lies beside this file.
LuLive.loadScrypted = () => import(new URL(`./poobot-scrypted.js?v=${version}`, import.meta.url).href);
defineElements("poobot", [LuButton, LuChoice, LuHoldButton, LuLive, LuRoot, LuSetting, LuSheet, LuSlider, LuSwitch]);
for (const [name, element] of Object.entries(ELEMENTS)) if (!customElements.get(name)) customElements.define(name, element);

const page = window as unknown as { customCards?: Array<Record<string, unknown>> };
page.customCards ??= [];
if (!page.customCards.some((card) => card["type"] === "poobot-card")) {
  page.customCards.push({
    type: "poobot-card",
    name: "Poobot Litter-Robot 4",
    description: `The robot as it moves, its levels, your cats' visits and every control (version ${version})`,
    documentationURL: "https://github.com/nphil/poobots",
    preview: true,
  });
}
