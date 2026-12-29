import assert from "node:assert/strict";
import { test } from "node:test";
import { furOf, told } from "../src/core/diary.ts";
import type { Cat, DiaryMessage, Visit } from "../src/core/diary.ts";
import { dayAfter, dayWeights, habit, habitsOf, lastWeek, weightTrend } from "../src/core/habits.ts";
import { compare } from "../src/core/words.ts";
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
  type: "all", box: "box", since: 1, weights: {}, inside: null, camera: null, visits: [visit("1", 1000), visit("2", 2000, { cat: null, by: null })],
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
  assert.equal(told({ ...diary, visits: [], since: null }, { type: "visit", visit: visit("9", 900) })!.since, 900, "the first visit ever");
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
/** The hours before now at which a cat was there, `perDay` times a day for so many days. */
const regular = (perDay: number, days: number): Visit[] => Array.from({ length: perDay * days }, (_, i) => visit(String(i), NOW - (i + 0.5) * (24 / perDay) * HOUR)).reverse();
const verdict = (visits: Visit[], unclear: Visit[] = [], days = 20) => habit(visits, unclear, NOW - days * 24 * HOUR, NOW);

test("a cat is compared with itself, and one visit more or less is still normal", () => {
  const visits = regular(4, 20);
  assert.deepEqual(verdict(visits).usual, { low: 4, high: 4 });
  assert.equal(verdict(visits).verdict, "usual");
  assert.equal(verdict([...visits, visit("x", NOW - HOUR)].sort((a, b) => a.at - b.at)).verdict, "usual");
  const often = [...visits, ...[1, 2, 3].map((i) => visit(`x${i}`, NOW - i * HOUR))].sort((a, b) => a.at - b.at);
  assert.equal(verdict(often).verdict, "more");
  assert.equal(verdict(often).count, 7);
});

test("fewer visits, or none for long, are noticed, unless somebody unknown was there", () => {
  const visits = regular(4, 20);
  const few = visits.filter(({ at: when }) => when < NOW - 24 * HOUR || when > NOW - 4 * HOUR);
  assert.equal(few.length, 77);
  assert.equal(verdict(few).verdict, "less");
  const unknown = [1, 2].map((i) => visit(`u${i}`, NOW - (4 + i) * HOUR, { cat: null }));
  assert.equal(verdict(few, unknown).verdict, "usual");
  const gone = visits.filter(({ at: when }) => when < NOW - 15 * HOUR);
  assert.equal(verdict(gone).verdict, "absent");
  assert.equal(verdict(gone, unknown).verdict === "absent", false);
});

test("nobody knows what is usual after a few days", () => {
  assert.equal(verdict(regular(4, 5), [], 5).verdict, null);
  assert.equal(verdict(regular(4, 7), [], 7).verdict, "usual");
  assert.equal(habit([], [], null, NOW).verdict, null);
  assert.equal(habit([], [], null, NOW).last, null);
});

/** What the page says about these visits of Luna and Milo, to everybody or about one of them. */
const page = (visits: Visit[], days: number, about?: string) => {
  const cats = ["Luna", "Milo"].map((name) => ({ id: name.toLowerCase(), name, color: "", picture: null, weight: null, looks: null }));
  const habits = habitsOf({ cats, visits: visits.toSorted((a, b) => a.at - b.at), since: NOW - days * 24 * HOUR }, NOW);
  return compare(cats.filter(({ name }) => !about || name === about).map(({ id, name }) => ({ name, habit: habits.cats[id]! })), about ? null : habits.all, NOW);
};
const of = (cat: string | null, visits: Visit[]): Visit[] => visits.map((one) => ({ ...one, cat, id: `${cat}${one.id}`, at: one.at - (cat === "milo" ? HOUR : 0) }));

test("the page compares each cat with itself", () => {
  const usual = [...of("luna", regular(4, 20)), ...of("milo", regular(3, 20))];
  assert.deepEqual(page(usual, 20), { odd: false, headline: "Both go as usual", detail: "Luna 4, Milo 3 in 24 hours" });
  assert.deepEqual(page(usual, 20, "Milo"), { odd: false, headline: "Milo goes as usual", detail: "3 visits in 24 hours, usually 3" });
  const often = [...usual, ...of("milo", [1, 2, 3].map((i) => visit(`x${i}`, NOW - (i + 0.2) * HOUR)))];
  assert.deepEqual(page(often, 20), { odd: true, headline: "Milo goes more often than usual", detail: "Milo: 6 visits in 24 hours, usually 3" });
  assert.equal(page(often, 20, "Luna").headline, "Luna goes as usual");
});

test("days on which nobody knew the cats say nothing about one of them, but still about all", () => {
  // Told apart only since yesterday, and today one of them goes all the time.
  const nameless = regular(8, 14).filter(({ at: when }) => when < NOW - 24 * HOUR);
  const today = [...of("luna", regular(12, 1)), ...of("milo", regular(3, 1))];
  const visits = [...of(null, nameless), ...today];
  assert.deepEqual(page(visits, 14), { odd: true, headline: "More visits than usual", detail: "15 visits in 24 hours, usually 8" });
  assert.deepEqual(page(visits, 14, "Luna"), { odd: false, headline: "12 visits in 24 hours", detail: "" });
  // One visit a day without a name is not enough to give up.
  const almost = [...of("luna", regular(4, 20)), ...of("milo", regular(3, 20)), ...of(null, regular(1, 20))];
  assert.equal(page(almost, 20).headline, "Both go as usual");
});

test("a robot nobody has used yet is not called usual", () => {
  assert.deepEqual(page([], 20), { odd: false, headline: "0 visits in 24 hours", detail: "" });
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
