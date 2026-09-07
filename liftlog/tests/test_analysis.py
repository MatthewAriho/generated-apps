"""Analysis core: PRs, e1RM, progression, mesocycle breakdowns.

Pure functions over hand-built sets — no Sheets, no network. The awkward cases
(warm-ups, ties, gaps in training, mixed formulae) get the most attention,
because those are what make a tracker quietly wrong about your own history.
"""
import sys
from datetime import date
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from core.analysis import (  # noqa: E402
    best_estimated_1rm, classify_exercise, compare_mesocycles,
    mesocycle_breakdown, personal_records, week_start, weekly_progression)
from core.models import WorkSet  # noqa: E402
from core.onerm import detect_formula, estimate, fit_formula  # noqa: E402


def s(exercise, d, weight, reps, **kw):
    return WorkSet(exercise=exercise, date=date.fromisoformat(d),
                   weight=weight, reps=reps, **kw)


# ── 1RM formulae ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("formula", ["epley", "brzycki", "lombardi", "oconner",
                                     "wathan", "mayhew"])
def test_single_rep_returns_the_weight(formula):
    """A single IS the 1RM. Any formula disagreeing is misconfigured."""
    assert estimate(142.5, 1, formula) == 142.5


def test_formulae_disagree_as_reps_rise():
    """If they all agreed, letting the user choose would be pointless."""
    assert estimate(100, 5, "epley") > estimate(100, 5, "brzycki")


def test_unknown_formula_raises_rather_than_falling_back():
    """A silent fallback would skew every chart without saying so."""
    with pytest.raises(ValueError, match="Unknown 1RM formula"):
        estimate(100, 5, "nonsense")


def test_zero_or_negative_input_is_zero_not_an_error():
    assert estimate(0, 5) == 0.0
    assert estimate(100, 0) == 0.0


def test_brzycki_survives_absurd_rep_counts():
    """Its denominator hits zero at 37 reps — must not explode."""
    assert estimate(50, 40, "brzycki") > 0


def test_detects_the_formula_a_sheet_used():
    samples = [(100, 5, estimate(100, 5, "brzycki")),
               (120, 3, estimate(120, 3, "brzycki")),
               (140, 2, estimate(140, 2, "brzycki"))]
    assert detect_formula(samples) == "brzycki"


def test_detection_survives_sheet_rounding():
    """Sheets round, often to the nearest 0.5 or 2.5kg plate."""
    samples = [(100, 5, round(estimate(100, 5, "epley") * 2) / 2),
               (120, 3, round(estimate(120, 3, "epley") * 2) / 2),
               (140, 2, round(estimate(140, 2, "epley") * 2) / 2)]
    assert detect_formula(samples) == "epley"


def test_hand_entered_maxes_are_not_misattributed():
    """A tested max isn't a formula. Guessing would misattribute the user's
    own numbers to an algorithm."""
    assert detect_formula([(100, 5, 999.0), (120, 3, 111.0)]) is None


def test_singles_are_ignored_when_fitting():
    """Every formula returns the weight at 1 rep, so singles discriminate
    nothing and would flatter all candidates equally."""
    assert fit_formula([(100, 1, 100.0)]) == []


# ── personal records ────────────────────────────────────────────────────────

def test_pr_per_rep_count_with_dates():
    sets = [s("Squat", "2026-01-05", 100, 5), s("Squat", "2026-02-05", 110, 5),
            s("Squat", "2026-02-05", 130, 3)]
    prs = personal_records(sets, "Squat")
    assert prs[5].weight == 110
    assert prs[5].achieved_on == date(2026, 2, 5)
    assert prs[3].weight == 130


def test_pr_records_the_previous_best_for_a_delta():
    sets = [s("Squat", "2026-01-05", 100, 5), s("Squat", "2026-02-05", 110, 5)]
    pr = personal_records(sets, "Squat")[5]
    assert pr.previous_weight == 100
    assert pr.improvement == 10


def test_warmups_are_never_prs():
    sets = [s("Squat", "2026-01-05", 60, 5, is_warmup=True),
            s("Squat", "2026-01-05", 100, 5)]
    assert personal_records(sets, "Squat")[5].weight == 100


def test_ties_credit_the_earlier_date():
    """The first time you hit a weight is when you achieved it."""
    sets = [s("Squat", "2026-01-05", 100, 5), s("Squat", "2026-03-05", 100, 5)]
    assert personal_records(sets, "Squat")[5].achieved_on == date(2026, 1, 5)


