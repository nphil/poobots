import assert from "node:assert/strict";
import { test } from "node:test";
import { SCENARIOS, pretendHass } from "../dev/robot.ts";
import type { Scenario } from "../dev/robot.ts";
import type { Hass } from "../src/core/hass.ts";
import { readRobot } from "../src/core/robot.ts";
import { findRobot, knownEnding } from "../src/core/roles.ts";
import { acts, health, levels, notices, say } from "../src/core/words.ts";

const NOW = Date.now();
const EN = { language: "en-US" };
const box = (id: string): string => id.replace(".", ".plant_room_box_");

function describe(hass: Hass, config = {}) {
  const found = findRobot(hass, config);
  const robot = readRobot(hass.states, found, NOW);
  return { found, robot, said: say(robot, NOW, EN), acts: acts(robot), main: acts(robot)[0], notices: notices(robot, "none", [], null, NOW).map((n) => n.text) };
}

/** A scenario of the pretend robot, with some states changed. */
function look(scenario: Scenario, change: Record<string, string> = {}) {
  const hass = pretendHass(scenario, NOW);
  for (const [id, state] of Object.entries(change)) hass.states[id] = { ...hass.states[id]!, state };
  return { hass, ...describe(hass) };
}

/** Another robot, from its entity ids. */
function make(platform: string, ids: Record<string, string>, device = "d"): Hass {
  return {
    states: Object.fromEntries(Object.entries(ids).map(([id, state]) => [id, { entity_id: id, state, attributes: {}, last_changed: "" }])),
    entities: Object.fromEntries(Object.keys(ids).map((id) => [id, { entity_id: id, device_id: device, platform }])),
    callService: async () => undefined,
    callWS: async () => { throw new Error("no answer"); },
  };
}

test("finds the robot by itself and ignores other ESPHome devices", () => {
  const { found } = look("ready");
  assert.equal(found.preset, "esphome");
  assert.equal(found.map.status, box("sensor.status"));
  assert.equal(found.map.reset, box("button.reset"));
});

test("a missing Reset button never becomes Factory Reset", () => {
  const hass = pretendHass("ready");
  delete hass.entities![box("button.reset")];
  delete hass.states[box("button.reset")];
  assert.equal(findRobot(hass, {}).map.reset, undefined);
  assert.equal(findRobot(hass, { prefix: "plant_room_box" }).map.reset, undefined);
  assert.equal(knownEnding("button.x_factory_reset"), "factory_reset");
  assert.equal(knownEnding("button.x_cat_1_tracker_reset"), "tracker_reset");
});

test("a status entity is never confused with hopper or cycle status", () => {
  const hass = pretendHass("ready");
  delete hass.entities![box("sensor.status")];
  assert.equal(findRobot(hass, {}).map.status, undefined);
});

test("configured entities win", () => {
  assert.equal(findRobot(pretendHass("ready"), { entities: { catWeight: "sensor.other" } }).map.catWeight, "sensor.other");
});

test("the integration's own fault sensor is not the robot's", () => {
  const cloud = make("litterrobot", { "sensor.box_status_code": "rdy", "sensor.box_waste_drawer": "40", "binary_sensor.box_recurring_fault": "on" });
  assert.equal(describe(cloud).found.map.fault, undefined);
  assert.equal(describe(cloud).robot.status, "ready");
});

