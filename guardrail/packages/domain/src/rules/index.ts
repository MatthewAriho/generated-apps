/**
 * The six MVP rules.
 *
 * Each is a pure function over the prepared Schedule. They return warnings
 * phrased the way the product principles require: state the calculation, never
 * shame, recommend rather than instruct.
 */

import type {
  ScheduleWarning,
  UserPreferences,
  WarningType,
} from "../types.js";
import {
  hasFreeEvening,
  socialEventIds,
  type Schedule,
  type ScheduleDay,
} from "../schedule.js";
import { addDays, humanClock, parseClock } from "../time.js";

function warn(
  type: WarningType,
  severity: ScheduleWarning["severity"],
  message: string,
  supportingEventIds: string[],
  date?: string,
): ScheduleWarning {
  return {
    type,
    severity,
    message,
    supportingEventIds,
    date,
    // Identity excludes the message so rewording copy doesn't re-notify.
    fingerprint: [type, date ?? "", [...supportingEventIds].sort().join(",")].join("|"),
  };
}

const plural = (n: number, one: string, many = `${one}s`) =>
  `${n} ${n === 1 ? one : many}`;

/** Rule 1 — runs of consecutive days containing at least one social event. */
export function consecutiveSocialDays(
  schedule: Schedule,
  prefs: UserPreferences,
): ScheduleWarning[] {
  const out: ScheduleWarning[] = [];
  let run: ScheduleDay[] = [];

  const flush = () => {
    if (run.length > prefs.maxConsecutiveSocialDays) {
      const ids = run.flatMap(socialEventIds);
      const last = run[run.length - 1]!;
      out.push(
        warn(
          "CONSECUTIVE_SOCIAL_DAYS",
          run.length > prefs.maxConsecutiveSocialDays + 1 ? "critical" : "warning",
          `That makes ${plural(run.length, "consecutive social day")} ` +
            `(${run[0]!.date} to ${last.date}). Your preference is a maximum of ` +
            `${prefs.maxConsecutiveSocialDays}.`,
          ids,
          last.date,
        ),
      );
    }
    run = [];
  };

  for (const day of schedule.days) {
    if (day.socialOccurrences.length) run.push(day);
    else flush();
  }
  flush();
  return out;
}

/**
 * Rule 2 — social commitments in a rolling 7-day window.
 *
 * Rolling rather than calendar-week: someone with three plans on Sat/Sun and
 * three the following Mon/Tue is overcommitted, even though no ISO week
 * exceeds the limit.
 */
export function weeklySocialLoad(
  schedule: Schedule,
  prefs: UserPreferences,
): ScheduleWarning[] {
  const out: ScheduleWarning[] = [];
  const seen = new Set<string>();

  for (const day of schedule.days) {
    const windowIds = new Set<string>();
    for (let i = 0; i < 7; i++) {
      const d = schedule.byDate.get(addDays(day.date, i));
      if (d) for (const id of socialEventIds(d)) windowIds.add(id);
    }
    if (windowIds.size > prefs.preferredWeeklySocialCommitments) {
      const ids = [...windowIds].sort();
      const key = ids.join(",");
      // One warning per distinct set — a sliding window would otherwise raise
      // the same overload on every day it covers.
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(
        warn(
          "WEEKLY_SOCIAL_LOAD",
          windowIds.size > prefs.preferredWeeklySocialCommitments + 1
            ? "critical"
            : "warning",
          `${plural(windowIds.size, "social commitment")} in the 7 days from ` +
            `${day.date}. Your usual preference is ` +
            `${prefs.preferredWeeklySocialCommitments}.`,
          ids,
          day.date,
        ),
      );
    }
  }
  return out;
}

