/** What a clean says about the robot, in words. Which faults keep coming back, the integration finds out (`Trouble` in diary.ts). Pure, so it can be tested. */
import type { Clean, Fault, Trouble } from "./diary.ts";
import type { Tone } from "./robot.ts";

/** From here on the mainboard takes the globe for stuck and turns it back. So no clean ever peaks much higher. */
const LIMIT_MA = 500;
/** An easy clean peaks at 320 to 410 mA. */
const STRAINS_MA = 440;

/** What the motor needed at most, in percent of what makes the robot give up. */
export const effort = (peak: number): number => Math.min(100, Math.round((peak / LIMIT_MA) * 100));
export const strains = (peak: number): boolean => peak >= STRAINS_MA;

/** Over-torque, the one fault with a plain word and something to do about it. */
export const hardToTurn = (kind: string): boolean => /torque/i.test(kind);

export function tellClean({ result, faults }: Clean): { text: string; tone: Tone } {
  if (result === "Stopped early") return { text: "Stopped early", tone: "bad" };
  if (faults.length) {
    const kinds = [...new Set(faults)];
    if (!kinds.every(hardToTurn)) return { text: kinds.join(", "), tone: "warn" };
    return { text: `Hard to turn${faults.length > 2 ? `, ${faults.length} times` : faults.length > 1 ? ", twice" : ""}`, tone: "warn" };
  }
  return { text: result === "Completed after pause" ? "Smooth, with a pause" : "Smooth", tone: "ok" };
}

/** Faults that came at another time than during a clean. */
export function besides(faults: readonly Fault[], cleans: readonly Clean[]): Fault[] {
  return faults.filter(({ at }) => !cleans.some((clean) => at <= clean.at && at >= clean.at - ((clean.seconds ?? 600) + 15) * 1000));
}

/** The trouble in one line. */
export function troubleSays({ kind, cleans, of }: Trouble): string {
  return `${hardToTurn(kind) ? "Globe hard to turn" : kind} in ${cleans} of ${of} cleans`;
}