test("a card set to one robot never controls another", () => {
  const upstairs = make("esphome", { "sensor.box_status": "Ready", "sensor.box_waste_drawer_level": "10", "button.box_reset": "" }, "up");
  const second = make("esphome", { "sensor.box_2_status": "Ready", "sensor.box_2_waste_drawer_level": "90", "button.box_2_reset": "" }, "down");
  const both: Hass = { ...upstairs, states: { ...upstairs.states, ...second.states }, entities: { ...upstairs.entities, ...second.entities } };
  const status = (config: object, hass = both): string | undefined => findRobot(hass, config).map.status;
  assert.equal(status({ prefix: "box" }), "sensor.box_status");
  assert.equal(status({ prefix: "box_2" }), "sensor.box_2_status");
  assert.equal(status({ device_id: "down" }), "sensor.box_2_status");
  // The chosen robot is gone: show nothing rather than the other one.
  assert.equal(status({ prefix: "basement" }), undefined);
  assert.equal(status({ device_id: "gone" }), undefined);
  assert.equal(status({ name: "Basement" }), undefined);
  assert.equal(describe(both, { prefix: "basement" }).said.headline, "No robot found");
  // Cards from before 0.4.0 were matched by their name. One robot needs no choosing.
  assert.equal(status({ name: "Box 2" }), "sensor.box_2_status");
  assert.equal(status({ name: "Poobot" }, upstairs), "sensor.box_status");
});

test("a prefix finds the whole robot, also entities that were renamed", () => {
  const hass = make("esphome", { "sensor.plant_room_box_last_visit": "", "sensor.plant_room_box_globe_position": "", "sensor.box_status": "Ready", "sensor.box_waste_drawer_level": "10" });
  const { map } = findRobot(hass, { prefix: "plant_room_box" });
  assert.equal(map.status, "sensor.box_status");
  assert.equal(map.lastVisit, "sensor.plant_room_box_last_visit");
});

test("every scenario gets its own state, a headline and at most one bright button", () => {
  const expected: Record<Scenario, string> = {
    ready: "ready", used: "ready", cat: "cat_detected", waiting: "waiting", cleaning: "cleaning", dispensing: "cleaning", paused: "paused", drawerFull: "drawer_full", drawerUneven: "drawer_full", drawerBack: "loaded", retrying: "cleaning",
    stopped: "drawer_full", problems: "ready", bonnet: "bonnet_removed", fault: "fault", filter: "filter", sleeping: "sleep", off: "off", offline: "offline",
    hopperLow: "ready", hopperEmpty: "ready", hopperGone: "ready",
  };
  for (const name of Object.keys(SCENARIOS) as Scenario[]) {
    const { robot, said, acts: buttons } = look(name);
    assert.equal(robot.status, expected[name], name);
    assert.ok(said.headline, name);
    assert.ok(buttons.filter((act) => act.bright && act.enabled).length <= 1, name);
  }
});

test("firmware statuses that used to read as Ready", () => {
  for (const [raw, status] of [
    ["Powered off", "off"], ["Powering on", "starting"], ["Filter replacement in progress", "filter"], ["Cycle interrupted", "paused"], ["On battery", "battery"], ["Calibration in progress", "calibrating"],
  ] as const) {
    const { robot } = look("ready", { [box("sensor.status")]: raw });
    assert.equal(robot.status, status, raw);
    assert.equal(robot.canClean, false, raw);
  }
});

test("an unknown status is shown as it is, not as Ready", () => {
  const { robot, said } = look("ready", { [box("sensor.status")]: "some_new_state" });
  assert.equal(said.headline, "Some new state");
  assert.equal(robot.canClean, false);
});

test("nothing can be started with a cat inside", () => {
  const { robot, main, said } = look("cat");
  assert.deepEqual([robot.resting, robot.canDispense, robot.canReset, main!.enabled], [false, false, false, false]);
  assert.equal(said.headline, "Cat inside, 7.8\u00a0lb");
  // The scale notices the cat before the robot changes its status.
  assert.equal(look("ready", { [box("binary_sensor.weight_detected")]: "on" }).robot.status, "cat_detected");
});

