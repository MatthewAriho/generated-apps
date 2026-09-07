"""Turning a discovered sheet into WorkSets.

Parsing is stateful, because the sheets are: a blank exercise cell means "same
as the row above", and the day a set belongs to comes from a sub-header several
rows earlier. So this walks rows top-to-bottom carrying context.

Everything refused is recorded in ParseReport.skipped rather than dropped
silently. On sheets this irregular, an invisible mis-parse would quietly lose
training history — the user needs to see what didn't make it and why.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .discovery import DAY_LABEL, Layout, WeekBlock, _norm
from .models import WorkSet
from .values import (
    DEFAULT_UNIT, is_blank, is_non_data_row, looks_performed, parse_load,
    parse_provided_1rm, parse_reps, parse_rpe,
)

# Sub-headers that start a new section rather than a set.
SECTION_WORDS = ("main movements", "accessories", "metrics", "warm-up",
                 "warm up", "mandatory")

WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}

# Tab names like "2025.08.11 Meso I Intro Block" or "Meso V 2026.03.01".
TAB_DATE = re.compile(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})")


@dataclass
class SkippedRow:
    row: int
    reason: str
    sample: str = ""


@dataclass
class ParseReport:
    """What came out, and what didn't."""
    sets: List[WorkSet] = field(default_factory=list)
    skipped: List[SkippedRow] = field(default_factory=list)
    unperformed: int = 0          # prescribed but never done
    exercises: List[str] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        return {
            "sets": len(self.sets),
            "exercises": len(set(s.exercise for s in self.sets)),
            "unperformed": self.unperformed,
            "skipped": len(self.skipped),
            # Typos are the one skip category the user can act on, so they
            # travel with the cell reference rather than as a bare count.
            "suspect_cells": [
                {"row": s.row, "exercise": s.sample, "reason": s.reason}
                for s in self.skipped if "typo" in s.reason
            ],
        }


def tab_start_date(tab_name: str) -> Optional[date]:
    """Block start date embedded in a tab name, if present.

    Macrocycle tabs carry it ("2025.08.11 Meso I Intro Block"); ES tabs
    ("Block 1") don't, so this returns None and dates stay relative.
    """
    m = TAB_DATE.search(tab_name or "")
    if not m:
        return None
    year, a, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
    # Ambiguous d/m ordering: prefer the reading that yields a valid date, and
    # favour month-first only when the alternative is impossible.
    for month, day in ((a, b), (b, a)):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return None


def resolve_tab_dates(tab_names: Sequence[str]) -> Dict[str, Any]:
    """Tab dates with mistyped years corrected against the tab order.

    Tabs are laid out chronologically, so a date that jumps BACKWARDS is a typo
    rather than history. The real Macrocycle has `2025.01.26 Meso IV` sitting
    between `2025.12.29` and `2026.03.01`: the year should be 2026, and that one
    character pulled the workbook's start date eight months earlier than the
    training actually began, stretching every chart to match.

    Only a +1 year bump is considered, and only when it restores order. Anything
    else is left exactly as written — silently rewriting a date the user meant
    would be worse than showing an odd one.

    Returns {tab_name: (date, note_or_None)} for tabs that carry a date.
    """
    resolved: Dict[str, Any] = {}
    previous: Optional[date] = None
    for name in tab_names:
        parsed = tab_start_date(name)
        if parsed is None:
            continue
        note = None
        if previous is not None and parsed < previous:
            try:
                bumped = parsed.replace(year=parsed.year + 1)
            except ValueError:            # 29 Feb in a non-leap year
                bumped = None
            if bumped is not None and bumped >= previous:
                note = (f"Tab {name!r} reads {parsed.isoformat()} but sits after "
                        f"{previous.isoformat()} in the workbook; treating the "
                        f"year as {bumped.year}.")
                parsed = bumped
        resolved[name] = (parsed, note)
        previous = parsed
    return resolved


BLOCK_NUMBER = re.compile(r"\bblock\s*(\d+)", re.I)


