/**
 * Turns raw normalized events into the day-by-day shape the rules work on.
 *
 * Doing this once, up front, keeps each rule small and means the awkward
 * cases — cancelled events, all-day events, midnight crossings, timezone
 * bucketing — are handled in exactly one place rather than six.
 */

import type { NormalizedEvent, UserPreferences } from "./types.js";
import {
  MINUTES_PER_DAY,
  addDays,
  dayKey,
  datesSpanned,
  daysBetween,
  parseClock,
  toLocal,
} from "./time.js";

/** An event projected onto a single local day. */
export interface DayOccurrence {
  eventId: string;
  date: string;
  /** Minutes from local midnight ON THIS DAY. Clamped for spanning events. */
  startMinutes: number;
  endMinutes: number;
  allDay: boolean;
  isSocial: boolean;
  summary?: string;
}

export interface ScheduleDay {
  date: string;
  occurrences: DayOccurrence[];
  socialOccurrences: DayOccurrence[];
}

export interface Schedule {
  days: ScheduleDay[];
  byDate: Map<string, ScheduleDay>;
  events: Map<string, NormalizedEvent>;
  timezone: string;
}

export function isActive(event: NormalizedEvent): boolean {
  // Cancelled events are still returned by Google (showDeleted=true) so the
  // caller can remove them; they must never influence the analysis.
  return event.status !== "cancelled";
}

export function isSocial(event: NormalizedEvent): boolean {
  return event.classification === "social";
}

/**
 * Project events onto local days.
 *
 * An event spanning midnight appears on both days, clamped to that day's
 * bounds — otherwise "3 consecutive social days" would miss a Friday-night
 * party that ends Saturday, and a short-gap check could compare times that
 * belong to different days.
 */
export function buildSchedule(
  events: NormalizedEvent[],
  preferences: UserPreferences,
): Schedule {
  const tz = preferences.timezone;
  const byDate = new Map<string, ScheduleDay>();
  const index = new Map<string, NormalizedEvent>();

  const ensureDay = (date: string): ScheduleDay => {
    let day = byDate.get(date);
    if (!day) {
      day = { date, occurrences: [], socialOccurrences: [] };
      byDate.set(date, day);
    }
    return day;
  };

  for (const event of events) {
    if (!isActive(event)) continue;
    index.set(event.id, event);

    const dates = datesSpanned(event.start, event.end, tz, event.allDay);
    const startLocal = toLocal(event.start, tz);
    const endLocal = toLocal(event.end, tz);
    const social = isSocial(event);

    for (const date of dates) {
      const isFirst = date === dates[0];
      const isLast = date === dates[dates.length - 1];
      const occurrence: DayOccurrence = {
        eventId: event.id,
        date,
        startMinutes: event.allDay ? 0 : isFirst ? startLocal.minutes : 0,
        endMinutes: event.allDay
          ? MINUTES_PER_DAY
          : isLast
            ? endLocal.minutes === 0
              ? MINUTES_PER_DAY
              : endLocal.minutes
            : MINUTES_PER_DAY,
        allDay: event.allDay,
        isSocial: social,
        summary: event.summary,
      };
      const day = ensureDay(date);
      day.occurrences.push(occurrence);
      if (social) day.socialOccurrences.push(occurrence);
    }
  }

  // Fill the gaps between the first and last dates: a day with nothing on it is
  // still meaningful (it breaks a streak, and it's a free evening).
  const keys = [...byDate.keys()].sort();
  if (keys.length) {
    const first = keys[0]!;
    const last = keys[keys.length - 1]!;
    for (let d = first; daysBetween(d, last) >= 0; d = addDays(d, 1)) ensureDay(d);
  }

  const days = [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date));
  for (const day of days) {
    day.occurrences.sort((a, b) => a.startMinutes - b.startMinutes);
    day.socialOccurrences.sort((a, b) => a.startMinutes - b.startMinutes);
  }

  return { days, byDate, events: index, timezone: tz };
}

/** Does this day have an evening with no social commitment in it? */
export function hasFreeEvening(day: ScheduleDay, preferences: UserPreferences): boolean {
  const from = parseClock(preferences.eveningStart);
  const to = parseClock(preferences.eveningEnd);
  return !day.socialOccurrences.some(
    (o) => o.startMinutes < to && from < o.endMinutes,
  );
}

/** Distinct social events on a day (a spanning event counts once). */
export function socialEventIds(day: ScheduleDay): string[] {
  return [...new Set(day.socialOccurrences.map((o) => o.eventId))];
}

export function dayKeyOf(event: NormalizedEvent, timezone: string): string {
  return dayKey(event.start, timezone);
}
