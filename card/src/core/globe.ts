/** How the globe moves, measured on a real LR4S (docs/stm32h563-re.md, section 5). Degrees seen from the front: 0 at rest, negative is counterclockwise.
 *  The firmware's Globe Position says where it is once a second; this fills the time in between, and stands in for robots that do not tell. */

/** Degrees a second, both ways. */
export const SPEED = 3.54;

interface Step {
  from: number;
  to: number;
  /** Seconds it stands still at the end. */
  rest: number;
}

/** The steps of a clean cycle by the mainboard's phase numbers: turning over, dropping the waste, turning back, levelling the litter. */
const STEPS: Readonly<Record<number, Step>> = {
  2: { from: 0, to: -186, rest: 2 },
  3: { from: -186, to: -167, rest: 0 },
  4: { from: -167, to: 25.5, rest: 2.1 },
  5: { from: 25.5, to: 0, rest: 1.9 },
};
const PHASES = [2, 3, 4, 5] as const;
export const PHASE_FILTER_PARKED = 15;

const lasts = ({ from, to, rest }: Step): number => Math.abs(to - from) / SPEED + rest;
export const CYCLE_SECONDS = PHASES.reduce((sum, phase) => sum + lasts(STEPS[phase]!), 0);

const COUNTERCLOCKWISE = new Set([2, 5, 7, 8, 9, 12, 14, 16, 18]);
const CLOCKWISE = new Set([3, 4, 6, 10, 15, 17, 19, 20, 21]);

/** Which way each of the mainboard's phases turns. */
export function direction(phase: number | null): -1 | 0 | 1 {
  return phase === null ? 0 : COUNTERCLOCKWISE.has(phase) ? -1 : CLOCKWISE.has(phase) ? 1 : 0;
}

/** Where the globe must be `seconds` into a phase, for a robot that does not say. */
export function angleByTime(phase: number | null, seconds: number): number {
  const step = STEPS[phase ?? 0];
  if (step) return step.from + Math.sign(step.to - step.from) * Math.min(Math.abs(step.to - step.from), seconds * SPEED);
  // Emptying: over to the other side, and back in the next phase.
  if (phase === 6) return Math.min(163, seconds * SPEED);
  if (phase === 7) return Math.max(0, 163 - seconds * SPEED);
  return 0;
}

/** The phase and the seconds into it, `seconds` after a clean cycle started, for a robot that only says that it cleans. */
export function phaseByTime(seconds: number): [phase: number, seconds: number] {
  let left = Math.max(0, seconds);
  for (const phase of PHASES) {
    const length = lasts(STEPS[phase]!);
    if (left < length || phase === 5) return [phase, left];
    left -= length;
  }
  return [5, left];
}

/** Seconds until a clean cycle is over. The globe's real position also counts for pauses, which the clock knows nothing about. */
export function secondsLeft(phase: number, angle: number): number | null {
  const step = STEPS[phase];
  if (!step) return null;
  const turn = Math.max(0, (step.to - angle) * Math.sign(step.to - step.from)) / SPEED;
  return PHASES.filter((p) => p > phase).reduce((sum, p) => sum + lasts(STEPS[p]!), turn + step.rest);
}

/** Litter follows the globe until it is too steep to hold, and slides from then on. */
const REPOSE = 28;

/** How the litter lies when nobody saw how it got there. */
function leanAt(angle: number, velocity: number): number {
  const lean = velocity > 0 ? (angle < 0 ? angle + 186 - REPOSE : angle) : velocity < 0 && angle > 0 ? REPOSE + angle - 25.5 : angle;
  return Math.max(-REPOSE, Math.min(REPOSE, lean));
}

/** A reading is a second old at most, plus the way to this browser. */
const FRESH_MS = 1600;
/** The settle of a critically damped spring of 260 ms. */
const OMEGA = (2 * Math.PI) / 0.26;
/** Further off than this is not a correction but another place: go there at once. */
const JUMP = 40;

/** Moves the picture's globe along with the real one: from reading to reading at the real speed, small corrections without a jolt. */
export class GlobeFollower {
  angle = 0;
  /** The slope of the litter's surface in degrees. The last turn back levels it, as in the real robot. */
  lean = 0;
  private speed = 0;
  private reading = 0;
  private velocity = 0;
  private readAt = -Infinity;
  private steppedAt = 0;
  private started = false;

  /** `velocity` in degrees a second; `at` on the clock that `step` uses, in milliseconds. */
  read(angle: number, velocity: number, at: number): void {
    this.reading = angle;
    this.velocity = velocity;
    this.readAt = at;
  }

  private target(now: number): number {
    return this.reading + (this.velocity * Math.max(0, Math.min(FRESH_MS, now - this.readAt))) / 1000;
  }

  /** Goes there without showing the way: the first look, or for people who asked for less motion. */
  jump(now: number): void {
    this.angle = this.target(now);
    this.speed = this.velocity;
    this.lean = leanAt(this.angle, this.velocity);
    this.steppedAt = now;
    this.started = true;
  }

  /** Moves on to `now`. False when the globe has come to rest and nothing will change until the next reading. */
  step(now: number): boolean {
    const target = this.target(now);
    if (!this.started || Math.abs(target - this.angle) > JUMP) {
      this.jump(now);
      return this.velocity !== 0;
    }
    const before = this.angle;
    const t = Math.min(0.25, Math.max(0, (now - this.steppedAt) / 1000));
    this.steppedAt = now;
    // A critically damped spring towards a target that moves, solved exactly, so the frame rate does not matter.
    const offset = this.angle - target;
    const drift = this.speed - this.velocity + OMEGA * offset;
    const decay = Math.exp(-OMEGA * t);
    this.angle = target + (offset + drift * t) * decay;
    this.speed = this.velocity + (drift - OMEGA * (offset + drift * t)) * decay;
    // No news for too long: it stays where it was last known to be going.
    if (this.velocity !== 0 && now - this.readAt >= FRESH_MS) {
      this.reading = target;
      this.velocity = 0;
    }
    if (this.velocity === 0 && Math.abs(this.angle - target) < 0.05 && Math.abs(this.speed) < 0.05) {
      this.angle = target;
      this.speed = 0;
    }
    this.lean = Math.max(-REPOSE, Math.min(REPOSE, this.lean + this.angle - before));
    return this.velocity !== 0 || this.speed !== 0;
  }
}