test("either sensor blocks every command, whatever the status says", () => {
  for (const sensor of ["weight_detected", "curtain_detected"]) {
    for (const state of ["on", "unknown", "unavailable"]) {
      for (const scenario of ["ready", "sleeping", "drawerFull", "paused", "fault", "bonnet", "off"] as const) {
        const { robot } = look(scenario, { [box("binary_sensor.weight_detected")]: "off", [box("binary_sensor.curtain_detected")]: "off", [box("sensor.live_scale_weight")]: "0", [box(`binary_sensor.${sensor}`)]: state });
        const { canClean, canResume, canReset, canTurnOn, canDispense } = robot;
        assert.deepEqual([canClean, canResume, canReset, canTurnOn, canDispense], [false, false, false, false, false], `${scenario}, ${sensor} ${state}`);
      }
    }
  }
  assert.equal(look("ready", { [box("binary_sensor.curtain_detected")]: "on" }).said.headline, "Something at the entrance");
});

test("a paused cycle can go on once both sensors are clear", () => {
  const clear = { [box("binary_sensor.curtain_detected")]: "off", [box("binary_sensor.weight_detected")]: "off", [box("sensor.live_scale_weight")]: "0" };
  const free = look("paused", clear);
  assert.deepEqual(free.acts.map((act) => [act.label, act.enabled]), [["Carry on", true], ["Reset", true]]);
  assert.equal(free.said.detail, "Goes on by itself in a moment");
  assert.equal(look("paused").said.headline, "Paused, cat inside, 9.1\u00a0lb");
  // The robot goes back to saying "in progress" when the cat leaves, although the globe still waits.
  const waiting = look("cleaning", { [box("sensor.cycle_sub_status")]: "4", [box("sensor.globe_motor_current")]: "0" });
  assert.deepEqual([waiting.robot.status, waiting.robot.secondsLeft, waiting.main!.enabled, waiting.robot.globe.velocity], ["paused", null, true, 0]);
  // A short planned stop is not a pause, but the globe stands still.
  const planned = look("cleaning", { [box("sensor.cycle_sub_status")]: "12" }).robot;
  assert.deepEqual([planned.status, planned.globe.velocity], ["cleaning", 0]);
});

test("no presence sensors, no guessing that a paused robot is empty", () => {
  const hass = pretendHass("paused");
  hass.states[box("sensor.live_scale_weight")]!.state = "0";
  for (const name of ["weight_detected", "curtain_detected"]) {
    delete hass.states[box(`binary_sensor.${name}`)];
    delete hass.entities![box(`binary_sensor.${name}`)];
  }
  const { robot } = describe(hass);
  assert.deepEqual([robot.canResume, robot.canReset], [false, false]);
});

test("the filter is only within reach once the globe stands still", () => {
  // Also in the first moment, when the last known phase is still "home" and nothing turns yet.
  for (const phase of ["1", "14"]) {
    const turning = look("filter", { [box("sensor.cycle_phase")]: phase });
    assert.deepEqual([turning.said.headline, turning.acts.length, turning.robot.canReset], ["Turning the globe", 0, false]);
  }
  const parked = look("filter");
  assert.deepEqual([parked.said.headline, parked.main!.label, parked.main!.enabled], ["Ready for a new filter", "Done", true]);
});

test("a turning globe or a loaded scale blocks commands although the robot still says Ready", () => {
  for (const [sensor, state, status] of [
    ["sensor.cycle_phase", "2", "cleaning"], ["sensor.cycle_sub_status", "3", "cleaning"], ["sensor.globe_motor_current", "225", "cleaning"], ["sensor.cycle_sub_status", "4", "paused"], ["sensor.live_scale_weight", "2.5", "loaded"],
  ] as const) {
    const { robot } = look("ready", { [box(sensor)]: state });
    assert.equal(robot.status, status, sensor);
    assert.deepEqual([robot.resting, robot.canClean, robot.canDispense], [false, false, false], sensor);
    if (status !== "paused") assert.equal(robot.canReset, false, sensor);
  }
  assert.equal(look("ready", { [box("sensor.live_scale_weight")]: "2.5" }).said.detail, "2.5\u00a0lb");
});

