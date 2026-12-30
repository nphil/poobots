/** Who used the box, when, and when it was cleaned. The Poobots integration keeps this diary; where it is not set up, visits.ts pieces one together from
 *  the recorder's history. */

import type { Robot } from "./robot.ts";

export interface Cat {
  id: string;
  name: string;
  color: string;
  /** A person, image or camera entity, or a web address. */
  picture: string | null;
  /** Usual weight, in pounds. */
  weight: number | null;
  /** In the owner's words: "black, short hair". */
  looks: string | null;
}

export type NamedBy = "camera" | "entity" | "automation" | "person" | "weight";

export interface Visit {
  id: string;
  /** When the cat left, in milliseconds. */
  at: number;
  seconds: number | null;
  /** In pounds. */
  weight: number | null;
  /** Null when nobody knows who it was. */
  cat: string | null;
  by: NamedBy | null;
  /** When the globe emptied after it. */
  cleaned: number | null;
  /** The camera kept a picture of it. */
  picture: boolean;
  /** And a video. It takes a moment after the visit. */
  video: boolean;
}

/** How a cat uses the box, compared with itself. The integration decides that once, so the phones hear the same. */
export interface Habit {
  /** Visits a day: on nine days out of ten it is between these. Null while nobody can know yet. */
  usual: readonly [low: number, high: number] | null;
  verdict: "usual" | "more" | "less" | "absent" | null;
  /** So far from usual that a phone is told. */
  alarm: Alarm | null;
}

export interface Alarm {
  reason: "often" | "absent";
  since: number;
  /** 2 when it got much worse since it began. */
  level: number;
  /** "Often": that many visits, within so many hours. */
  visits: number;
  hours: number;
}

export interface Clean {
  /** When it ended, in milliseconds. */
  at: number;
  seconds: number | null;
  /** In the robot's words. */
  result: string | null;
  /** The most its motor drew, in mA. */
  peak: number | null;
  /** What went wrong during it, in the robot's words, once for each time. */
  faults: string[];
}

export interface Fault {
  at: number;
  kind: string;
  /** Null while it lasts, or when nobody saw its end. */
  seconds: number | null;
}

/** The same fault in clean after clean. */
export interface Trouble {
  kind: string;
  /** The end of the first clean with it. */
  since: number;
  /** So many cleans with it, `of` so many since then. */
  cleans: number;
  of: number;
  /** The most times in one clean. */
  tries: number;
  /** Cleans that were not finished. */
  stopped: number;
  /** Seconds after the start, when it is always the same moment. */
  spot: number | null;
  /** 2 when it needs somebody soon. */
  level: number;
}

/** In percent of the camera's picture. */
export interface Area {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** A day, by its midnight, and what the cat weighed then in pounds. */
export type DayWeight = readonly [day: number, weight: number];

/** The last visit. The robot also tells of a cat that only looked in; the integration's diary leaves that out. */
export function lastCounted(told: Robot["visit"], diary: Diary | null): Robot["visit"] {
  const last = diary?.kept ? diary.visits.at(-1) : undefined;
  return last && told.at !== null && last.at < told.at - 1500 ? { ...told, at: last.at, weight: null, seconds: last.seconds } : told;
}

export interface Diary {
  /** Kept by the integration: a name can be corrected and there may be pictures. */
  kept: boolean;
  /** The litter box, for the address of a picture. */
  box: string;
  cats: Cat[];
  /** Oldest first. */
  visits: Visit[];
  /** Nothing is known about the time before. Null: nothing is known at all. */
  since: number | null;
  weights: Readonly<Record<string, readonly DayWeight[]>>;
  inside: { since: number; cat: string | null } | null;
  camera: { entity_id: string; area: Area | null } | null;
  /** By the cat's id, and under "" everybody together. */
  habits: Readonly<Record<string, Habit>>;
  /** Oldest first. */
  cleans: Clean[];
  /** All of them, also those during a clean. */
  faults: Fault[];
  trouble: Trouble | null;
}

const COLOURS = ["#3fa7a0", "#9a5b9e", "#d08a3c", "#4b7fc4", "#b8566b"];
export const colourOf = (own: string | null | undefined, index: number): string => own || COLOURS[index % COLOURS.length]!;

/** Not told by an integration from before 0.9, which goes on after an update until Home Assistant is restarted. */
type Newer = "habits" | "cleans" | "faults" | "trouble";

/** What the integration tells: everything at first and after its settings changed, then only what is new. */
export type DiaryMessage =
  | (Omit<Diary, "kept" | "cats" | Newer> & Partial<Pick<Diary, Newer>> & { type: "all"; cats: Array<Omit<Cat, "color"> & { color: string | null }> })
  | { type: "visit"; visit: Visit }
  | { type: "gone"; id: string }
  | { type: "inside"; inside: Diary["inside"] }
  | { type: "habits"; habits: Diary["habits"] }
  | ({ type: "robot" } & Pick<Diary, "cleans" | "faults" | "trouble">);

export function told(diary: Diary | null, message: DiaryMessage): Diary | null {
  if (message.type === "all") {
    const { type: _type, cats, ...rest } = message;
    return { habits: {}, cleans: [], faults: [], trouble: null, ...rest, kept: true, cats: cats.map((cat, i) => ({ ...cat, color: colourOf(cat.color, i) })) };
  }
  if (!diary) return null;
  if (message.type === "inside" || message.type === "habits" || message.type === "robot") {
    const { type: _type, ...news } = message;
    return { ...diary, ...news };
  }
  const id = message.type === "gone" ? message.id : message.visit.id;
  const others = diary.visits.filter((visit) => visit.id !== id);
  return { ...diary, visits: message.type === "gone" ? others : [...others, message.visit].sort((a, b) => a.at - b.at), since: diary.since ?? (message.type === "gone" ? null : message.visit.at) };
}

export interface Fur {
  fur: string;
  low: string;
  high: string;
  eyes: string;
  stripes: boolean;
}

/** The colours of a cat, from the owner's words for it. The first word that names a coat decides. */
const COATS: ReadonlyArray<readonly [words: RegExp, fur: string, low: string, high: string, eyes: string]> = [
  [/\bblack|\bdark/, "#33373e", "#16181c", "#4b515a", "#d3bd62"],
  [/\borange|\bginger|\bred\b|\bapricot/, "#d79a5e", "#a9683a", "#f2d9b8", "#20262e"],
  [/\bwhite|\bcream|\bsnow/, "#f1ede6", "#c9c2b6", "#ffffff", "#20262e"],
  [/\bgr[ae]y|\bsilver|\bblue/, "#9aa0a8", "#666c75", "#cfd3d8", "#20262e"],
  [/\bbrown|\bchocolate|\btabby/, "#ab957b", "#6f5c48", "#d9cbb8", "#20262e"],
];

export function furOf(looks: string | null | undefined): Fur | null {
  const words = looks?.toLowerCase() ?? "";
  const found = COATS.map((coat) => ({ coat, at: words.search(coat[0]) })).filter(({ at }) => at >= 0).sort((a, b) => a.at - b.at)[0];
  if (!found) return null;
  const [, fur, low, high, eyes] = found.coat;
  return { fur, low, high, eyes, stripes: /tabby|strip|spotted|bengal/.test(words) };
}
