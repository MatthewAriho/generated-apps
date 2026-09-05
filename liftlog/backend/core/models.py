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
    is_warmup: bool = False
    notes: Optional[str] = None
    source_sheet: Optional[str] = None
    source_row: Optional[int] = None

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