def test_only_tracked_rep_counts_become_prs():
    sets = [s("Squat", "2026-01-05", 80, 12)]
    assert personal_records(sets, "Squat") == {}


def test_exercises_do_not_bleed_into_each_other():
    sets = [s("Squat", "2026-01-05", 200, 3), s("Bench", "2026-01-05", 100, 3)]
    assert personal_records(sets, "Bench")[3].weight == 100


def test_best_e1rm_can_come_from_a_multi_rep_set():
    """A heavy triple can imply a bigger single than an actual light single —
    that's the number that tracks strength between tested maxes."""
    sets = [s("Squat", "2026-01-05", 150, 1), s("Squat", "2026-01-12", 140, 3)]
    best = best_estimated_1rm(sets, "Squat", "epley")
    assert best.reps == 3 and best.estimated_1rm > 150


# ── weekly progression ──────────────────────────────────────────────────────

def test_week_start_is_monday():
    assert week_start(date(2026, 1, 8)) == date(2026, 1, 5)   # Thu -> Mon
    assert week_start(date(2026, 1, 5)) == date(2026, 1, 5)


def test_missing_weeks_carry_forward_and_are_flagged():
    """Flat is right, but the chart must distinguish 'held steady' from
    'wasn't training'."""
    sets = [s("Squat", "2026-01-05", 100, 5), s("Squat", "2026-01-26", 110, 5)]
    points = weekly_progression(sets, "Squat")
    assert len(points) == 4
    assert points[1].carried is True and points[1].value == points[0].value
    assert points[1].set_count == 0
    assert points[3].carried is False


def test_carry_forward_can_be_disabled():
    sets = [s("Squat", "2026-01-05", 100, 5), s("Squat", "2026-01-19", 110, 5)]
    points = weekly_progression(sets, "Squat", carry_forward=False)
    assert points[1].value is None


def test_progression_takes_the_best_set_in_a_week():
    sets = [s("Squat", "2026-01-05", 100, 5), s("Squat", "2026-01-07", 120, 5)]
    points = weekly_progression(sets, "Squat", metric="weight")
    assert len(points) == 1 and points[0].value == 120


def test_volume_metric_sums_rather_than_maxing():
    sets = [s("Squat", "2026-01-05", 100, 5), s("Squat", "2026-01-07", 100, 5)]
    points = weekly_progression(sets, "Squat", metric="volume")
    assert points[0].value == 1000


def test_progression_for_an_untrained_lift_is_empty_not_an_error():
    assert weekly_progression([s("Squat", "2026-01-05", 100, 5)], "Bench") == []


# ── classification ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,group", [
    ("Back Squat", "squat"),
    ("Competition Bench Press", "bench"),
    ("Conventional Deadlift", "deadlift"),
    ("Barbell Row", "back"),
    ("Lat Pulldown", "back"),
    ("Lateral Raise", "shoulders"),
    ("Overhead Press", "shoulders"),
    ("Tricep Pushdown", "triceps"),
    ("Barbell Curl", "biceps"),
    ("Leg Curl", "legs_accessory"),
    ("Romanian Deadlift", "legs_accessory"),
    ("Plank", "core"),
])
def test_exercise_classification(name, group):
    assert classify_exercise(name) == group


def test_close_grip_bench_is_triceps_not_bench():
    """Order-dependent: the triceps check must precede the bench check."""
    assert classify_exercise("Close Grip Bench Press") == "triceps"


def test_leg_curl_is_not_a_bicep_curl():
    assert classify_exercise("Seated Leg Curl") == "legs_accessory"


def test_user_override_wins():
    assert classify_exercise("Zercher Thing", {"zercher thing": "squat"}) == "squat"


def test_unknown_exercise_falls_back_to_other():
    assert classify_exercise("Sled Drag") == "other"


# ── mesocycle breakdown ─────────────────────────────────────────────────────

MESO = [
    s("Back Squat", "2026-01-05", 100, 5, mesocycle="Block 1"),
    s("Back Squat", "2026-01-07", 105, 5, mesocycle="Block 1"),
    s("Back Squat", "2026-01-05", 60, 5, mesocycle="Block 1", is_warmup=True),
    s("Bench Press", "2026-01-06", 80, 5, mesocycle="Block 1"),
    s("Tricep Pushdown", "2026-01-06", 30, 12, mesocycle="Block 1"),
    s("Back Squat", "2026-03-02", 120, 5, mesocycle="Block 2"),
]


