"""Turns raw normalized events into the day-by-day shape the rules work on.

Doing this once, up front, keeps each rule small and means the awkward cases —
cancelled events, all-day events, midnight crossings, timezone bucketing — are
handled in exactly one place rather than six.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .timeutil import (
    MINUTES_PER_DAY, add_days, day_key, dates_spanned, days_between,
    parse_clock, to_local,
)
from .types import NormalizedEvent, UserPreferences


@dataclass
class DayOccurrence:
    """An event projected onto a single local day."""

    event_id: str
    date: str
    # Minutes from local midnight ON THIS DAY. Clamped for spanning events.
    start_minutes: int
    end_minutes: int
    all_day: bool
    is_social: bool
    summary: Optional[str] = None


@dataclass
class ScheduleDay:
    date: str
    occurrences: List[DayOccurrence] = field(default_factory=list)
    social_occurrences: List[DayOccurrence] = field(default_factory=list)


@dataclass
class Schedule:
    days: List[ScheduleDay]
    by_date: Dict[str, ScheduleDay]
    events: Dict[str, NormalizedEvent]
    timezone: str


def is_active(event: NormalizedEvent) -> bool:
    # Cancelled events are still returned by Google (showDeleted=true) so the
    # caller can remove them; they must never influence the analysis.
    return event.status != "cancelled"


def is_social(event: NormalizedEvent) -> bool:
    return event.classification == "social"


def build_schedule(
    events: List[NormalizedEvent], preferences: UserPreferences
) -> Schedule:
    """Project events onto local days.

    An event spanning midnight appears on both days, clamped to that day's
    bounds — otherwise "3 consecutive social days" would miss a Friday-night
    party that ends Saturday, and a short-gap check could compare times that
    belong to different days.
    """
    tz = preferences.timezone
    by_date: Dict[str, ScheduleDay] = {}
    index: Dict[str, NormalizedEvent] = {}

    def ensure_day(date: str) -> ScheduleDay:
        day = by_date.get(date)
        if day is None:
            day = ScheduleDay(date=date)
            by_date[date] = day
        return day

    for event in events:
        if not is_active(event):
            continue
        index[event.id] = event

        dates = dates_spanned(event.start, event.end, tz, event.all_day)
        start_local = to_local(event.start, tz)
        end_local = to_local(event.end, tz)
        social = is_social(event)

        for date in dates:
            is_first = date == dates[0]
            is_last = date == dates[-1]
            if event.all_day:
                start_minutes, end_minutes = 0, MINUTES_PER_DAY
            else:
                start_minutes = start_local.minutes if is_first else 0
                if is_last:
                    end_minutes = end_local.minutes or MINUTES_PER_DAY
                else:
                    end_minutes = MINUTES_PER_DAY

            occurrence = DayOccurrence(
                event_id=event.id,
                date=date,
                start_minutes=start_minutes,
                end_minutes=end_minutes,
                all_day=event.all_day,
                is_social=social,
                summary=event.summary,
            )
            day = ensure_day(date)
            day.occurrences.append(occurrence)
            if social:
                day.social_occurrences.append(occurrence)

    # Fill the gaps between the first and last dates: a day with nothing on it
    # is still meaningful (it breaks a streak, and it's a free evening).
    keys = sorted(by_date)
    if keys:
        cursor, last = keys[0], keys[-1]
        while days_between(cursor, last) >= 0:
            ensure_day(cursor)
            cursor = add_days(cursor, 1)

    days = [by_date[k] for k in sorted(by_date)]
    for day in days:
        day.occurrences.sort(key=lambda o: o.start_minutes)
        day.social_occurrences.sort(key=lambda o: o.start_minutes)

    return Schedule(days=days, by_date=by_date, events=index, timezone=tz)


def has_free_evening(day: ScheduleDay, preferences: UserPreferences) -> bool:
    """Does this day have an evening with no social commitment in it?"""
    start = parse_clock(preferences.evening_start)
    end = parse_clock(preferences.evening_end)
    return not any(
        o.start_minutes < end and start < o.end_minutes
        for o in day.social_occurrences
    )


def social_event_ids(day: ScheduleDay) -> List[str]:
    """Distinct social events on a day (a spanning event counts once)."""
    seen: Dict[str, None] = {}
    for o in day.social_occurrences:
        seen.setdefault(o.event_id, None)
    return list(seen)


def day_key_of(event: NormalizedEvent, timezone: str) -> str:
    return day_key(event.start, timezone)
