"""Parsing the messy cells real training sheets contain.

Every case here comes from the two supplied files (see INGESTION.md), not from
imagination. The theme: an unparseable value must become ABSENT, never zero —
a `#VALUE!` read as 0 registers as a real 0kg lift, and a blank "Actual Load"
means the set wasn't performed rather than performed at no load.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from core.values import (  # noqa: E402
    is_blank, is_non_data_row, looks_performed, parse_load, parse_provided_1rm,
    parse_reps, parse_rpe)


# ── blanks and spreadsheet errors ───────────────────────────────────────────

@pytest.mark.parametrize("raw", ["#VALUE!", "#N/A", "#REF!", "#DIV/0!", "",
                                 "  ", None, "-", "n/a"])
def test_errors_and_blanks_are_absent(raw):
    assert is_blank(raw) is True


def test_a_real_value_is_not_blank():
    assert is_blank("100") is False


# ── load ────────────────────────────────────────────────────────────────────

def test_bare_number_defaults_to_pounds():
    """A unitless load is pounds unless the sheet proves otherwise.

    Root cause: this defaulted to kg, and both real workbooks are written in
    pounds — so a 264 lb bench was stored and displayed as 264 kg, a world
    record, presented to the user as their own PR. discovery.detect_unit
    overrides this per sheet when the sheet shows kg/lb pairs.
    """
    load = parse_load("160")
    assert load.weight == 160 and load.unit == "lb"
    assert parse_load("160", "kg").unit == "kg"


def test_decimal_and_thousands_separator():
    assert parse_load("102.5").weight == 102.5
    assert parse_load("1,020 lbs").weight == 1020
    # 1,020 lb is a hair under the all-time deadlift record, so it parses. Four
    # digits are only rejected once they pass IMPLAUSIBLE_LB — see
    # test_typo_load_is_rejected_not_lifted.
    assert parse_load("1,020").weight == 1020
    assert parse_load("1,020", "kg").weight is None


def test_explicit_units():
    assert parse_load("100kg").unit == "kg"
    assert parse_load("225 lbs").unit == "lb"
    assert parse_load("225 lbs").weight == 225


def test_kg_lb_pair_takes_kg():
    """The sheets write "95 / 206" — the same load twice. The ratio identifies
    which is which, rather than trusting column order."""
    load = parse_load("95 / 206")
    assert load.weight == 95 and load.unit == "kg"


def test_slash_pair_that_is_not_units_is_not_guessed():
    """"3 / 5" is sets/reps, not kg/lb — the ratio rules it out."""
    load = parse_load("3 / 5")
    assert load.weight is None and load.resolvable is False


def test_bodyweight():
    load = parse_load("Bodyweight")
    assert load.bodyweight is True and load.weight == 0


def test_relative_prescription_is_unresolvable_not_zero():
    """"-10% Off Top Set Of 5" describes a plan and can't be resolved without
    the referenced set. Guessing a number here would fabricate a lift."""
    load = parse_load("-10% Off Top Set Of 5")
    assert load.weight is None and load.resolvable is False
    assert load.raw == "-10% Off Top Set Of 5"   # kept for display


def test_percentage_of_1rm_is_a_prescription():
    assert parse_load("80% of 1RM").resolvable is False


def test_error_value_never_becomes_a_zero_lift():
    assert parse_load("#VALUE!").weight is None


def test_unparseable_text_keeps_its_raw_form():
    load = parse_load("see notes")
    assert load.weight is None and load.raw == "see notes"


# ── reps ────────────────────────────────────────────────────────────────────

def test_plain_reps():
    assert parse_reps("6").count == 6


def test_range_takes_the_lower_bound():
    """"10-12" means somewhere in that range. Claiming 12 would invent PRs."""
    reps = parse_reps("10-12")
    assert reps.count == 10 and reps.is_range is True


def test_en_dash_range():
    assert parse_reps("8–10").count == 8


def test_amrap_has_no_count():
    reps = parse_reps("AMRAP")
    assert reps.amrap is True and reps.count is None


def test_blank_reps():
    assert parse_reps("").count is None


# ── RPE ─────────────────────────────────────────────────────────────────────

def test_plain_and_prefixed_rpe():
    assert parse_rpe("8").value == 8
    assert parse_rpe("RPE 8").value == 8


def test_rpe_range_averages():
    assert parse_rpe("RPE 7-8").value == 7.5


def test_rpe_cap_is_flagged():
    rpe = parse_rpe("RPE 6 Cap")
    assert rpe.value == 6 and rpe.is_cap is True


def test_nonsense_rpe_is_absent():
    assert parse_rpe("hard").value is None


# ── provided 1RM ────────────────────────────────────────────────────────────

def test_provided_1rm_parses():
    assert parse_provided_1rm("227.5") == 227.5


def test_zero_1rm_is_absent_not_zero():
    """The ES sheet writes 0 in Daily E1RM for unfilled rows. Treating that as
    a real value would drag every chart and average down."""
    assert parse_provided_1rm("0") is None
    assert parse_provided_1rm(0) is None


def test_error_1rm_is_absent():
    assert parse_provided_1rm("#VALUE!") is None


# ── row filtering ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("cell", [
    'Click the "+" Sign on the row below',
    "Metrics",
    "Main Movements",
    "Accessories",
    "Week 1",
    "Day 1 - Monday",
    "Tuesday",
    "Mandatory Warm-Ups",
    "",
    None,
])
def test_non_data_rows_are_recognised(cell):
    assert is_non_data_row(cell) is True


@pytest.mark.parametrize("cell", [
    "Competition Squat", "High Bar Squat", "Conventional DL", "Leg Press",
])
def test_real_exercises_are_kept(cell):
    assert is_non_data_row(cell) is False


# ── performed vs prescribed ─────────────────────────────────────────────────

def test_a_loaded_set_with_reps_was_performed():
    assert looks_performed(parse_load("160"), parse_reps("10"), None) is True


def test_prescription_without_an_actual_load_was_not_performed():
    """The most damaging possible error: counting intentions as training."""
    assert looks_performed(parse_load(""), parse_reps("6"), None) is False


def test_relative_prescription_alone_was_not_performed():
    assert looks_performed(parse_load("-10% Off Top Set Of 5"),
                           parse_reps("5"), None) is False


def test_bodyweight_set_counts_as_performed():
    assert looks_performed(parse_load("Bodyweight"), parse_reps("20"), None) is True


def test_a_filled_in_1rm_implies_the_set_happened():
    assert looks_performed(parse_load(""), parse_reps(""), 227.5) is True


def test_amrap_with_load_counts():
    assert looks_performed(parse_load("60"), parse_reps("AMRAP"), None) is True


# ── implausible loads ────────────────────────────────────────────────────────

def test_typo_load_is_rejected_not_lifted():
    """A load no human could lift is a data-entry typo, not a PR.

    Root cause: the real Macrocycle sheet has `237220` in an Actual Load cell
    where `237` was meant — the previous week's `220` was left on the end. Read
    as data it became a 237,220 kg 3RM that sat at the top of the PR screen and
    every chart forever, which is worse than no data at all.

    Fix: parse_load flags anything past IMPLAUSIBLE_KG/LB, clears the
    weight, and the parser records it in ParseReport.skipped so the user is told
    which cell to correct rather than silently losing the set.
    """
    load = parse_load(237220.0)
    assert load.weight is None
    assert load.implausible is True
    assert load.raw == "237220.0"


def test_heaviest_real_lifts_still_parse():
    # The bound must sit above any human lift: the all-time deadlift record is
    # about 501 kg. If this fails, the threshold is discarding real training.
    assert parse_load(501.0).weight == 501.0
    assert parse_load("1102 lb").weight == 1102.0
    assert parse_load("1102 lb").implausible is False


def test_implausible_provided_1rm_is_absent():
    assert parse_provided_1rm(237220) is None
    assert parse_provided_1rm(700) == 700.0
