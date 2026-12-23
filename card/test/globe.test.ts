import assert from "node:assert/strict";
import { test } from "node:test";
import { RECORDED } from "../dev/robot.ts";
import { CYCLE_SECONDS, GlobeFollower, SPEED, angleByTime, direction, phaseByTime, secondsLeft } from "../src/core/globe.ts";
import { RADIUS, bed, clumpsAt, layClumps, settle } from "../src/core/litter.ts";

/** Plays the recorded clean to the picture as it arrives in a browser: once a second, up to `late` ms late. */
function play(late: (i: number) => number, frame: (seconds: number, globe: GlobeFollower) => void): GlobeFollower {
  const globe = new GlobeFollower();
  globe.read(0, 0, 0);
  globe.jump(0);
  let next = 0;
  for (let ms = 0; ms < 130_000; ms += 40) {
    while (next < RECORDED.length && RECORDED[next]![0] * 1000 + late(next) <= ms) {
      const [, phase, sub, position] = RECORDED[next]!;
      globe.read(position, sub === 3 ? direction(phase) * SPEED : 0, ms);
      next++;
    }
    globe.step(ms);
    frame(ms / 1000, globe);
  }
  return globe;
}

test("follows a recorded clean without jumps, and ends where it began", () => {
  let before = 0;
  let fastest = 0;
  const globe = play((i) => (i * 97) % 260, (seconds, { angle }) => {
    fastest = Math.max(fastest, Math.abs(angle - before) / 0.04);
    before = angle;
    const [phase, into] = phaseByTime(seconds);
    // Messages come up to a quarter of a second late, and whole degrees are rounded.
    if (seconds < 126) assert.ok(Math.abs(angle - angleByTime(phase, into)) < 4, `${seconds} s: ${angle}, ${angleByTime(phase, into)}`);
  });
  // The globe turns with 3.5 degrees a second. Corrections may be quicker, but nothing leaps.
  assert.ok(fastest < 16, String(fastest));
  assert.equal(globe.angle, 0);
  assert.ok(Math.abs(globe.lean) < 5, `the last turn levels the litter, not ${globe.lean}`);
});

test("stands still when the messages stop", () => {
  const globe = new GlobeFollower();
  globe.read(-50, -SPEED, 0);
  globe.jump(0);
  let moving = true;
  for (let ms = 0; ms < 10_000 && moving; ms += 40) moving = globe.step(ms);
  assert.equal(moving, false);
  assert.ok(globe.angle > -57 && globe.angle < -54, String(globe.angle));
});

test("goes straight to a place far away", () => {
  const globe = new GlobeFollower();
  globe.read(0, 0, 0);
  globe.jump(0);
  globe.read(-150, -SPEED, 1000);
  globe.step(1000);
  assert.ok(Math.abs(globe.angle + 150) < 1);
  assert.equal(globe.lean, -28);
});

test("counts down to the end of a clean", () => {
  assert.ok(Math.abs(CYCLE_SECONDS - 126) < 2, String(CYCLE_SECONDS));
  assert.ok(Math.abs(secondsLeft(2, 0)! - CYCLE_SECONDS) < 0.01);
  let last = Infinity;
  for (let seconds = 0; seconds < 126; seconds++) {
    const [phase, into] = phaseByTime(seconds);
    const left = secondsLeft(phase, angleByTime(phase, into))!;
    assert.ok(left <= last, `${seconds}: ${left} after ${last}`);
    assert.ok(Math.abs(left - (CYCLE_SECONDS - seconds)) < 2.2);
    last = left;
  }
  assert.equal(secondsLeft(1, 0), null);
});

test("litter runs through the sieve and back, and none gets lost", () => {
  assert.equal(bed(0, 60).back, RADIUS);
  assert.ok(bed(0, 60).front < 45);
  assert.equal(bed(-186, 60).front, RADIUS);
  assert.ok(bed(-186, 60).back < 45);
  assert.ok(bed(0, 90).front < bed(0, 20).front, "more litter stands higher");
});

test("every clump falls through the port when the globe is upside down, not before", () => {
  for (const count of [1, 2, 3, 4]) {
    const clumps = layClumps(count, bed(0, 60).front);
    const fell: number[] = [];
    play(() => 0, (seconds, { angle, lean }) => {
      const before = clumps.map((clump) => clump.gone);
      const { front } = bed(angle, 60);
      for (let k = 0; k < 2; k++) settle(clumps, angle, lean, front);
      for (const [i, clump] of clumps.entries()) {
        if (clump.gone && !before[i]) fell.push(angle);
        assert.ok(Math.hypot(clump.x - 160, clump.y - 132) < RADIUS + 4, `${seconds} s: clump ${i} left the drum`);
      }
    });
    assert.equal(fell.length, count);
    assert.ok(fell.every((angle) => angle < -160), String(fell));
  }
});

test("somebody who opens the card in the middle of a clean sees the clumps where they are", () => {
  const [clump] = clumpsAt(1, -90, -28, 60);
  assert.equal(clump!.gone, false);
  assert.ok(clump!.y > 170, "it lies at the bottom");
});