test("the drawer that goes back in is not a cat, and only a person may say so", () => {
  /** Weight on the scale since `lies` seconds; the entrance last changed `beam` seconds ago. */
  const weigh = (status: string, lies: number, beam: number, entrance = "off", change: Record<string, string> = {}) => {
    const { hass } = look("drawerBack", { [box("sensor.status")]: status, [box("binary_sensor.curtain_detected")]: entrance, ...change });
    hass.states[box("binary_sensor.weight_detected")]!.last_changed = new Date(NOW - lies * 1000).toISOString();
    hass.states[box("binary_sensor.curtain_detected")]!.last_changed = new Date(NOW - beam * 1000).toISOString();
    return describe(hass);
  };
  const { robot, said, acts: buttons } = weigh("Ready", 60, 250);
  assert.deepEqual([said.headline, said.detail], ["Something on the scale", "2.9\u00a0lb"]);
  assert.deepEqual(buttons.map((act) => [act.press, act.enabled, act.hold]), [["reset", true, true]]);
  // It stays unsafe for everything that turns the globe.
  assert.deepEqual([robot.canZero, robot.canReset, robot.canClean, robot.canDispense, robot.resting], [true, false, false, false, false]);
  // Fresh litter: the robot itself takes it for a cat.
  assert.equal(weigh("Cat detected", 1700, 2060).robot.canZero, true);
  // Real cats: through the beam 3 seconds before, or at last 15 seconds after the scale felt them. Then there is nothing to zero, however long they stay.
  for (const [lies, beam] of [[90, 93], [90, 75], [600, 601], [21, 40]] as const) {
    for (const status of ["Ready", "Cat detected"]) assert.deepEqual([weigh(status, lies, beam).robot.status, weigh(status, lies, beam).robot.canZero], ["cat_detected", false], `${status}, ${lies}, ${beam}`);
  }
  // Too early to tell, somebody at the entrance, an entrance nobody knows about, or a globe that turns.
  for (const one of [weigh("Ready", 10, 250), weigh("Ready", 60, 250, "on"), weigh("Ready", 60, 250, "unknown"), weigh("Ready", 60, 250, "off", { [box("sensor.cycle_phase")]: "2" }), weigh("Cycle interrupted", 60, 250)]) assert.equal(one.robot.canZero, false);
});

test("a sensor that Home Assistant has not restored yet does not count as clear", () => {
  const hass = pretendHass("ready");
  delete hass.states[box("binary_sensor.curtain_detected")];
  const { robot } = describe(hass);
  assert.deepEqual([robot.canClean, robot.canReset], [false, false]);
});

test("turning the robot on starts a cycle, so not with a cat inside", () => {
  assert.deepEqual([look("off").main!.label, look("off").main!.enabled], ["Turn on", true]);
  assert.equal(look("off", { [box("binary_sensor.weight_detected")]: "on" }).main!.enabled, false);
  assert.equal(look("off", { [box("sensor.live_scale_weight")]: "8" }).main!.enabled, false);
});

test("litter can only be added by a hopper that is there and at rest", () => {
  assert.equal(look("ready").robot.canDispense, true);
  for (const status of ["Not connected", "Disabled", "Running"]) assert.equal(look("ready", { [box("sensor.hopper_status")]: status }).robot.canDispense, false, status);
  assert.equal(look("ready", { [box("switch.hopper")]: "off" }).robot.canDispense, false);
});

test("a robot whose mainboard went silent is not shown as Ready", () => {
  const { robot, said, main } = look("ready", { [box("binary_sensor.mainboard_link")]: "off" });
  assert.equal(said.headline, "Not responding");
  assert.deepEqual([main!.enabled, robot.canReset], [false, false]);
});

