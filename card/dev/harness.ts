/** The test page: `npm run dev`. Besides the states of dev/robot.ts there is `cycle`, a recorded clean played in real time (`from=40` starts 40 seconds in).
 *  `page=drawer|litter|visits|cleaning|night|care|robot` opens a sheet, `shell=black`, `cats=0`, `refuse=1` lets the robot ignore every command.
 *  `history=20` lets the history fail for the first 20 seconds, `history=never` for good. */
import { mountHarness } from "lucent-ha/harness";
import type { FakeHass } from "lucent-ha/harness";
import "../src/main.ts";
import type { PoobotCard } from "../src/card.ts";
import type { Page } from "../src/core/words.ts";
import { CATS, CAT_STATES, DEVICE, P, RECORDED, SCENARIOS, pretend, pretendWeek } from "./robot.ts";
import type { Scenario } from "./robot.ts";

const asked = new URLSearchParams(location.search);

/** Draws a cat's face for the picture entities. */
function face(fur: string, eyes: string): string {
  return `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 80"><rect width="80" height="80" fill="#cfd8dc"/><path d="M14 80c0-22 10-34 26-34s26 12 26 34z" fill="${fur}"/><path d="M18 40 20 12l14 12h12l14-12 2 28c0 14-10 22-22 22S18 54 18 40z" fill="${fur}"/><circle cx="31" cy="38" r="4.500" fill="${eyes}"/><circle cx="49" cy="38" r="4.500" fill="${eyes}"/><circle cx="31" cy="38" r="2" fill="#111"/><circle cx="49" cy="38" r="2" fill="#111"/><path d="M37 47h6l-3 3.500z" fill="#d98880"/></svg>`)}`;
}

/** The robot answers as the real one does: after a moment, and only when it can. */
function behave(hass: FakeHass): void {
  hass.serviceDelay = 250;
  const later = (ms: number, act: () => void): void => void setTimeout(act, ms);
  hass.onService = ({ service, data }) => {
    if (asked.get("refuse") === "1") return;
    const id = String(data["entity_id"]);
    if (service === "turn_on" || service === "turn_off") later(300, () => hass.set(id, service === "turn_on" ? "on" : "off"));
    else if (service === "set_value") later(300, () => hass.set(id, String(data["value"] ?? data["time"])));
    else if (service === "select_option") later(300, () => hass.set(id, String(data["option"])));
    else if (id.endsWith("_manual_cycle")) later(900, () => play(hass, 0));
    else if (id.endsWith("_dispense_litter")) {
      later(500, () => hass.set(`sensor.${P}_hopper_status`, "Running"));
      later(3500, () => hass.set(`sensor.${P}_hopper_status`, "Ready"));
    } else if (id.endsWith("_reset")) {
      later(900, () => {
        // With weight on the scale the first press only zeroes it.
        if (hass.states[`binary_sensor.${P}_weight_detected`]?.state === "on") {
          hass.set(`sensor.${P}_live_scale_weight`, "0.0");
          hass.set(`binary_sensor.${P}_weight_detected`, "off");
          return;
        }
        hass.set(`binary_sensor.${P}_waste_drawer_full`, "off");
        hass.set(`sensor.${P}_cycles_since_drawer_full`, "0");
        hass.set(`sensor.${P}_waste_drawer_cycles`, "0");
        hass.set(`sensor.${P}_drawer_highest_pile`, "0");
        hass.set(`sensor.${P}_waste_drawer_level`, "0");
        hass.set(`sensor.${P}_status`, "Ready");
      });
    }
  };
  hass.onWS = (message) => {
    if (message.type === "poobots/support_report") return { markdown: "report" };
    if (message.type !== "history/history_during_period") throw new Error(`unknown ${message.type}`);
    const [first] = message["entity_ids"] as string[];
    const now = Date.now();
    const silent = asked.get("history");
    if (silent === "never" || performance.now() < Number(silent ?? 0) * 1000) throw new Error("no history yet");
    // A level: the drawer fills until it is emptied, the litter sinks until it is topped up.
    if (first!.endsWith("_level")) {
      const end = Number(hass.states[first!]!.state);
      return { [first!]: Array.from({ length: 40 }, (_, i) => ({ s: String(first!.endsWith("drawer_level") ? (i < 14 ? 52 + i * 3.2 : Math.max(0, ((i - 14) / 25) * end)) : end + 9 * Math.sin(i / 3) * (1 - i / 39)), lu: (now - (40 - i) * 4.2 * 3_600_000) / 1000 })) };
    }
    return pretendWeek(hass.states as unknown as Parameters<typeof pretendWeek>[0], now);
  };
}

/** Plays the recorded clean, one message a second. */
function play(hass: FakeHass, from: number): void {
  const started = performance.now() - from * 1000;
  const tell = (name: string, value: string): void => {
    if (hass.states[`${name.includes(".") ? "" : "sensor."}${name.includes(".") ? name : `${P}_${name}`}`]?.state !== value) hass.set(name.includes(".") ? name : `sensor.${P}_${name}`, value);
  };
  tell("status", "Clean cycle in progress");
  let next = Math.max(0, RECORDED.findIndex(([second]) => second >= from) - 1);
  const step = (): void => {
    const [, phase, sub, position] = RECORDED[next]!;
    tell("cycle_phase", String(phase));
    tell("cycle_sub_status", String(sub));
    tell("globe_position", String(position));
    if (phase === 3) tell(`binary_sensor.${P}_needs_cleaning`, "off");
    if (phase === 1) {
      tell("status", "Ready");
      tell("last_cycle", new Date().toISOString());
      return;
    }
    next++;
    setTimeout(step, Math.max(0, started + RECORDED[next]![0] * 1000 - performance.now()));
  };
  step();
}

function scene(scenario: Scenario): (hass: FakeHass) => void {
  return (hass) => {
    const { states, entities } = pretend(scenario);
    Object.assign(hass.states, states);
    Object.assign(hass.entities, entities);
    for (const [id, [state, attributes]] of Object.entries(CAT_STATES)) hass.set(id, state, attributes);
    hass.set("image.luna", "2026-01-01T00:00:00+00:00", { entity_picture: face("#6b6f78", "#c5d86d") });
    hass.set("image.milo", "2026-01-01T00:00:00+00:00", { entity_picture: face("#d9a066", "#7fb069") });
    hass.devices[DEVICE] = { name: "Poobot" };
    behave(hass);
  };
}

mountHarness({
  scenarios: {
    ...Object.fromEntries((Object.keys(SCENARIOS) as Scenario[]).map((name) => [name, scene(name)])),
    cycle: (hass) => {
      scene("used")(hass);
      play(hass, Number(asked.get("from") ?? 0));
    },
  },
  create: (hass, params) => {
    const card = document.createElement("poobot-card") as PoobotCard;
    card.setConfig({ links: [{ name: "Phone alerts", detail: "Who gets them, and about what", path: "#my-alerts" }], ...(params.get("shell") === "black" ? { shell: "black" as const } : {}), ...(params.get("cats") === "0" ? {} : { cats: CATS.map((cat) => ({ ...cat, picture: `image.${cat.name.toLowerCase()}` })) }) });
    card.hass = Object.assign(hass.view(), { config: { components: ["poobots"] } }) as unknown as PoobotCard["hass"];
    const page = params.get("page") as Page | null;
    if (page) setTimeout(() => card.controller.open(page), 60);
    return card as unknown as HTMLElement;
  },
});
