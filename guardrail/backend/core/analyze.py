"""The public entry point: events + preferences -> deterministic analysis.

Deterministic is the requirement, not a nicety. The same inputs must always
give the same warnings, or notification de-duplication (which keys on
fingerprints) would re-alert the user about things they've already dismissed.
"""
from __future__ import annotations

from typing import Any, List, Mapping, Optional

from .rules import ALL_RULES
from .schedule import build_schedule, has_free_evening, social_event_ids
from .types import (
    DaySummary, NormalizedEvent, PlanCheck, ScheduleAnalysis, ScheduleTotals,
    ScheduleWarning, UserPreferences, resolve_preferences,
)

_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def analyze_schedule(
    events: List[NormalizedEvent],
    preferences: Optional[Mapping[str, Any] | UserPreferences] = None,
) -> ScheduleAnalysis:
    prefs = resolve_preferences(preferences)
    schedule = build_schedule(events, prefs)

    warnings: List[ScheduleWarning] = []
    for rule in ALL_RULES:
        warnings.extend(rule(schedule, prefs))

    # Stable ordering: severity first, then date, then type. Without this the
    # output would depend on rule registration order and fingerprints would
    # shuffle between runs.
    warnings.sort(
        key=lambda w: (_SEVERITY_ORDER[w.severity], w.date or "", w.type)
    )

    days = [
        DaySummary(
            date=day.date,
            social_event_ids=social_event_ids(day),
            is_social=bool(day.social_occurrences),
            has_free_evening=has_free_evening(day, prefs),
        )
        for day in schedule.days
    ]

    longest = run = 0
    for day in days:
        run = run + 1 if day.is_social else 0
        longest = max(longest, run)

    all_social = {i for d in days for i in d.social_event_ids}
    totals = ScheduleTotals(
        social_days=sum(1 for d in days if d.is_social),
        social_commitments=len(all_social),
        longest_social_streak=longest,
        free_evenings=sum(1 for d in days if d.has_free_evening),
    )

    worst = warnings[0].severity if warnings else None
    status = "busy" if worst == "critical" else "moderate" if worst == "warning" else "healthy"

    return ScheduleAnalysis(warnings=warnings, days=days, totals=totals, status=status)


def check_plan(
    events: List[NormalizedEvent],
    candidate: NormalizedEvent,
    preferences: Optional[Mapping[str, Any] | UserPreferences] = None,
) -> PlanCheck:
    """"Should I say yes to this?" — analyse the schedule with a hypothetical
    event added, and report only what that event newly causes.

    Diffing against the baseline matters: showing every pre-existing warning
    would drown the one answer the user asked for.
    """
    before = analyze_schedule(events, preferences)
    seen = {w.fingerprint for w in before.warnings}
    analysis = analyze_schedule([*events, candidate], preferences)
    new_warnings = [w for w in analysis.warnings if w.fingerprint not in seen]

    worst = new_warnings[0].severity if new_warnings else None
    verdict = "heavy" if worst == "critical" else "caution" if worst == "warning" else "clear"
    return PlanCheck(analysis=analysis, new_warnings=new_warnings, verdict=verdict)
