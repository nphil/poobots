import assert from "node:assert/strict";
import { test } from "node:test";

import { SCENARIOS, makeHass } from "./robot.mjs";

globalThis.HTMLElement = class {};
globalThis.customElements = { get: () => undefined, define: () => {} };
globalThis.window = globalThis;
const { describeButtons, describeHealth, describeRobot, knownEnding, resolvePoobotEntities } = await import("../../www/poobot-card.js");

const NOW = Date.now();
const look = (scenario, change = {}) => {
  const hass = makeHass(scenario, { now: NOW });
  for (const [id, state] of Object.entries(change)) hass.states[id] = { ...hass.states[id], state };
  const map = resolvePoobotEntities(hass, {});
  const view = describeRobot(hass.states, map, NOW);
  return { hass, map, view, buttons: describeButtons(view, map) };
};
const box = (id) => id.replace(".", ".plant_room_box_");

test("finds the robot by itself and ignores other ESPHome devices", () => {
  const { map } = look("ready");
  assert.equal(map.preset, "esphome");
  assert.equal(map.status, box("sensor.status"));
  assert.equal(map.reset, box("button.reset"));
});

test("a missing Reset button never becomes Factory Reset", () => {
  const hass = makeHass("ready");
  delete hass.entities[box("button.reset")];
  delete hass.states[box("button.reset")];
  assert.equal(resolvePoobotEntities(hass, {}).reset, undefined);
  assert.equal(resolvePoobotEntities(hass, { prefix: "plant_room_box" }).reset, undefined);
  assert.equal(knownEnding("button.x_factory_reset"), "factory_reset");
  assert.equal(knownEnding("button.x_cat_1_tracker_reset"), "tracker_reset");
});

test("a status entity is never confused with hopper or cycle status", () => {
  const hass = makeHass("ready");
  delete hass.entities[box("sensor.status")];
  assert.equal(resolvePoobotEntities(hass, {}).status, undefined);
});

test("configured entities win", () => {
  const map = resolvePoobotEntities(makeHass("ready"), { entities: { catWeight: "sensor.other" } });
  assert.equal(map.catWeight, "sensor.other");
});

test("every scenario gets its own state", () => {
  const expected = {
    ready: "ready", cat: "cat_detected", waiting: "waiting", cleaning: "cleaning", dispensing: "cleaning", paused: "paused",
    drawerFull: "drawer_full", problems: "ready", bonnet: "bonnet_removed", fault: "fault", sleeping: "sleep", off: "off",
    offline: "offline",
  };
  for (const name of Object.keys(SCENARIOS)) assert.equal(look(name).view.status, expected[name], name);
});

test("firmware statuses that used to read as Ready", () => {
  for (const [raw, status] of [
    ["Powered off", "off"], ["Powering on", "starting"], ["Filter replacement in progress", "filter"],
    ["Cycle interrupted", "paused"], ["On battery", "battery"], ["Calibration in progress", "calibrating"],
  ]) {
    const { view } = look("ready", { [box("sensor.status")]: raw });
    assert.equal(view.status, status, raw);
    assert.equal(view.canClean, false, raw);
  }
});

test("an unknown status is shown as it is, not as Ready", () => {
  const { view } = look("ready", { [box("sensor.status")]: "some_new_state" });
  assert.equal(view.status, "other");
  assert.equal(view.label, "Some new state");
  assert.equal(view.canClean, false);
});

test("nothing can be started with a cat inside", () => {
  const { view, buttons } = look("cat");
  assert.equal(view.resting, false);
  assert.equal(view.canDispense, false);
  assert.equal(buttons.clean.enabled, false);
  assert.equal(buttons.reset.enabled, false);
  assert.equal(view.label, "Cat inside, 7.8 lb");
  // The scale notices the cat before the robot changes its status.
  assert.equal(look("ready", { [box("binary_sensor.weight_detected")]: "on" }).view.status, "cat_detected");
});

test("either sensor blocks every command, whatever the status says", () => {
  for (const sensor of ["weight_detected", "curtain_detected"]) {
    for (const state of ["on", "unknown", "unavailable"]) {
      for (const scenario of ["ready", "sleeping", "drawerFull", "paused", "fault", "bonnet"]) {
        const { view, buttons } = look(scenario, {
          [box("binary_sensor.weight_detected")]: "off", [box("binary_sensor.curtain_detected")]: "off", [box(`binary_sensor.${sensor}`)]: state,
        });
        const name = `${scenario}, ${sensor} ${state}`;
        assert.equal(buttons.clean.enabled, false, name);
        assert.equal(buttons.reset.enabled, false, name);
        assert.equal(view.canDispense, false, name);
      }
    }
  }
  assert.equal(look("ready", { [box("binary_sensor.curtain_detected")]: "on" }).view.label, "Something at the entrance");
});

