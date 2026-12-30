import assert from "node:assert/strict";
import { test } from "node:test";
import { pretendHass } from "../dev/robot.ts";
import { besides, effort, tellClean, troubleSays } from "../src/core/cleans.ts";
import type { Clean, Habit, Trouble } from "../src/core/diary.ts";
import { useOf } from "../src/core/habits.ts";
import { readRobot } from "../src/core/robot.ts";
import { findRobot } from "../src/core/roles.ts";
import { cleansSaid, health, notices, when } from "../src/core/words.ts";

const EN = { language: "en-US" };
const HOUR = 3_600_000;
const NOW = new Date(2026, 11, 29, 18, 30).getTime();
const TORQUE = "Globe motor over-torque";
const clean = (hoursAgo: number, more: Partial<Clean> = {}): Clean => ({ at: NOW - hoursAgo * HOUR, seconds: 126, result: "Completed", peak: 340, faults: [], ...more });
/** As a real one had it: from Monday noon on nearly every clean needed a second try. */
const TROUBLE: Trouble = { kind: TORQUE, since: NOW - 31 * HOUR, cleans: 18, of: 20, tries: 1, stopped: 0, spot: 10, level: 1 };

test("every clean gets a few plain words", () => {
  assert.deepEqual(tellClean(clean(1)), { text: "Smooth", tone: "ok" });
  assert.deepEqual(tellClean(clean(1, { result: "Completed after pause" })), { text: "Smooth, with a pause", tone: "ok" });
  assert.deepEqual(tellClean(clean(1, { faults: [TORQUE] })), { text: "Hard to turn", tone: "warn" });
  assert.deepEqual(tellClean(clean(1, { faults: [TORQUE, TORQUE] })), { text: "Hard to turn, twice", tone: "warn" });
  assert.equal(tellClean(clean(1, { faults: [TORQUE, TORQUE, TORQUE] })).text, "Hard to turn, 3 times");
  assert.deepEqual(tellClean(clean(1, { faults: ["Pinch detected", TORQUE, "Pinch detected"] })), { text: `Pinch detected, ${TORQUE}`, tone: "warn" });
  assert.deepEqual(tellClean(clean(1, { faults: [TORQUE], result: "Stopped early" })), { text: "Stopped early", tone: "bad" });
  assert.deepEqual(tellClean(clean(1, { result: null, seconds: null, peak: null })), { text: "Smooth", tone: "ok" }, "a robot that only counts its cleans");
});

test("the motor's effort is told by what makes the robot give up", () => {
  assert.deepEqual([340, 414, 500, 511].map(effort), [68, 83, 100, 100]);
});

test("trouble is said once, with since when", () => {
  assert.equal(troubleSays(TROUBLE), "Globe hard to turn in 18 of 20 cleans");
  const said = (trouble: Trouble) => cleansSaid([clean(1)], trouble, NOW, EN);
  assert.deepEqual(said(TROUBLE), { tone: "warn", headline: "The globe is hard to turn", detail: "18 of 20 cleans since Monday, 11:30 AM. It tried again and finished." });
  assert.equal(said({ ...TROUBLE, cleans: 20 }).detail, "Every clean since Monday, 11:30 AM. It tried again and finished.");
  assert.deepEqual([said({ ...TROUBLE, tries: 2, level: 2 }).tone, said({ ...TROUBLE, tries: 2, level: 2 }).detail], ["bad", "18 of 20 cleans since Monday, 11:30 AM. Up to 2 new tries in one clean."]);
  assert.match(said({ ...TROUBLE, tries: 3, stopped: 1, level: 2 }).detail, /1 did not finish\.$/);
  // A fault without a plain word keeps the robot's own, and nothing is said about how it went on.
  assert.deepEqual(said({ ...TROUBLE, kind: "Pinch detected", spot: null }), { tone: "warn", headline: "Pinch detected, again and again", detail: "18 of 20 cleans since Monday, 11:30 AM." });
});

