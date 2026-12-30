import assert from "node:assert/strict";
import { test } from "node:test";
import { furOf, lastCounted, told } from "../src/core/diary.ts";
import type { Cat, DiaryMessage, Habit, Visit } from "../src/core/diary.ts";
import { dayAfter, dayWeights, lastWeek, useOf, usualStay, weightTrend } from "../src/core/habits.ts";
import { compare, unusual } from "../src/core/words.ts";
import type { States } from "../src/core/hass.ts";
import { nameVisits, readVisits, upToNow, whose } from "../src/core/visits.ts";
import type { Change } from "../src/core/visits.ts";
import { spread } from "../src/ui/week.ts";

const MAP = { lastVisit: "sensor.last_visit", catWeight: "sensor.weight", visitDuration: "sensor.duration", lastCycle: "sensor.last_cycle", lastCycleResult: "sensor.result" };
const DAY = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10);
const at = (time: string): number => Date.parse(`${DAY}T${time}Z`);
const changes = (list: Array<[time: string, value: string]>): Change[] => list.map(([time, value]) => ({ at: at(time), value: /^\d\d:/.test(value) ? `${DAY}T${value}+00:00` : value }));
const cat = (id: string, weight: number | null): Cat => ({ id, name: id, weight, color: "#000", picture: null, looks: null });
const LUNA = cat("Luna", 7.9);
const MILO = cat("Milo", 9.6);

/** A real night: three visits, the last one without a weight, two restarts of the Wi-Fi module, and one of Home Assistant. */
const NIGHT: Record<string, Change[]> = {
  "sensor.last_visit": changes([["04:55:00", "unknown"], ["05:08:45", "05:08:15"], ["05:33:36", "05:33:05"], ["05:44:31", "05:44:00"], ["05:57:50", "unavailable"], ["05:58:02", "05:44:00"], ["06:12:31", "unavailable"], ["06:12:32", "05:44:00"]]),
  "sensor.weight": changes([["04:55:00", "unknown"], ["05:08:45", "7.90999984741211"], ["05:33:36", "7.96000003814697"], ["05:44:31", "unknown"], ["05:57:50", "unavailable"], ["05:58:02", "unknown"]]),
  "sensor.duration": changes([["04:55:00", "unknown"], ["05:08:45", "113.0"], ["05:33:36", "76.0"], ["05:44:31", "123.0"], ["05:57:50", "unavailable"], ["05:58:02", "123.0"]]),
  "sensor.last_cycle": changes([["05:02:38", "05:02:37"], ["05:17:22", "05:17:21"], ["05:44:32", "05:44:31"], ["05:53:07", "05:53:06"], ["05:57:50", "unavailable"], ["05:58:02", "unknown"]]),
  "sensor.result": changes([["05:02:38", "Completed"], ["05:44:32", "Stopped early"], ["05:53:07", "Completed"], ["05:58:02", "unknown"]]),
};

test("reads a real night back, each visit once", () => {
  const { visits, since } = readVisits(NIGHT, MAP, {});
  assert.equal(since, at("04:55:00"));
  assert.deepEqual(visits.map((visit) => [visit.at, visit.weight?.toFixed(2) ?? null, visit.seconds]), [[at("05:08:15"), "7.91", 113], [at("05:33:05"), "7.96", 76], [at("05:44:00"), null, 123]]);
  // A clean that was cut short cleans nothing.
  assert.deepEqual(visits.map((visit) => visit.cleaned), [at("05:17:21"), at("05:53:06"), at("05:53:06")]);
});

test("weights in kilograms are compared in pounds", () => {
  const kilos: States = { "sensor.weight": { entity_id: "sensor.weight", state: "", attributes: { unit_of_measurement: "kg" } } };
  assert.equal(readVisits({ ...NIGHT, "sensor.weight": changes([["05:08:45", "3.6"]]) }, MAP, kilos).visits[0]!.weight?.toFixed(1), "7.9");
});

test("nothing recorded, nothing claimed", () => {
  assert.deepEqual(readVisits({}, MAP, {}), { visits: [], since: null });
  assert.deepEqual(readVisits({}, {}, {}), { visits: [], since: null });
});

test("a visit gets a name by weight only when that is clear", () => {
  const cats = [LUNA, cat("Milo", 8.8), cat("Ghost", null)];
  assert.equal(whose(7.7, cats), "Luna");
  assert.equal(whose(8.9, cats), "Milo");
  assert.equal(whose(8.35, cats), null, "right between the two");
  assert.equal(whose(12, cats), null, "neither of them");
  assert.equal(whose(null, cats), null);
  assert.equal(whose(7.9, []), null);
});