def block_number(tab_name: str) -> Optional[int]:
    """The block's own number from its tab name ("Block 3" -> 3).

    Used for spacing undated blocks on the calendar. The sheet INDEX can't be
    used for this: the ES workbook interleaves Pivot/metrics tabs between the
    training blocks, so Blocks 1, 2 and 3 sit at sheet indices 2, 7 and 9 and
    spacing by index would stretch the gaps arbitrarily.
    """
    m = BLOCK_NUMBER.search(tab_name or "")
    return int(m.group(1)) if m else None


def mesocycle_name(tab_name: str) -> str:
    """Human-facing block name. The tab name IS the mesocycle (user's choice)."""
    return (tab_name or "").strip()


def session_date(
    start: Optional[date], week: int, weekday_name: Optional[str]
) -> Optional[date]:
    """Derive a session date from block start + week number + weekday.

    Only approximate, and deliberately so: the sheets record which week and
    which day, not calendar dates. Ordering is what progression charts need,
    and this preserves it exactly. Without a block start date we return None
    rather than inventing one.
    """
    if start is None:
        return None
    offset = WEEKDAYS.get((weekday_name or "").strip().lower())
    if offset is None:
        offset = 0
    # Align the block start to its own Monday so week 1 day 1 lands correctly.
    monday = start - timedelta(days=start.weekday())
    return monday + timedelta(weeks=max(0, week - 1), days=offset)


def _cell(row: Sequence[Any], index: Optional[int]) -> Any:
    if index is None or index < 0 or index >= len(row):
        return None
    return row[index]


def _looks_numeric(text: str) -> bool:
    """Is this cell a number rather than an exercise name?"""
    try:
        float(str(text).strip())
        return True
    except (TypeError, ValueError):
        return False


def _is_section(text: str) -> bool:
    low = _norm(text)
    return any(w in low for w in SECTION_WORDS)


