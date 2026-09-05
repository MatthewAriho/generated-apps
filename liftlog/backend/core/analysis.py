"""PRs, estimated 1RM series, weekly progression and mesocycle breakdowns.

Pure functions over normalised WorkSets — no Sheets, no HTTP, no database — so
every rule here is testable against hand-built data.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence

from .models import (
    ExerciseBreakdown,
    Mesocycle,
    MesocycleBreakdown,
    PersonalRecord,
    ProgressPoint,
    WorkSet,
)
from .onerm import DEFAULT_FORMULA, estimate

# Rep counts tracked as distinct PR categories, per the brief.
TRACKED_REPS = (1, 2, 3, 4, 5, 6)


def _working(sets: Iterable[WorkSet]) -> List[WorkSet]:
    """Warm-ups are excluded from PRs and volume.

    A 60kg x 5 warm-up is not a 5-rep PR, and counting it would also inflate
    every set count in the mesocycle breakdown.
    """
    return [s for s in sets if not s.is_warmup and s.weight > 0 and s.reps > 0]


def week_start(when: date) -> date:
    """Monday of the week containing `when`. Weeks are the chart's unit."""
    return when - timedelta(days=when.weekday())


def personal_records(
    sets: Sequence[WorkSet],
    exercise: Optional[str] = None,
    formula: str = DEFAULT_FORMULA,
    tracked_reps: Sequence[int] = TRACKED_REPS,
) -> Dict[int, PersonalRecord]:
    """Best set at each tracked rep count.

    Ties go to the EARLIER date: the first time you hit a weight is when you
    achieved it, and later repeats aren't new records.
    """
    pool = _working(sets)
    if exercise:
        pool = [s for s in pool if s.exercise.lower() == exercise.lower()]

    by_reps: Dict[int, List[WorkSet]] = defaultdict(list)
    for s in pool:
        if s.reps in tracked_reps:
            by_reps[s.reps].append(s)

    records: Dict[int, PersonalRecord] = {}
    for reps, candidates in by_reps.items():
        candidates.sort(key=lambda s: (s.date, s.weight))
        best: Optional[WorkSet] = None
        previous: Optional[WorkSet] = None
        for s in candidates:
            if best is None or s.weight > best.weight:
                previous, best = best, s
        if best is None:
            continue
        records[reps] = PersonalRecord(
            exercise=best.exercise,
            reps=reps,
            weight=best.weight,
            unit=best.unit,
            achieved_on=best.date,
            estimated_1rm=estimate(best.weight, reps, formula),
            mesocycle=best.mesocycle,
            previous_weight=previous.weight if previous else None,
            previous_on=previous.date if previous else None,
        )
    return dict(sorted(records.items()))


def best_estimated_1rm(
    sets: Sequence[WorkSet],
    exercise: Optional[str] = None,
    formula: str = DEFAULT_FORMULA,
) -> Optional[PersonalRecord]:
    """Highest estimated single from any set.

    Separate from the per-rep PRs because a 3-rep set can imply a bigger single
    than the actual 1-rep best — that's the number that tracks strength between
    tested maxes.
    """
    pool = _working(sets)
    if exercise:
        pool = [s for s in pool if s.exercise.lower() == exercise.lower()]
    if not pool:
        return None

    scored = [(estimate(s.weight, s.reps, formula), s) for s in pool]
    # Earliest date wins ties, same reasoning as personal_records.
    scored.sort(key=lambda pair: (-pair[0], pair[1].date))
    top, best = scored[0]
    return PersonalRecord(
        exercise=best.exercise,
        reps=best.reps,
        weight=best.weight,
        unit=best.unit,
        achieved_on=best.date,
        estimated_1rm=top,
        mesocycle=best.mesocycle,
    )


def weekly_progression(
    sets: Sequence[WorkSet],
    exercise: str,
    formula: str = DEFAULT_FORMULA,
    metric: str = "e1rm",
    carry_forward: bool = True,
    until: Optional[date] = None,
) -> List[ProgressPoint]:
    """Week-by-week series for one exercise.

    Weeks with no data carry the previous value forward and are marked
    `carried=True` — the brief asks for flat, but the chart must be able to
    distinguish "held steady" from "wasn't training", so the flag travels with
    the point rather than being baked invisibly into the value.

    Leading gaps stay None: nothing to carry from before the first session.
    """
    pool = [s for s in _working(sets) if s.exercise.lower() == exercise.lower()]
    if not pool:
        return []

    def value_of(s: WorkSet) -> float:
        if metric == "weight":
            return s.weight
        if metric == "volume":
            return s.volume
        return estimate(s.weight, s.reps, formula)

    weekly: Dict[date, List[WorkSet]] = defaultdict(list)
    for s in pool:
        weekly[week_start(s.date)].append(s)

    first = min(weekly)
    last = max(weekly)
    if until:
        last = max(last, week_start(until))

    points: List[ProgressPoint] = []
    previous: Optional[float] = None
    cursor = first
    while cursor <= last:
        in_week = weekly.get(cursor, [])
        if in_week:
            if metric == "volume":
                value = round(sum(value_of(s) for s in in_week), 2)
            else:
                value = round(max(value_of(s) for s in in_week), 2)
            previous = value
            points.append(
                ProgressPoint(
                    week_start=cursor,
                    value=value,
                    carried=False,
                    set_count=len(in_week),
                    mesocycle=in_week[0].mesocycle,
                )
            )
        else:
            points.append(
                ProgressPoint(
                    week_start=cursor,
                    value=previous if carry_forward else None,
                    carried=carry_forward and previous is not None,
                    set_count=0,
                )
            )
        cursor += timedelta(days=7)
    return points