test("a recorded visit is that cat's, whatever the scale says", () => {
  const { visits } = readVisits(NIGHT, MAP, {});
  // One helper without a time zone, as Home Assistant's date and time helpers are, and one sensor with. Records began after the first visit.
  const local = (time: string): string => new Date(at(time) - 5 * 3_600_000).toISOString().slice(0, 19).replace("T", " ");
  const milo = [{ at: at("05:20:00"), value: local("01:00:00") }, { at: at("05:33:37"), value: local("05:33:05") }];
  assert.deepEqual(nameVisits(visits, [LUNA, MILO], [[{ at: at("05:20:00"), value: "unknown" }], milo], "Etc/GMT+5").map((visit) => visit.cat), ["Luna", "Milo", null], "by weight only before there were records");
  assert.deepEqual(nameVisits(visits, [LUNA, MILO], [[{ at: at("05:20:00"), value: new Date(at("05:44:00")).toISOString() }], []], "Etc/GMT+5").map((visit) => visit.cat), ["Luna", null, "Luna"]);
  assert.deepEqual(nameVisits(visits, [LUNA], [[]]).map((visit) => visit.cat), ["Luna", "Luna", null], "without records only the weight counts");
});

test("a name written down a moment ago counts, although the recorder has not saved it yet", () => {
  // As it happened: the visit was in the recorder, the record of whose it was came two seconds later, and the card read the history in between.
  const recorded = { "sensor.last_visit": changes([["20:38:38", "20:37:53"]]), "luna.visits": changes([["20:24:53", "20:24:21"]]) };
  const states: States = { "luna.visits": { entity_id: "luna.visits", state: `${DAY}T20:37:53+00:00`, attributes: {}, last_changed: `${DAY}T20:38:40Z` } };
  const history = upToNow(recorded, states);
  const { visits } = readVisits(history, { lastVisit: "sensor.last_visit" }, states);
  assert.equal(nameVisits(visits, [LUNA], [history["luna.visits"]!])[0]!.cat, "Luna");
  assert.deepEqual(upToNow(history, states), history, "and it is not counted twice");
});

// ---- The integration's diary ------------------------------------------------------------------------------------------------------------------

const visit = (id: string, when: number, extra: Partial<Visit> = {}): Visit => ({ id, at: when, seconds: 80, weight: 7.9, cat: "a", by: "camera", cleaned: null, picture: false, video: false, ...extra });
const ALL: DiaryMessage = {
  type: "all", box: "box", since: 1, weights: {}, inside: null, camera: null, habits: {}, cleans: [], faults: [], trouble: null, visits: [visit("1", 1000), visit("2", 2000, { cat: null, by: null })],
  cats: [{ id: "a", name: "Luna", color: null, picture: null, weight: 7.9, looks: null }, { id: "b", name: "Milo", color: "#123456", picture: null, weight: null, looks: null }],
};

test("follows the integration's diary", () => {
  assert.equal(told(null, { type: "visit", visit: visit("3", 3000) }), null, "news without the whole story means nothing");
  let diary = told(null, ALL)!;
  assert.deepEqual(diary.cats.map((one) => one.color), ["#3fa7a0", "#123456"]);
  diary = told(diary, { type: "inside", inside: { since: 2500, cat: "b" } })!;
  assert.equal(diary.inside?.cat, "b");
  diary = told(diary, { type: "visit", visit: visit("2", 2000, { cat: "b", by: "person" }) })!;
  assert.deepEqual(diary.visits.map(({ id, cat: who }) => [id, who]), [["1", "a"], ["2", "b"]], "a corrected visit stays one visit");
  diary = told(diary, { type: "visit", visit: visit("0", 500) })!;
  assert.deepEqual(diary.visits.map(({ id }) => id), ["0", "1", "2"], "in the order they happened");
  assert.deepEqual(told(diary, { type: "gone", id: "1" })!.visits.map(({ id }) => id), ["0", "2"]);
  const often: Habit = { usual: [4, 5], verdict: "more", alarm: { reason: "often", since: 1, level: 1, visits: 5, hours: 3 } };
  diary = told(diary, { type: "habits", habits: { a: often } })!;
  diary = told(diary, { type: "robot", cleans: [{ at: 9, seconds: 126, result: "Completed", peak: 340, faults: [] }], faults: [], trouble: null })!;
  assert.deepEqual([diary.habits["a"], diary.cleans.length, diary.visits.length, diary.kept, "type" in diary], [often, 1, 3, true, false], "news about one thing leaves the rest alone");
  const wire = JSON.stringify({ ...ALL, habits: undefined, cleans: undefined, faults: undefined, trouble: undefined });
  const old = told(null, JSON.parse(wire) as DiaryMessage)!;
  assert.deepEqual([old.habits, old.cleans, old.faults, old.trouble, old.visits.length], [{}, [], [], null, 2], "an integration that is not restarted yet");
  assert.equal(told({ ...diary, visits: [], since: null }, { type: "visit", visit: visit("9", 900) })!.since, 900, "the first visit ever");
});

