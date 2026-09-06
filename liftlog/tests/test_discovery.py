"""Layout discovery, built against the two real workbooks.

Both files lay weeks out horizontally — Macrocycle repeats every 8 columns,
ES every 11 — so discovery means finding the stride and the header row, not
choosing between "long" and "wide".

The fixtures below mirror the real sheets closely, including the parts that
broke the first implementation.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from core.discovery import (  # noqa: E402
    detect_stride, discover, find_header_row, is_training_tab, match_field)


# Mirrors "2025.08.11 Meso I Intro Block": title/day/session rows above the
# header, 4 week blocks, stride 8.
MACRO = [
    [None] * 34,
    [None, "Week 1", None, None, None, None, None, None,
     None, "Week 2", None, None, None, None, None, None,
     None, "Week 3", None, None, None, None, None, None,
     None, "Week 4", None, None, None, None, None, None, None, None],
    [None, "Monday", None, None, None, None, None, None,
     None, "Monday", None, None, None, None, None, None,
     None, "Monday", None, None, None, None, None, None,
     None, "Monday", None, None, None, None, None, None, None, None],
    [None, "SBD - Secondary Squat", None, None, None, None, None, None,
     None, "SBD - Secondary Squat", None, None, None, None, None, None,
     None, "SBD - Secondary Squat", None, None, None, None, None, None,
     None, "SBD - Secondary Squat", None, None, None, None, None, None, None, None],
    [None, "Main Movements", "Sets", "Reps", "Load", "% of 1 RM", "Actual Load", "RPE",
     "Notes", "Main Movements", "Sets", "Reps", "Load", "% of 1 RM", "Actual Load", "RPE",
     "Notes", "Main Movements", "Sets", "Reps", "Load", "% of 1 RM", "Actual Load", "RPE",
     "Notes", "Main Movements", "Sets", "Reps", "Load", "% of 1 RM", "Actual Load", "RPE",
     "Notes", None],
    [None, "Pause Safety Squat", 1.0, 5.0, "RPE 6", None, 176.0, 6.0, None] + [None] * 25,
]

# Mirrors "Block 1": header on row 8, stride 11, and — critically — weeks 2-4
# omit the "Exercise" header because the names are only written on the left.
ES = [
    [None, None, "MATTHEW ARIHO"] + [None] * 40,
    *[[None] * 43 for _ in range(4)],
    [None, None, "Week 1", None, None, None, None, None, None, None, None,
     "Week 2", None, None, None, None, None, None, None, None, None, None,
     "Week 3"] + [None] * 20,
    ["Monday", None, "Day 1"] + [None] * 40,
    ["Type", "Exercise", "Load Used", "Sets", "Reps", "Perscribed RPE",
     "Actual RPE", "Guidance/\nLoad Range", "Daily E1RM", "Total Stress", "Central Stress",
     # Week 2: no "Exercise" header — this is what broke the first version.
     "Type", None, "Load Used", "Sets", "Reps", "Perscribed RPE",
     "Actual RPE", "Guidance/\nLoad Range", "Daily E1RM", "Total Stress", "Central Stress",
     "Type", None, "Load Used", "Sets", "Reps", "Perscribed RPE",
     "Actual RPE", "Guidance/\nLoad Range", "Daily E1RM", "Total Stress", "Central Stress"],
    ["Knee", "Comp. Squats", 125.0, 1.0, 6.0, 7.0, 7.0, None, 160] + [None] * 34,
]


# ── header matching ─────────────────────────────────────────────────────────

def test_longest_synonym_wins():
    """"Actual Load" must not be read as the prescription "Load" — that's the
    difference between what was planned and what was lifted."""
    assert match_field("Actual Load") == "actual_weight"
    assert match_field("Load") == "prescription"


def test_actual_rpe_beats_bare_rpe():
    assert match_field("Actual RPE") == "rpe"
    assert match_field("Perscribed RPE") == "prescribed_rpe"


def test_matching_tolerates_the_real_typo():
    """The sheet really does say "Perscribed"."""
    assert match_field("Perscribed RPE") == "prescribed_rpe"


def test_matching_tolerates_embedded_newlines():
    assert match_field("Guidance/\nLoad Range") == "prescription"


def test_unknown_header_is_none():
    assert match_field("Total Stress") is None
    assert match_field(None) is None


# ── header row ──────────────────────────────────────────────────────────────

def test_header_row_found_below_title_rows():
    """Neither real file puts headers on row 1."""
    assert find_header_row(MACRO) == 4      # row 5, 1-indexed
    assert find_header_row(ES) == 7         # row 8


def test_no_header_row_in_junk():
    assert find_header_row([[None, "hello"], [1, 2]]) is None


# ── stride ──────────────────────────────────────────────────────────────────

def test_stride_detected_for_both_real_layouts():
    assert detect_stride(MACRO, 4) == 8
    assert detect_stride(ES, 7) == 11


def test_single_block_has_no_stride():
    grid = [["Exercise", "Sets", "Reps", "Actual Load"]]
    assert detect_stride(grid, 0) is None


# ── whole-sheet discovery ───────────────────────────────────────────────────

def test_macrocycle_layout():
    layout = discover(MACRO, "2025.08.11 Meso I Intro Block")
    assert layout.usable is True
    assert layout.stride == 8
    assert len(layout.weeks) == 4
    assert layout.columns["exercise"] == 1
    assert layout.columns["actual_weight"] == 6
    assert layout.confidence == 1.0


def test_es_layout():
    layout = discover(ES, "Block 1")
    assert layout.usable is True
    assert layout.stride == 11
    assert layout.columns["actual_weight"] == 2
    assert layout.columns["provided_1rm"] == 8


def test_week_blocks_without_a_repeated_exercise_header_are_kept():
    """Regression: ES weeks 2-4 leave "Exercise" blank because the names are
    written once on the left. Gating on that header discarded three quarters of
    every block."""
    layout = discover(ES, "Block 1")
    assert len(layout.weeks) == 3, f"expected 3 week blocks, got {len(layout.weeks)}"


def test_later_weeks_inherit_column_offsets():
    layout = discover(ES, "Block 1")
    second = layout.weeks[1]
    assert second.columns["exercise"] == 12    # inherited, header was blank
    assert second.columns["actual_weight"] == 13


def test_week_numbers_come_from_the_sheets_own_labels():
    layout = discover(MACRO, "meso")
    assert [w.index for w in layout.weeks] == [1, 2, 3, 4]


def test_prescription_and_actual_both_present_is_reported():
    layout = discover(MACRO, "meso")
    assert any("only the actual column" in n for n in layout.notes)


def test_discovery_explains_itself():
    """A heuristic that can't be inspected can't be corrected."""
    layout = discover(MACRO, "meso")
    assert layout.notes and any("Header row" in n for n in layout.notes)


# ── tab filtering ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("tab", [
    "Pivot 1", "Pivot 12", "Block Overview", "Master Exercise List",
    "Fatigue Metrics", "Stress Index Metrics", "Meet Planning", "25 Meet Card",
    "Warm-Up Exercise",
])
def test_non_training_tabs_are_skipped(tab):
    """The ES workbook has 34 tabs; only about 14 hold performed sets."""
    assert is_training_tab(tab) is False


@pytest.mark.parametrize("tab", [
    "Block 1", "Block 14 Return of Matthew", "TAPER WEEEEEEEEK",
    "2025.08.11 Meso I Intro Block", "Meso V 2026.03.01",
])
def test_training_tabs_are_kept(tab):
    assert is_training_tab(tab) is True


def test_skipped_tab_says_why():
    layout = discover(MACRO, "Pivot 3")
    assert layout.usable is False
    assert any("reference or summary" in n for n in layout.notes)