test("a paused cycle can go on once both sensors are clear", () => {
  const { buttons } = look("paused", { [box("binary_sensor.curtain_detected")]: "off" });
  assert.deepEqual([buttons.clean.label, buttons.clean.enabled, buttons.reset.enabled], ["Carry on", true, true]);
  assert.equal(look("paused", { [box("binary_sensor.curtain_detected")]: "off" }).view.label, "Paused, goes on by itself");
  assert.equal(look("paused").view.label, "Paused, something is in the way");
  // The robot goes back to saying "in progress" when the cat leaves, although the globe still waits.
  const waiting = look("cleaning", { [box("sensor.cycle_sub_status")]: "4" });
  assert.equal(waiting.view.status, "paused");
  assert.equal(waiting.view.secondsLeft, null);
  assert.equal(waiting.buttons.clean.enabled, true);
  // A short planned stop is not a pause.
  assert.equal(look("cleaning", { [box("sensor.cycle_sub_status")]: "12" }).view.status, "cleaning");
});

test("no presence sensors, no guessing that a paused robot is empty", () => {
  const hass = makeHass("paused");
  for (const name of ["weight_detected", "curtain_detected"]) {
    delete hass.states[box(`binary_sensor.${name}`)];
    delete hass.entities[box(`binary_sensor.${name}`)];
  }
  const map = resolvePoobotEntities(hass, {});
  const buttons = describeButtons(describeRobot(hass.states, map, NOW), map);
  assert.equal(buttons.clean.enabled, false);
  assert.equal(buttons.reset.enabled, false);
});

test("the filter is only within reach once the globe stands still", () => {
  const change = { [box("sensor.status")]: "Filter replacement in progress" };
  // Also in the first moment, when the last known phase is still "home" and nothing turns yet.
  for (const phase of ["1", "14"]) {
    const turning = look("ready", { ...change, [box("sensor.cycle_phase")]: phase });
    assert.equal(turning.view.label, "Turning the globe for the filter");
    assert.equal(turning.buttons.reset.enabled, false);
  }
  const parked = look("ready", { ...change, [box("sensor.cycle_phase")]: "15" });
  assert.equal(parked.view.label, "Ready for a new filter");
  assert.equal(parked.buttons.reset.enabled, true);
});

test("a turning globe or a loaded scale blocks commands although the robot still says Ready", () => {
  for (const [sensor, state, status] of [
    ["sensor.cycle_phase", "2", "cleaning"], ["sensor.cycle_sub_status", "3", "cleaning"], ["sensor.globe_motor_current", "225", "cleaning"],
    ["sensor.cycle_sub_status", "4", "paused"], ["sensor.live_scale_weight", "2.5", "loaded"],
  ]) {
    const { view, buttons } = look("ready", { [box(sensor)]: state });
    assert.equal(view.status, status, sensor);
    assert.equal(view.resting, false, sensor);
    assert.equal(view.canDispense, false, sensor);
    if (status !== "paused") assert.deepEqual([buttons.clean.enabled, buttons.reset.enabled], [false, false], sensor);
  }
  assert.equal(look("ready", { [box("sensor.live_scale_weight")]: "2.5" }).view.label, "Weight on the scale, 2.5 lb");
});

test("a sensor that Home Assistant has not restored yet does not count as clear", () => {
  const hass = makeHass("ready");
  delete hass.states[box("binary_sensor.curtain_detected")];
  const map = resolvePoobotEntities(hass, {});
  const buttons = describeButtons(describeRobot(hass.states, map, NOW), map);
  assert.deepEqual([buttons.clean.enabled, buttons.reset.enabled], [false, false]);
});

test("turning the robot on starts a cycle, so not with a cat inside", () => {
  assert.deepEqual([look("off").buttons.clean.label, look("off").buttons.clean.enabled], ["Turn on", true]);
  for (const sensor of ["binary_sensor.weight_detected", "binary_sensor.curtain_detected"]) {
    assert.equal(look("off", { [box(sensor)]: "on" }).buttons.clean.enabled, false, sensor);
    // The switch in the settings asks for the same, also in the moment before the robot says "off".
    assert.equal(look("ready", { [box(sensor)]: "on" }).view.clear, false, sensor);
  }
  assert.equal(look("ready").view.clear && look("off").view.clear, true);
  assert.equal(look("off", { [box("sensor.live_scale_weight")]: "8" }).buttons.clean.enabled, false);
});

