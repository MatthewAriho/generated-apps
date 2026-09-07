"""Alias merging, unit detection and the ES date anchor.

Three separate bugs found against the real workbooks, all of which made the app
state things that were not true:

  * "Competition Bench" (226 sets), "Comp. Bench" (45) and "Comp. Bench Press"
    (15) were three exercises, so every PR and chart saw a third of the history.
  * The load column is POUNDS in both files and was read as kilos, turning a
    264 lb bench into a claimed 264 kg — a world record — on the PR screen.
  * The ES workbook carries no date anywhere, so its blocks landed at an
    arbitrary epoch decades from the dated data.
"""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from core.discovery import WeekBlock, detect_unit  # noqa: E402
from core.exercises import (  # noqa: E402
    PRIMARY_LIFTS, merge_aliases, normalise, primary_lift,
)
from core.models import WorkSet, convert  # noqa: E402
from core.parser import block_number  # noqa: E402


# ── alias merging ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("a,b", [
    ("Competition Bench", "Comp. Bench"),
    ("Competition Bench", "Comp. Bench Press"),
    ("Competition Deadlift", "Comp. Deadlift"),
    ("Competition Deadlift", "Comp. Deadlifts"),
    ("Competition Squat", "Comp. Squats"),
    ("Lat-Pull-Downs", "Lat-Pulldowns"),
    ("Pull Ups", "Pullups"),
])
def test_same_lift_written_differently_merges(a, b):
    assert normalise(a) == normalise(b)


@pytest.mark.parametrize("a,b", [
    # Every one of these pairs appears in the real workbooks and is two
    # different lifts. Over-merging invents PRs the lifter never hit.
    ("Competition Squat", "Beltless Comp. Squats"),
    ("Competition Squat", "Competition Safety Squat Bar Squat"),
    ("Competition Bench", "Comp Grip Touch & Go Bench"),
    ("2 Count Pause Bench", "3 Count Pause Bench"),
    ("Hyperextensions", "45° Hyperextensions"),
    ("Tempo Bench", "5:3:0 Tempo Bench"),
    ("4:1:0 Tempo Bench Press", "6:0:0 Tempo Bench Press"),
    ("Competition Squat", "Competition Deadlift"),
])
def test_different_lifts_stay_separate(a, b):
    assert normalise(a) != normalise(b)


def test_primary_lift_recognises_only_the_competition_lifts():
    assert primary_lift("Comp. Squats") == "Competition Squat"
    assert primary_lift("Comp. Bench Press") == "Competition Bench"
    assert primary_lift("Competition Deadlift") == "Competition Deadlift"
    # Variations are trained as their own lifts; their bests are not comp bests.
    assert primary_lift("Beltless Comp. Squats") is None
    assert primary_lift("Competition Safety Squat Bar Squat") is None
    assert primary_lift("Comp Grip Touch & Go Bench") is None
    assert primary_lift("Barbell Row") is None


def test_merge_picks_the_canonical_name_for_primaries():
    mapping = merge_aliases(["Comp. Bench", "Competition Bench", "Comp. Bench Press"])
    assert set(mapping.values()) == {"Competition Bench"}


def test_merge_picks_the_most_common_spelling_otherwise():
    names = ["Lat-Pulldowns"] * 59 + ["Lat-Pull-Downs"] * 3
    mapping = merge_aliases(names)
    assert set(mapping.values()) == {"Lat-Pulldowns"}


def test_merge_is_deterministic_on_ties():
    a = merge_aliases(["Lat-Pulldowns", "Lat-Pull-Downs"])
    b = merge_aliases(["Lat-Pull-Downs", "Lat-Pulldowns"])
    assert a == b


# ── units ───────────────────────────────────────────────────────────────────

def _grid_with_pairs(pairs):
    """Rows shaped like the Macrocycle: prescription pair, then actual load."""
    return [[None, p, None, actual] for p, actual in pairs]


