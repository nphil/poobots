/** What happens inside the drum, in the picture's units: the litter leans, runs through the sieve into the back chamber and out again, and the clumps ride on
 *  the sieve until they fall through the waste port. Kept apart from the drawing so it can be tested. */

/** The middle of the drum and the inside of its wall. */
export const CX = 160;
export const CY = 132;
export const RADIUS = 86;

type Point = readonly [x: number, y: number];

const rad = (degrees: number): number => (degrees * Math.PI) / 180;
const onWall = (degrees: number): Point => [CX + RADIUS * Math.cos(rad(degrees)), CY + RADIUS * Math.sin(rad(degrees))];

/** The sieve goes from the wall at the left to the wall at the top, with the back chamber behind it. Angles as in SVG: 0 is right, 90 is down. */
const SIEVE_LOW = onWall(176);
const SIEVE_HIGH = onWall(262);
const BEND_HIGH: Point = [162, 84];
const BEND_LOW: Point = [134, 114];
/** The opening the clumps fall through once the globe is upside down. */
const PORT = { from: 270, to: 304 };

const text = ([x, y]: Point): string => `${x.toFixed(1)} ${y.toFixed(1)}`;
export const SIEVE_LINE = `M${text(SIEVE_HIGH)} C${text(BEND_HIGH)} ${text(BEND_LOW)} ${text(SIEVE_LOW)}`;
export const BACK_CHAMBER = `${SIEVE_LINE} A${RADIUS} ${RADIUS} 0 0 1 ${text(SIEVE_HIGH)} Z`;
export const FRONT_CHAMBER = `${SIEVE_LINE} A${RADIUS} ${RADIUS} 0 1 0 ${text(SIEVE_HIGH)} Z`;
export const PORT_SHAPE = (() => {
  const at = (degrees: number, radius: number): string => text([CX + radius * Math.cos(rad(degrees)), CY + radius * Math.sin(rad(degrees))]);
  return `M${at(PORT.from, 66)} A66 66 0 0 1 ${at(PORT.to, 66)} L${at(PORT.to, 90)} A90 90 0 0 0 ${at(PORT.from, 90)} Z`;
})();

/** The sieve as short straight pieces, for finding out what a clump lies on. */
const SIEVE: readonly Point[] = Array.from({ length: 25 }, (_, i) => {
  const t = i / 24;
  const u = 1 - t;
  const mix = (axis: 0 | 1): number => u ** 3 * SIEVE_HIGH[axis] + 3 * u * u * t * BEND_HIGH[axis] + 3 * u * t * t * BEND_LOW[axis] + t ** 3 * SIEVE_LOW[axis];
  return [mix(0), mix(1)];
});

function turned([x, y]: Point, degrees: number): Point {
  const [sin, cos] = [Math.sin(rad(degrees)), Math.cos(rad(degrees))];
  return [CX + (x - CX) * cos - (y - CY) * sin, CY + (x - CX) * sin + (y - CY) * cos];
}

const smooth = (t: number): number => {
  const c = Math.max(0, Math.min(1, t));
  return c * c * (3 - 2 * c);
};

export interface Bed {
  /** How far below the middle the litter's surface is, in the front and in the back chamber. `RADIUS` when there is none. */
  front: number;
  back: number;
}

/** The litter's two surfaces: it runs through the sieve while that passes below it. `percent` null draws an ordinary amount. */
export function bed(angle: number, percent: number | null): Bed {
  const height = 25 + 0.34 * (percent ?? 60);
  const through = smooth((-angle - 50) / 75);
  const surface = (share: number): number => (share < 0.01 ? RADIUS : RADIUS - height * share ** 0.7);
  return { front: surface(1 - through), back: surface(through) };
}

export interface Clump {
  x: number;
  y: number;
  /** It lies in the drawer now. */
  gone: boolean;
}

/** Half the height of a clump: it lies this far above what carries it. */
const HALF = 5;

/** What lies below a point in the front chamber: the litter, the sieve, or the wall. */
function floor(x: number, from: number, angle: number, lean: number, front: number): number {
  const across = Math.max(-RADIUS + 1, Math.min(RADIUS - 1, x - CX));
  let below = CY + Math.sqrt(RADIUS * RADIUS - across * across);
  // The surface: a line at the distance `front` below the middle, turned by the lean.
  const surface = CY + front / Math.cos(rad(lean)) + across * Math.tan(rad(lean));
  if (surface >= from - 8) below = Math.min(below, surface);
  let last = turned(SIEVE[0]!, angle);
  for (const point of SIEVE.slice(1)) {
    const next = turned(point, angle);
    if ((last[0] - x) * (next[0] - x) <= 0 && last[0] !== next[0]) {
      const y = last[1] + ((x - last[0]) / (next[0] - last[0])) * (next[1] - last[1]);
      if (y >= from - 8) below = Math.min(below, y);
    }
    last = next;
  }
  return below;
}