test("says clean only when it knows, and leaves a robot that cleans by itself alone", () => {
  assert.deepEqual([look("ready").said.headline, look("ready").main!.bright], ["Clean and ready", false]);
  const used = look("used");
  assert.deepEqual([used.said.headline, used.said.detail, used.main!.bright, used.main!.enabled], ["Used, not cleaned yet", "Cleans by itself in a few minutes", false, true]);
  const manual = look("used", { [box("switch.auto_cycle")]: "off" });
  assert.deepEqual([manual.said.detail, manual.main!.bright], ["Automatic cleaning is off", true]);
  const forgotten = look("used", { [box("binary_sensor.cleaning_overdue")]: "on" });
  assert.deepEqual([forgotten.said.headline, forgotten.main!.bright], ["A visit was not cleaned", true]);
  // Older firmware does not tell; the two times do, and after a restart nobody knows.
  const older = { [box("binary_sensor.needs_cleaning")]: "unavailable" };
  assert.equal(look("ready", older).said.headline, "Clean and ready");
  assert.equal(look("ready", { ...older, [box("sensor.last_visit")]: new Date(NOW - 60_000).toISOString() }).said.headline, "Used, not cleaned yet");
  assert.equal(look("ready", { ...older, [box("sensor.last_cycle")]: "unknown" }).said.headline, "Ready");
});

test("a cat that never leaves is something in the entrance", () => {
  assert.equal(look("cat", { [box("binary_sensor.cleaning_overdue")]: "on" }).said.headline, "Waiting for too long");
});

test("counts down to the automatic clean", () => {
  const { said, acts: buttons } = look("waiting");
  assert.equal(said.headline, "Cleaning in 4:09");
  assert.equal(buttons.length, 0);
  const off = look("waiting", { [box("switch.auto_cycle")]: "off" });
  assert.deepEqual([off.robot.secondsLeft, off.said.headline], [null, "Waiting to clean"]);
});

test("the time left follows the globe, not the clock", () => {
  const { robot } = look("cleaning");
  assert.ok(robot.secondsLeft! > 95 && robot.secondsLeft! < 105, String(robot.secondsLeft));
  // The same moment by the clock, but the globe is further.
  const further = look("cleaning", { [box("sensor.globe_position")]: "-150" }).robot;
  assert.ok(further.secondsLeft! < robot.secondsLeft! - 15);
  assert.ok(further.progress! > robot.progress!);
  // A robot that does not say where its globe is.
  const silent = look("cleaning", { [box("sensor.globe_position")]: "unknown" }).robot;
  assert.ok(Math.abs(silent.globe.angle + 88) < 3, String(silent.globe.angle));
  assert.ok(silent.globe.velocity < 0);
});

test("a full drawer says when cleaning will stop, and what to do", () => {
  const full = look("drawerFull");
  assert.deepEqual([full.said.headline, full.said.detail], ["The drawer is full", "Cleans 2 times more, then it stops"]);
  assert.deepEqual(full.acts.map((act) => [act.press, act.enabled, act.bright]), [["drawer", true, true], ["clean", true, false]]);
  const stopped = look("stopped");
  assert.equal(stopped.said.headline, "Stopped, the drawer is full");
  // From then on the robot refuses to clean, but it still has to be told the drawer was emptied.
  assert.deepEqual([stopped.acts.length, stopped.robot.canClean, stopped.robot.canReset], [1, false, true]);
});

test("levels carry their own notes", () => {
  const notes = (scenario: Scenario, change = {}): string[] => levels(look(scenario, change).robot).map((level) => `${level.label}: ${level.note}`);
  assert.deepEqual(notes("ready"), ["Drawer: about 2 days left", "Litter: "]);
  assert.equal(notes("problems")[1], "Litter: low, hopper empty");
  assert.equal(notes("ready", { [box("sensor.drawer_cycles_until_full")]: "2" })[0], "Drawer: nearly full");
  assert.equal(notes("dispensing")[1], "Litter: adding litter");
  assert.equal(notes("drawerFull")[0], "Drawer: full");
  assert.equal(notes("drawerUneven")[0], "Drawer: nearly full");
});

