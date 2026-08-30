/**
 * The public entry point: events + preferences -> deterministic analysis.
 *
 * Deterministic is the requirement, not a nicety. The same inputs must always
 * give the same warnings, or notification de-duplication (which keys on
 * fingerprints) would re-alert the user about things they've already dismissed.
 */

import type {
  DaySummary,
  NormalizedEvent,
  ScheduleAnalysis,
  ScheduleWarning,
  UserPreferences,
} from "./types.js";
import { DEFAULT_PREFERENCES } from "./types.js";
import { buildSchedule, hasFreeEvening, socialEventIds } from "./schedule.js";
import { ALL_RULES } from "./rules/index.js";

const SEVERITY_ORDER = { critical: 0, warning: 1, info: 2 } as const;

export function analyzeSchedule(
  events: NormalizedEvent[],
  preferences: Partial<UserPreferences> = {},
): ScheduleAnalysis {
  const prefs: UserPreferences = { ...DEFAULT_PREFERENCES, ...preferences };
  const schedule = buildSchedule(events, prefs);

  const warnings: ScheduleWarning[] = ALL_RULES.flatMap((rule) => rule(schedule, prefs));

  // Stable ordering: severity first, then date, then type. Without this the
  // output would depend on rule registration order and fingerprints would
  // shuffle between runs.
  warnings.sort(
    (a, b) =>
      SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity] ||
      (a.date ?? "").localeCompare(b.date ?? "") ||
      a.type.localeCompare(b.type),
  );

  const days: DaySummary[] = schedule.days.map((day) => ({
    date: day.date,
    socialEventIds: socialEventIds(day),
    isSocial: day.socialOccurrences.length > 0,
    hasFreeEvening: hasFreeEvening(day, prefs),
  }));

  let longest = 0;
  let run = 0;
  for (const day of days) {
    run = day.isSocial ? run + 1 : 0;
    longest = Math.max(longest, run);
  }

  const allSocial = new Set(days.flatMap((d) => d.socialEventIds));
  const totals = {
    socialDays: days.filter((d) => d.isSocial).length,
    socialCommitments: allSocial.size,
    longestSocialStreak: longest,
    freeEvenings: days.filter((d) => d.hasFreeEvening).length,
  };

  const worst = warnings[0]?.severity;
  const status: ScheduleAnalysis["status"] =
    worst === "critical" ? "busy" : worst === "warning" ? "moderate" : "healthy";

  return { warnings, days, totals, status };
}

/**
 * "Should I say yes to this?" — analyse the schedule with a hypothetical event
 * added, and report only what that event newly causes.
 *
 * Diffing against the baseline matters: showing every pre-existing warning
 * would drown the one answer the user asked for.
 */
export function checkPlan(
  events: NormalizedEvent[],
  candidate: NormalizedEvent,
  preferences: Partial<UserPreferences> = {},
): {
  analysis: ScheduleAnalysis;
  newWarnings: ScheduleWarning[];
  verdict: "clear" | "caution" | "heavy";
} {
  const before = analyzeSchedule(events, preferences);
  const seen = new Set(before.warnings.map((w) => w.fingerprint));
  const analysis = analyzeSchedule([...events, candidate], preferences);
  const newWarnings = analysis.warnings.filter((w) => !seen.has(w.fingerprint));

  const worst = newWarnings[0]?.severity;
  return {
    analysis,
    newWarnings,
    verdict: worst === "critical" ? "heavy" : worst === "warning" ? "caution" : "clear",
  };
}
