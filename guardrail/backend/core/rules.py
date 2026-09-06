"""The six MVP rules.

Each is a pure function over the prepared Schedule. They return warnings
phrased the way the product principles require: state the calculation, never
shame, recommend rather than instruct.
"""
from __future__ import annotations

from typing import Callable, List, Optional, Sequence

from .schedule import Schedule, ScheduleDay, has_free_evening, social_event_ids
from .timeutil import add_days, human_clock, parse_clock
from .types import ScheduleWarning, UserPreferences


def _warn(
    type_: str,
    severity: str,
    message: str,
    supporting_event_ids: Sequence[str],
    date: Optional[str] = None,
) -> ScheduleWarning:
    ids = list(supporting_event_ids)
    return ScheduleWarning(
        type=type_,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        message=message,
        supporting_event_ids=ids,
        date=date,
        # Identity excludes the message so rewording copy doesn't re-notify.
        fingerprint="|".join([type_, date or "", ",".join(sorted(ids))]),
    )


def _plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def consecutive_social_days(
    schedule: Schedule, prefs: UserPreferences
) -> List[ScheduleWarning]:
    """Rule 1 — runs of consecutive days containing at least one social event."""
    out: List[ScheduleWarning] = []
    run: List[ScheduleDay] = []

    def flush() -> None:
        nonlocal run
        if len(run) > prefs.max_consecutive_social_days:
            ids = [i for day in run for i in social_event_ids(day)]
            last = run[-1]
            out.append(
                _warn(
                    "CONSECUTIVE_SOCIAL_DAYS",
                    "critical"
                    if len(run) > prefs.max_consecutive_social_days + 1
                    else "warning",
                    f"That makes {_plural(len(run), 'consecutive social day')} "
                    f"({run[0].date} to {last.date}). Your preference is a "
                    f"maximum of {prefs.max_consecutive_social_days}.",
                    ids,
                    last.date,
                )
            )
        run = []

    for day in schedule.days:
        if day.social_occurrences:
            run.append(day)
        else:
            flush()
    flush()
    return out


def weekly_social_load(
    schedule: Schedule, prefs: UserPreferences
) -> List[ScheduleWarning]:
    """Rule 2 — social commitments in a rolling 7-day window.

    Rolling rather than calendar-week: someone with three plans on Sat/Sun and
    three the following Mon/Tue is overcommitted, even though no ISO week
    exceeds the limit.
    """
    out: List[ScheduleWarning] = []
    seen: set[str] = set()

    for day in schedule.days:
        window_ids: set[str] = set()
        for i in range(7):
            other = schedule.by_date.get(add_days(day.date, i))
            if other:
                window_ids.update(social_event_ids(other))
        if len(window_ids) > prefs.preferred_weekly_social_commitments:
            ids = sorted(window_ids)
            key = ",".join(ids)
            # One warning per distinct set — a sliding window would otherwise
            # raise the same overload on every day it covers.
            if key in seen:
                continue
            seen.add(key)
            out.append(
                _warn(
                    "WEEKLY_SOCIAL_LOAD",
                    "critical"
                    if len(window_ids) > prefs.preferred_weekly_social_commitments + 1
                    else "warning",
                    f"{_plural(len(window_ids), 'social commitment')} in the 7 "
                    f"days from {day.date}. Your usual preference is "
                    f"{prefs.preferred_weekly_social_commitments}.",
                    ids,
                    day.date,
                )
            )
    return out


def few_free_evenings(
    schedule: Schedule, prefs: UserPreferences
) -> List[ScheduleWarning]:
    """Rule 3 — evenings with no social commitment, over a rolling 7 days."""
    out: List[ScheduleWarning] = []
    # Only judge complete windows; a 3-day range can't be short of 2 free
    # evenings in any meaningful sense.
    if len(schedule.days) < 7:
        return out

    seen: set[str] = set()
    for i in range(len(schedule.days) - 6):
        window = schedule.days[i : i + 7]
        free = [d for d in window if has_free_evening(d, prefs)]
        if len(free) < prefs.minimum_free_evenings:
            key = window[0].date
            if key in seen:
                continue
            seen.add(key)
            out.append(
                _warn(
                    "FEW_FREE_EVENINGS",
                    "critical" if not free else "warning",
                    f"Only {_plural(len(free), 'free evening')} in the 7 days "
                    f"from {window[0].date}. You prefer at least "
                    f"{prefs.minimum_free_evenings}. Consider keeping your next "
                    "evening open.",
                    [i for d in window for i in social_event_ids(d)],
                    window[0].date,
                )
            )
    return out