test("the drawer is drawn as the lasers measured it", () => {
  const drawer = (scenario: Scenario, change = {}) => look(scenario, change).robot.drawer;
  assert.deepEqual([drawer("drawerUneven").heights, drawer("drawerUneven").measured], [[91, 95, 47], true]);
  assert.deepEqual(drawer("drawerFull").heights, [91, 107, 66]);
  // Three readings that do not belong to this level: one got lost, or Reset has just emptied it.
  const old = drawer("drawerFull", { [box("sensor.waste_drawer_level")]: "74", [box("sensor.drawer_highest_pile")]: "101" });
  assert.deepEqual([old.measured, old.heights], [false, [61, 100, 61]]);
  const emptied = drawer("drawerUneven", { [box("sensor.waste_drawer_level")]: "0", [box("binary_sensor.waste_drawer_full")]: "off" });
  assert.deepEqual([emptied.measured, emptied.heights, emptied.top], [false, [0, 0, 0], 0]);
  // Older firmware: the average and the highest pile, or the average alone.
  const older = { [box("sensor.waste_pile_left")]: "unavailable" };
  assert.deepEqual(drawer("drawerUneven", older).heights, [67.65, 95.7, 67.65]);
  assert.deepEqual(drawer("ready", { ...older, [box("sensor.drawer_highest_pile")]: "unavailable" }).heights, [46, 46, 46]);
});

test("called full, but the highest pile is below the line: it goes on, and levelling helps", () => {
  const { robot, said } = look("drawerUneven");
  assert.deepEqual([said.headline, said.detail], ["The drawer is nearly full", "Level the pile for about 9 more cleans"]);
  assert.deepEqual([robot.canClean, robot.drawer.stopped, robot.drawer.over, robot.drawer.tone], [true, false, false, "warn"]);
  const level = { [box("sensor.waste_pile_left")]: "76", [box("sensor.waste_pile_middle")]: "80", [box("sensor.waste_pile_right")]: "76", [box("sensor.drawer_highest_pile")]: "80" };
  assert.equal(look("drawerUneven", level).said.detail, "Empty it soon");
  // Once it has stopped, only emptying helps.
  assert.deepEqual([look("stopped").robot.drawer.levelled, look("stopped").said.detail], [null, "Empty it, then it goes on by itself"]);
});

test("over-torque that the robot gets over by itself is part of the clean", () => {
  const { robot, said, acts: buttons } = look("retrying");
  assert.deepEqual([robot.status, said.detail, buttons.length], ["cleaning", "Hard to turn, trying again", 0]);
  assert.ok(robot.secondsLeft! > 110 && !robot.globe.moving);
  // One that lasts, or that ends the clean, needs a person.
  assert.equal(look("fault").robot.status, "fault");
  assert.equal(look("retrying", { [box("sensor.cycle_phase")]: "1" }).robot.status, "fault");
});

test("the hopper says whether there is litter, never how much", () => {
  const fill = (change: Record<string, string>) => look("ready", change).robot.hopper!.fill;
  const level = box("sensor.hopper_level");
  // The firmware's level is how hard the feeder works: it drops below 40% only with the last top-ups.
  assert.deepEqual(["100", "45", "40", "39", "5"].map((state) => fill({ [level]: state })), ["some", "some", "some", "low", "low"]);
  assert.equal(fill({ [level]: "unknown" }), null);
  assert.equal(fill({ [level]: "100", [box("binary_sensor.hopper_empty")]: "on" }), "empty");
  for (const state of ["100", "unknown"]) assert.deepEqual(levels(look("ready", { [level]: state }).robot).map(({ label, note, loud }) => [label, note, loud])[1], ["Litter", "", false]);
  // Other integrations measure something else there. Their status is what counts.
  const other = describe(make("poobots", { "sensor.box_status": "ready", "sensor.box_waste_drawer_level": "40", "sensor.box_hopper_status": "ready", "sensor.box_hopper_level": "20" }));
  assert.equal(other.robot.hopper!.fill, "some");
  assert.equal(look("ready", { [box("switch.hopper")]: "off" }).robot.hopper, null);
});

