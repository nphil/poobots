import assert from "node:assert/strict";
import { test } from "node:test";
import type { States } from "../src/core/hass.ts";
import { cleanedAfter, nameVisits, readDiary, whose } from "../src/core/visits.ts";
import type { Change } from "../src/core/visits.ts";

const MAP = { lastVisit: "sensor.last_visit", catWeight: "sensor.weight", visitDuration: "sensor.duration", lastCycle: "sensor.last_cycle", lastCycleResult: "sensor.result" };
const DAY = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10);
const at = (time: string): number => Date.parse(`${DAY}T${time}Z`);
const changes = (list: Array<[time: string, value: string]>): Change[] => list.map(([time, value]) => ({ at: at(time), value: /^\d\d:/.test(value) ? `${DAY}T${value}+00:00` : value }));

/** A real night: three visits, the last one without a weight, two restarts of the Wi-Fi module, and one of Home Assistant. */
const NIGHT: Record<string, Change[]> = {
  "sensor.last_visit": changes([["04:55:00", "unknown"], ["05:08:45", "05:08:15"], ["05:33:36", "05:33:05"], ["05:44:31", "05:44:00"], ["05:57:50", "unavailable"], ["05:58:02", "05:44:00"], ["06:12:31", "unavailable"], ["06:12:32", "05:44:00"]]),
  "sensor.weight": changes([["04:55:00", "unknown"], ["05:08:45", "7.90999984741211"], ["05:33:36", "7.96000003814697"], ["05:44:31", "unknown"], ["05:57:50", "unavailable"], ["05:58:02", "unknown"]]),
  "sensor.duration": changes([["04:55:00", "unknown"], ["05:08:45", "113.0"], ["05:33:36", "76.0"], ["05:44:31", "123.0"], ["05:57:50", "unavailable"], ["05:58:02", "123.0"]]),
  "sensor.last_cycle": changes([["05:02:38", "05:02:37"], ["05:17:22", "05:17:21"], ["05:44:32", "05:44:31"], ["05:53:07", "05:53:06"], ["05:57:50", "unavailable"], ["05:58:02", "unknown"]]),
  "sensor.result": changes([["05:02:38", "Completed"], ["05:44:32", "Stopped early"], ["05:53:07", "Completed"], ["05:58:02", "unknown"]]),
};

test("reads a real night back, each visit once", () => {
  const { visits, cleans, since } = readDiary(NIGHT, MAP, {});
  assert.equal(since, at("04:55:00"));
  assert.deepEqual(visits.map((visit) => [visit.at, visit.weight?.toFixed(2) ?? null, visit.seconds]), [[at("05:08:15"), "7.91", 113], [at("05:33:05"), "7.96", 76], [at("05:44:00"), null, 123]]);
  assert.deepEqual(cleans.map((clean) => [clean.at, clean.completed]), [[at("05:02:37"), true], [at("05:17:21"), true], [at("05:44:31"), false], [at("05:53:06"), true]]);
  // A clean that was cut short cleans nothing.
  assert.equal(cleanedAfter(visits[2]!, cleans)?.at, at("05:53:06"));
  assert.equal(cleanedAfter({ at: at("05:54:00"), weight: null, seconds: null }, cleans), undefined);
});

test("weights in kilograms are compared in pounds", () => {
  const kilos: States = { "sensor.weight": { entity_id: "sensor.weight", state: "", attributes: { unit_of_measurement: "kg" } } };
  assert.equal(readDiary({ ...NIGHT, "sensor.weight": changes([["05:08:45", "3.6"]]) }, MAP, kilos).visits[0]!.weight?.toFixed(1), "7.9");
});

test("nothing recorded, nothing claimed", () => {
  assert.deepEqual(readDiary({}, MAP, {}), { visits: [], cleans: [], since: Infinity });
  assert.deepEqual(readDiary({}, {}, {}), { visits: [], cleans: [], since: Infinity });
});

test("a visit gets a name only when the weight is clear", () => {
  const cats = [{ name: "Luna", weight: "a" }, { name: "Milo", weight: "b" }, { name: "Ghost" }];
  const states: States = { a: { entity_id: "a", state: "7.9", attributes: {} }, b: { entity_id: "b", state: "4", attributes: { unit_of_measurement: "kg" } } };
  assert.equal(whose({ weight: 7.7 }, cats, states), 0);
  assert.equal(whose({ weight: 8.9 }, cats, states), 1);
  assert.equal(whose({ weight: 8.35 }, cats, states), -1, "right between the two");
  assert.equal(whose({ weight: 12 }, cats, states), -1, "neither of them");
  assert.equal(whose({ weight: null }, cats, states), -1);
  assert.equal(whose({ weight: 7.9 }, [], states), -1);
});

test("a recorded visit is that cat's, whatever the scale says", () => {
  const cats = [{ name: "Luna", weight: "a", visits: "luna.visits" }, { name: "Milo", weight: "b", visits: "milo.visits" }];
  const states: States = { a: { entity_id: "a", state: "7.9", attributes: {} }, b: { entity_id: "b", state: "9.6", attributes: {} } };
  const { visits } = readDiary(NIGHT, MAP, {});
  // One helper without a time zone, as Home Assistant's date and time helpers are, and one sensor with. Records began after the first visit.
  const local = (time: string): string => new Date(at(time) - 5 * 3_600_000).toISOString().slice(0, 19).replace("T", " ");
  const history = { "luna.visits": [{ at: at("05:20:00"), value: "unknown" }], "milo.visits": [{ at: at("05:20:00"), value: local("01:00:00") }, { at: at("05:33:37"), value: local("05:33:05") }] };
  nameVisits(visits, cats, history, "Etc/GMT+5");
  assert.deepEqual(visits.map((visit) => visit.cat), [undefined, 1, -1]);
  assert.deepEqual(visits.map((visit) => whose(visit, cats, states)), [0, 1, -1], "by weight only before there were records");
  nameVisits(visits, cats, { "luna.visits": [{ at: at("05:20:00"), value: new Date(at("05:44:00")).toISOString() }] }, "Etc/GMT+5");
  assert.deepEqual(visits.map((visit) => visit.cat), [undefined, -1, 0]);
});

test("without records only the weight counts", () => {
  const { visits } = readDiary(NIGHT, MAP, {});
  nameVisits(visits, [{ name: "Luna", weight: "a" }], {});
  assert.ok(visits.every((visit) => visit.cat === undefined));
});