def late_start(schedule: Schedule, prefs: UserPreferences) -> List[ScheduleWarning]:
    """Rule 4 — social events starting after the preferred latest start."""
    limit = parse_clock(prefs.latest_preferred_social_start)
    out: List[ScheduleWarning] = []
    reported: set[str] = set()

    for day in schedule.days:
        for o in day.social_occurrences:
            # All-day events have no meaningful start time, and a spanning
            # event's second day starts at 00:00 by construction, not by choice.
            if o.all_day or o.start_minutes == 0:
                continue
            if o.start_minutes > limit and o.event_id not in reported:
                reported.add(o.event_id)
                out.append(
                    _warn(
                        "LATE_START",
                        "info",
                        f"{o.summary or 'That plan'} starts at "
                        f"{human_clock(o.start_minutes)}. Your preferred latest "
                        f"start is {human_clock(limit)}.",
                        [o.event_id],
                        day.date,
                    )
                )
    return out


def short_gap(schedule: Schedule, prefs: UserPreferences) -> List[ScheduleWarning]:
    """Rule 5 — too little breathing room between back-to-back commitments."""
    out: List[ScheduleWarning] = []

    for day in schedule.days:
        # Any commitment counts as the earlier half — being rushed from work
        # into dinner is the same problem as dinner into drinks.
        timed = [o for o in day.occurrences if not o.all_day]
        for i in range(1, len(timed)):
            previous, following = timed[i - 1], timed[i]
            if not following.is_social and not previous.is_social:
                continue
            gap = following.start_minutes - previous.end_minutes
            if gap < 0:
                continue  # overlapping, not a gap — a different problem
            if gap < prefs.minimum_gap_minutes:
                out.append(
                    _warn(
                        "SHORT_GAP",
                        "warning" if gap < prefs.minimum_gap_minutes / 2 else "info",
                        f"Only {_plural(gap, 'minute')} between "
                        f"{previous.summary or 'your previous commitment'} (ends "
                        f"{human_clock(previous.end_minutes)}) and "
                        f"{following.summary or 'the next'} (starts "
                        f"{human_clock(following.start_minutes)}). You prefer at "
                        f"least {prefs.minimum_gap_minutes} minutes.",
                        [previous.event_id, following.event_id],
                        day.date,
                    )
                )
    return out


def early_next_day(
    schedule: Schedule, prefs: UserPreferences
) -> List[ScheduleWarning]:
    """Rule 6 — a late social night followed by an early start. Informational."""
    late_night = parse_clock(prefs.late_night_threshold)
    early_morning = parse_clock(prefs.early_next_day_threshold)
    out: List[ScheduleWarning] = []

    for day in schedule.days:
        timed_social = [o for o in day.social_occurrences if not o.all_day]
        latest = max((o.end_minutes for o in timed_social), default=-1)
        if latest < late_night:
            continue

        tomorrow = schedule.by_date.get(add_days(day.date, 1))
        if tomorrow is None:
            continue
        earliest = min(
            (o.start_minutes for o in tomorrow.occurrences
             if not o.all_day and o.start_minutes > 0),
            default=None,
        )
        if earliest is None or earliest > early_morning:
            continue

        late_event = next(o for o in timed_social if o.end_minutes == latest)
        early_event = next(
            o for o in tomorrow.occurrences if o.start_minutes == earliest
        )
        out.append(
            _warn(
                "EARLY_NEXT_DAY",
                "info",
                f"That runs until {human_clock(latest)} and you have something "
                f"at {human_clock(earliest)} the next morning.",
                [late_event.event_id, early_event.event_id],
                day.date,
            )
        )
    return out


Rule = Callable[[Schedule, UserPreferences], List[ScheduleWarning]]

ALL_RULES: tuple[Rule, ...] = (
    consecutive_social_days,
    weekly_social_load,
    few_free_evenings,
    late_start,
    short_gap,
    early_next_day,
)