def test_detects_pounds_when_actual_load_tracks_the_larger_half():
    # "95 / 208" is 95 kg = 208 lb; the lifter writes 208, so the column is lb.
    grid = _grid_with_pairs([("95 / 208", 209.0), ("100 / 220", 220.0),
                             ("110 / 242", 242.0), ("85 / 187", 187.0)])
    weeks = [WeekBlock(index=1, first_col=0,
                       columns={"prescription": 1, "actual_weight": 3})]
    assert detect_unit(grid, weeks) == "lb"


def test_detects_kilos_when_actual_load_tracks_the_smaller_half():
    grid = _grid_with_pairs([("95 / 208", 95.0), ("100 / 220", 100.0),
                             ("110 / 242", 110.0), ("85 / 187", 85.0)])
    weeks = [WeekBlock(index=1, first_col=0,
                       columns={"prescription": 1, "actual_weight": 3})]
    assert detect_unit(grid, weeks) == "kg"


def test_says_nothing_without_enough_evidence():
    """Silence beats a guess — the caller's default is at least explicit."""
    grid = _grid_with_pairs([("95 / 208", 208.0)])
    weeks = [WeekBlock(index=1, first_col=0,
                       columns={"prescription": 1, "actual_weight": 3})]
    assert detect_unit(grid, weeks) is None


def test_ignores_pairs_that_are_not_kg_lb():
    # "3 / 5" is sets/reps, not a unit pair — the 2.0-2.4 ratio guard rejects it.
    grid = _grid_with_pairs([("3 / 5", 5.0)] * 6)
    weeks = [WeekBlock(index=1, first_col=0,
                       columns={"prescription": 1, "actual_weight": 3})]
    assert detect_unit(grid, weeks) is None


def test_sets_compare_in_a_single_canonical_unit():
    """A pound set and a kilo set must rank correctly against each other."""
    heavier = WorkSet(exercise="x", date=date(2025, 1, 1), weight=100, reps=1,
                      unit="kg")
    lighter = WorkSet(exercise="x", date=date(2025, 1, 2), weight=200, reps=1,
                      unit="lb")
    # Naively 200 > 100, so a raw comparison would rank the 200 lb set as the
    # bigger lift. It isn't: 200 lb is 90.7 kg.
    assert lighter.weight > heavier.weight
    assert lighter.weight_kg < heavier.weight_kg


def test_conversion_round_trips():
    assert round(convert(convert(225, "lb", "kg"), "kg", "lb"), 6) == 225


# ── block ordering for undated workbooks ────────────────────────────────────

def test_block_number_comes_from_the_tab_name():
    assert block_number("Block 1") == 1
    assert block_number("Block 14 Return of Matthew") == 14
    assert block_number("Post-Meet Pivot") is None
    assert block_number("2025.08.11 Meso I Intro Block") is None


def test_block_10_does_not_sort_between_1_and_2():
    """Why the number is parsed rather than the name sorted as text."""
    names = ["Block 1", "Block 2", "Block 10"]
    assert sorted(names, key=lambda n: block_number(n) or 0) == [
        "Block 1", "Block 2", "Block 10"]


# ── mistyped tab years ──────────────────────────────────────────────────────

def test_a_year_typo_that_breaks_tab_order_is_corrected():
    """Root cause: the real Macrocycle has `2025.01.26 Meso IV` sitting between
    `2025.12.29` and `Meso V 2026.03.01`. Tabs run chronologically, so a date
    that jumps backwards is a typo — and that single character pulled the
    workbook's start date eight months earlier than training began, stretching
    every chart and every "range" readout to match.
    """
    from core.parser import resolve_tab_dates
    names = ["2025.12.29 Meso III", "2025.01.26 Meso IV", "Meso V 2026.03.01"]
    resolved = resolve_tab_dates(names)
    fixed, note = resolved["2025.01.26 Meso IV"]
    assert fixed == date(2026, 1, 26)
    assert note and "2026" in note


def test_dates_in_order_are_left_alone():
    from core.parser import resolve_tab_dates
    names = ["2025.08.11 Meso I", "2025.09.08 Meso II", "2025.10.05 Meso III"]
    resolved = resolve_tab_dates(names)
    assert [d for d, _ in resolved.values()] == [
        date(2025, 8, 11), date(2025, 9, 8), date(2025, 10, 5)]
    assert all(note is None for _, note in resolved.values())