test("litter can only be added by a hopper that is there and at rest", () => {
  assert.equal(look("ready").view.canDispense, true);
  for (const status of ["Not connected", "Disabled", "Running"]) {
    assert.equal(look("ready", { [box("sensor.hopper_status")]: status }).view.canDispense, false, status);
  }
  assert.equal(look("ready", { [box("switch.hopper")]: "off" }).view.canDispense, false);
});

test("a robot whose mainboard went silent is not shown as Ready", () => {
  const { view, buttons } = look("ready", { [box("binary_sensor.mainboard_link")]: "off" });
  assert.equal(view.label, "Not responding");
  assert.equal(view.alerts[0].text, "The robot's mainboard does not answer");
  assert.equal(buttons.clean.enabled, false);
  assert.equal(buttons.reset.enabled, false);
});

test("counts down to the automatic clean", () => {
  const { view } = look("waiting");
  assert.equal(view.label, "Cleaning in 4:09");
  const off = look("waiting", { [box("switch.auto_cycle")]: "off" }).view;
  assert.equal(off.secondsLeft, null);
  assert.equal(off.label, "Waiting to clean");
});

test("time left in a cycle falls with every phase", () => {
  const start = look("cleaning").view.secondsLeft;
  const later = look("dispensing").view.secondsLeft;
  assert.ok(start > 105 && start < 120, String(start));
  assert.ok(later > 30 && later < 45, String(later));
});

test("a full drawer says when cleaning will stop", () => {
  assert.equal(look("drawerFull").view.alerts[0].text, "Stops cleaning after 2 more cycles");
  assert.equal(look("drawerFull", { [box("sensor.cycles_since_drawer_full")]: "3" }).view.alerts[0].text, "Cleaning has stopped");
  assert.equal(look("ready").view.drawer.note, "about 2 days left");
  // One high pile is enough for the robot, so 74% can be full. The heap keeps the volume of the level.
  const heap = look("drawerFull", { [box("sensor.waste_drawer_level")]: "74", [box("sensor.drawer_highest_pile")]: "101" }).view.drawer;
  assert.deepEqual([heap.note, heap.percent, heap.top, heap.sides], ["full, one high pile", 74, 100, 61]);
  const flat = look("ready", { [box("sensor.drawer_highest_pile")]: "unavailable" }).view.drawer;
  assert.deepEqual([flat.percent, flat.top, flat.sides], [60, 60, 60]);
  assert.equal(look("ready", { [box("sensor.drawer_cycles_until_full")]: "2" }).view.drawer.note, "nearly full");
  // From then on the robot refuses to clean, but it still has to be told the drawer was emptied.
  assert.equal(look("drawerFull").buttons.clean.enabled, true);
  const locked = look("drawerFull", { [box("sensor.cycles_since_drawer_full")]: "3" }).buttons;
  assert.equal(locked.clean.enabled, false);
  assert.deepEqual([locked.reset.label, locked.reset.enabled], ["Drawer emptied", true]);
});

test("quiet when all is well, clear when it is not", () => {
  assert.deepEqual(look("ready").view.alerts, []);
  assert.deepEqual(look("problems").view.alerts.map((a) => a.text), [
    "A visit was not cleaned", "Hopper needs litter", "Litter is low", "Wipe the lasers", "Automatic cleaning is off",
  ]);
});

test("the hopper shows dispensing and disappears when lifted off", () => {
  assert.equal(look("dispensing").view.hopper.running, true);
  const gone = look("ready", { [box("sensor.hopper_status")]: "Not connected" }).view;
  assert.equal(gone.hopper, null);
  assert.equal(gone.alerts[0].text, "Hopper not connected");
});

test("an offline robot claims nothing", () => {
  const { view } = look("offline");
  assert.equal(view.label, "Offline");
  assert.equal(view.drawer.percent, null);
  assert.equal(view.visit, "");
  assert.deepEqual(view.alerts, []);
});

test("health list flags what is unusual", () => {
  const healthy = look("ready");
  const list = describeHealth(healthy.hass.states, healthy.map, NOW);
  assert.ok(list.length >= 7);
  assert.ok(list.every((item) => !item.warn));
  assert.equal(list[1].value, "Completed in 2 min 18 s, 1 h ago");
  const bad = look("problems");
  const warned = describeHealth(bad.hass.states, bad.map, NOW).filter((item) => item.warn).map((item) => item.label);
  assert.deepEqual(warned, ["Last clean cycle", "Globe motor effort", "Lasers"]);
  const fault = look("fault");
  assert.deepEqual(describeHealth(fault.hass.states, fault.map, NOW)[0], {
    role: "status", label: "Robot", value: "Globe motor over-torque", warn: true,
  });
});

const make = (platform, ids, device = "d") => ({
  states: Object.fromEntries(Object.entries(ids).map(([id, state]) => [id, { entity_id: id, state, attributes: {}, last_changed: "" }])),
  entities: Object.fromEntries(Object.keys(ids).map((id) => [id, { entity_id: id, device_id: device, platform }])),
});

