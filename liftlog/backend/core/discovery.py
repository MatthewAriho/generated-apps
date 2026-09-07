"""Working out the shape of a training sheet before parsing it.

Both real workbooks lay weeks out HORIZONTALLY: the same block of columns
repeats once per week. Macrocycle repeats every 8 columns, ES every 11. So the
first job isn't "long or wide", it's finding the stride and the header row.

Everything here is heuristic, so everything here is also *reported*. The caller
gets a Layout describing what was detected and why, which the UI shows for
confirmation before anything is ingested. Silent auto-detection on data this
irregular would quietly poison years of training history.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

Grid = Sequence[Sequence[Any]]  # rows of cells, 0-indexed

# Canonical field -> header spellings seen in the wild. Matching is fuzzy
# because real headers contain typos ("Perscribed RPE") and line breaks
# ("Guidance/\nLoad Range").
FIELD_SYNONYMS: Dict[str, List[str]] = {
    "exercise":     ["exercise", "movement", "main movements", "lift", "accessories"],
    "sets":         ["sets", "set"],
    "reps":         ["reps", "rep", "repetitions"],
    # The prescription. Deliberately distinct from actual_weight: only the
    # latter is evidence that anything was lifted.
    "prescription": ["load", "load range", "guidance", "guidance/load range",
                     "prescribed", "perscribed", "% of 1 rm", "percent"],
    "actual_weight": ["actual load", "load used", "weight", "actual weight",
                      "weight used"],
    "rpe":          ["actual rpe", "rpe actual"],
    "prescribed_rpe": ["perscribed rpe", "prescribed rpe", "target rpe"],
    "provided_1rm": ["daily e1rm", "e1rm", "est 1rm", "estimated 1rm", "1rm",
                     "e1 rm"],
    "group":        ["type", "category", "movement type", "pattern"],
    "notes":        ["notes", "comment", "comments"],
}

# Tabs that hold no performed sets. Filtering these matters: the ES workbook has
# 34 tabs of which only ~14 are training blocks.
NON_TRAINING_TAB_PATTERNS = (
    r"^pivot", r"overview$", r"^master ", r"metrics$", r"^stress ",
    r"planning$", r"meet card$", r"warm-?up exercise$", r"^fatigue",
)

WEEK_LABEL = re.compile(r"^week\s*(\d+)", re.I)
DAY_LABEL = re.compile(r"^(day\s*\d+|mon|tues|wednes|thurs|fri|satur|sun)", re.I)


def _norm(value: Any) -> str:
    """Normalise a header cell for comparison: lowercase, collapse whitespace."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip().lower()


def match_field(header: Any) -> Optional[str]:
    """Canonical field name for a header cell, or None.

    Longest synonym wins, so "actual rpe" beats "rpe" and "load used" beats
    "load" — otherwise the prescription column would be mistaken for the
    performance column, which is the difference between planned and lifted.
    """
    text = _norm(header)
    if not text:
        return None
    best: Optional[str] = None
    best_len = 0
    for field_name, synonyms in FIELD_SYNONYMS.items():
        for syn in synonyms:
            if syn in text and len(syn) > best_len:
                best, best_len = field_name, len(syn)
    return best


@dataclass
class WeekBlock:
    """One week's worth of columns within a wide layout."""
    index: int              # 1-based week number
    first_col: int          # 0-indexed
    columns: Dict[str, int] = field(default_factory=dict)  # field -> abs col


@dataclass
class Layout:
    """What discovery concluded, and the evidence for it."""
    header_row: Optional[int] = None
    stride: Optional[int] = None
    # Unit the load column is written in. Detected from evidence in the sheet
    # (see detect_unit); None means "no evidence", and the caller's default
    # applies. Getting this wrong silently is the worst failure this app has —
    # it mislabels every number on every screen.
    unit: Optional[str] = None
    weeks: List[WeekBlock] = field(default_factory=list)
    columns: Dict[str, int] = field(default_factory=dict)   # first week's map
    confidence: float = 0.0
    # Human-readable reasoning, shown in the confirmation UI. Discovery that
    # can't explain itself can't be corrected.
    notes: List[str] = field(default_factory=list)

    @property
    def is_wide(self) -> bool:
        return len(self.weeks) > 1

    @property
    def usable(self) -> bool:
        """Enough to attempt a parse: we know where rows start and how to read
        an exercise and a load."""
        return (
            self.header_row is not None
            and "exercise" in self.columns
            and ("actual_weight" in self.columns or "provided_1rm" in self.columns)
        )