test("quiet when all is well, clear when it is not", () => {
  assert.deepEqual(look("ready").notices, []);
  assert.deepEqual(look("problems").notices, ["Wipe the lasers at the entrance", "Automatic cleaning is off"]);
  const gone = look("ready", { [box("sensor.hopper_status")]: "Not connected" });
  assert.equal(gone.robot.hopper, null);
  assert.deepEqual([gone.notices, levels(gone.robot)[1]!.note, levels(gone.robot)[1]!.loud], [[], "hopper not connected", true]);
});

test("an offline robot claims nothing", () => {
  const { robot, said, notices: list } = look("offline");
  assert.equal(said.headline, "Offline");
  assert.deepEqual([robot.drawer.percent, robot.visit.at, robot.used, list], [null, null, null, []]);
});

test("sleeps until its own time", () => {
  assert.equal(look("sleeping").said.headline, "Sleeping until 7:00 AM");
  assert.equal(look("sleeping", { [box("binary_sensor.needs_cleaning")]: "on" }).said.detail, "Cleans up when it wakes");
});

test("health flags what is unusual", () => {
  const good = look("ready");
  const facts = health(good.hass.states, good.found, good.robot, NOW);
  assert.ok(facts.length >= 7);
  assert.ok(facts.every((fact) => !fact.warn));
  assert.equal(facts[0]!.value, "Completed in 2\u00a0min 6\u00a0s, 1 h ago");
  const bad = look("problems");
  assert.deepEqual(health(bad.hass.states, bad.found, bad.robot, NOW).filter((fact) => fact.warn).map((fact) => fact.label), ["Last clean", "Globe motor", "Entrance lasers"]);
  const fault = look("fault");
  assert.deepEqual(health(fault.hass.states, fault.found, fault.robot, NOW)[0], { role: "status", label: "Robot", value: "Globe motor over-torque", warn: true });
});

test("still reads the stock cloud and local integrations", () => {
  const cloud = describe(make("litterrobot", { "sensor.box_status_code": "ccp", "sensor.box_waste_drawer": "40", "vacuum.box_litter_box": "cleaning" }));
  assert.deepEqual([cloud.found.preset, cloud.robot.status], ["litterrobot", "cleaning"]);
  // "Last seen" is the robot checking in, not a cat.
  const idle = describe(make("litterrobot", { "sensor.box_status_code": "rdy", "sensor.box_waste_drawer": "40", "sensor.box_last_seen": "2026-12-22T10:00:00+00:00", "button.box_reset": "", "sensor.box_hopper_status": "empty" }));
  assert.deepEqual([idle.said.headline, idle.said.detail, levels(idle.robot)[1]!.note], ["Ready", "", "hopper empty"]);
  const local = describe(make("poobots", { "sensor.box_status": "cat_sensor_timing", "sensor.box_waste_drawer_level": "40" }));
  assert.deepEqual([local.found.preset, local.robot.status], ["whiskerless", "waiting"]);
  const low = describe(make("litterrobot", { "sensor.box_status_code": "rdy", "sensor.box_waste_drawer": "10", "sensor.box_hopper_status": "litter_low" }));
  assert.equal(levels(low.robot)[1]!.note, "hopper low");
});

test("a robot that says it is locked out is believed without the counter", () => {
  for (const hass of [
    make("poobots", { "sensor.box_status": "drawer_full_lockout", "sensor.box_waste_drawer_level": "90", "button.box_clean_cycle": "", "button.box_reset": "" }),
    make("litterrobot", { "sensor.box_status_code": "dfs", "sensor.box_waste_drawer": "100", "vacuum.box_litter_box": "error", "button.box_reset": "" }),
  ]) {
    const { robot, said } = describe(hass);
    assert.deepEqual([robot.canClean, robot.canReset, said.headline], [false, true, "Stopped, the drawer is full"]);
  }
});
