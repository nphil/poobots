/** The slice of Home Assistant's frontend `hass` object the card uses, and how the card reads values from it. */
export interface HassState {
  entity_id: string;
  state: string;
  attributes: Record<string, unknown>;
  last_changed?: string;
  last_updated?: string;
}

export type States = Record<string, HassState | undefined>;

export interface Hass {
  states: States;
  entities?: Record<string, { entity_id: string; device_id?: string | null; platform?: string } | undefined>;
  devices?: Record<string, { name?: string | null; name_by_user?: string | null; sw_version?: string | null } | undefined>;
  config?: { components?: string[]; time_zone?: string; state?: string };
  locale?: { language?: string; time_format?: string };
  language?: string;
  themes?: { darkMode?: boolean };
  callService(domain: string, service: string, data?: Record<string, unknown>): Promise<unknown>;
  callWS<T>(message: { type: string; [key: string]: unknown }): Promise<T>;
  /** Follows something on the server. After a lost connection Home Assistant's frontend asks again by itself. */
  connection?: { subscribeMessage<T>(callback: (message: T) => void, message: { type: string; [key: string]: unknown }): Promise<() => unknown> };
}

export const LB_PER_KG = 2.20462;

export function isKnown(state: unknown): state is string {
  return state !== undefined && state !== null && state !== "" && state !== "unknown" && state !== "unavailable";
}

export function toNumber(value: unknown): number | null {
  return isKnown(value) && Number.isFinite(Number(value)) ? Number(value) : null;
}

/** A point in time in milliseconds, or null. */
export function toTime(value: unknown): number | null {
  const time = isKnown(value) ? Date.parse(value) : NaN;
  return Number.isFinite(time) ? time : null;
}
