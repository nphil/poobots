/** The test page: `npm run dev`. Besides the states of dev/robot.ts there is `cycle`, a recorded clean played in real time (`from=40` starts 40 seconds in).
 *  `page=drawer|litter|visits|cleans|cleaning|night|care|robot` opens a sheet, `shell=black`, `cats=0`, `refuse=1` lets the robot ignore every command.
 *  `diary=0` is a home without the integration's diary, `odd=more|less|absent|often|gone|unsure|new|unnamed` changes the visits, `cat=luna` opens that cat's tab, `live=1` the camera.
 *  `rough=once|again|worse|pinch|new` changes the cleans. `film=broken` is a video that cannot be played. Without a diary `history=20` lets the history fail for the first 20 seconds, `history=never` for good. */
import { mountHarness } from "lucent-ha/harness";
import type { FakeHass } from "lucent-ha/harness";
import "../src/main.ts";
import type { PoobotCard } from "../src/card.ts";
import type { Page } from "../src/core/words.ts";
import { CATS, CAT_STATES, DEVICE, P, RECORDED, SCENARIOS, pretend, pretendDiary, pretendWeek } from "./robot.ts";
import type { Oddity, Rough, Scenario } from "./robot.ts";
import type { DiaryMessage } from "../src/core/diary.ts";

const asked = new URLSearchParams(location.search);

/** Draws a cat's face for the picture entities. */
function face(fur: string, eyes: string): string {
  return `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 80"><rect width="80" height="80" fill="#cfd8dc"/><path d="M14 80c0-22 10-34 26-34s26 12 26 34z" fill="${fur}"/><path d="M18 40 20 12l14 12h12l14-12 2 28c0 14-10 22-22 22S18 54 18 40z" fill="${fur}"/><circle cx="31" cy="38" r="4.500" fill="${eyes}"/><circle cx="49" cy="38" r="4.500" fill="${eyes}"/><circle cx="31" cy="38" r="2" fill="#111"/><circle cx="49" cy="38" r="2" fill="#111"/><path d="M37 47h6l-3 3.500z" fill="#d98880"/></svg>`)}`;
}

/** The room as its camera sees it at night, without and with a cat. */
function room(fur = ""): string {
  const cat = fur ? `<path d="M610 640c0-60 30-92 76-92s76 32 76 92v44H610z" fill="${fur}"/><path d="M640 560l6-46 30 22h22l30-22 6 46c0 28-20 44-47 44s-47-16-47-44z" fill="${fur}"/>` : "";
  return `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 900"><rect width="1600" height="900" fill="#8b8f93"/><rect y="820" width="1600" height="80" fill="#55585b"/><rect x="170" y="470" width="260" height="370" fill="#34373a"/><path d="M1120 0h480v430h-480z" fill="#6d7175"/><ellipse cx="630" cy="600" rx="190" ry="185" fill="#d8dadc"/><circle cx="630" cy="600" r="138" fill="#3a3d41"/><path d="M500 640a138 138 0 0 0 260 0z" fill="#767268"/>${cat}<path d="M500 760h260l-20 120H520z" fill="#c4c7ca"/></svg>`)}`;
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
    if (message.type === "auth/sign_path" && String(message["path"]).includes("/video/")) return film.then((path) => ({ path }));
    if (message.type === "auth/sign_path") return { path: room(Number.parseInt(String(message["path"]).split("/").at(-1)!, 36) % 2 ? "#a7abaf" : "#47494c") };
    if (message.type === "poobots/visit/name") {
      if (asked.get("refuse") === "1") throw new Error("The integration did not answer");
      const { visits } = pretended;
      const visit = visits.find((one) => one.id === message["visit"])!;
      const cat = message["cat"] as string | null;
      Object.assign(visit, { cat, by: "person" });
      setTimeout(() => tell(cat === "nobody" ? { type: "gone", id: visit.id } : { type: "visit", visit: { ...visit } }), 300);
      return null;
    }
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

/** Two seconds of a cat that turns around, as a real video file. `film=broken` is one that cannot be played. */
const film = (async () => {
  if (asked.get("film") === "broken") return "data:video/mp4;base64,AAAA";
  const canvas = Object.assign(document.createElement("canvas"), { width: 420, height: 490 });
  const pen = canvas.getContext("2d")!;
  const recorder = new MediaRecorder(canvas.captureStream(15));
  const parts: Blob[] = [];
  recorder.ondataavailable = ({ data }) => parts.push(data);
  const done = new Promise((ready) => (recorder.onstop = ready));
  recorder.start();
  for (let i = 0; i < 30; i++) {
    pen.fillStyle = "#8b8f93";
    pen.fillRect(0, 0, 420, 490);
    pen.fillStyle = "#3a3d41";
    pen.beginPath();
    pen.arc(210, 200, 150, 0, 7);
    pen.fill();
    pen.fillStyle = "#6b6f78";
    pen.beginPath();
    pen.ellipse(210 + 40 * Math.sin(i / 5), 260, 80, 55, 0, 0, 7);
    pen.fill();
    await new Promise((next) => setTimeout(next, 66));
  }
  recorder.stop();
  await done;
  return URL.createObjectURL(new Blob(parts, { type: recorder.mimeType }));
})();

let pretended: Extract<DiaryMessage, { type: "all" }>;
let tell: (message: DiaryMessage) => void = () => undefined;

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
    hass.set("camera.room", "idle", { entity_picture: room(scenario === "cat" ? "#47494c" : ""), supported_features: 0 });
    behave(hass);
    pretended = pretendDiary(states, (asked.get("odd") ?? "none") as Oddity, Date.now(), (asked.get("rough") ?? "none") as Rough);
    hass.onSubscribe = (message, send) => {
      if (message.type !== "poobots/diary") return;
      tell = send;
      setTimeout(() => send(pretended), Number(asked.get("wait") ?? 0.05) * 1000);
    };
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
    const config = { components: params.get("diary") === "0" ? [] : ["poobots"] };
    const view = hass.view.bind(hass);
    hass.view = () => Object.assign(view(), { config });
    card.hass = hass.view() as unknown as PoobotCard["hass"];
    const page = params.get("page") as Page | null;
    if (page) setTimeout(() => (page === "visits" ? card.controller.openVisits(params.get("cat")) : card.controller.open(page)), 120);
    if (params.get("live") === "1") setTimeout(() => card.controller.watch(true), 200);
    return card as unknown as HTMLElement;
  },
});
