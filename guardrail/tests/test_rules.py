"""Rule-engine tests.

Per the plan, this is the engineering foundation: the rules must be
deterministic and provable without touching Google, a database or a UI. The
awkward cases (midnight crossings, all-day events, DST, cancellations) get as
much attention as the happy path, because those are what make a scheduling
engine quietly wrong.

Ported case-for-case from the original vitest suite so the Python rewrite is
provably equivalent, not merely similar.
"""
import sys
from dataclasses import asdict, replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from core import (  # noqa: E402
    DEFAULT_PREFERENCES, NormalizedEvent, analyze_schedule, check_plan,
)

TZ = "Europe/London"


def ev(id_, date, start, end, **opts):
    """Build an event from local wall-clock times in TZ (offset supplied here)."""
    return NormalizedEvent(
        id=id_,
        start=f"{date}T{start}:00+01:00",
        end=f"{date}T{end}:00+01:00",
        all_day=False,
        classification=opts.pop("classification", "social"),
        **opts,
    )


def types(warnings):
    return [w.type for w in warnings]


def has(warnings, t):
    return t in types(warnings)


# Generous defaults so unrelated rules stay quiet unless a test wants them.
PREFS = replace(
    DEFAULT_PREFERENCES,
    timezone=TZ,
    preferred_weekly_social_commitments=99,
    minimum_free_evenings=0,
    minimum_gap_minutes=0,
    latest_preferred_social_start="23:59",
)


# ── consecutive social days ─────────────────────────────────────────────────

def test_says_nothing_for_an_empty_calendar():
    a = analyze_schedule([], PREFS)
    assert a.warnings == []
    assert a.status == "healthy"
    assert a.totals.social_days == 0


def test_allows_one_social_day():
    a = analyze_schedule([ev("a", "2026-09-01", "19:00", "22:00")], PREFS)
    assert not has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")


def test_allows_exactly_the_preferred_maximum():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"), ev("b", "2026-09-02", "19:00", "22:00")],
        PREFS,
    )
    assert not has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")
    assert a.totals.longest_social_streak == 2


def test_warns_on_one_more_than_the_maximum():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"),
         ev("b", "2026-09-02", "19:00", "22:00"),
         ev("c", "2026-09-03", "19:00", "22:00")],
        PREFS,
    )
    assert has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")
    assert a.totals.longest_social_streak == 3


def test_escalates_to_critical_as_the_streak_grows():
    events = [ev(f"e{i}", f"2026-09-0{d}", "19:00", "22:00")
              for i, d in enumerate(["1", "2", "3", "4"])]
    w = next(x for x in analyze_schedule(events, PREFS).warnings
             if x.type == "CONSECUTIVE_SOCIAL_DAYS")
    assert w.severity == "critical"


def test_a_free_day_breaks_the_streak():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"),
         ev("b", "2026-09-02", "19:00", "22:00"),
         # 3rd is free
         ev("c", "2026-09-04", "19:00", "22:00")],
        PREFS,
    )
    assert not has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")


def test_ignores_non_social_events_entirely():
    a = analyze_schedule(
        [ev(f"w{i}", f"2026-09-0{d}", "09:00", "17:00", classification="work")
         for i, d in enumerate(["1", "2", "3"])],
        PREFS,
    )
    assert a.totals.social_days == 0
    assert a.warnings == []


def test_ignores_cancelled_events():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"),
         ev("b", "2026-09-02", "19:00", "22:00", status="cancelled"),
         ev("c", "2026-09-03", "19:00", "22:00")],
        PREFS,
    )
    assert not has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")
    assert a.totals.social_commitments == 2


def test_counts_several_events_on_one_day_as_a_single_social_day():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "12:00", "13:00"),
         ev("b", "2026-09-01", "19:00", "22:00"),
         ev("c", "2026-09-01", "22:30", "23:30")],
        PREFS,
    )
    assert a.totals.social_days == 1
    assert a.totals.social_commitments == 3
    assert not has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")


# ── events crossing midnight ────────────────────────────────────────────────

PARTY = NormalizedEvent(
    id="party",
    start="2026-09-01T21:00:00+01:00",
    end="2026-09-02T02:00:00+01:00",
    all_day=False,
    classification="social",
)


def test_midnight_crossing_occupies_both_days():
    assert analyze_schedule([PARTY], PREFS).totals.social_days == 2


def test_a_party_into_the_small_hours_can_complete_a_3_day_streak():
    a = analyze_schedule([ev("a", "2026-08-31", "19:00", "22:00"), PARTY], PREFS)
    # 31st, 1st, 2nd — the crossing is what makes it three.
    assert a.totals.longest_social_streak == 3
    assert has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")