/** The back chamber's outline, a bit past the wall. */
const BACK: readonly Point[] = [...SIEVE, ...Array.from({ length: 9 }, (_, i): Point => [CX + 120 * Math.cos(rad(176 + i * 10.75)), CY + 120 * Math.sin(rad(176 + i * 10.75))])];

function isBehind([x, y]: Point): boolean {
  let inside = false;
  for (const [i, [ax, ay]] of BACK.entries()) {
    const [bx, by] = BACK[(i || BACK.length) - 1]!;
    if (ay > y !== by > y && x < ((bx - ax) * (y - ay)) / (by - ay) + ax) inside = !inside;
  }
  return inside;
}

/** The sieve never passes over a clump, it takes it along. */
function pushOut(clump: Clump, angle: number): void {
  const point = turned([clump.x, clump.y], -angle);
  if (!isBehind(point)) return;
  let nearest: Point = SIEVE[0]!;
  let away = Infinity;
  for (const [i, [bx, by]] of SIEVE.entries()) {
    const [ax, ay] = SIEVE[Math.max(0, i - 1)]!;
    const length = (bx - ax) ** 2 + (by - ay) ** 2;
    const t = length ? Math.max(0, Math.min(1, ((point[0] - ax) * (bx - ax) + (point[1] - ay) * (by - ay)) / length)) : 0;
    const on: Point = [ax + t * (bx - ax), ay + t * (by - ay)];
    const distance = Math.hypot(on[0] - point[0], on[1] - point[1]);
    if (distance < away) [nearest, away] = [on, distance];
  }
  const step = away > 0.01 ? HALF / away : 0;
  [clump.x, clump.y] = turned([nearest[0] + (nearest[0] - point[0]) * step, nearest[1] + (nearest[1] - point[1]) * step], angle);
}

/** Lets the clumps settle for a fiftieth of a second: they slide downhill and fall out where the port is below them. */
export function settle(clumps: Clump[], globe: number, lean: number, front: number): void {
  for (const [index, clump] of clumps.entries()) {
    if (clump.gone) continue;
    // One after the other, not all at once.
    const angle = globe + 4 * index;
    pushOut(clump, angle);
    const ground = (x: number): number => floor(x, clump.y, angle, lean, front);
    const slope = (ground(clump.x + 3) - ground(clump.x - 3)) / 6;
    // On the litter they stay where they are; on the bare sieve and wall they slide.
    const grip = front < RADIUS - 6 ? 0.62 : 0.12;
    if (Math.abs(slope) > grip) clump.x += Math.sign(slope) * Math.min(1.4, Math.abs(slope) * 1.6);
    clump.x = Math.max(CX - RADIUS + 9, Math.min(CX + RADIUS - 9, clump.x));
    const rest = ground(clump.x) - HALF;
    clump.y += Math.max(-3, Math.min(3, rest - clump.y));
    const where = (Math.atan2(clump.y - CY, clump.x - CX) * 180) / Math.PI;
    const port = (((where - angle) % 360) + 360) % 360;
    if (angle < -164 && port > PORT.from - 4 && port < PORT.to + 4) clump.gone = true;
  }
}

/** Where clumps lie on the litter before a clean. */
const LANES = [-16, 14, 38, -40];

export function layClumps(count: number, front: number): Clump[] {
  return LANES.slice(0, count).map((lane) => ({ x: CX + lane, y: CY + front - HALF + 2, gone: false }));
}

/** Clumps for somebody who starts watching in the middle of a clean. */
export function clumpsAt(count: number, angle: number, lean: number, percent: number | null): Clump[] {
  const clumps = layClumps(count, bed(0, percent).front);
  const steps = Math.ceil(Math.abs(angle) / 2);
  for (let i = 1; i <= steps; i++) {
    const at = (angle * i) / steps;
    for (let j = 0; j < 6; j++) settle(clumps, at, Math.max(-28, Math.min(28, i === steps ? lean : at)), bed(at, percent).front);
  }
  return clumps;
}