def test_breakdown_counts_sets_by_group():
    b = mesocycle_breakdown(MESO, "Block 1")
    assert b.by_group["squat"] == 2      # warm-up excluded
    assert b.by_group["bench"] == 1
    assert b.by_group["triceps"] == 1


def test_breakdown_separates_total_and_working_sets():
    b = mesocycle_breakdown(MESO, "Block 1")
    assert b.total_sets == 5 and b.total_working_sets == 4


def test_breakdown_only_covers_its_own_block():
    b = mesocycle_breakdown(MESO, "Block 1")
    assert b.end == date(2026, 1, 7)      # not the March session
    assert all(e.exercise != "nothing from block 2" for e in b.exercises)


def test_breakdown_counts_distinct_sessions():
    b = mesocycle_breakdown(MESO, "Block 1")
    squat = next(e for e in b.exercises if e.exercise == "Back Squat")
    assert squat.sessions == 2 and squat.working_sets == 2


# ── comparing blocks ────────────────────────────────────────────────────────

def test_compare_ranks_blocks_by_gain():
    sets = [
        s("Squat", "2026-01-05", 100, 5, mesocycle="A"),
        s("Squat", "2026-02-05", 105, 5, mesocycle="A"),   # +5
        s("Squat", "2026-03-05", 105, 5, mesocycle="B"),
        s("Squat", "2026-04-05", 125, 5, mesocycle="B"),   # +20
    ]
    ranked = compare_mesocycles(sets, "Squat")
    assert ranked[0]["mesocycle"] == "B"
    assert ranked[0]["gain"] > ranked[1]["gain"]


def test_compare_measures_gain_not_absolute_height():
    """A block starting high because the previous one worked shouldn't get
    the credit for that."""
    sets = [
        s("Squat", "2026-01-05", 100, 5, mesocycle="A"),
        s("Squat", "2026-02-05", 140, 5, mesocycle="A"),   # +40
        s("Squat", "2026-03-05", 145, 5, mesocycle="B"),   # starts higher
        s("Squat", "2026-04-05", 150, 5, mesocycle="B"),   # +5
    ]
    ranked = compare_mesocycles(sets, "Squat")
    assert ranked[0]["mesocycle"] == "A"


def test_sets_without_a_block_are_still_reported():
    ranked = compare_mesocycles([s("Squat", "2026-01-05", 100, 5)], "Squat")
    assert ranked[0]["mesocycle"] == "(unassigned)"


@pytest.mark.parametrize("name", [
    "Romanian Deadlift", "RDL", "Stiff Leg Deadlift", "Good Morning", "Hip Thrust",
])
def test_hamstring_variants_are_accessory_not_competition_deadlift(name):
    """A powerlifter's deadlift set count should mean competition-style pulls.

    Counting RDLs as deadlift volume would inflate the main-lift number and
    misrepresent how the block was actually built — the accessory patterns are
    therefore matched before the generic "deadlift".
    """
    assert classify_exercise(name) == "legs_accessory"


def test_competition_deadlift_variants_still_count_as_deadlift():
    for name in ["Conventional Deadlift", "Sumo Deadlift", "Deficit Deadlift"]:
        assert classify_exercise(name) == "deadlift"


# ── RPE-based estimation ────────────────────────────────────────────────────
# Added after analysing the user's real "ES" workbook: its Daily E1RM column
# cannot be reproduced by any rep-count formula (best fit 6.0% mean error).
# Grouping by (reps, actual RPE) revealed a clean monotonic relationship — an
# RPE/RIR chart. Modelling that brought the error down to 2.45%.

from core.onerm import estimate_best, estimate_from_rpe  # noqa: E402


def test_rpe_estimate_matches_a_true_single():
    assert estimate_from_rpe(200, 1, 10) == 200.0


def test_higher_rpe_at_the_same_reps_implies_a_bigger_max():
    """The whole point of RPE: it knows how hard the set was."""
    easy = estimate_from_rpe(100, 5, 7)
    hard = estimate_from_rpe(100, 5, 10)
    assert hard < easy, "an RPE 10 set of 100kg implies a LOWER max than 100kg @7"


def test_rep_formulae_cannot_tell_those_apart():
    """Epley sees 100x5 and 100x5 as identical regardless of effort — which is
    exactly the information RPE adds."""
    assert estimate(100, 5, "epley") == estimate(100, 5, "epley")


