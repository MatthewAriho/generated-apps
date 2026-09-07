"""Normalised training data.

Everything ingested from a sheet — whatever its original shape — becomes these
types. Keeping the analysis layer downstream of one normal form is what lets
wildly different sheet layouts be compared at all.

Weight is stored as a float in a single unit per set. Mixing kg and lb silently
is the single most damaging thing an app like this can do, so the unit travels
with the set rather than being assumed globally.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

Unit = str  # "kg" | "lb"

LB_PER_KG = 2.2046226218


def to_kg(weight: float, unit: Unit) -> float:
    return weight / LB_PER_KG if unit == "lb" else weight


def from_kg(weight_kg: float, unit: Unit) -> float:
    return weight_kg * LB_PER_KG if unit == "lb" else weight_kg


def convert(weight: float, unit: Unit, target: Unit) -> float:
    return from_kg(to_kg(weight, unit), target)

# Movement groups, powerlifting-centric per the brief. Order matters: the
# competition lifts come first in every breakdown.
MOVEMENT_GROUPS = [
    "squat",
    "bench",
    "deadlift",
    "back",
    "shoulders",
    "triceps",
    "biceps",
    "legs_accessory",
    "core",
    "other",
]


@dataclass
class Attachment:
    """A video (or image) stored on the NAS.

    v1 only defines the shape — nothing uploads yet. It's here because
    retrofitting an attachment relation later means migrating every stored set,
    whereas a nullable list costs nothing now.

    Files live under {DATA_PATH}/media/ and are referenced by a generated id,
    never by original filename: phone exports collide constantly (IMG_0042.mov)
    and a user-supplied name in a path is a traversal risk.

    Deliberately attachable to EITHER a set or a session, per how recording
    actually happens — a top single gets filmed individually, but a whole
    session often gets one batch upload.
    """
    id: str
    filename: str          # original name, for display only
    stored_path: str       # relative to the media root
    content_type: str
    size_bytes: int
    created_at: Optional[date] = None
    # Exactly one of these should be set.
    set_id: Optional[str] = None
    session_date: Optional[date] = None
    exercise: Optional[str] = None
    notes: Optional[str] = None


@dataclass
class WorkSet:
    """One performed set."""
    exercise: str
    date: date
    weight: float
    reps: int
    unit: Unit = "kg"
    rpe: Optional[float] = None
    # 1RM as written in the sheet, if it had one. Kept distinct from anything
    # the app computes so the two can be shown side by side.
    provided_1rm: Optional[float] = None
    mesocycle: Optional[str] = None
    week: Optional[int] = None
    # True when the date was derived from block/week ordering rather than read
    # from the sheet — the UI must not present it as a real calendar date.
    date_is_estimated: bool = False
    is_warmup: bool = False
    notes: Optional[str] = None
    source_sheet: Optional[str] = None
    source_tab: Optional[str] = None
    source_row: Optional[int] = None
    # Stable identity for this set, independent of its row position — sheet rows
    # renumber when anything is inserted above them. Also what an attachment
    # points at. See SYNC.md.
    set_id: Optional[str] = None
    attachments: List[str] = field(default_factory=list)

    @property
    def weight_kg(self) -> float:
        """Canonical weight, for comparing sets across sheets.

        PRs and progression rank sets against each other, so they must not
        compare a number in pounds with a number in kilos. `weight`/`unit` keep
        what the sheet actually said, for display; every comparison goes through
        this.
        """
        return to_kg(self.weight, self.unit)

    def display_weight(self, unit: Unit) -> float:
        return round(convert(self.weight, self.unit, unit), 1)

    @property
    def volume(self) -> float:
        return self.weight * self.reps


@dataclass
class PersonalRecord:
    """Best set at a given rep count, with the date it happened."""
    exercise: str
    reps: int
    weight: float
    unit: Unit
    achieved_on: date
    estimated_1rm: float
    mesocycle: Optional[str] = None
    # Previous best at this rep count, so the UI can show the delta.
    previous_weight: Optional[float] = None
    previous_on: Optional[date] = None

    @property
    def improvement(self) -> Optional[float]:
        if self.previous_weight is None:
            return None
        return round(self.weight - self.previous_weight, 2)


@dataclass
class Mesocycle:
    """A training block. Identified by sheet/tab name in v1."""
    name: str
    start: Optional[date] = None
    end: Optional[date] = None
    source_sheet: Optional[str] = None

    def contains(self, when: date) -> bool:
        if self.start and when < self.start:
            return False
        if self.end and when > self.end:
            return False
        return True


@dataclass
class ExerciseBreakdown:
    """Set counts for one exercise within a block."""
    exercise: str
    group: str
    sets: int
    working_sets: int
    total_reps: int
    total_volume: float
    sessions: int


@dataclass
class MesocycleBreakdown:
    mesocycle: str
    start: Optional[date]
    end: Optional[date]
    by_group: Dict[str, int] = field(default_factory=dict)
    exercises: List[ExerciseBreakdown] = field(default_factory=list)
    total_sets: int = 0
    total_working_sets: int = 0


@dataclass
class ProgressPoint:
    """One week on a progression chart."""
    week_start: date
    value: Optional[float]
    # True when nothing was logged and the previous value was carried forward.
    # The chart must be able to distinguish "flat because I trained the same"
    # from "flat because I wasn't here".
    carried: bool = False
    set_count: int = 0
    mesocycle: Optional[str] = None
