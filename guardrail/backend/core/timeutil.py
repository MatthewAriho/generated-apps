"""Time helpers.

Everything the rules ask ("which day is this on?", "is this after 8pm?") is a
question about the user's LOCAL wall clock, not UTC. An event at
2026-09-01T23:30:00Z is Wednesday in London but still Tuesday afternoon in
Vancouver — bucketing by UTC would mis-count consecutive days and free evenings
for anyone not on UTC.

The TypeScript original went through Intl.DateTimeFormat with an explicit
timeZone. Python's stdlib `zoneinfo` does the same job directly and handles DST
transitions, so no date library is needed here either.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date as _date, datetime, timedelta
from typing import List
from zoneinfo import ZoneInfo

MINUTES_PER_DAY = 1440

_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")
_zone_cache: dict[str, ZoneInfo] = {}


@dataclass(frozen=True)
class LocalMoment:
    date: str   # local calendar date, "YYYY-MM-DD"
    minutes: int  # minutes since local midnight (0-1439)


def _zone(timezone: str) -> ZoneInfo:
    zone = _zone_cache.get(timezone)
    if zone is None:
        zone = ZoneInfo(timezone)
        _zone_cache[timezone] = zone
    return zone


def parse_instant(iso: str) -> datetime:
    """Parse an ISO 8601 string that carries a UTC offset.

    An offset-naive string is REJECTED rather than assumed to be in the user's
    zone or the server's. Guessing would make the analysis depend on where the
    process happens to run, which is precisely the class of bug this module
    exists to prevent — and it would fail silently.
    """
    text = (iso or "").strip()
    # fromisoformat only learned "Z" in 3.11; normalise for older runtimes.
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        at = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"Invalid date: {iso}") from exc
    if at.tzinfo is None:
        raise ValueError(
            f"Timestamp {iso!r} has no UTC offset. Normalize events to an "
            "absolute instant before analysis."
        )
    return at


def to_local(iso: str, timezone: str) -> LocalMoment:
    local = parse_instant(iso).astimezone(_zone(timezone))
    return LocalMoment(
        date=local.strftime("%Y-%m-%d"),
        minutes=local.hour * 60 + local.minute,
    )


def day_key(iso: str, timezone: str) -> str:
    """Local calendar date of an instant."""
    return to_local(iso, timezone).date


def parse_clock(clock: str) -> int:
    """"HH:MM" -> minutes since midnight."""
    match = _CLOCK.match((clock or "").strip())
    if not match:
        raise ValueError(f"Invalid time of day: {clock}")
    hours, minutes = int(match.group(1)), int(match.group(2))
    if hours > 23 or minutes > 59:
        raise ValueError(f"Invalid time of day: {clock}")
    return hours * 60 + minutes


def format_clock(minutes: int) -> str:
    return f"{(minutes // 60) % 24:02d}:{minutes % 60:02d}"


def human_clock(minutes: int) -> str:
    """Friendly 12-hour rendering for user-facing messages ("8:30 PM")."""
    h24 = (minutes // 60) % 24
    suffix = "AM" if h24 < 12 else "PM"
    h12 = 12 if h24 % 12 == 0 else h24 % 12
    return f"{h12}:{minutes % 60:02d} {suffix}"


def add_days(date: str, days: int) -> str:
    """Add days to a "YYYY-MM-DD" key. Pure date arithmetic — no zone involved."""
    return (_date.fromisoformat(date) + timedelta(days=days)).isoformat()


def days_between(start: str, end: str) -> int:
    return (_date.fromisoformat(end) - _date.fromisoformat(start)).days


def dates_spanned(
    start_iso: str, end_iso: str, timezone: str, all_day: bool
) -> List[str]:
    """Inclusive list of local dates an event touches."""
    start = day_key(start_iso, timezone)
    end_local = to_local(end_iso, timezone)
    end = end_local.date

    # Ends are exclusive. A 19:00-23:00 event shouldn't claim the next day, and
    # an all-day event ending "2026-09-02" covers only the 1st.
    if end_local.minutes == 0 or all_day:
        previous = add_days(end, -1)
        if days_between(start, previous) >= 0:
            end = previous

    out: List[str] = []
    cursor = start
    while days_between(cursor, end) >= 0:
        out.append(cursor)
        if len(out) > 366:  # guard against a pathological range
            break
        cursor = add_days(cursor, 1)
    return out or [start]


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    """Do two [start, end) minute ranges overlap? Touching endpoints don't count."""
    return a_start < b_end and b_start < a_end
