"""Estimated 1RM formulae, and identifying which one a sheet already used.

Two jobs here:

1. Estimate a 1RM from a set (weight x reps), under a formula the user chooses.
2. When a sheet ALREADY has a 1RM column, work out which formula produced it,
   so its numbers can be reproduced rather than contradicted.

(2) matters more than it looks. If a sheet says 142.5 and the app recomputes
147.0 under a different formula, every chart built from mixed sources develops
a silent step change at the point the sources switch. Fitting the sheet's own
formula keeps history continuous; showing both keeps it honest.

All formulae take (weight, reps) and return an estimated single. At reps == 1
every one of them must return the weight unchanged — a single IS the 1RM, and a
formula that disagrees is misconfigured.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Tuple

# Above roughly 12 reps every one of these becomes unreliable — they were fitted
# on low-rep work. Estimates are still returned (a 15-rep set is real data) but
# flagged so the UI can present them with less confidence.
RELIABLE_REP_CEILING = 12


def epley(weight: float, reps: int) -> float:
    """Most common; tends to read high at higher reps."""
    return weight if reps <= 1 else weight * (1 + reps / 30.0)


def brzycki(weight: float, reps: int) -> float:
    """Popular alternative; reads lower than Epley past ~5 reps.

    Undefined at 37 reps (the denominator hits zero), so it's clamped well
    before that.
    """
    if reps <= 1:
        return weight
    reps = min(reps, 36)
    return weight * 36.0 / (37.0 - reps)


def lombardi(weight: float, reps: int) -> float:
    return weight if reps <= 1 else weight * reps ** 0.10


def oconner(weight: float, reps: int) -> float:
    return weight if reps <= 1 else weight * (1 + reps / 40.0)


def wathan(weight: float, reps: int) -> float:
    if reps <= 1:
        return weight
    return 100.0 * weight / (48.8 + 53.8 * pow(2.71828182845905, -0.075 * reps))


def mayhew(weight: float, reps: int) -> float:
    if reps <= 1:
        return weight
    return 100.0 * weight / (52.2 + 41.9 * pow(2.71828182845905, -0.055 * reps))


FORMULAE: Dict[str, Callable[[float, int], float]] = {
    "epley": epley,
    "brzycki": brzycki,
    "lombardi": lombardi,
    "oconner": oconner,
    "wathan": wathan,
    "mayhew": mayhew,
}

DEFAULT_FORMULA = "epley"


def estimate(weight: float, reps: int, formula: str = DEFAULT_FORMULA) -> float:
    """Estimated 1RM for a set. Raises on an unknown formula rather than
    silently falling back — a wrong formula quietly skews every chart."""
    try:
        fn = FORMULAE[formula]
    except KeyError:
        raise ValueError(
            f"Unknown 1RM formula {formula!r}. Known: {', '.join(sorted(FORMULAE))}"
        ) from None
    if weight <= 0 or reps <= 0:
        return 0.0
    return round(fn(float(weight), int(reps)), 2)


def is_reliable(reps: int) -> bool:
    return 0 < reps <= RELIABLE_REP_CEILING


@dataclass
class FormulaFit:
    """How well a formula reproduces the 1RMs a sheet already contains."""
    formula: str
    mean_abs_error: float
    max_abs_error: float
    samples: int

    @property
    def is_match(self) -> bool:
        # Sheets round, and some round hard (to 2.5kg plates). Within 1% mean
        # and 2.5% worst-case is "this is the same formula, rounded".
        return self.mean_abs_error <= 1.0 and self.max_abs_error <= 2.5


def fit_formula(samples: Iterable[Tuple[float, int, float]]) -> List[FormulaFit]:
    """Rank formulae by how closely they reproduce provided 1RMs.

    `samples` is (weight, reps, provided_1rm). Errors are relative (percent), so
    a heavy squat and a light curl contribute comparably instead of the squat
    dominating.

    Sets at 1 rep are skipped: every formula returns the weight unchanged there,
    so they discriminate nothing and would flatter all candidates equally.
    """
    usable = [(w, r, p) for (w, r, p) in samples if w > 0 and r > 1 and p > 0]
    if not usable:
        return []

    fits: List[FormulaFit] = []
    for name, fn in FORMULAE.items():
        errors = []
        for weight, reps, provided in usable:
            predicted = fn(float(weight), int(reps))
            errors.append(abs(predicted - provided) / provided * 100.0)
        fits.append(
            FormulaFit(
                formula=name,
                mean_abs_error=round(sum(errors) / len(errors), 3),
                max_abs_error=round(max(errors), 3),
                samples=len(usable),
            )
        )
    fits.sort(key=lambda f: (f.mean_abs_error, f.max_abs_error))
    return fits


def detect_formula(samples: Iterable[Tuple[float, int, float]]) -> Optional[str]:
    """The formula a sheet appears to have used, or None if nothing fits.

    Returning None is a real answer: the column might be a hand-entered tested
    max, or a formula not in this list. Guessing in that case would misattribute
    the user's own numbers.
    """
    fits = fit_formula(samples)
    if not fits:
        return None
    best = fits[0]
    return best.formula if best.is_match else None