test("a card set to one robot never controls another", () => {
  const upstairs = make("esphome", { "sensor.box_status": "Ready", "sensor.box_waste_drawer_level": "10", "button.box_reset": "" }, "up");
  const second = make("esphome", { "sensor.box_2_status": "Ready", "sensor.box_2_waste_drawer_level": "90", "button.box_2_reset": "" }, "down");
  const both = { states: { ...upstairs.states, ...second.states }, entities: { ...upstairs.entities, ...second.entities } };
  const status = (config, hass = both) => resolvePoobotEntities(hass, config).status;
  assert.equal(status({ prefix: "box" }), "sensor.box_status");
  assert.equal(status({ prefix: "box_2" }), "sensor.box_2_status");
  assert.equal(status({ device_id: "down" }), "sensor.box_2_status");
  // The chosen robot is gone: show nothing rather than the other one.
  assert.equal(status({ prefix: "basement" }), undefined);
  assert.equal(status({ device_id: "gone" }), undefined);
  assert.equal(status({ name: "Basement" }), undefined);
  assert.match(describeRobot(both.states, resolvePoobotEntities(both, { prefix: "basement" }), NOW).label, /not found/);
  // Cards from before 0.4.0 were matched by their name. One robot needs no choosing.
  assert.equal(status({ name: "Box 2" }), "sensor.box_2_status");
  assert.equal(status({ name: "Poobot" }, upstairs), "sensor.box_status");
});

test("a prefix finds the whole robot, also entities that were renamed", () => {
  const hass = make("esphome", {
    "sensor.plant_room_box_last_visit": "", "sensor.plant_room_box_hall_sensor": "", "sensor.box_status": "Ready", "sensor.box_waste_drawer_level": "10",
  });
  const map = resolvePoobotEntities(hass, { prefix: "plant_room_box" });
  assert.equal(map.status, "sensor.box_status");
  assert.equal(map.lastVisit, "sensor.plant_room_box_last_visit");
});

test("still reads the stock cloud and local integrations", () => {
  const cloud = make("litterrobot", { "sensor.box_status_code": "ccp", "sensor.box_waste_drawer": "40", "vacuum.box_litter_box": "cleaning" });
  let map = resolvePoobotEntities(cloud, {});
  assert.equal(map.preset, "litterrobot");
  assert.equal(describeRobot(cloud.states, map, NOW).status, "cleaning");
  // The cloud's Reset may start a cycle, and "last seen" is the robot checking in, not a cat.
  const idle = make("litterrobot", {
    "sensor.box_status_code": "rdy", "sensor.box_waste_drawer": "40", "sensor.box_last_seen": "2026-12-22T10:00:00+00:00",
    "button.box_reset": "", "sensor.box_hopper_status": "empty",
  });
  map = resolvePoobotEntities(idle, {});
  const view = describeRobot(idle.states, map, NOW);
  assert.equal(view.visit, "");
  assert.equal(describeButtons(view, map).reset.label, "Reset");
  assert.notEqual(describeButtons(view, map).reset.ask, "");
  assert.deepEqual(view.alerts.map(({ text, role }) => [text, role]), [["Hopper needs litter", "hopperStatus"]]);
  const local = make("poobots", { "sensor.box_status": "cat_sensor_timing", "sensor.box_waste_drawer_level": "40" });
  map = resolvePoobotEntities(local, {});
  assert.equal(map.preset, "whiskerless");
  assert.equal(describeRobot(local.states, map, NOW).status, "waiting");
});

test("a robot that says it is locked out is believed without the counter", () => {
  for (const [platform, ids] of [
    ["poobots", { "sensor.box_status": "drawer_full_lockout", "sensor.box_waste_drawer_level": "90", "button.box_clean_cycle": "", "button.box_reset": "" }],
    ["litterrobot", { "sensor.box_status_code": "dfs", "sensor.box_waste_drawer": "100", "vacuum.box_litter_box": "error", "button.box_reset": "" }],
  ]) {
    const hass = make(platform, ids);
    const map = resolvePoobotEntities(hass, {});
    const buttons = describeButtons(describeRobot(hass.states, map, NOW), map);
    assert.deepEqual([buttons.clean.enabled, buttons.reset.enabled], [false, true], platform);
  }
  const low = make("litterrobot", { "sensor.box_status_code": "rdy", "sensor.box_waste_drawer": "10", "sensor.box_hopper_status": "litter_low" });
  assert.equal(describeRobot(low.states, resolvePoobotEntities(low, {}), NOW).alerts[0].text, "Hopper is running low");
});