test("a cat that only looked in is not the last visit", () => {
  const diary = told(null, ALL)!;
  const last = diary.visits.at(-1)!;
  const robot = { at: last.at + 60_000, weight: 8.1, unit: "lb", seconds: 10 };
  assert.deepEqual(lastCounted(robot, diary), { at: last.at, weight: null, unit: "lb", seconds: last.seconds });
  assert.equal(lastCounted({ ...robot, at: last.at + 400 }, diary).weight, 8.1, "the same visit, told by both");
  assert.equal(lastCounted(robot, { ...diary, kept: false }).at, robot.at, "without the integration the robot's word counts");
  assert.equal(lastCounted(robot, null).at, robot.at);
});

test("the drawn cat wears its owner's words", () => {
  assert.equal(furOf("Black, short hair with a white spot")?.fur, "#33373e");
  assert.equal(furOf("a grey tabby")?.stripes, true);
  assert.equal(furOf("loud"), null);
  assert.equal(furOf(null), null);
});

// ---- Habits -----------------------------------------------------------------------------------------------------------------------------------

const HOUR = 3_600_000;
const NOW = Date.parse("2026-12-20T15:00:00Z");
/** So many visits, one every so many hours, the last one an hour ago. */
const regular = (count: number, every: number): Visit[] => Array.from({ length: count }, (_, i) => visit(String(i), NOW - (1 + i * every) * HOUR)).reverse();
const usual = (low: number, high: number, more: Partial<Habit> = {}): Habit => ({ usual: [low, high], verdict: "usual", alarm: null, ...more });

/** What the page says about Luna, who came four times in 24 hours, and Milo, to everybody or about one of them. */
const page = (milo: Visit[], habits: Record<string, Habit>, about?: string) => {
  const cats = [{ name: "Luna", use: useOf(regular(4, 7), habits["luna"], NOW) }, { name: "Milo", use: useOf(milo, habits["milo"], NOW) }];
  const all = useOf([...regular(4, 7), ...milo], habits[""], NOW);
  return compare(cats.filter(({ name }) => !about || name === about), about ? null : all, NOW);
};

test("the page compares each cat with itself", () => {
  const habits = { luna: usual(4, 4), milo: usual(3, 3) };
  assert.deepEqual(page(regular(3, 8), habits), { odd: false, headline: "Both go as usual", detail: "Luna 4, Milo 3 in 24 hours", vet: "" });
  assert.deepEqual(page(regular(3, 8), habits, "Milo"), { odd: false, headline: "Milo goes as usual", detail: "3 visits in 24 hours, usually 3", vet: "" });
  const often = { ...habits, milo: usual(3, 4, { verdict: "more" }) };
  assert.deepEqual(page(regular(6, 3), often), { odd: true, headline: "Milo goes more often than usual", detail: "Milo: 6 visits in 24 hours, usually 3 to 4", vet: "" });
  assert.equal(page(regular(6, 3), often, "Luna").headline, "Luna goes as usual");
  const absent = { ...habits, milo: usual(3, 4, { verdict: "absent" }) };
  assert.deepEqual(page([visit("1", NOW - 15 * HOUR)], absent, "Milo"), { odd: true, headline: "Milo has not been for 15\u00a0h", detail: "1 visit in 24 hours, usually 3 to 4", vet: "" });
});

