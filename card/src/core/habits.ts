/** What the card counts itself about a cat's visits and weight. What is unusual, the integration says (`Habit` in diary.ts). Pure, so it can be tested. */
import type { DayWeight, Habit, Visit } from "./diary.ts";

const DAY_MS = 86_400_000;

export interface Use extends Habit {
  /** Visits in the last 24 hours. */
  count: number;
  last: Visit | null;
}

const median = (values: readonly number[]): number | null => {
  const sorted = [...values].sort((a, b) => a - b);
  const half = sorted.length / 2;
  return sorted.length ? (sorted[Math.ceil(half) - 1]! + sorted[Math.floor(half)]!) / 2 : null;
};

/** `habit` is missing where no integration compares. */
export function useOf(visits: readonly Visit[], habit: Habit | undefined, now: number): Use {
  return { usual: null, verdict: null, alarm: null, ...habit, count: visits.filter(({ at }) => at > now - DAY_MS && at <= now).length, last: visits.at(-1) ?? null };
}

/** How long a visit of the last week lasted, in seconds: half of them took longer. */
export function usualStay(visits: readonly Visit[], now: number): number | null {
  return median(visits.filter(({ at }) => at > now - 7 * DAY_MS).flatMap(({ seconds }) => seconds ?? []));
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