def test_a_backwards_date_a_year_bump_cannot_fix_is_left_as_written():
    """Only a correction that actually restores order is applied. Rewriting a
    date the user meant would be worse than showing an odd one."""
    from core.parser import resolve_tab_dates
    names = ["2026.05.01 Block A", "2020.01.01 Block B"]
    resolved = resolve_tab_dates(names)
    fixed, note = resolved["2020.01.01 Block B"]
    assert fixed == date(2020, 1, 1)
    assert note is None


# ── shared exercise-name columns ────────────────────────────────────────────

def _es_grid(week2_name_col_values):
    """Two week blocks; names live only in week 1's column (the ES shape)."""
    header = ["Type", "Exercise", "Load Used", "Sets", "Reps",
              "Type2", "Filler", "Load Used", "Sets", "Reps"]
    rows = [header]
    for i, w2name in enumerate(week2_name_col_values):
        rows.append(["Knee", f"Comp. Squats", 200 + i, 1, 5,
                     None, w2name, 300 + i, 1, 5])
    return rows


def test_week_two_borrows_names_when_its_own_column_is_blank():
    """The ES workbook writes exercise names once and lets them apply across.

    Root cause: weeks 2+ found no name, so every row was skipped and three
    quarters of that workbook vanished — silently, with the loads all present
    but orphaned.
    """
    from core.discovery import Layout, WeekBlock
    from core.parser import parse_week
    grid = _es_grid([None, None, None, None])
    layout = Layout(header_row=0, weeks=[
        WeekBlock(index=1, first_col=0, columns={"exercise": 1, "actual_weight": 2,
                                                 "sets": 3, "reps": 4}),
        WeekBlock(index=2, first_col=5, columns={"exercise": 6, "actual_weight": 7,
                                                 "sets": 8, "reps": 9}),
    ])
    report = parse_week(grid, layout, layout.weeks[1], "Block 1")
    assert len(report.sets) == 4
    assert {s.exercise for s in report.sets} == {"Comp. Squats"}


def test_a_stress_column_full_of_numbers_does_not_count_as_names():
    """A tab with an extra metrics column shifts week 2's inherited offset onto
    "Total Stress" — numbers, plus a repeated header echo. One stray text cell
    used to make that column look real and disable the fallback."""
    from core.discovery import Layout, WeekBlock
    from core.parser import parse_week
    grid = _es_grid([0.4, 0.5, "Total Stress", 0.6])
    layout = Layout(header_row=0, weeks=[
        WeekBlock(index=1, first_col=0, columns={"exercise": 1, "actual_weight": 2,
                                                 "sets": 3, "reps": 4}),
        WeekBlock(index=2, first_col=5, columns={"exercise": 6, "actual_weight": 7,
                                                 "sets": 8, "reps": 9}),
    ])
    report = parse_week(grid, layout, layout.weeks[1], "Block 10")
    assert len(report.sets) >= 3
    assert {s.exercise for s in report.sets} == {"Comp. Squats"}


def test_a_week_with_real_names_of_its_own_does_not_borrow():
    """The Macrocycle repeats names per week; borrowing there dragged its
    section headers into rows that legitimately carry a name down from above."""
    from core.discovery import Layout, WeekBlock
    from core.parser import parse_week
    grid = _es_grid(["Comp. Bench", "Comp. Bench", "Comp. Bench", "Comp. Bench"])
    layout = Layout(header_row=0, weeks=[
        WeekBlock(index=1, first_col=0, columns={"exercise": 1, "actual_weight": 2,
                                                 "sets": 3, "reps": 4}),
        WeekBlock(index=2, first_col=5, columns={"exercise": 6, "actual_weight": 7,
                                                 "sets": 8, "reps": 9}),
    ])
    report = parse_week(grid, layout, layout.weeks[1], "Meso I")
    assert {s.exercise for s in report.sets} == {"Comp. Bench"}
