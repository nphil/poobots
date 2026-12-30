/** The diary without the integration's help: visits and cleans read back from the recorder, and the cat worked out from its weight or from a record somebody
 *  else keeps. */
import { colourOf } from "./diary.ts";
import type { Cat, Diary, Visit } from "./diary.ts";
import { LB_PER_KG, toNumber, toTime } from "./hass.ts";
import type { Hass, HassState, States } from "./hass.ts";
import type { Entities, Role } from "./roles.ts";

export interface CatConfig {
  name: string;
  /** An entity with this cat's usual weight: decides who it was when nobody kept a record. */
  weight?: string;
  /** An entity with the time of this cat's latest visit, set by whoever knows better than the scale. */
  visits?: string;
  /** A person, image or camera entity, or a web address. */
  picture?: string;
  color?: string;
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

/** The recorder writes a few seconds behind. What an entity says right now belongs to its history too, or the newest visit misses its name for good. */
export function upToNow(history: Record<string, Change[]>, states: States): Record<string, Change[]> {
  return Object.fromEntries(Object.entries(history).map(([id, changes]) => {
    const state = states[id];
    const at = toTime(state?.last_changed);
    return [id, state && at !== null && state.state !== changes.at(-1)?.value ? [...changes.filter((change) => change.at < at), { value: state.state, at }] : changes];
  }));
}

const inPounds = (value: number, state: HassState | undefined): number => value * (state?.attributes["unit_of_measurement"] === "kg" ? LB_PER_KG : 1);

/** The visits in a week of history, with nobody's name yet. Last Visit and Last Cycle change last, so what the other sensors say at that moment belongs to them. */
export function readVisits(history: Record<string, Change[]>, map: Entities, states: States): { visits: Visit[]; since: number | null } {
  const of = (role: Role): Change[] => (map[role] && history[map[role]]) || [];
  const at = (role: Role, time: number): string | undefined => of(role).findLast((change) => change.at <= time + 500)?.value;
  const cleans = of("lastCycle").flatMap(({ value, at: told }) => (at("lastCycleResult", told) === "Stopped early" ? [] : toTime(value) ?? [])).sort((a, b) => a - b);
  const visits = new Map<number, Visit>();
  for (const { value, at: told } of of("lastVisit")) {
    const left = toTime(value);
    // After a restart the last one is told again, by then without knowing better.
    if (left === null || visits.has(left)) continue;
    const weight = toNumber(at("catWeight", told));
    visits.set(left, {
      id: String(left), at: left, seconds: toNumber(at("visitDuration", told)), weight: weight !== null && weight > 1 ? inPounds(weight, states[map.catWeight!]) : null,
      cat: null, by: null, cleaned: cleans.find((clean) => clean > left) ?? null, picture: false, video: false,
    });
  }
  const oldest = Date.now() - WEEK_MS;
  return { visits: [...visits.values()].filter((visit) => visit.at >= oldest).sort((a, b) => a.at - b.at), since: of("lastVisit")[0]?.at ?? null };
}

/** Further from every cat than this, it was somebody else, or two at once. */
const STRANGER_LB = 1.2;
/** Closer to call than this, nobody knows. */
const TOSS_UP_LB = 0.15;

/** The cat of a weight, or null when that is not clear. */
export function whose(weight: number | null, cats: readonly Cat[]): string | null {
  if (weight === null) return null;
  const [first, second] = cats.map(({ id, weight: usual }) => ({ id, off: usual === null ? Infinity : Math.abs(weight - usual) })).sort((a, b) => a.off - b.off);
  return !first || first.off > STRANGER_LB || (second && second.off - first.off < TOSS_UP_LB) ? null : first.id;
}

/** Says who the visits were. From the first record on only the records count, before that the weight. A record is the time of a visit, with a time zone or in the
 *  one Home Assistant runs in. */
export function nameVisits(visits: readonly Visit[], cats: readonly Cat[], records: ReadonlyArray<readonly Change[]>, timeZone?: string): Visit[] {
  const since = Math.min(...records.map((record) => record[0]?.at ?? Infinity));
  const local = new Intl.DateTimeFormat("sv-SE", { timeZone, dateStyle: "short", timeStyle: "medium" });
  const times = records.map((record) => new Set(record.map(({ value }) => {
    const time = /(Z|[+-]\d\d:?\d\d)$/.test(value) ? toTime(value) : null;
    return time === null ? value : local.format(time);
  })));
  return visits.map((visit) => {
    if (visit.at < since) return { ...visit, cat: whose(visit.weight, cats), by: "weight" };
    const when = local.format(visit.at);
    return { ...visit, cat: cats[times.findIndex((one) => one.has(when))]?.id ?? null, by: "automation" };
  });
}

/** A week of diary from the recorder. */
export async function lookBack(hass: Hass, map: Entities, configured: readonly CatConfig[]): Promise<Diary> {
  const { states } = hass;
  const cats: Cat[] = configured.map(({ name, weight, picture, color }, i) => {
    const usual = toNumber(weight && states[weight]?.state);
    return { id: name, name, color: colourOf(color, i), picture: picture ?? null, weight: usual === null ? null : inPounds(usual, states[weight!]), looks: null };
  });
  const ids = [...DIARY_ROLES.map((role) => map[role]), ...configured.map((cat) => cat.visits)].filter((id): id is string => Boolean(id));
  const history = upToNow(await fetchHistory(hass, ids, Date.now() - WEEK_MS), states);
  const { visits, since } = readVisits(history, map, states);
  const records = configured.map((cat) => (cat.visits && history[cat.visits]) || []);
  return { kept: false, box: "", cats, visits: nameVisits(visits, cats, records, hass.config?.time_zone), since, weights: {}, inside: null, camera: null, habits: {}, cleans: [], faults: [], trouble: null };
}
