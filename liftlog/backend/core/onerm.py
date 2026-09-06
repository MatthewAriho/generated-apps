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


# ── RPE / RIR-based estimation ──────────────────────────────────────────────
# Discovered from the user's own "ES" workbook: its `Daily E1RM` column cannot
# be reproduced by ANY rep-count formula (best fit ~6% mean error, which is far
# too loose to be a match). Grouping its rows by (reps, actual RPE) shows a
# clean monotonic relationship instead — higher RPE at the same reps implies a
# higher %1RM, with very little spread. That's an RPE chart, the standard tool
# in modern powerlifting programming.
#
# This matters because RPE-based estimation uses information the rep formulae
# throw away: how hard the set actually felt. 100kg x 5 @7 and 100kg x 5 @10
# imply very different maxes, and Epley calls them identical.
#
# Values are the widely-used Reps-In-Reserve chart (RPE 10 = 0 RIR). Indexed
# [rpe_key][reps] -> fraction of 1RM.
RPE_CHART = {
    10.0: {1: 1.000, 2: 0.955, 3: 0.922, 4: 0.892, 5: 0.863, 6: 0.837,
           7: 0.811, 8: 0.786, 9: 0.762, 10: 0.739, 11: 0.707, 12: 0.680},
    9.5:  {1: 0.978, 2: 0.939, 3: 0.907, 4: 0.878, 5: 0.850, 6: 0.824,
           7: 0.799, 8: 0.774, 9: 0.751, 10: 0.723, 11: 0.694, 12: 0.667},
    9.0:  {1: 0.955, 2: 0.922, 3: 0.892, 4: 0.863, 5: 0.837, 6: 0.811,
           7: 0.786, 8: 0.762, 9: 0.739, 10: 0.707, 11: 0.680, 12: 0.653},
    8.5:  {1: 0.939, 2: 0.907, 3: 0.878, 4: 0.850, 5: 0.824, 6: 0.799,
           7: 0.774, 8: 0.751, 9: 0.723, 10: 0.694, 11: 0.667, 12: 0.640},
    8.0:  {1: 0.922, 2: 0.892, 3: 0.863, 4: 0.837, 5: 0.811, 6: 0.786,
           7: 0.762, 8: 0.739, 9: 0.707, 10: 0.680, 11: 0.653, 12: 0.626},
    7.5:  {1: 0.907, 2: 0.878, 3: 0.850, 4: 0.824, 5: 0.799, 6: 0.774,
           7: 0.751, 8: 0.723, 9: 0.694, 10: 0.667, 11: 0.640, 12: 0.613},
    7.0:  {1: 0.892, 2: 0.863, 3: 0.837, 4: 0.811, 5: 0.786, 6: 0.762,
           7: 0.739, 8: 0.707, 9: 0.680, 10: 0.653, 11: 0.626, 12: 0.599},
    6.5:  {1: 0.878, 2: 0.850, 3: 0.824, 4: 0.799, 5: 0.774, 6: 0.751,
           7: 0.723, 8: 0.694, 9: 0.667, 10: 0.640, 11: 0.613, 12: 0.586},
    6.0:  {1: 0.863, 2: 0.837, 3: 0.811, 4: 0.786, 5: 0.762, 6: 0.739,
           7: 0.707, 8: 0.680, 9: 0.653, 10: 0.626, 11: 0.599, 12: 0.572},
}

RPE_FORMULA = "rpe"


def estimate_from_rpe(weight: float, reps: int, rpe: float) -> Optional[float]:
    """Estimated 1RM from load, reps and RPE.

    Returns None rather than guessing when the set falls outside the chart —
    an unrecorded RPE or a 20-rep set has no defensible entry, and inventing
    one would put a fabricated number on a progress chart.
    """
    if weight <= 0 or reps <= 0 or rpe is None:
        return None
    # RPE is charted in half-point steps; anything lower than 6 is too easy to
    # say anything useful about a maximum.
    key = round(float(rpe) * 2) / 2
    if key < 6.0 or key > 10.0:
        return None
    row = RPE_CHART.get(key)
    if not row:
        return None
    pct = row.get(int(reps))
    if not pct:
        return None
    return round(weight / pct, 2)


def estimate_best(
    weight: float,
    reps: int,
    rpe: Optional[float] = None,
    formula: str = DEFAULT_FORMULA,
) -> Tuple[float, str]:
    """Best available estimate, preferring RPE when it's recorded.

    Returns (value, method) so the UI can say which was used. RPE wins because
    it knows how hard the set was; a rep formula has to assume every set was
    taken to failure, which inflates estimates from back-off work.
    """
    if rpe is not None:
        from_rpe = estimate_from_rpe(weight, reps, rpe)
        if from_rpe is not None:
            return from_rpe, RPE_FORMULA
    return estimate(weight, reps, formula), formula