def is_training_tab(name: str) -> bool:
    """Does this tab plausibly hold performed sets?"""
    text = _norm(name)
    return not any(re.search(p, text) for p in NON_TRAINING_TAB_PATTERNS)


def find_header_row(grid: Grid, max_scan: int = 30) -> Optional[int]:
    """The row that looks most like column headers.

    Scored by content, not position: neither real file has headers on row 1
    (Macrocycle starts on row 5, ES on row 8, under title and week labels).
    """
    best_row, best_score = None, 0
    for r, row in enumerate(grid[:max_scan]):
        matched = {match_field(cell) for cell in row}
        matched.discard(None)
        # Require the anchors of a set table. A row containing only "Notes"
        # isn't a header.
        score = len(matched)
        if "exercise" in matched:
            score += 2
        if {"sets", "reps"} <= matched:
            score += 2
        if score > best_score:
            best_row, best_score = r, score
    return best_row if best_score >= 4 else None


def detect_stride(grid: Grid, header_row: int) -> Optional[int]:
    """Column distance between repeated week blocks, or None if not wide.

    Found by looking for a header cell that appears several times along the
    header row at a constant interval.
    """
    positions: Dict[str, List[int]] = defaultdict(list)
    for c, cell in enumerate(grid[header_row]):
        key = _norm(cell)
        if key and match_field(cell):
            positions[key].append(c)

    strides: Counter = Counter()
    for cols in positions.values():
        if len(cols) < 2:
            continue
        gaps = {cols[i + 1] - cols[i] for i in range(len(cols) - 1)}
        # A genuine repeat has ONE consistent gap. Irregular spacing means the
        # header word simply occurs twice for unrelated reasons.
        if len(gaps) == 1:
            strides[gaps.pop()] += 1
    if not strides:
        return None
    stride, votes = strides.most_common(1)[0]
    # One agreeing column could be coincidence; two or more is a layout.
    return stride if votes >= 2 and stride > 1 else None


def find_week_labels(grid: Grid, header_row: int, lookback: int = 8) -> Dict[int, int]:
    """Map column -> week number, from "Week N" labels above the headers."""
    found: Dict[int, int] = {}
    start = max(0, header_row - lookback)
    for r in range(start, header_row):
        for c, cell in enumerate(grid[r]):
            m = WEEK_LABEL.match(_norm(cell))
            if m:
                found.setdefault(c, int(m.group(1)))
    return found


def map_columns(grid: Grid, header_row: int, first_col: int, stride: Optional[int]) -> Dict[str, int]:
    """Field -> absolute column index, within one week block."""
    end = first_col + stride if stride else len(grid[header_row])
    mapping: Dict[str, int] = {}
    for c in range(first_col, min(end, len(grid[header_row]))):
        field_name = match_field(grid[header_row][c])
        if field_name and field_name not in mapping:
            mapping[field_name] = c
    return mapping


_PAIR = re.compile(r"^\s*([\d.]+)\s*/\s*([\d.]+)\s*$")


def detect_unit(grid: Grid, weeks, prescription_col_offset: int = 0) -> Optional[str]:
    """Which unit the performed-load column is written in.

    Evidence: the sheets prescribe loads as a "95 / 208" kg/lb pair, and the
    lifter then writes what they actually used in the Actual Load column. If
    those numbers track the LARGER half of the pair, the column is pounds.

    This is not a nicety. Both supplied workbooks record pounds, and reading
    them as kilos turned a 264 lb bench into a claimed 264 kg — a world record —
    presented as the user's own PR. Assuming a unit is exactly how that happens,
    so this only concludes when the sheet actually shows its working; otherwise
    it returns None and the caller's default applies.
    """
    lb_votes = kg_votes = 0
    for week in weeks:
        pres_col = week.columns.get("prescription")
        load_col = week.columns.get("actual_weight")
        if pres_col is None or load_col is None:
            continue
        for row in grid:
            if pres_col >= len(row) or load_col >= len(row):
                continue
            m = _PAIR.match(str(row[pres_col] or ""))
            actual = row[load_col]
            if not m or not isinstance(actual, (int, float)) or isinstance(actual, bool):
                continue
            a, b = float(m.group(1)), float(m.group(2))
            lo, hi = min(a, b), max(a, b)
            # Only a genuine kg/lb pair tells us anything (1 kg ~ 2.2 lb).
            if lo <= 0 or not (2.0 <= hi / lo <= 2.4):
                continue
            actual = float(actual)
            if abs(actual - hi) <= max(6.0, hi * 0.06):
                lb_votes += 1
            elif abs(actual - lo) <= max(4.0, lo * 0.06):
                kg_votes += 1

    if lb_votes + kg_votes < 3:
        return None          # too little evidence to overrule the default
    if lb_votes >= 3 * kg_votes:
        return "lb"
    if kg_votes >= 3 * lb_votes:
        return "kg"
    return None              # contradictory: say nothing rather than guess