def test_an_event_ending_exactly_at_midnight_does_not_claim_the_next_day():
    a = analyze_schedule(
        [NormalizedEvent(id="a", start="2026-09-01T19:00:00+01:00",
                         end="2026-09-02T00:00:00+01:00", all_day=False,
                         classification="social")],
        PREFS,
    )
    assert a.totals.social_days == 1


# ── all-day events ──────────────────────────────────────────────────────────

WEDDING = NormalizedEvent(
    id="wedding",
    start="2026-09-05T00:00:00+01:00",
    end="2026-09-06T00:00:00+01:00",
    all_day=True,
    classification="social",
)


def test_all_day_counts_as_a_social_day():
    a = analyze_schedule([WEDDING], PREFS)
    assert a.totals.social_days == 1
    assert next(d for d in a.days if d.date == "2026-09-05").is_social


def test_all_day_occupies_the_evening_so_it_isnt_free():
    a = analyze_schedule([WEDDING], PREFS)
    assert next(d for d in a.days if d.date == "2026-09-05").has_free_evening is False


def test_all_day_never_raises_a_late_start_warning():
    a = analyze_schedule([WEDDING], replace(PREFS, latest_preferred_social_start="20:00"))
    assert not has(a.warnings, "LATE_START")


# ── weekly social load ──────────────────────────────────────────────────────

WEEKLY = replace(PREFS, preferred_weekly_social_commitments=3)


def test_weekly_stays_quiet_at_the_preferred_number():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"),
         ev("b", "2026-09-03", "19:00", "22:00"),
         ev("c", "2026-09-05", "19:00", "22:00")],
        WEEKLY,
    )
    assert not has(a.warnings, "WEEKLY_SOCIAL_LOAD")


def test_weekly_warns_above_it():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"),
         ev("b", "2026-09-02", "19:00", "22:00"),
         ev("c", "2026-09-04", "19:00", "22:00"),
         ev("d", "2026-09-06", "19:00", "22:00")],
        WEEKLY,
    )
    assert has(a.warnings, "WEEKLY_SOCIAL_LOAD")


def test_weekly_uses_a_rolling_window_not_the_calendar_week():
    # Sat/Sun then Mon/Tue/Wed — no ISO week has 4, but 7 rolling days do.
    a = analyze_schedule(
        [ev("a", "2026-09-05", "19:00", "22:00"),
         ev("b", "2026-09-06", "19:00", "22:00"),
         ev("c", "2026-09-07", "19:00", "22:00"),
         ev("d", "2026-09-08", "19:00", "22:00")],
        WEEKLY,
    )
    assert has(a.warnings, "WEEKLY_SOCIAL_LOAD")


def test_weekly_reports_one_warning_per_distinct_set_not_per_day():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"),
         ev("b", "2026-09-02", "19:00", "22:00"),
         ev("c", "2026-09-03", "19:00", "22:00"),
         ev("d", "2026-09-04", "19:00", "22:00")],
        WEEKLY,
    )
    assert len([w for w in a.warnings if w.type == "WEEKLY_SOCIAL_LOAD"]) == 1


# ── free evenings ───────────────────────────────────────────────────────────

EVENINGS = replace(PREFS, minimum_free_evenings=2)


def test_warns_when_too_few_evenings_are_free():
    events = [ev(f"e{i}", f"2026-09-0{i + 1}", "19:00", "22:00") for i in range(7)]
    a = analyze_schedule(events, replace(EVENINGS, max_consecutive_social_days=99))
    assert has(a.warnings, "FEW_FREE_EVENINGS")


def test_a_daytime_plan_leaves_the_evening_free():
    events = [ev(f"e{i}", f"2026-09-0{i + 1}", "12:00", "14:00") for i in range(7)]
    a = analyze_schedule(events, replace(EVENINGS, max_consecutive_social_days=99))
    assert not has(a.warnings, "FEW_FREE_EVENINGS")
    assert a.totals.free_evenings == 7


def test_an_event_touching_the_window_boundary_still_leaves_it_free():
    # Ends exactly at 18:00, when the evening starts.
    events = [ev(f"e{i}", f"2026-09-0{i + 1}", "16:00", "18:00") for i in range(7)]
    a = analyze_schedule(events, replace(EVENINGS, max_consecutive_social_days=99))
    assert a.totals.free_evenings == 7


def test_does_not_judge_a_window_shorter_than_7_days():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"), ev("b", "2026-09-02", "19:00", "22:00")],
        EVENINGS,
    )
    assert not has(a.warnings, "FEW_FREE_EVENINGS")


# ── late start ──────────────────────────────────────────────────────────────

LATE = replace(PREFS, latest_preferred_social_start="20:00")


def test_warns_after_the_preferred_latest_start():
    a = analyze_schedule([ev("a", "2026-09-01", "20:30", "23:00")], LATE)
    assert has(a.warnings, "LATE_START")
    assert "8:30 PM" in a.warnings[0].message


