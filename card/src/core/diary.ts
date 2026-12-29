/** Who used the box, when, and when it was cleaned. The Poobots integration keeps this diary; where it is not set up, visits.ts pieces one together from
 *  the recorder's history. */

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

/** In percent of the camera's picture. */
export interface Area {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** A day, by its midnight, and what the cat weighed then in pounds. */
export type DayWeight = readonly [day: number, weight: number];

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
}

const COLOURS = ["#3fa7a0", "#9a5b9e", "#d08a3c", "#4b7fc4", "#b8566b"];
export const colourOf = (own: string | null | undefined, index: number): string => own || COLOURS[index % COLOURS.length]!;

/** What the integration tells: everything at first and after its settings changed, then only what is new. */
export type DiaryMessage =
  | (Omit<Diary, "kept" | "cats"> & { type: "all"; cats: Array<Omit<Cat, "color"> & { color: string | null }> })
  | { type: "visit"; visit: Visit }
  | { type: "gone"; id: string }
  | { type: "inside"; inside: Diary["inside"] };

export function told(diary: Diary | null, message: DiaryMessage): Diary | null {
  if (message.type === "all") {
    const { box, cats, visits, since, weights, inside, camera } = message;
    return { kept: true, box, visits, since, weights, inside, camera, cats: cats.map((cat, i) => ({ ...cat, color: colourOf(cat.color, i) })) };
  }
  if (!diary) return null;
  if (message.type === "inside") return { ...diary, inside: message.inside };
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