def discover(grid: Grid, tab_name: str = "") -> Layout:
    """Work out how to read this sheet."""
    layout = Layout()

    if tab_name and not is_training_tab(tab_name):
        layout.notes.append(
            f"Tab {tab_name!r} looks like reference or summary data, not training sets."
        )
        return layout

    header_row = find_header_row(grid)
    if header_row is None:
        layout.notes.append(
            "No header row found in the first 30 rows — expected columns like "
            "Exercise / Sets / Reps."
        )
        return layout

    layout.header_row = header_row
    layout.notes.append(f"Header row detected at row {header_row + 1}.")

    stride = detect_stride(grid, header_row)
    layout.stride = stride

    week_labels = find_week_labels(grid, header_row)
    starts: List[int] = []
    if stride:
        # Anchor on the first mapped exercise column, then step by the stride.
        first = None
        for c, cell in enumerate(grid[header_row]):
            if match_field(cell) == "exercise":
                first = c
                break
        if first is None:
            first = 0
        c = first
        while c < len(grid[header_row]):
            cols = map_columns(grid, header_row, c, stride)
            # Gate on the LOAD column, not the exercise name. In the ES
            # workbook weeks 2-4 leave the "Exercise" header blank — the names
            # are written once on the left and apply across the row — so
            # requiring it silently discarded three quarters of every block.
            if "actual_weight" in cols or "provided_1rm" in cols:
                starts.append(c)
            c += stride
        layout.notes.append(
            f"Wide layout: {len(starts)} week blocks repeating every {stride} columns."
        )
    else:
        starts = [0]
        layout.notes.append("Single block — weeks are not repeated across columns.")

    first_cols: Dict[str, int] = {}
    for i, start in enumerate(starts, 1):
        cols = map_columns(grid, header_row, start, stride)
        if not cols:
            continue
        # Later week blocks may omit repeated headers (see above). Inherit the
        # first block's field offsets so their columns still resolve.
        if i == 1:
            first_cols = cols
        else:
            for fname, col in first_cols.items():
                cols.setdefault(fname, col - starts[0] + start)
        # Prefer the sheet's own "Week N" label over positional numbering.
        label = None
        for col, num in week_labels.items():
            if start <= col < start + (stride or len(grid[header_row])):
                label = num
                break
        layout.weeks.append(WeekBlock(index=label or i, first_col=start, columns=cols))

    if layout.weeks:
        layout.columns = layout.weeks[0].columns
        found = sorted(layout.columns)
        layout.notes.append(f"Columns mapped: {', '.join(found)}.")
        # Confidence is the share of the fields that actually matter, not of
        # every field we know about — a sheet without a Notes column is not
        # less trustworthy.
        core_fields = {"exercise", "sets", "reps", "actual_weight"}
        layout.confidence = round(
            len(core_fields & set(layout.columns)) / len(core_fields), 2
        )

    layout.unit = detect_unit(grid, layout.weeks)
    if layout.unit:
        layout.notes.append(
            f"Load column reads as {layout.unit}, matched against the sheet's own "
            f"kg/lb prescription pairs."
        )

    if "actual_weight" not in layout.columns and "provided_1rm" not in layout.columns:
        layout.notes.append(
            "No performed-load column found — this sheet may only hold "
            "prescriptions."
        )
    if "prescription" in layout.columns and "actual_weight" in layout.columns:
        layout.notes.append(
            "Both prescribed and actual load present; only the actual column "
            "will be ingested."
        )
    return layout
