"""Recognising when two exercise names mean the same lift.

The two workbooks name the same movement several ways — "Competition Bench"
(226 sets), "Comp. Bench" (45) and "Comp. Bench Press" (15) are one lift split
three ways, which fragments PRs and makes progression charts lie by omission.

The hard part is NOT merging. These look similar and are different lifts:

    Competition Squat          vs  Beltless Comp. Squats
    Competition Squat          vs  Competition Safety Squat Bar Squat
    Competition Bench          vs  Comp Grip Touch & Go Bench
    2 Count Pause Bench        vs  3 Count Pause Bench
    Hyperextensions            vs  45° Hyperextensions
    Tempo Bench                vs  5:3:0 Tempo Bench

Over-merging is worse than under-merging: a beltless squat folded into the
competition squat would invent a PR the lifter never hit under competition
conditions. So the rule is deliberately conservative — expand abbreviations and
normalise plurals and punctuation, then require an EXACT match on the result.
Every qualifier (beltless, tempo digits, pause counts, bar type, grip, angle)
survives normalisation and therefore keeps the lifts apart.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

# Abbreviations seen in the real sheets. Expansion happens on whole words only,
# so "comp" in "compound" is untouched.
ABBREVIATIONS: Dict[str, str] = {
    "comp": "competition",
    "db": "dumbbell",
    "bb": "barbell",
    "ohp": "overhead press",
    "rdl": "romanian deadlift",
    "sldl": "stiff leg deadlift",
    "gm": "good morning",
    "ssb": "safety squat bar",
    "bw": "bodyweight",
    "lat": "lat",
    "tng": "touch and go",
}

# Plural -> singular for head nouns only. A blanket "strip trailing s" would
# mangle "press" and "hyperextensions".
PLURALS: Dict[str, str] = {
    "squats": "squat",
    "deadlifts": "deadlift",
    "benches": "bench",
    "presses": "press",
    "rows": "row",
    "curls": "curl",
    "raises": "raise",
    "extensions": "extension",
    "pulldowns": "pulldown",
    "pullups": "pullup",
    "chinups": "chinup",
    "dips": "dip",
    "lunges": "lunge",
    "flyes": "fly",
    "flys": "fly",
    "pushdowns": "pushdown",
    "shrugs": "shrug",
    "hyperextensions": "hyperextension",
    "pullovers": "pullover",
    "kickbacks": "kickback",
}

# "Bench press" and "bench" are the same movement in these sheets; every other
# "<x> press" is its own lift, so this is a single explicit phrase rule rather
# than a general one.
PHRASE_RULES = [
    (re.compile(r"\bbench press\b"), "bench"),
    (re.compile(r"\btouch & go\b"), "touch and go"),
    # Compounds the sheets write both ways ("Lat-Pull-Downs" / "Lat-Pulldowns").
    # Joining them is safe: no lift is distinguished by this spacing alone.
    (re.compile(r"\bpull downs?\b"), "pulldown"),
    (re.compile(r"\bpull ups?\b"), "pullup"),
    (re.compile(r"\bchin ups?\b"), "chinup"),
    (re.compile(r"\bpush downs?\b"), "pushdown"),
    (re.compile(r"\bpush ups?\b"), "pushup"),
    (re.compile(r"\bsit ups?\b"), "situp"),
    (re.compile(r"\bstep ups?\b"), "stepup"),
]


def normalise(name: str) -> str:
    """Canonical comparison form of an exercise name.

    Keeps every qualifier and every digit — those are what distinguish
    "2 Count Pause Bench" from "3 Count Pause Bench".
    """
    text = (name or "").lower().strip()
    # Degree signs, punctuation and separators become spaces; digits stay.
    text = re.sub(r"[°º]", " degree ", text)
    text = re.sub(r"[^a-z0-9:]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    words = [ABBREVIATIONS.get(w, w) for w in text.split(" ") if w]
    words = [PLURALS.get(w, w) for w in words]
    text = " ".join(words)

    for pattern, replacement in PHRASE_RULES:
        text = pattern.sub(replacement, text)
    return re.sub(r"\s+", " ", text).strip()


# ── the three competition lifts ─────────────────────────────────────────────
#
# Matched by EXACT normalised form. Anything carrying an extra qualifier falls
# through and stays its own exercise, which is the safe direction.

SQUAT = "Competition Squat"
BENCH = "Competition Bench"
DEADLIFT = "Competition Deadlift"

PRIMARY_LIFTS = (SQUAT, BENCH, DEADLIFT)

_PRIMARY_ALIASES: Dict[str, str] = {
    "competition squat": SQUAT,
    "competition back squat": SQUAT,
    "competition bench": BENCH,
    "competition bench press": BENCH,   # normalise() already folds this to bench
    "competition deadlift": DEADLIFT,
}

# Group each primary lift belongs to, for the movement-group breakdowns.
PRIMARY_GROUP = {SQUAT: "squat", BENCH: "bench", DEADLIFT: "deadlift"}


def primary_lift(name: str) -> Optional[str]:
    """The competition lift this name IS, or None.

    None for every variation — beltless, SSB, tempo, pause, touch-and-go — since
    those are trained deliberately as different lifts and their bests are not
    competition bests.
    """
    return _PRIMARY_ALIASES.get(normalise(name))


def canonical_name(name: str, seen: Optional[Dict[str, str]] = None) -> str:
    """Display name for a lift, merging aliases of the same movement.

    Primary lifts get their canonical spelling. Everything else keeps the first
    spelling encountered for its normalised key, so "Lat-Pull-Downs" and
    "Lat-Pulldowns" become one exercise under whichever appeared first rather
    than an invented name.
    """
    lift = primary_lift(name)
    if lift:
        return lift
    key = normalise(name)
    if not key:
        return (name or "").strip()
    if seen is None:
        return (name or "").strip()
    return seen.setdefault(key, (name or "").strip())


def merge_aliases(names: List[str]) -> Dict[str, str]:
    """Map every raw name to its canonical name.

    The winner for a non-primary group is the spelling used most often, so the
    app shows the name the user actually types rather than a rare variant.
    """
    by_key: Dict[str, List[str]] = {}
    for name in names:
        by_key.setdefault(normalise(name), []).append(name)

    mapping: Dict[str, str] = {}
    for key, group in by_key.items():
        lift = _PRIMARY_ALIASES.get(key)
        if lift:
            winner = lift
        else:
            # Most frequent spelling; ties broken alphabetically so the result
            # is deterministic across runs.
            counts: Dict[str, int] = {}
            for raw in group:
                counts[raw.strip()] = counts.get(raw.strip(), 0) + 1
            winner = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        for raw in group:
            mapping[raw] = winner
    return mapping