def _stable_id(*parts: Any) -> str:
    """Deterministic id for a set.

    Content-derived rather than positional: re-ingesting the same sheet must
    produce the same ids, or every sync would duplicate history and any
    attachment would lose its anchor.
    """
    raw = "|".join("" if p is None else str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


# Fallback anchor for tabs with no date of their own. Only used when the caller
# supplies no real start date; ORDER is what progression needs, and blocks are
# numbered. Deliberately NOT year 2000 any more: the ES workbook has no dates at
# all, so every one of its blocks landed a quarter-century before the dated
# Macrocycle data, which stretched every chart across 26 years and buried the
# recent history in a corner. See `anchor` below — the real fix is to ask.
ORDINAL_EPOCH = date(2024, 1, 1)   # a Monday

# Weeks reserved per undated block. Real blocks in these sheets run 4-5 weeks;
# 6 leaves room without overlapping the next one.
ORDINAL_BLOCK_WEEKS = 6


def _ordinal_date(
    block_index: int,
    week: int,
    weekday_name: Optional[str],
    anchor: Optional[date] = None,
    block_ordinal: Optional[int] = None,
) -> date:
    """Best-effort calendar date for a block that carries no date of its own.

    `anchor` is the real start date of the FIRST block in the workbook, supplied
    by the user (the ES file records nothing — not in a cell, not in a tab name,
    not in the block overview). Given it, blocks are laid out consecutively from
    there, which puts undated history on the same timeline as dated history
    instead of decades away.

    These dates remain estimates and every set built from one is flagged
    `date_is_estimated`, because block lengths and gaps between blocks are not
    recorded anywhere either.
    """
    offset = WEEKDAYS.get((weekday_name or "").strip().lower(), 0)
    start = anchor or ORDINAL_EPOCH
    # Align to the anchor's own Monday so week 1 day 1 lands on the right day.
    start = start - timedelta(days=start.weekday())
    index = block_index if block_ordinal is None else block_ordinal
    return start + timedelta(
        weeks=max(0, index) * ORDINAL_BLOCK_WEEKS + max(0, week - 1), days=offset
    )


def parse_week(
    grid: Sequence[Sequence[Any]],
    layout: Layout,
    week: WeekBlock,
    tab_name: str,
    sheet_name: str = "",
    default_unit: str = DEFAULT_UNIT,
    block_index: int = 0,
    anchor: Optional[date] = None,
    block_ordinal: Optional[int] = None,
    tab_date: Optional[date] = None,
) -> ParseReport:
    """Parse one week block into sets."""
    report = ParseReport()
    cols = week.columns
    # An explicit date beats the tab name: the caller has seen every tab and can
    # correct a mistyped year that the name alone can't reveal.
    start = tab_date or tab_start_date(tab_name)
    meso = mesocycle_name(tab_name)
    # What the sheet itself demonstrates beats any caller-supplied default.
    unit = layout.unit or default_unit

    # Some layouts write the exercise names ONCE, in the first week's column,
    # and let them apply across every week to the right (the ES workbook does
    # this). Without a fallback to that column, weeks 2+ find no name, every row
    # is skipped, and three quarters of the workbook silently disappears — the
    # loads are all there, just orphaned.
    # Only used when THIS week's name column is genuinely empty. The Macrocycle
    # repeats the names in every week block, and borrowing there would drag its
    # section headers ("Accessories") into rows that legitimately carry the name
    # down from above — which silently dropped six real sets when this fallback
    # was unconditional.
    name_col = cols.get("exercise")
    shared_name_col = (
        layout.weeks[0].columns.get("exercise") if layout.weeks else None
    )
    if shared_name_col is not None and shared_name_col != name_col:
        # Count PLAUSIBLE names, not merely non-blank cells. Later week blocks
        # inherit the first week's column offsets, so on a tab with an extra
        # metrics column that offset lands on "Total Stress" — mostly numbers
        # like 0.4, plus a repeated header echo. Any single text cell used to
        # make the column look real, which disabled the fallback and silently
        # dropped weeks 2-5 of four ES blocks.
        def _plausible_names(col: Optional[int]) -> int:
            if col is None:
                return 0
            n = 0
            for r in range(layout.header_row + 1, len(grid)):
                v = _cell(grid[r], col)
                if v is None:
                    continue
                text = str(v).strip()
                if text and not _looks_numeric(text) and not is_non_data_row(text):
                    n += 1
            return n

        if _plausible_names(name_col) >= max(3, _plausible_names(shared_name_col) // 4):
            shared_name_col = None

    current_exercise: Optional[str] = None
    current_day: Optional[str] = None
    current_group: Optional[str] = None

    for r in range(layout.header_row + 1, len(grid)):
        row = grid[r]
        first = _cell(row, name_col)
        # Blank OR numeric both mean "no name here": when a tab carries an extra
        # metrics column, this week's inherited offset lands on a stress score
        # (0.4, 0.5) rather than an exercise, and a number is never a lift name.
        if shared_name_col is not None and shared_name_col != name_col and (
            first is None or not str(first).strip() or _looks_numeric(first)
        ):
            first = _cell(row, shared_name_col)
        text = "" if first is None else str(first).strip()

        # A day sub-header resets the exercise context.
        if text and DAY_LABEL.match(_norm(text)):
            current_day = text
            current_exercise = None
            continue

        if text and _is_section(text):
            # "Metrics" is a weekly SUMMARY of set counts, not performed sets.
            # Ingesting it would double-count the whole week.
            if "metrics" in _norm(text):
                report.skipped.append(
                    SkippedRow(r + 1, "weekly metrics summary, not performed sets", text)
                )
                current_exercise = None
                continue
            current_exercise = None
            continue

        if text and is_non_data_row(text):
            report.skipped.append(SkippedRow(r + 1, "header or template row", text[:60]))
            continue

        # A named cell sets the exercise; a blank one continues the previous
        # exercise (the sheets only write the name on its first set).
        if text:
            # An exercise name is text. A bare number in this column means the
            # week block has run past the end of the exercise list into an
            # adjacent metrics column (the ES sheet keeps stress scores like
            # 0.7 to the right), and treating those as exercises produced
            # hundreds of phantom "0.7" lifts.
            if _looks_numeric(text):
                current_exercise = None
                continue
            current_exercise = text
        if not current_exercise:
            continue

        load = parse_load(_cell(row, cols.get("actual_weight")), unit)
        reps = parse_reps(_cell(row, cols.get("reps")))
        rpe = parse_rpe(_cell(row, cols.get("rpe")))
        provided = parse_provided_1rm(_cell(row, cols.get("provided_1rm")))

        if load.implausible:
            # The set was performed, but the number is a typo (see
            # values.IMPLAUSIBLE_KG). Report it so the user can correct the
            # sheet — dropping it silently would leave a hole in the history
            # with no explanation.
            report.skipped.append(SkippedRow(
                r + 1,
                f"load {load.raw!r} is outside human range — looks like a typo",
                f"{current_exercise}",
            ))
            continue

        if not looks_performed(load, reps, provided):
            # Prescribed but not done. Counting these as training would be the
            # most damaging error possible in a progress tracker.
            if reps.count or load.raw:
                report.unperformed += 1
            continue

        # "Sets" is a count of identical sets on one line; expand so each
        # performed set is a row and set counts come out right.
        try:
            set_count = int(float(_cell(row, cols.get("sets")) or 1))
        except (TypeError, ValueError):
            set_count = 1
        set_count = max(1, min(set_count, 20))

        when = session_date(start, week.index, current_day)
        group_cell = _cell(row, cols.get("group"))
        if group_cell and str(group_cell).strip():
            current_group = str(group_cell).strip()

        for n in range(set_count):
            report.sets.append(
                WorkSet(
                    exercise=current_exercise,
                    # Tabs like "Block 1" carry no date. Rather than invent one,
                    # fall back to an ordering-only date derived from the block
                    # index, so progression charts still sequence correctly and
                    # `date_is_estimated` tells the UI not to present it as fact.
                    date=when or _ordinal_date(
                        block_index, week.index, current_day,
                        anchor=anchor, block_ordinal=block_ordinal),
                    date_is_estimated=when is None,
                    weight=load.weight or 0.0,
                    reps=reps.count or 0,
                    unit=load.unit,
                    rpe=rpe.value,
                    provided_1rm=provided,
                    mesocycle=meso,
                    week=week.index,
                    notes=(str(_cell(row, cols.get("notes")) or "") or None),
                    source_sheet=sheet_name or None,
                    source_tab=tab_name or None,
                    source_row=r + 1,
                    set_id=_stable_id(sheet_name, tab_name, week.index, r, n,
                                      current_exercise, load.weight, reps.count),
                )
            )

    report.exercises = sorted({s.exercise for s in report.sets})
    return report


def parse_sheet(
    grid: Sequence[Sequence[Any]],
    layout: Layout,
    tab_name: str,
    sheet_name: str = "",
    default_unit: str = DEFAULT_UNIT,
    block_index: int = 0,
    anchor: Optional[date] = None,
    tab_date: Optional[date] = None,
) -> ParseReport:
    """Parse every week block in a discovered tab."""
    combined = ParseReport()
    if not layout.usable:
        combined.skipped.append(
            SkippedRow(0, "; ".join(layout.notes) or "layout not understood")
        )
        return combined

    # Undated blocks are spaced by their own number, not their sheet position.
    ordinal = block_number(tab_name)
    ordinal = (ordinal - 1) if ordinal else None

    for week in layout.weeks:
        part = parse_week(grid, layout, week, tab_name, sheet_name, default_unit,
                          block_index, anchor=anchor, block_ordinal=ordinal,
                          tab_date=tab_date)
        combined.sets.extend(part.sets)
        combined.skipped.extend(part.skipped)
        combined.unperformed += part.unperformed

    combined.exercises = sorted({s.exercise for s in combined.sets})
    return combined