test("without trouble the last day counts", () => {
  const said = (cleans: Clean[]) => cleansSaid(cleans, null, NOW, EN);
  assert.deepEqual(said([clean(30, { faults: [TORQUE] }), clean(5), clean(1)]), { tone: "ok", headline: "Every clean went smoothly", detail: "2 cleans in 24 hours" });
  assert.deepEqual(said([clean(1)]), { tone: "ok", headline: "The last clean went smoothly", detail: "1 clean in 24 hours" });
  assert.deepEqual(said([clean(5), clean(3, { faults: [TORQUE] }), clean(1)]), { tone: "warn", headline: "One clean was not smooth", detail: "Of 3 in 24 hours" });
  assert.deepEqual(said([clean(26)]), { tone: "ok", headline: "No clean in 24 hours", detail: "Last one Monday, 4:30 PM" });
  assert.equal(said([]).detail, "They appear here from the next one on");
});

test("a fault belongs to the clean it came in, others stand for themselves", () => {
  const cleans = [clean(5), clean(1, { seconds: 138 }), clean(0.5, { seconds: null })];
  const at = (hoursAgo: number, seconds: number) => ({ at: NOW - hoursAgo * HOUR - seconds * 1000, kind: TORQUE, seconds: 2 });
  assert.deepEqual(besides([at(5, 200), at(1, 130), at(0.5, 300)], cleans), [at(5, 200)]);
});

test("a day is named only as long as that is clear", () => {
  assert.equal(when(NOW - HOUR, NOW, EN), "5:30 PM");
  assert.equal(when(NOW - 24 * HOUR, NOW, EN), "Monday, 6:30 PM");
  assert.equal(when(NOW - 7 * 24 * HOUR, NOW, EN), "December 22, 6:30 PM");
});

test("the card's face says what the phones are told, the cats first", () => {
  const hass = pretendHass("ready", NOW);
  const robot = readRobot(hass.states, findRobot(hass, {}), NOW);
  const often: Habit = { usual: [4, 5], verdict: "more", alarm: { reason: "often", since: NOW - 2 * HOUR, level: 1, visits: 5, hours: 3 } };
  const seen = { id: "1", at: NOW - 26 * HOUR, seconds: 40, weight: 9, cat: "milo", by: "camera" as const, cleaned: null, picture: false, video: false };
  const gone: Habit = { usual: [4, 5], verdict: "absent", alarm: { reason: "absent", since: seen.at, level: 1, visits: 0, hours: 24 } };
  const cats = [{ id: "luna", name: "Luna", use: useOf([], often, NOW) }, { id: "milo", name: "Milo", use: useOf([seen], gone, NOW) }];
  assert.deepEqual(notices(robot, "ready", cats, TROUBLE, NOW).map(({ text, tone, page, cat }) => [text, tone, page, cat]), [
    ["Luna went 5 times in 3 hours", "bad", "visits", "luna"],
    ["Milo has not been for 26\u00a0h", "bad", "visits", "milo"],
    ["Globe hard to turn in 18 of 20 cleans", "warn", "cleans", undefined],
    ["Firmware update ready", "quiet", "robot", undefined],
  ]);
  assert.equal(notices(robot, "none", [], { ...TROUBLE, level: 2 }, NOW)[0]!.tone, "bad");
  // A little more than usual is for the page of the visits, not for the face.
  assert.deepEqual(notices(robot, "none", [{ id: "luna", name: "Luna", use: useOf([], { ...often, alarm: null }, NOW) }], null, NOW), []);
});

test("the settings never call a motor easy that had to try again", () => {
  const hass = pretendHass("ready", NOW);
  const found = findRobot(hass, {});
  const motor = (peak: string, trouble: Trouble | null = null, last?: Clean) => {
    const states = { ...hass.states, [found.map.lastCyclePeak!]: { ...hass.states[found.map.lastCyclePeak!]!, state: peak } };
    const { value, warn } = health(states, found, readRobot(states, found, NOW), NOW, trouble, last).find(({ label }) => label === "Globe motor")!;
    return [value, warn];
  };
  assert.deepEqual(motor("341.0"), ["Turns easily, 341\u00a0mA", false]);
  // Six hours before a real globe got stuck for the first time.
  assert.deepEqual(motor("466.0"), ["Works hard, 466\u00a0mA", true]);
  assert.deepEqual(motor("382.0", TROUBLE), ["Hard to turn", true]);
  assert.deepEqual(motor("382.0", null, clean(1, { faults: [TORQUE] })), ["Hard to turn last time", true]);
  assert.deepEqual(motor("341.0", { ...TROUBLE, kind: "Pinch detected" }, clean(1)), ["Turns easily, 341\u00a0mA", false]);
});