def classify_exercise(name: str, overrides: Optional[Dict[str, str]] = None) -> str:
    """Map an exercise name to a movement group.

    Keyword matching, deliberately not an LLM: it's predictable, instant, and
    correctable. `overrides` (user-set, keyed by lowercase name) always wins so
    a wrong guess can be fixed permanently.

    Order matters — "close grip bench" is a triceps movement in most programmes,
    so the triceps check has to precede the generic bench check.
    """
    key = name.strip().lower()
    if overrides and key in overrides:
        return overrides[key]

    def has(*words: str) -> bool:
        return any(w in key for w in words)

    if has("close grip", "close-grip", "jm press", "skull", "pushdown", "push down",
           "tricep", "overhead extension", "dip"):
        return "triceps"
    if has("curl") and not has("leg curl", "hamstring curl", "nordic"):
        return "biceps"
    if has("squat", "hack", "leg press", "pendulum"):
        return "squat" if has("squat") else "legs_accessory"
    # RDLs/stiff-leg/deficit-off-blocks are hamstring or positional accessory
    # work, not competition deadlift volume. Counting them as "deadlift" would
    # inflate the main-lift set count and misrepresent how a block was built —
    # so the accessory variants are checked BEFORE the generic "deadlift".
    if has("rdl", "romanian", "stiff leg", "stiff-leg", "straight leg",
           "good morning", "pull through", "hip thrust", "back extension"):
        return "legs_accessory"
    if has("deadlift"):
        return "deadlift"
    if has("bench", "chest press", "fly", "flye", "pec"):
        return "bench"
    if has("row", "pulldown", "pull down", "pull up", "pullup", "chin", "lat ",
           "shrug", "face pull", "rear delt"):
        return "back"
    if has("press") and has("overhead", "shoulder", "military", "ohp", "arnold"):
        return "shoulders"
    if has("lateral", "side raise", "front raise", "delt"):
        return "shoulders"
    if has("leg curl", "hamstring", "leg extension", "calf", "lunge", "split squat",
           "nordic", "adduct", "abduct"):
        return "legs_accessory"
    if has("plank", "ab ", "abs", "crunch", "hanging leg", "core", "pallof"):
        return "core"
    if has("press"):  # generic press, after the specific cases
        return "shoulders"
    return "other"


def mesocycle_breakdown(
    sets: Sequence[WorkSet],
    mesocycle: str,
    overrides: Optional[Dict[str, str]] = None,
) -> MesocycleBreakdown:
    """Exercise selection and set counts for one block."""
    pool = [s for s in sets if (s.mesocycle or "") == mesocycle]
    working = _working(pool)

    by_exercise: Dict[str, List[WorkSet]] = defaultdict(list)
    for s in pool:
        by_exercise[s.exercise].append(s)

    exercises: List[ExerciseBreakdown] = []
    by_group: Dict[str, int] = defaultdict(int)
    for name, entries in by_exercise.items():
        group = classify_exercise(name, overrides)
        work = _working(entries)
        exercises.append(
            ExerciseBreakdown(
                exercise=name,
                group=group,
                sets=len(entries),
                working_sets=len(work),
                total_reps=sum(s.reps for s in work),
                total_volume=round(sum(s.volume for s in work), 2),
                sessions=len({s.date for s in entries}),
            )
        )
        # Group counts use WORKING sets: warm-ups say nothing about how a block
        # allocated effort.
        by_group[group] += len(work)

    # Heaviest-worked groups first, then most-worked exercises.
    exercises.sort(key=lambda e: (-e.working_sets, e.exercise))
    dates = [s.date for s in pool]

    return MesocycleBreakdown(
        mesocycle=mesocycle,
        start=min(dates) if dates else None,
        end=max(dates) if dates else None,
        by_group=dict(sorted(by_group.items(), key=lambda kv: -kv[1])),
        exercises=exercises,
        total_sets=len(pool),
        total_working_sets=len(working),
    )


def compare_mesocycles(
    sets: Sequence[WorkSet],
    exercise: str,
    formula: str = DEFAULT_FORMULA,
) -> List[Dict[str, object]]:
    """Which block moved this lift most — the "what worked?" question.

    Reports the e1RM gain within each block (last minus first), not just the
    peak, since a block that starts high because the previous one worked
    shouldn't get the credit for it.
    """
    pool = [s for s in _working(sets) if s.exercise.lower() == exercise.lower()]
    by_meso: Dict[str, List[WorkSet]] = defaultdict(list)
    for s in pool:
        by_meso[s.mesocycle or "(unassigned)"].append(s)

    out: List[Dict[str, object]] = []
    for meso, entries in by_meso.items():
        entries.sort(key=lambda s: s.date)
        scores = [(s.date, estimate(s.weight, s.reps, formula)) for s in entries]
        # Best on the first and last training day, so a single bad set at the
        # edges doesn't define the block.
        first_day = scores[0][0]
        last_day = scores[-1][0]
        start_best = max(v for d, v in scores if d == first_day)
        end_best = max(v for d, v in scores if d == last_day)
        peak = max(v for _, v in scores)
        out.append(
            {
                "mesocycle": meso,
                "start": first_day,
                "end": last_day,
                "sessions": len({s.date for s in entries}),
                "sets": len(entries),
                "start_e1rm": round(start_best, 2),
                "end_e1rm": round(end_best, 2),
                "peak_e1rm": round(peak, 2),
                "gain": round(end_best - start_best, 2),
                "total_volume": round(sum(s.volume for s in entries), 2),
            }
        )
    out.sort(key=lambda row: row["gain"], reverse=True)  # type: ignore[arg-type,return-value]
    return out