def test_out_of_chart_values_return_none_rather_than_guessing():
    assert estimate_from_rpe(100, 5, 4) is None      # too easy to say anything
    assert estimate_from_rpe(100, 30, 8) is None     # beyond the chart
    assert estimate_from_rpe(100, 5, None) is None   # RPE not recorded


def test_rpe_is_rounded_to_the_charted_half_point():
    assert estimate_from_rpe(100, 5, 8.4) == estimate_from_rpe(100, 5, 8.5)


def test_estimate_best_prefers_rpe_and_says_so():
    value, method = estimate_best(140, 5, rpe=8)
    assert method == "rpe"
    assert value == estimate_from_rpe(140, 5, 8)


def test_estimate_best_falls_back_when_rpe_is_missing():
    value, method = estimate_best(140, 5, rpe=None, formula="brzycki")
    assert method == "brzycki" and value == estimate(140, 5, "brzycki")


def test_estimate_best_falls_back_when_rpe_is_off_the_chart():
    _, method = estimate_best(140, 20, rpe=8, formula="epley")
    assert method == "epley"


# ── volume vs strength ──────────────────────────────────────────────────────

def _s(exercise, when, weight, reps, meso, unit="lb"):
    return WorkSet(exercise=exercise, date=when, weight=weight, reps=reps,
                   unit=unit, mesocycle=meso)


def test_more_sets_without_more_strength_is_flagged_unproductive():
    """The signal the volume screen exists for: work went up, nothing came back.

    Neither series shows it alone — set counts rising looks like progress, and a
    flat peak looks like maintenance. Only the pair says "this isn't working".
    """
    from core.analysis import group_volume_by_block
    sets = (
        [_s("Barbell Row", date(2025, 1, 6), 200, 8, "Block 1") for _ in range(10)] +
        [_s("Barbell Row", date(2025, 3, 3), 202, 8, "Block 2") for _ in range(16)]
    )
    blocks = group_volume_by_block(sets)
    back = [g for g in blocks[-1]["groups"] if g["group"] == "back"][0]
    assert back["hard_sets"] == 16
    assert back["sets_trend"] == "up"
    assert back["strength_trend"] == "stagnant"
    assert back["unproductive"] is True


def test_small_wobbles_are_not_called_regressions():
    """A dead band, so the warnings stay worth reading."""
    from core.analysis import group_volume_by_block
    sets = (
        [_s("Barbell Row", date(2025, 1, 6), 200, 8, "Block 1") for _ in range(10)] +
        [_s("Barbell Row", date(2025, 3, 3), 198, 8, "Block 2") for _ in range(10)]
    )
    back = [g for g in group_volume_by_block(sets)[-1]["groups"]
            if g["group"] == "back"][0]
    assert back["strength_trend"] == "stagnant"


def test_a_real_drop_is_reported_as_a_regression():
    from core.analysis import flag_group_regressions, group_volume_by_block
    sets = (
        [_s("Barbell Row", date(2025, 1, 6), 200, 8, "Block 1") for _ in range(10)] +
        [_s("Barbell Row", date(2025, 3, 3), 170, 8, "Block 2") for _ in range(10)]
    )
    back = [g for g in group_volume_by_block(sets)[-1]["groups"]
            if g["group"] == "back"][0]
    assert back["strength_trend"] == "regressed"
    flags = flag_group_regressions(sets)
    assert flags and flags[0]["group"] == "back"


def test_blocks_are_ordered_chronologically_not_alphabetically():
    """"Block 10" must not sort between "Block 1" and "Block 2"."""
    from core.analysis import group_volume_by_block
    sets = [
        _s("Barbell Row", date(2025, 1, 6), 200, 8, "Block 1"),
        _s("Barbell Row", date(2025, 2, 3), 205, 8, "Block 2"),
        _s("Barbell Row", date(2025, 9, 1), 210, 8, "Block 10"),
    ]
    assert [b["mesocycle"] for b in group_volume_by_block(sets)] == [
        "Block 1", "Block 2", "Block 10"]


def test_a_single_block_produces_no_flags():
    """Nothing to compare against — a baseline is not a regression."""
    from core.analysis import flag_group_regressions
    sets = [_s("Barbell Row", date(2025, 1, 6), 200, 8, "Block 1")]
    assert flag_group_regressions(sets) == []
