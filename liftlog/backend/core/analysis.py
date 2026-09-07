"""PRs, estimated 1RM series, weekly progression and mesocycle breakdowns.

Pure functions over normalised WorkSets — no Sheets, no HTTP, no database — so
every rule here is testable against hand-built data.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence

from .models import (
    MOVEMENT_GROUPS,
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

    # Everything below compares in kilos. The sheets are written in pounds and
    # a future one may not be; ranking a pound number against a kilo number
    # would silently invent records. Display conversion happens at the API.
    by_reps: Dict[int, List[WorkSet]] = defaultdict(list)
    for s in pool:
        if s.reps in tracked_reps:
            by_reps[s.reps].append(s)

    records: Dict[int, PersonalRecord] = {}
    for reps, candidates in by_reps.items():
        candidates.sort(key=lambda s: (s.date, s.weight_kg))
        best: Optional[WorkSet] = None
        previous: Optional[WorkSet] = None
        for s in candidates:
            if best is None or s.weight_kg > best.weight_kg:
                previous, best = best, s
        if best is None:
            continue
        records[reps] = PersonalRecord(
            exercise=best.exercise,
            reps=reps,
            weight=best.weight_kg,
            unit="kg",
            achieved_on=best.date,
            estimated_1rm=estimate(best.weight_kg, reps, formula),
            mesocycle=best.mesocycle,
            previous_weight=previous.weight_kg if previous else None,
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

    scored = [(estimate(s.weight_kg, s.reps, formula), s) for s in pool]
    # Earliest date wins ties, same reasoning as personal_records.
    scored.sort(key=lambda pair: (-pair[0], pair[1].date))
    top, best = scored[0]
    return PersonalRecord(
        exercise=best.exercise,
        reps=best.reps,
        weight=best.weight_kg,
        unit="kg",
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
        # Kilos throughout, same reason as personal_records — a series mixing
        # units would show a step change where no real one happened.
        if metric == "weight":
            return s.weight_kg
        if metric == "volume":
            return s.weight_kg * s.reps
        return estimate(s.weight_kg, s.reps, formula)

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
        scores = [(s.date, estimate(s.weight_kg, s.reps, formula)) for s in entries]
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
                "total_volume": round(sum(s.weight_kg * s.reps for s in entries), 2),
            }
        )
    out.sort(key=lambda row: row["gain"], reverse=True)  # type: ignore[arg-type,return-value]
    return out


# ── volume vs strength, per muscle group ────────────────────────────────────

# How much change counts as real. Below this a block-to-block difference is
# noise: set counts wobble when a session is missed, and e1RM wobbles with
# daily readiness. Flagging that noise as "regression" would train the user to
# ignore the warnings, which is worse than not showing them.
STAGNATION_BAND = 0.03      # ±3% — treated as "held"
REGRESSION_BAND = -0.05     # worse than -5% — called out


def _trend(current: float, previous: Optional[float]) -> str:
    """Label a block-on-block change, with a dead band around zero."""
    if previous is None or previous <= 0:
        return "baseline"
    change = (current - previous) / previous
    if change <= REGRESSION_BAND:
        return "regressed"
    if abs(change) <= STAGNATION_BAND:
        return "stagnant"
    return "up" if change > 0 else "down"


def group_volume_by_block(
    sets: Sequence[WorkSet],
    formula: str = DEFAULT_FORMULA,
    overrides: Optional[Dict[str, str]] = None,
) -> List[Dict[str, object]]:
    """Hard sets per muscle group per block, alongside peak strength in it.

    The pairing is the point. A rising set count with a flat or falling peak is
    the signal that matters for accessories — more work buying nothing — and
    neither number shows it alone. Reported per group rather than per exercise
    because accessory selection rotates between blocks (this sheet has 149
    distinct exercise names), so exercise-level series are too sparse to read.

    Only working sets count, so warm-ups don't inflate the volume.
    """
    pool = _working(sets)
    if not pool:
        return []

    # Block order is chronological, not alphabetical: "Block 10" must not sort
    # between "Block 1" and "Block 2".
    starts: Dict[str, date] = {}
    for s in pool:
        name = s.mesocycle or "(unassigned)"
        if name not in starts or s.date < starts[name]:
            starts[name] = s.date
    order = sorted(starts, key=lambda n: starts[n])

    by_block_group: Dict[str, Dict[str, List[WorkSet]]] = defaultdict(
        lambda: defaultdict(list))
    for s in pool:
        group = classify_exercise(s.exercise, overrides)
        by_block_group[s.mesocycle or "(unassigned)"][group].append(s)

    previous: Dict[str, Dict[str, float]] = {}
    out: List[Dict[str, object]] = []
    for name in order:
        groups = by_block_group.get(name, {})
        rows = []
        for group, entries in groups.items():
            hard_sets = len(entries)
            peak = max(estimate(s.weight_kg, s.reps, formula) for s in entries)
            prior = previous.get(group, {})
            rows.append({
                "group": group,
                "hard_sets": hard_sets,
                "peak_e1rm": round(peak, 2),
                "exercises": len({s.exercise for s in entries}),
                "sessions": len({s.date for s in entries}),
                "sets_trend": _trend(hard_sets, prior.get("hard_sets")),
                "strength_trend": _trend(peak, prior.get("peak_e1rm")),
                # The headline: work went up (or held) and strength didn't
                # follow. Only meaningful once there's a previous block.
                "unproductive": bool(
                    prior
                    and hard_sets >= prior.get("hard_sets", 0) * (1 - STAGNATION_BAND)
                    and _trend(peak, prior.get("peak_e1rm")) in ("regressed", "stagnant")
                ),
            })
            previous.setdefault(group, {})
            previous[group] = {"hard_sets": hard_sets, "peak_e1rm": peak}
        rows.sort(key=lambda r: MOVEMENT_GROUPS.index(r["group"])
                  if r["group"] in MOVEMENT_GROUPS else 99)
        out.append({
            "mesocycle": name,
            "start": starts[name],
            "groups": rows,
            "total_sets": sum(r["hard_sets"] for r in rows),
        })
    return out


def flag_group_regressions(
    sets: Sequence[WorkSet],
    formula: str = DEFAULT_FORMULA,
    overrides: Optional[Dict[str, str]] = None,
) -> List[Dict[str, object]]:
    """Muscle groups whose latest block went backwards or stalled.

    Ordered worst-first so the screen leads with what actually needs attention
    rather than a wall of green.
    """
    blocks = group_volume_by_block(sets, formula, overrides)
    if len(blocks) < 2:
        return []

    latest = blocks[-1]
    prior = blocks[-2]
    prior_by_group = {r["group"]: r for r in prior["groups"]}   # type: ignore[index]

    flags: List[Dict[str, object]] = []
    for row in latest["groups"]:                                # type: ignore[index]
        before = prior_by_group.get(row["group"])
        if not before:
            continue
        if row["strength_trend"] not in ("regressed", "stagnant"):
            continue
        flags.append({
            "group": row["group"],
            "mesocycle": latest["mesocycle"],
            "hard_sets": row["hard_sets"],
            "previous_hard_sets": before["hard_sets"],
            "peak_e1rm": row["peak_e1rm"],
            "previous_peak_e1rm": before["peak_e1rm"],
            "strength_trend": row["strength_trend"],
            "sets_trend": row["sets_trend"],
            "unproductive": row["unproductive"],
        })
    flags.sort(key=lambda f: (
        0 if f["strength_trend"] == "regressed" else 1,
        -(f["previous_peak_e1rm"] - f["peak_e1rm"]),   # type: ignore[operator]
    ))
    return flags
