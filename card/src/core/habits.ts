/** How a cat uses the box, compared with itself: how often, how long, and how its weight goes. Pure, so it can be tested. */
import type { DayWeight, Diary, Visit } from "./diary.ts";

const DAY_MS = 86_400_000;
const HOUR_MS = 3_600_000;
/** With fewer full days than this nobody knows what is usual. */
const DAYS_TO_KNOW = 5;
const DAYS_TO_COMPARE = 28;
/** A day with more visits than this nobody has a name for says nothing about a single cat. */
const UNCLEAR_A_DAY = 1;

export type Verdict = "usual" | "more" | "less" | "absent";

export interface Habit {
  /** Visits in the last 24 hours. */
  count: number;
  /** On nine days out of ten it is between these. */
  usual: { low: number; high: number } | null;
  verdict: Verdict | null;
  last: Visit | null;
  /** How long a visit of the last week lasted, in seconds: half of them took longer. */
  stay: number | null;
}

const median = (values: readonly number[]): number | null => {
  const sorted = [...values].sort((a, b) => a - b);
  const half = sorted.length / 2;
  return sorted.length ? (sorted[Math.ceil(half) - 1]! + sorted[Math.floor(half)]!) / 2 : null;
};

/** `unclear`: visits nobody has a name for. They may have been this cat's, so they never make it look as if it went less, and days full of them are not compared with. */
export function habit(visits: readonly Visit[], unclear: readonly Visit[], since: number | null, now: number): Habit {
  const within = (all: readonly Visit[], daysAgo: number): number => all.filter(({ at }) => at > now - (daysAgo + 1) * DAY_MS && at <= now - daysAgo * DAY_MS).length;
  const count = within(visits, 0);
  const last = visits.at(-1) ?? null;
  const stay = median(visits.filter(({ at }) => at > now - 7 * DAY_MS).flatMap(({ seconds }) => seconds ?? []));
  const days = since === null ? 0 : Math.min(DAYS_TO_COMPARE, Math.floor((now - since) / DAY_MS) - 1);
  const counts: number[] = [];
  for (let ago = 1; ago <= days; ago++) if (within(unclear, ago) <= UNCLEAR_A_DAY) counts.push(within(visits, ago));
  if (!last || counts.length < DAYS_TO_KNOW) return { count, usual: null, verdict: null, last, stay };

  counts.sort((a, b) => a - b);
  const low = counts[Math.floor(counts.length * 0.1)]!;
  const high = counts[Math.ceil(counts.length * 0.9) - 1]!;
  const gaps = visits.slice(1).flatMap(({ at }, i) => (unclear.some((other) => other.at > visits[i]!.at && other.at < at) ? [] : at - visits[i]!.at));
  const longest = gaps.length >= 10 ? Math.max(12 * HOUR_MS, Math.max(...gaps) * 1.2) : Infinity;
  let verdict: Verdict = "usual";
  // One visit more or less than on the days before is still a normal day.
  if (count >= high + Math.max(2, Math.ceil(high * 0.3))) verdict = "more";
  else if (now - last.at > longest && !unclear.some(({ at }) => at > last.at)) verdict = "absent";
  else if (count + within(unclear, 0) <= low - Math.max(1, Math.ceil(low * 0.4))) verdict = "less";
  return { count, usual: { low, high }, verdict, last, stay };
}

export interface Habits {
  cats: Readonly<Record<string, Habit>>;
  /** Everybody together, named or not. */
  all: Habit;
}

export function habitsOf({ cats, visits, since }: Pick<Diary, "cats" | "visits" | "since">, now: number): Habits {
  const unclear = visits.filter(({ cat }) => cat === null);
  return { cats: Object.fromEntries(cats.map(({ id }) => [id, habit(visits.filter(({ cat }) => cat === id), unclear, since, now)])), all: habit(visits, [], since, now) };
}

export interface WeightTrend {
  /** What the cat weighs these days, in pounds. */
  now: number;
  /** How much that differs from `weeks` ago. */
  change: number;
  /** 0 while there is nothing to compare with. */
  weeks: number;
  /** Worth a word: more than one part in twenty-five. */
  notable: boolean;
}

export function weightTrend(days: readonly DayWeight[], now: number): WeightTrend | null {
  const between = (from: number, until: number): number | null => median(days.filter(([day]) => day > now - from * DAY_MS && day <= now - until * DAY_MS).map(([, weight]) => weight));
  const recent = between(8, 0) ?? days.at(-1)?.[1] ?? null;
  if (recent === null) return null;
  for (const weeks of [4, 3, 2]) {
    const before = between(weeks * 7 + 4, weeks * 7 - 4);
    if (before !== null) return { now: recent, change: recent - before, weeks, notable: Math.abs(recent - before) > before / 25 };
  }
  return { now: recent, change: 0, weeks: 0, notable: false };
}

/** The weight of each day, where only the visits are known. */
export function dayWeights(visits: readonly Visit[]): DayWeight[] {
  const days = new Map<number, number[]>();
  for (const { at, weight } of visits) {
    if (weight === null) continue;
    const day = new Date(at).setHours(0, 0, 0, 0);
    days.set(day, [...(days.get(day) ?? []), weight]);
  }
  return [...days].map(([day, weights]) => [day, median(weights)!] as const);
}

/** The local midnights of the last seven days, oldest first. */
export function lastWeek(now: number): number[] {
  return Array.from({ length: 7 }, (_, i) => {
    const day = new Date(now);
    day.setHours(0, 0, 0, 0);
    return day.setDate(day.getDate() - 6 + i);
  });
}

/** The midnight after a midnight, also on the two days that have 23 or 25 hours. */
export function dayAfter(midnight: number): number {
  const day = new Date(midnight);
  return day.setDate(day.getDate() + 1);
}