test("what cannot wait comes first and says so", () => {
  const milo = regular(11, 0.25);
  const often: Habit = usual(3, 4, { verdict: "more", alarm: { reason: "often", since: NOW - 2 * HOUR, level: 2, visits: 11, hours: 3 } });
  // Luna is a little unusual as well, but Milo is the one to look at.
  const said = page(milo, { luna: usual(6, 7, { verdict: "less" }), milo: often });
  assert.deepEqual(said, { odd: true, headline: "Milo goes far too often", detail: "Milo: 11 times in 3 hours, 11 in 24 hours, usually 3 to 4", vet: "If Milo strains or only drops come, call a vet today" });
  assert.equal(unusual(useOf(milo, often, NOW), NOW), "11 times in 3\u00a0h");
  // Nobody knows yet what is usual, but this is too much for any cat.
  assert.equal(page(milo, { milo: { ...often, usual: null, verdict: null } }, "Milo").detail, "11 times in 3 hours, 11 in 24 hours");
  const slowly: Habit = usual(4, 5, { verdict: "more", alarm: { reason: "often", since: NOW - 9 * HOUR, level: 1, visits: 12, hours: 24 } });
  assert.equal(page(regular(12, 2), { milo: slowly }, "Milo").detail, "12 times in 24 hours, usually 4 to 5");
  const gone: Habit = usual(3, 4, { verdict: "absent", alarm: { reason: "absent", since: NOW - 26 * HOUR, level: 1, visits: 0, hours: 24 } });
  assert.deepEqual(page([visit("1", NOW - 26 * HOUR)], { milo: gone }, "Milo"), { odd: true, headline: "Milo has not been for 26\u00a0h", detail: "0 visits in 24 hours, usually 3 to 4", vet: "If Milo has not peed anywhere else, call a vet today" });
});

test("where nobody can tell the cats apart, all of them are compared together", () => {
  const nameless = { "": usual(8, 8, { verdict: "more" }) };
  assert.deepEqual(page(regular(11, 2), nameless), { odd: true, headline: "More visits than usual", detail: "15 visits in 24 hours, usually 8", vet: "" });
  assert.deepEqual(page(regular(11, 2), nameless, "Milo"), { odd: false, headline: "11 visits in 24 hours", detail: "", vet: "" });
  assert.deepEqual(page([], {}, "Milo"), { odd: false, headline: "0 visits in 24 hours", detail: "", vet: "" }, "without the integration it only counts");
  assert.equal(unusual(undefined, NOW), "");
});

test("the usual stay is one of the last week", () => {
  assert.equal(usualStay([visit("old", NOW - 9 * 24 * HOUR, { seconds: 999 }), visit("1", NOW - HOUR, { seconds: 40 }), visit("2", NOW, { seconds: 60 }), visit("3", NOW, { seconds: null })], NOW), 50);
  assert.equal(usualStay([], NOW), null);
});

test("weight is compared with four weeks ago, or with as long as there is", () => {
  const day = 24 * HOUR;
  const days = (list: Array<[ago: number, weight: number]>) => list.map(([ago, weight]) => [NOW - ago * day, weight] as const);
  assert.deepEqual(weightTrend(days([[30, 10], [28, 10.1], [26, 9.9], [3, 9.4], [1, 9.5]]), NOW), { now: 9.45, change: 9.45 - 10, weeks: 4, notable: true });
  assert.equal(weightTrend(days([[15, 8], [13, 8], [1, 8.1]]), NOW)?.weeks, 2);
  assert.equal(weightTrend(days([[15, 8], [13, 8], [1, 8.1]]), NOW)?.notable, false);
  assert.deepEqual(weightTrend(days([[3, 8], [1, 8.2]]), NOW), { now: 8.1, change: 0, weeks: 0, notable: false });
  assert.equal(weightTrend([], NOW), null);
});

test("days begin at midnight here, also when the clocks change", () => {
  const week = lastWeek(new Date(2026, 10, 3, 12).getTime());
  assert.deepEqual(week.map((midnight) => [new Date(midnight).getDate(), new Date(midnight).getHours()]), [[28, 0], [29, 0], [30, 0], [31, 0], [1, 0], [2, 0], [3, 0]]);
  for (const [i, midnight] of week.slice(0, -1).entries()) assert.equal(dayAfter(midnight), week[i + 1]);
  const [one] = dayWeights([visit("1", week[0]! + HOUR, { weight: 8 }), visit("2", week[0]! + 9 * HOUR, { weight: 9 }), visit("3", week[0]! + 10 * HOUR, { weight: null })]);
  assert.deepEqual(one, [week[0], 8.5]);
});

test("two visits within minutes stay two marks, inside the day", () => {
  const near = (got: number[], want: number[]): void => assert.deepEqual(got.map((place) => Math.round(place * 100) / 100), want);
  near(spread([10, 50]), [10, 50]);
  // Around their middle: neither earlier nor later than they were.
  near(spread([50, 50, 50]), [48.3, 50, 51.7]);
  near(spread([20, 50, 50.3, 80]), [20, 49.3, 51, 80]);
  near(spread([0, 0.1, 99.9, 100]), [1.5, 3.2, 96.8, 98.5]);
  // Nobody was there later than now.
  near(spread([69, 70, 70], 70), [66.6, 68.3, 70]);
  const crowd = spread(Array.from({ length: 50 }, () => 99));
  assert.ok(crowd.every((place, i) => i === 0 || place - crowd[i - 1]! >= 1.69));
});