/** Rule 3 — evenings with no social commitment, over a rolling 7 days. */
export function fewFreeEvenings(
  schedule: Schedule,
  prefs: UserPreferences,
): ScheduleWarning[] {
  const out: ScheduleWarning[] = [];
  // Only judge complete windows; a 3-day range can't be short of 2 free
  // evenings in any meaningful sense.
  if (schedule.days.length < 7) return out;

  const seen = new Set<string>();
  for (let i = 0; i + 7 <= schedule.days.length; i++) {
    const window = schedule.days.slice(i, i + 7);
    const free = window.filter((d) => hasFreeEvening(d, prefs));
    if (free.length < prefs.minimumFreeEvenings) {
      const key = `${window[0]!.date}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(
        warn(
          "FEW_FREE_EVENINGS",
          free.length === 0 ? "critical" : "warning",
          `Only ${plural(free.length, "free evening")} in the 7 days from ` +
            `${window[0]!.date}. You prefer at least ` +
            `${prefs.minimumFreeEvenings}. Consider keeping your next evening open.`,
          window.flatMap(socialEventIds),
          window[0]!.date,
        ),
      );
    }
  }
  return out;
}

/** Rule 4 — social events starting after the preferred latest start. */
export function lateStart(
  schedule: Schedule,
  prefs: UserPreferences,
): ScheduleWarning[] {
  const limit = parseClock(prefs.latestPreferredSocialStart);
  const out: ScheduleWarning[] = [];
  const reported = new Set<string>();

  for (const day of schedule.days) {
    for (const o of day.socialOccurrences) {
      // All-day events have no meaningful start time, and a spanning event's
      // second day starts at 00:00 by construction, not by choice.
      if (o.allDay || o.startMinutes === 0) continue;
      if (o.startMinutes > limit && !reported.has(o.eventId)) {
        reported.add(o.eventId);
        out.push(
          warn(
            "LATE_START",
            "info",
            `${o.summary ?? "That plan"} starts at ${humanClock(o.startMinutes)}. ` +
              `Your preferred latest start is ` +
              `${humanClock(limit)}.`,
            [o.eventId],
            day.date,
          ),
        );
      }
    }
  }
  return out;
}

/** Rule 5 — too little breathing room between back-to-back commitments. */
export function shortGap(
  schedule: Schedule,
  prefs: UserPreferences,
): ScheduleWarning[] {
  const out: ScheduleWarning[] = [];

  for (const day of schedule.days) {
    // Any commitment counts as the earlier half — being rushed from work into
    // dinner is the same problem as dinner into drinks.
    const timed = day.occurrences.filter((o) => !o.allDay);
    for (let i = 1; i < timed.length; i++) {
      const previous = timed[i - 1]!;
      const next = timed[i]!;
      if (!next.isSocial && !previous.isSocial) continue;
      const gap = next.startMinutes - previous.endMinutes;
      if (gap < 0) continue; // overlapping, not a gap — a different problem
      if (gap < prefs.minimumGapMinutes) {
        out.push(
          warn(
            "SHORT_GAP",
            gap < prefs.minimumGapMinutes / 2 ? "warning" : "info",
            `Only ${plural(gap, "minute")} between ` +
              `${previous.summary ?? "your previous commitment"} (ends ` +
              `${humanClock(previous.endMinutes)}) and ` +
              `${next.summary ?? "the next"} (starts ` +
              `${humanClock(next.startMinutes)}). You prefer at least ` +
              `${prefs.minimumGapMinutes} minutes.`,
            [previous.eventId, next.eventId],
            day.date,
          ),
        );
      }
    }
  }
  return out;
}

/** Rule 6 — a late social night followed by an early start. Informational. */
export function earlyNextDay(
  schedule: Schedule,
  prefs: UserPreferences,
): ScheduleWarning[] {
  const lateNight = parseClock(prefs.lateNightThreshold);
  const earlyMorning = parseClock(prefs.earlyNextDayThreshold);
  const out: ScheduleWarning[] = [];

  for (const day of schedule.days) {
    const latest = day.socialOccurrences
      .filter((o) => !o.allDay)
      .reduce<number>((max, o) => Math.max(max, o.endMinutes), -1);
    if (latest < lateNight) continue;

    const tomorrow = schedule.byDate.get(addDays(day.date, 1));
    if (!tomorrow) continue;
    const earliest = tomorrow.occurrences
      .filter((o) => !o.allDay && o.startMinutes > 0)
      .reduce<number>((min, o) => Math.min(min, o.startMinutes), Number.MAX_SAFE_INTEGER);
    if (earliest > earlyMorning) continue;

    const lateEvent = day.socialOccurrences.find((o) => o.endMinutes === latest);
    const earlyEvent = tomorrow.occurrences.find((o) => o.startMinutes === earliest);
    out.push(
      warn(
        "EARLY_NEXT_DAY",
        "info",
        `That runs until ${humanClock(latest)} and you have something at ` +
          `${humanClock(earliest)} the next morning.`,
        [lateEvent?.eventId, earlyEvent?.eventId].filter((x): x is string => !!x),
        day.date,
      ),
    );
  }
  return out;
}

export const ALL_RULES = [
  consecutiveSocialDays,
  weeklySocialLoad,
  fewFreeEvenings,
  lateStart,
  shortGap,
  earlyNextDay,
] as const;