def test_late_start_is_quiet_exactly_at_the_boundary():
    a = analyze_schedule([ev("a", "2026-09-01", "20:00", "23:00")], LATE)
    assert not has(a.warnings, "LATE_START")


def test_late_start_ignores_late_non_social_events():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "21:00", "23:00", classification="work")], LATE
    )
    assert not has(a.warnings, "LATE_START")


def test_late_start_does_not_fire_twice_for_one_event_spanning_midnight():
    a = analyze_schedule([PARTY], LATE)
    assert len([w for w in a.warnings if w.type == "LATE_START"]) == 1


# ── short gap ───────────────────────────────────────────────────────────────

GAP = replace(PREFS, minimum_gap_minutes=90)


def test_warns_when_commitments_are_stacked_too_tightly():
    a = analyze_schedule(
        [ev("work", "2026-09-01", "17:00", "18:30", classification="work"),
         ev("dinner", "2026-09-01", "19:00", "22:00")],
        GAP,
    )
    assert has(a.warnings, "SHORT_GAP")
    assert "30 minutes" in next(w for w in a.warnings if w.type == "SHORT_GAP").message


def test_short_gap_is_quiet_at_exactly_the_minimum():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "16:00", "17:00", classification="work"),
         ev("b", "2026-09-01", "18:30", "22:00")],
        GAP,
    )
    assert not has(a.warnings, "SHORT_GAP")


def test_short_gap_ignores_overlapping_events():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "18:00", "21:00"),
         ev("b", "2026-09-01", "20:00", "22:00")],
        GAP,
    )
    assert not has(a.warnings, "SHORT_GAP")


def test_short_gap_does_not_compare_across_different_days():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "22:00", "23:00"),
         ev("b", "2026-09-02", "09:00", "10:00", classification="work")],
        replace(GAP, max_consecutive_social_days=99),
    )
    assert not has(a.warnings, "SHORT_GAP")


# ── early next day ──────────────────────────────────────────────────────────

EARLY = replace(
    PREFS,
    late_night_threshold="23:00",
    early_next_day_threshold="09:00",
    max_consecutive_social_days=99,
)


def test_flags_a_late_night_before_an_early_start():
    a = analyze_schedule(
        [ev("drinks", "2026-09-01", "20:00", "23:30"),
         ev("standup", "2026-09-02", "08:00", "09:00", classification="work")],
        EARLY,
    )
    assert has(a.warnings, "EARLY_NEXT_DAY")


def test_early_next_day_is_informational_never_critical():
    a = analyze_schedule(
        [ev("drinks", "2026-09-01", "20:00", "23:30"),
         ev("standup", "2026-09-02", "08:00", "09:00", classification="work")],
        EARLY,
    )
    assert next(w for w in a.warnings if w.type == "EARLY_NEXT_DAY").severity == "info"


def test_early_next_day_quiet_when_the_next_morning_is_clear():
    a = analyze_schedule(
        [ev("drinks", "2026-09-01", "20:00", "23:30"),
         ev("lunch", "2026-09-02", "13:00", "14:00", classification="work")],
        EARLY,
    )
    assert not has(a.warnings, "EARLY_NEXT_DAY")


def test_early_next_day_quiet_when_the_night_ends_early():
    a = analyze_schedule(
        [ev("dinner", "2026-09-01", "18:00", "20:00"),
         ev("standup", "2026-09-02", "08:00", "09:00", classification="work")],
        EARLY,
    )
    assert not has(a.warnings, "EARLY_NEXT_DAY")


# ── timezones ───────────────────────────────────────────────────────────────

CROSSING = [
    NormalizedEvent(id="a", start="2026-09-01T23:30:00Z",
                    end="2026-09-02T00:30:00Z", all_day=False,
                    classification="social")
]


def test_buckets_days_by_the_users_zone_not_utc():
    # 23:30 UTC on the 1st is 16:30 on the 1st in Vancouver — same day there.
    vancouver = analyze_schedule(CROSSING, replace(PREFS, timezone="America/Vancouver"))
    assert all(d.date == "2026-09-01" for d in vancouver.days)
    assert vancouver.totals.social_days == 1


def test_the_same_instants_land_on_a_different_date_in_another_zone():
    # 23:30Z on the 1st is already 00:30 on the 2nd in BST, so this identical
    # pair of instants is Tuesday in Vancouver and Wednesday in London. Getting
    # this wrong would mis-count streaks for anyone not on UTC.
    london = analyze_schedule(CROSSING, replace(PREFS, timezone="Europe/London"))
    vancouver = analyze_schedule(CROSSING, replace(PREFS, timezone="America/Vancouver"))
    assert [d.date for d in london.days] == ["2026-09-02"]
    assert [d.date for d in vancouver.days] == ["2026-09-01"]
    assert london.totals.social_days == 1


