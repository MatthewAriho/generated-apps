"""Domain types for the social-schedule rule engine.

Deliberately free of Google Calendar, HTTP and database concerns: this package
takes normalized events plus preferences and returns warnings. That separation
is what lets the rules be tested exhaustively without a network, and it's why
the engine can be reused by an API, a worker or a "check this plan" screen
without change.

Ported from the original TypeScript `packages/domain` so the whole repo is one
language (see README). Field names are snake_case here; the JSON the API emits
uses the same names, so there is no camelCase/snake_case seam to get wrong.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Literal, Mapping, Optional

Classification = Literal["social", "personal", "work", "unknown"]
ClassificationSource = Literal["calendar", "manual", "heuristic"]
EventStatus = Literal["confirmed", "tentative", "cancelled"]


@dataclass
class NormalizedEvent:
    """An event after normalization, stripped of anything the rules don't need."""

    id: str
    # ISO 8601 WITH offset, e.g. "2026-09-01T19:30:00+01:00". An offset-naive
    # string is rejected in timeutil rather than assumed to be server-local —
    # silently guessing a zone is the exact bug this module exists to prevent.
    start: str
    end: str  # exclusive, as Google reports it
    all_day: bool = False
    classification: Classification = "unknown"
    status: Optional[EventStatus] = None
    summary: Optional[str] = None
    classification_source: Optional[ClassificationSource] = None


@dataclass(frozen=True)
class UserPreferences:
    """What the user considers too much. Every rule reads from here."""

    # IANA zone. Days are bucketed in THIS zone.
    timezone: str = "Europe/London"
    max_consecutive_social_days: int = 2
    preferred_weekly_social_commitments: int = 3
    minimum_free_evenings: int = 2
    # Local wall-clock "HH:MM" after which a social start is "late".
    latest_preferred_social_start: str = "20:00"
    minimum_gap_minutes: int = 90
    # A social event ending at/after this counts as a late night.
    late_night_threshold: str = "23:00"
    # A commitment starting at/before this counts as an early morning.
    early_next_day_threshold: str = "09:00"
    # Window that defines an "evening", used by the free-evenings rule.
    evening_start: str = "18:00"
    evening_end: str = "22:00"


DEFAULT_PREFERENCES = UserPreferences()


def resolve_preferences(
    preferences: Optional[Mapping[str, Any] | UserPreferences] = None,
) -> UserPreferences:
    """Accept a full UserPreferences or a partial mapping of overrides.

    Mirrors the TypeScript `{...DEFAULT_PREFERENCES, ...preferences}` spread.
    An unknown key raises rather than being ignored: a typo in a preference
    name would otherwise silently leave the default in place, and the user
    would see warnings they thought they had turned off.
    """
    if preferences is None:
        return DEFAULT_PREFERENCES
    if isinstance(preferences, UserPreferences):
        return preferences
    known = {f.name for f in UserPreferences.__dataclass_fields__.values()}
    unknown = set(preferences) - known
    if unknown:
        raise ValueError(f"Unknown preference(s): {', '.join(sorted(unknown))}")
    return replace(DEFAULT_PREFERENCES, **dict(preferences))


WarningType = Literal[
    "CONSECUTIVE_SOCIAL_DAYS",
    "WEEKLY_SOCIAL_LOAD",
    "LATE_START",
    "SHORT_GAP",
    "FEW_FREE_EVENINGS",
    "EARLY_NEXT_DAY",
]

ViolationSeverity = Literal["info", "warning", "critical"]


@dataclass
class ScheduleWarning:
    type: WarningType
    severity: ViolationSeverity
    # Plain language, explaining the calculation — never shaming.
    message: str
    supporting_event_ids: List[str] = field(default_factory=list)
    # Local date "YYYY-MM-DD" the warning is anchored to, when applicable.
    date: Optional[str] = None
    # Stable identity, so the notification layer can avoid re-alerting for
    # something already seen. Deliberately excludes the message text so wording
    # changes don't re-notify.
    fingerprint: str = ""


@dataclass
class DaySummary:
    date: str  # local, "YYYY-MM-DD"
    social_event_ids: List[str]
    is_social: bool
    has_free_evening: bool


@dataclass
class ScheduleTotals:
    social_days: int
    social_commitments: int
    longest_social_streak: int
    free_evenings: int


@dataclass
class ScheduleAnalysis:
    warnings: List[ScheduleWarning]
    days: List[DaySummary]
    totals: ScheduleTotals
    # Green when nothing is breached — the app should be quiet when fine.
    status: Literal["healthy", "moderate", "busy"]


@dataclass
class PlanCheck:
    analysis: ScheduleAnalysis
    new_warnings: List[ScheduleWarning]
    verdict: Literal["clear", "caution", "heavy"]
