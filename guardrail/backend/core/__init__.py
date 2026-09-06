"""Guardrail rule engine — framework-independent social-schedule analysis.

    from core import analyze_schedule, check_plan

    analysis = analyze_schedule(events, {"timezone": "Europe/London"})
    result = check_plan(events, candidate, prefs)
"""
from .analyze import analyze_schedule, check_plan
from .rules import (
    ALL_RULES, consecutive_social_days, early_next_day, few_free_evenings,
    late_start, short_gap, weekly_social_load,
)
from .schedule import (
    DayOccurrence, Schedule, ScheduleDay, build_schedule, has_free_evening,
    is_active, is_social, social_event_ids,
)
from .timeutil import (
    MINUTES_PER_DAY, LocalMoment, add_days, day_key, dates_spanned,
    days_between, format_clock, human_clock, overlaps, parse_clock,
    parse_instant, to_local,
)
from .types import (
    DEFAULT_PREFERENCES, DaySummary, NormalizedEvent, PlanCheck,
    ScheduleAnalysis, ScheduleTotals, ScheduleWarning, UserPreferences,
    resolve_preferences,
)

__all__ = [
    "ALL_RULES", "DEFAULT_PREFERENCES", "DayOccurrence", "DaySummary",
    "LocalMoment", "MINUTES_PER_DAY", "NormalizedEvent", "PlanCheck",
    "Schedule", "ScheduleAnalysis", "ScheduleDay", "ScheduleTotals",
    "ScheduleWarning", "UserPreferences", "add_days", "analyze_schedule",
    "build_schedule", "check_plan", "consecutive_social_days",
    "day_key", "dates_spanned", "days_between", "early_next_day",
    "few_free_evenings", "format_clock", "has_free_evening", "human_clock",
    "is_active", "is_social", "late_start", "overlaps", "parse_clock",
    "parse_instant", "resolve_preferences", "short_gap", "social_event_ids",
    "to_local", "weekly_social_load",
]
