/**
 * Domain types for the social-schedule rule engine.
 *
 * This package is deliberately free of Google Calendar, HTTP and database
 * concerns: it takes normalized events plus preferences and returns warnings.
 * That separation is what lets the rules be tested exhaustively without a
 * network, and it's why the engine can be reused by an API, a worker or a
 * "check this plan" screen without change.
 */

export type Classification = "social" | "personal" | "work" | "unknown";
export type ClassificationSource = "calendar" | "manual" | "heuristic";

/** An event after normalization, stripped of anything the rules don't need. */
export interface NormalizedEvent {
  id: string;
  /** ISO 8601 with offset, e.g. "2026-09-01T19:30:00+01:00". */
  start: string;
  /** ISO 8601 with offset. Exclusive end, as Google reports it. */
  end: string;
  allDay: boolean;
  /** Google's event status. "cancelled" events are ignored by every rule. */
  status?: "confirmed" | "tentative" | "cancelled";
  summary?: string;
  classification: Classification;
  classificationSource?: ClassificationSource;
}

export interface UserPreferences {
  /** IANA zone, e.g. "Europe/London". Days are bucketed in THIS zone. */
  timezone: string;
  maxConsecutiveSocialDays: number;
  preferredWeeklySocialCommitments: number;
  minimumFreeEvenings: number;
  /** Local wall-clock "HH:MM" after which a social start is "late". */
  latestPreferredSocialStart: string;
  minimumGapMinutes: number;
  /** A social event ending at/after this counts as a late night. */
  lateNightThreshold: string;
  /** A commitment starting at/before this counts as an early morning. */
  earlyNextDayThreshold: string;
  /** Window that defines an "evening", used by the free-evenings rule. */
  eveningStart: string;
  eveningEnd: string;
}

export const DEFAULT_PREFERENCES: UserPreferences = {
  timezone: "Europe/London",
  maxConsecutiveSocialDays: 2,
  preferredWeeklySocialCommitments: 3,
  minimumFreeEvenings: 2,
  latestPreferredSocialStart: "20:00",
  minimumGapMinutes: 90,
  lateNightThreshold: "23:00",
  earlyNextDayThreshold: "09:00",
  eveningStart: "18:00",
  eveningEnd: "22:00",
};

export type WarningType =
  | "CONSECUTIVE_SOCIAL_DAYS"
  | "WEEKLY_SOCIAL_LOAD"
  | "LATE_START"
  | "SHORT_GAP"
  | "FEW_FREE_EVENINGS"
  | "EARLY_NEXT_DAY";

export type ViolationSeverity = "info" | "warning" | "critical";

export interface ScheduleWarning {
  type: WarningType;
  severity: ViolationSeverity;
  /** Local date "YYYY-MM-DD" the warning is anchored to, when applicable. */
  date?: string;
  /** Plain language, explaining the calculation — never shaming. */
  message: string;
  supportingEventIds: string[];
  /**
   * Stable identity for a warning, so the notification layer can avoid
   * re-alerting for something the user has already seen. Deliberately excludes
   * the message text so wording changes don't re-notify.
   */
  fingerprint: string;
}

export interface DaySummary {
  /** Local date, "YYYY-MM-DD". */
  date: string;
  socialEventIds: string[];
  isSocial: boolean;
  hasFreeEvening: boolean;
}

export interface ScheduleAnalysis {
  warnings: ScheduleWarning[];
  days: DaySummary[];
  totals: {
    socialDays: number;
    socialCommitments: number;
    longestSocialStreak: number;
    freeEvenings: number;
  };
  /** Green when nothing is breached — the app should be quiet when fine. */
  status: "healthy" | "moderate" | "busy";
}
