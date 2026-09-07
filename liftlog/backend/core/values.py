"""Parsing the messy cell values real training sheets contain.

Every rule here comes from the two supplied files, not from imagination —
see INGESTION.md. The guiding principle is that an unparseable value must
become *absent*, never zero and never an exception:

  * A `#VALUE!` error read as 0 would register as a real 0kg lift.
  * A blank "Actual Load" means the set wasn't performed, which is different
    from performing it at no load.
  * A crash on one odd cell loses the whole sheet.

So each parser returns None on failure and keeps the raw text for display.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

# Spreadsheet error literals. Read as numbers these become silent fake data.
ERROR_VALUES = {
    "#value!", "#n/a", "#na", "#ref!", "#div/0!", "#name?", "#null!", "#num!",
    "#error!", "#gettingdata", "n/a", "na", "-", "--", "",
}

# Cells that mark a set as bodyweight rather than loaded.
BODYWEIGHT_TOKENS = {"bw", "bodyweight", "body weight", "body-weight"}

# Both supplied workbooks record pounds, and a bare number in a load column is
# far more often lb than kg in this data. Discovery overrides this per sheet
# when the sheet shows its own kg/lb pairs (see discovery.detect_unit); this is
# only the fallback when a sheet offers no evidence either way.
DEFAULT_UNIT = "lb"

# Reps entries that aren't counts.
AMRAP_TOKENS = {"amrap", "max", "max reps", "to failure", "failure"}

# Loads above these are not lifts, they're typos. The heaviest deadlift ever
# recorded is about 501 kg, so anything past 600 kg is a data-entry slip — the
# real sheets contain `237220` where `237` was meant, the `220` from the
# previous week left on the end. Such a value must never reach a PR: it would
# sit at the top of every chart forever and make the whole app untrustworthy.
# The bound is deliberately far above any human lift, so no real set trips it.
IMPLAUSIBLE_KG = 600.0
IMPLAUSIBLE_LB = 1400.0


def implausible_load(weight: Optional[float], unit: str) -> bool:
    if weight is None:
        return False
    return weight > (IMPLAUSIBLE_LB if unit == "lb" else IMPLAUSIBLE_KG)


def is_blank(raw) -> bool:
    """True for anything that carries no value, including spreadsheet errors."""
    if raw is None:
        return True
    return str(raw).strip().lower() in ERROR_VALUES


@dataclass
class Load:
    """A parsed load cell."""
    weight: Optional[float]
    unit: str = "kg"
    bodyweight: bool = False
    # Kept so the UI can show what the sheet actually said, and so an
    # unresolvable prescription isn't silently discarded.
    raw: str = ""
    resolvable: bool = True
    # Parsed cleanly but outside the range of a human lift — a typo in the
    # sheet. Kept distinct from `resolvable`: we understood the cell perfectly,
    # we just don't believe it.
    implausible: bool = False


def parse_load(raw, default_unit: str = DEFAULT_UNIT) -> Load:
    """Parse a load cell, rejecting values no human could lift.

    The plausibility check is applied once here rather than at each return
    inside `_parse_load`, so a new load format can't be added without it.
    """
    load = _parse_load(raw, default_unit)
    if implausible_load(load.weight, load.unit):
        load.implausible = True
        load.resolvable = False
        load.weight = None
    return load


def _parse_load(raw, default_unit: str = DEFAULT_UNIT) -> Load:
    """Parse a load cell.

    Handles the forms found in the real sheets: a bare number, a "95 / 206"
    kg/lb pair, an explicit unit suffix, bodyweight, and relative prescriptions
    like "-10% Off Top Set Of 5" (which cannot be resolved without knowing the
    referenced set, so they're marked unresolvable rather than guessed at).
    """
    if is_blank(raw):
        return Load(weight=None, unit=default_unit, raw="" if raw is None else str(raw))

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
        if value <= 0:
            return Load(weight=None, unit=default_unit, raw=str(raw))
        return Load(weight=value, unit=default_unit, raw=str(raw))

    text = str(raw).strip()
    low = text.lower()

    if low in BODYWEIGHT_TOKENS:
        return Load(weight=0.0, unit=default_unit, bodyweight=True, raw=text)

    # Relative prescriptions: "-10% Off Top Set Of 5", "80% of 1RM".
    # These describe a plan, not a performance.
    if "%" in text and not re.fullmatch(r"[\d.]+\s*%?", text):
        return Load(weight=None, unit=default_unit, raw=text, resolvable=False)

    # "95 / 206" — the same load in kg and lb. Take the smaller as kg; the
    # ratio confirms it (1 kg ≈ 2.2 lb) rather than assuming column order.
    pair = re.fullmatch(r"\s*([\d.]+)\s*/\s*([\d.]+)\s*", text)
    if pair:
        a, b = float(pair.group(1)), float(pair.group(2))
        lo, hi = min(a, b), max(a, b)
        if lo > 0 and 2.0 <= hi / lo <= 2.4:
            return Load(weight=lo, unit="kg", raw=text)
        # Not a unit pair — probably "sets / reps" or similar. Don't guess.
        return Load(weight=None, unit=default_unit, raw=text, resolvable=False)

    # Explicit unit suffix.
    m = re.fullmatch(r"\s*([\d,]*\.?\d+)\s*(kg|kgs|lb|lbs|pounds?)\s*", text, re.I)
    if m:
        unit = "lb" if m.group(2).lower().startswith(("lb", "pound")) else "kg"
        try:
            return Load(weight=float(m.group(1).replace(",", "")), unit=unit, raw=text)
        except ValueError:
            pass

    # Bare number, possibly with thousands separators.
    m = re.fullmatch(r"\s*([\d,]*\.?\d+)\s*", text)
    if m:
        try:
            return Load(weight=float(m.group(1).replace(",", "")),
                        unit=default_unit, raw=text)
        except ValueError:
            pass

    return Load(weight=None, unit=default_unit, raw=text, resolvable=False)


@dataclass
class Reps:
    count: Optional[int]
    amrap: bool = False
    raw: str = ""
    # True when the cell was a range ("8-10"); count holds the lower bound,
    # since claiming the top of a range as achieved would inflate PRs.
    is_range: bool = False


def parse_reps(raw) -> Reps:
    """Parse a reps cell: a number, a range, or AMRAP."""
    if is_blank(raw):
        return Reps(count=None, raw="" if raw is None else str(raw))

    # Spreadsheets store whole numbers as floats, so a reps cell arrives as
    # 6.0 and str() makes it "6.0" — which an integer regex rejects. Handle the
    # numeric type directly rather than round-tripping through text.
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
        # Negative values are formula artefacts (the sheets contain -0.15 in
        # RPE-adjacent columns), not rep counts.
        if value <= 0:
            return Reps(count=None, raw=str(raw))
        return Reps(count=int(round(value)), raw=str(raw))

    text = str(raw).strip()
    low = text.lower()

    if low in AMRAP_TOKENS or "amrap" in low:
        return Reps(count=None, amrap=True, raw=text)

    # A duration, not a rep count: "45-60 Seconds", "30 Seconds Holds".
    if re.search(r"\b(sec|second|min|minute)", low):
        return Reps(count=None, raw=text)

    # A range like "10-12" or "8 - 10". Take the LOWER bound: the sheet says
    # somewhere in this range was done, and assuming the top would invent PRs.
    m = re.fullmatch(r"\s*(\d+)\s*[-–—]\s*(\d+)\s*", text)
    if m:
        return Reps(count=int(m.group(1)), raw=text, is_range=True)

    m = re.fullmatch(r"\s*(\d+)\s*", text)
    if m:
        return Reps(count=int(m.group(1)), raw=text)

    return Reps(count=None, raw=text)


@dataclass
class Rpe:
    value: Optional[float]
    raw: str = ""
    is_cap: bool = False


def parse_rpe(raw) -> Rpe:
    """Parse RPE: "8", "RPE 8", "RPE 7-8", "RPE 6 Cap"."""
    if is_blank(raw):
        return Rpe(value=None, raw="" if raw is None else str(raw))

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
        # RPE is 1-10; anything outside that (notably the -0.15 seen in the
        # real sheets) is a formula artefact rather than a rating.
        return Rpe(value=value if 0 < value <= 10 else None, raw=str(raw))

    text = str(raw).strip()
    low = text.lower()
    is_cap = "cap" in low

    numbers = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
    numbers = [n for n in numbers if 0 < n <= 10]
    if not numbers:
        return Rpe(value=None, raw=text, is_cap=is_cap)
    # A range averages; a cap is its own ceiling.
    value = sum(numbers) / len(numbers) if len(numbers) > 1 else numbers[0]
    return Rpe(value=round(value, 1), raw=text, is_cap=is_cap)


def parse_provided_1rm(raw) -> Optional[float]:
    """Parse a sheet's own 1RM column.

    Zero is treated as absent, not as a real value: the "ES" sheet writes 0 in
    `Daily E1RM` for rows that haven't been filled in, and a 0 would otherwise
    drag every average and chart down.
    """
    if is_blank(raw):
        return None
    try:
        value = float(str(raw).strip().replace(",", ""))
    except ValueError:
        return None
    if value <= 0:
        return None
    # Same typo guard as parse_load. The column carries no unit, so use the
    # looser lb bound rather than risk discarding a real 700 lb e1RM.
    return None if value > IMPLAUSIBLE_LB else value


# Rows that look like data but aren't. Matching is deliberately conservative:
# wrongly skipping a real set loses training history, so each pattern here
# corresponds to something actually seen in the supplied files.
NON_DATA_PATTERNS = (
    r'click the "\+" sign',        # template instruction
    r"^metrics$",                   # weekly summary block, not performed sets
    r"^main movements$",
    r"^accessories$",
    r"^mandatory warm-?ups$",
    r"^week \d+$",
    r"^day \d+",
    r"^(mon|tues|wednes|thurs|fri|satur|sun)day$",
    r"^(type|exercise|load|sets|reps|notes)$",   # header echoes
    # Metric columns that sit to the right of the exercise list and bleed into
    # a week block when the stride overshoots.
    r"^(total|central|peripheral) stress$",
    r"^(leg|push|pull) soreness$",
    r"soreness$", r"^tiredness$", r"^motivation", r"^percieved", r"^perceived",
    r"^sum$", r"^\^$", r"^stress index",
)


def is_non_data_row(first_cell) -> bool:
    """Is this row a header, section label or template instruction?"""
    if first_cell is None:
        return True
    text = str(first_cell).strip().lower()
    if not text:
        return True
    return any(re.search(p, text) for p in NON_DATA_PATTERNS)


def looks_performed(load: Load, reps: Reps, provided_1rm: Optional[float]) -> bool:
    """Was this set actually done, as opposed to merely prescribed?

    The sheets carry planned rows with a prescription but no actual load. Those
    are intentions, and counting them as performed would invent training that
    never happened — the most damaging possible error in a progress tracker.
    """
    if load.bodyweight and reps.count:
        return True
    if load.weight is not None and load.weight > 0 and (reps.count or reps.amrap):
        return True
    # A filled-in 1RM implies the set happened even if the load cell is odd.
    return provided_1rm is not None
