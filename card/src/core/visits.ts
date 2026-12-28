/** Who was there, when, and when it was cleaned: read back from Home Assistant's history. */
import { LB_PER_KG, toNumber, toTime } from "./hass.ts";
import type { Hass, States } from "./hass.ts";
import type { Entities, Role } from "./roles.ts";

export interface CatConfig {
  name: string;
  /** An entity with this cat's usual weight: decides who it was when nobody kept a record. */
  weight?: string;
  /** An entity with the time of this cat's latest visit, set by whoever knows better than the scale, for example a camera. */
  visits?: string;
  /** A person, image or camera entity, or a web address. */
  picture?: string;
  color?: string;
}

export interface Visit {
  /** When the cat left, in milliseconds. */
  at: number;
  /** In pounds. */
  weight: number | null;
  seconds: number | null;
  /** Index of the cat it was recorded for, -1 when it was for none of them. Missing for a visit from before there were records. */
  cat?: number;
}

export interface Clean {
  at: number;
  completed: boolean;
}

export interface Diary {
  visits: Visit[];
  cleans: Clean[];
  /** Nothing is known about the time before. */
  since: number;
}

/** One state change of an entity, oldest first. */
export interface Change {
  value: string;
  at: number;
}

const WEEK_MS = 7 * 86_400_000;
export const DIARY_ROLES = ["lastVisit", "catWeight", "visitDuration", "lastCycle", "lastCycleResult"] as const satisfies readonly Role[];

/** History as the recorder tells it over the websocket: `s` the state, `lc` when it changed, or `lu` when only the attributes did. In seconds. */
type Recorded = Record<string, ReadonlyArray<{ s: string; lc?: number; lu: number }> | undefined>;

export async function fetchHistory(hass: Hass, ids: readonly string[], since: number): Promise<Record<string, Change[]>> {
  const recorded = await hass.callWS<Recorded>({
    type: "history/history_during_period",
    start_time: new Date(since).toISOString(),
    entity_ids: ids,
    minimal_response: true,
    no_attributes: true,
    significant_changes_only: false,
  });
  return Object.fromEntries(ids.map((id) => [id, (recorded[id] ?? []).map(({ s, lc, lu }) => ({ value: s, at: (lc ?? lu) * 1000 }))]));
}

/** The visits and cleans in a week of history. Last Visit and Last Cycle change last, so what the other sensors say at that moment belongs to them. */
export function readDiary(history: Record<string, Change[]>, map: Entities, states: States): Diary {
  const of = (role: Role): Change[] => (map[role] && history[map[role]]) || [];
  const at = (role: Role, time: number): string | undefined => of(role).findLast((change) => change.at <= time + 500)?.value;
  const perUnit = map.catWeight && states[map.catWeight]?.attributes["unit_of_measurement"] === "kg" ? LB_PER_KG : 1;
  const visits = new Map<number, Visit>();
  for (const { value, at: told } of of("lastVisit")) {
    const left = toTime(value);
    // After a restart the last one is told again, by then without knowing better.
    if (left === null || visits.has(left)) continue;
    const weight = toNumber(at("catWeight", told));
    visits.set(left, { at: left, weight: weight !== null && weight > 1 ? weight * perUnit : null, seconds: toNumber(at("visitDuration", told)) });
  }
  const cleans = new Map<number, Clean>();
  for (const { value, at: told } of of("lastCycle")) {
    const ended = toTime(value);
    if (ended !== null && !cleans.has(ended)) cleans.set(ended, { at: ended, completed: at("lastCycleResult", told) !== "Stopped early" });
  }
  const oldest = Date.now() - WEEK_MS;
  const inOrder = <T extends { at: number }>(all: Iterable<T>): T[] => [...all].filter((one) => one.at >= oldest).sort((a, b) => a.at - b.at);
  return { visits: inOrder(visits.values()), cleans: inOrder(cleans.values()), since: of("lastVisit")[0]?.at ?? Infinity };
}

/** Fills in who the visits were recorded for. A record is the time of a visit, with a time zone or in the one Home Assistant runs in. */
export function nameVisits(visits: readonly Visit[], cats: readonly CatConfig[], history: Record<string, Change[]>, timeZone?: string): void {
  const records = cats.map((cat) => (cat.visits && history[cat.visits]) || []);
  const since = Math.min(...records.map((record) => record[0]?.at ?? Infinity));
  const local = new Intl.DateTimeFormat("sv-SE", { timeZone, dateStyle: "short", timeStyle: "medium" });
  const times = records.map((record) => new Set(record.map(({ value }) => {
    const time = /(Z|[+-]\d\d:?\d\d)$/.test(value) ? toTime(value) : null;
    return time === null ? value : local.format(time);
  })));
  for (const visit of visits) {
    if (visit.at < since) continue;
    const when = local.format(visit.at);
    visit.cat = times.findIndex((one) => one.has(when));
  }
}

/** Further from every cat than this, it was somebody else, or two at once. */
const STRANGER_LB = 1.2;
/** Closer to call than this, nobody knows. */
const TOSS_UP_LB = 0.15;

/** Index of the cat a visit belongs to, or -1 when that is not clear. */
export function whose({ cat, weight }: Pick<Visit, "cat" | "weight">, cats: readonly CatConfig[], states: States): number {
  if (cat !== undefined) return cat;
  if (weight === null) return -1;
  const distances = cats
    .map((cat, index) => {
      const entity = cat.weight ? states[cat.weight] : undefined;
      const usual = toNumber(entity?.state);
      return { index, off: usual === null ? Infinity : Math.abs(weight - usual * (entity?.attributes["unit_of_measurement"] === "kg" ? LB_PER_KG : 1)) };
    })
    .sort((a, b) => a.off - b.off);
  const [first, second] = distances;
  if (!first || first.off > STRANGER_LB || (second && second.off - first.off < TOSS_UP_LB)) return -1;
  return first.index;
}

/** The first completed clean after a visit, if the box was cleaned before the next one mattered. */
export function cleanedAfter(visit: Visit, cleans: readonly Clean[]): Clean | undefined {
  return cleans.find((clean) => clean.completed && clean.at > visit.at);
}