def test_survives_a_dst_transition_without_losing_a_day():
    # UK clocks go back on 2026-10-25.
    a = analyze_schedule(
        [ev("a", "2026-10-24", "19:00", "22:00"),
         NormalizedEvent(id="b", start="2026-10-25T19:00:00+00:00",
                         end="2026-10-25T22:00:00+00:00", all_day=False,
                         classification="social"),
         NormalizedEvent(id="c", start="2026-10-26T19:00:00+00:00",
                         end="2026-10-26T22:00:00+00:00", all_day=False,
                         classification="social")],
        PREFS,
    )
    assert a.totals.social_days == 3
    assert a.totals.longest_social_streak == 3


# ── determinism and identity ────────────────────────────────────────────────

DETERMINISM_EVENTS = [
    ev("a", "2026-09-01", "19:00", "22:00"),
    ev("b", "2026-09-02", "20:30", "23:30"),
    ev("c", "2026-09-03", "19:00", "22:00"),
]


def test_gives_identical_output_for_identical_input():
    one = analyze_schedule(DETERMINISM_EVENTS, PREFS)
    two = analyze_schedule(DETERMINISM_EVENTS, PREFS)
    assert asdict(one) == asdict(two)


def test_does_not_depend_on_input_ordering():
    forward = analyze_schedule(DETERMINISM_EVENTS, PREFS)
    reversed_ = analyze_schedule(list(reversed(DETERMINISM_EVENTS)), PREFS)
    assert [w.fingerprint for w in forward.warnings] == \
           [w.fingerprint for w in reversed_.warnings]


def test_fingerprints_ignore_wording_so_copy_edits_dont_renotify():
    w = analyze_schedule(DETERMINISM_EVENTS, PREFS).warnings[0]
    assert w.message not in w.fingerprint


def test_orders_the_most_severe_warning_first():
    a = analyze_schedule(
        [ev(f"e{i}", f"2026-09-0{d}", "20:30", "23:00")
         for i, d in enumerate(["1", "2", "3", "4"])],
        replace(PREFS, latest_preferred_social_start="20:00"),
    )
    assert a.warnings[0].severity == "critical"


# ── plan check ──────────────────────────────────────────────────────────────

EXISTING = [
    ev("a", "2026-09-01", "19:00", "22:00"),
    ev("b", "2026-09-02", "19:00", "22:00"),
]


def test_reports_only_what_the_new_plan_causes():
    result = check_plan(EXISTING, ev("new", "2026-09-03", "19:00", "22:00"), PREFS)
    assert "CONSECUTIVE_SOCIAL_DAYS" in [w.type for w in result.new_warnings]
    assert result.verdict == "caution"


def test_is_clear_when_the_plan_is_well_spaced():
    result = check_plan(EXISTING, ev("new", "2026-09-10", "18:00", "20:00"), PREFS)
    assert result.new_warnings == []
    assert result.verdict == "clear"


def test_does_not_re_report_warnings_the_schedule_already_had():
    crowded = [*EXISTING, ev("c", "2026-09-03", "19:00", "22:00")]  # already 3-day streak
    result = check_plan(crowded, ev("new", "2026-09-20", "18:00", "20:00"), PREFS)
    assert result.new_warnings == []


# ── Python-specific: guards the TS version didn't need ──────────────────────

def test_offset_naive_timestamps_are_rejected():
    """A timestamp with no UTC offset must raise, not be guessed at.

    JavaScript's `new Date("2026-09-01T19:00:00")` silently interprets a naive
    string in the runtime's local zone. Python's fromisoformat would produce a
    naive datetime that .astimezone() then treats as system-local — so the same
    calendar would analyse differently on a laptop and on the NAS. Failing loudly
    is the only safe behaviour for a module whose entire job is local-time
    correctness.
    """
    with pytest.raises(ValueError, match="no UTC offset"):
        analyze_schedule(
            [NormalizedEvent(id="a", start="2026-09-01T19:00:00",
                             end="2026-09-01T22:00:00", all_day=False,
                             classification="social")],
            PREFS,
        )


def test_unknown_preference_keys_are_rejected():
    """A typo'd preference must not silently fall back to the default."""
    with pytest.raises(ValueError, match="Unknown preference"):
        analyze_schedule([], {"timezone": TZ, "max_consecutive_days": 2})


def test_partial_preferences_merge_over_the_defaults():
    a = analyze_schedule(
        [ev("a", "2026-09-01", "19:00", "22:00"),
         ev("b", "2026-09-02", "19:00", "22:00"),
         ev("c", "2026-09-03", "19:00", "22:00")],
        {"timezone": TZ, "max_consecutive_social_days": 99,
         "preferred_weekly_social_commitments": 99, "minimum_free_evenings": 0,
         "minimum_gap_minutes": 0, "latest_preferred_social_start": "23:59"},
    )
    assert a.warnings == []
