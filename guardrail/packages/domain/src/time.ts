/**
 * Time helpers.
 *
 * Everything the rules ask ("which day is this on?", "is this after 8pm?") is a
 * question about the user's LOCAL wall clock, not UTC. An event at
 * 2026-09-01T23:30:00Z is Tuesday in London but still Tuesday afternoon in
 * Vancouver — bucketing by UTC would mis-count consecutive days and free
 * evenings for anyone not on UTC.
 *
 * So all conversion goes through Intl.DateTimeFormat with an explicit
 * timeZone, which handles DST transitions correctly without a date library.
 */

export interface LocalMoment {
  /** Local calendar date, "YYYY-MM-DD". */
  date: string;
  /** Minutes since local midnight (0–1439). */
  minutes: number;
}

const formatterCache = new Map<string, Intl.DateTimeFormat>();

function formatterFor(timeZone: string): Intl.DateTimeFormat {
  let fmt = formatterCache.get(timeZone);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
    formatterCache.set(timeZone, fmt);
  }
  return fmt;
}

export function toLocal(iso: string, timeZone: string): LocalMoment {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) {
    throw new Error(`Invalid date: ${iso}`);
  }
  const parts = formatterFor(timeZone).formatToParts(at);
  const get = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((p) => p.type === type)?.value ?? "00";

  // en-CA gives hour "24" for midnight in some runtimes; normalise it.
  const hour = get("hour") === "24" ? 0 : Number(get("hour"));
  return {
    date: `${get("year")}-${get("month")}-${get("day")}`,
    minutes: hour * 60 + Number(get("minute")),
  };
}

/** Local calendar date of an instant. */
export function dayKey(iso: string, timeZone: string): string {
  return toLocal(iso, timeZone).date;
}

/** "HH:MM" -> minutes since midnight. */
export function parseClock(clock: string): number {
  const match = /^(\d{1,2}):(\d{2})$/.exec(clock.trim());
  if (!match) throw new Error(`Invalid time of day: ${clock}`);
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours > 23 || minutes > 59) throw new Error(`Invalid time of day: ${clock}`);
  return hours * 60 + minutes;
}

export function formatClock(minutes: number): string {
  const h = Math.floor(minutes / 60) % 24;
  const m = minutes % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

/** Friendly 12-hour rendering for user-facing messages ("8:30 PM"). */
export function humanClock(minutes: number): string {
  const h24 = Math.floor(minutes / 60) % 24;
  const m = minutes % 60;
  const suffix = h24 < 12 ? "AM" : "PM";
  const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
  return `${h12}:${String(m).padStart(2, "0")} ${suffix}`;
}

/** Add days to a "YYYY-MM-DD" key. Pure date arithmetic — no zone involved. */
export function addDays(date: string, days: number): string {
  const [y, m, d] = date.split("-").map(Number) as [number, number, number];
  const at = new Date(Date.UTC(y, m - 1, d));
  at.setUTCDate(at.getUTCDate() + days);
  return at.toISOString().slice(0, 10);
}

export function daysBetween(from: string, to: string): number {
  const a = Date.parse(`${from}T00:00:00Z`);
  const b = Date.parse(`${to}T00:00:00Z`);
  return Math.round((b - a) / 86_400_000);
}

/** Inclusive list of local dates an event touches. */
export function datesSpanned(
  startIso: string,
  endIso: string,
  timeZone: string,
  allDay: boolean,
): string[] {
  const start = dayKey(startIso, timeZone);
  const startLocal = toLocal(startIso, timeZone);
  const endLocal = toLocal(endIso, timeZone);
  let end = endLocal.date;

  // Ends are exclusive. A 19:00–23:00 event shouldn't claim the next day, and
  // an all-day event ending "2026-09-02" covers only the 1st.
  if (endLocal.minutes === 0 || allDay) {
    const previous = addDays(end, -1);
    if (daysBetween(start, previous) >= 0) end = previous;
  }

  const out: string[] = [];
  for (let d = start; daysBetween(d, end) >= 0; d = addDays(d, 1)) {
    out.push(d);
    if (out.length > 366) break; // guard against a pathological range
  }
  return out.length ? out : [start];
}

/** Do two [start, end) minute ranges overlap? Touching endpoints don't count. */
export function overlaps(
  aStart: number,
  aEnd: number,
  bStart: number,
  bEnd: number,
): boolean {
  return aStart < bEnd && bStart < aEnd;
}

export const MINUTES_PER_DAY = 1440;
