"""Which muscles an exercise works, and when two names are the same exercise."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache

SHORT = {"comp": "competition", "db": "dumbbell", "bb": "barbell", "ohp": "overhead press", "rdl": "romanian deadlift", "dl": "deadlift",
         "sldl": "stiff leg deadlift", "gm": "good morning", "ssb": "safety squat bar", "bw": "bodyweight", "tng": "touch and go",
         "conv": "conventional", "cg": "close grip", "pusdown": "pushdown", "hookyling": "hooklying", "flye": "fly", "flyes": "fly", "flys": "fly", "flies": "fly", "presses": "press", "crunches": "crunch", "lunges": "lunge"}
KEEP_S = ("press", "abs", "triceps", "biceps", "cross", "glutes", "lats", "hamstrings", "quads", "t")
JOIN = [(r"\b(\d+)ct\b", r"\1 count"), (r"\bbss( squat)?\b", "bulgarian split squat"), (r"\bbench press\b", "bench"), (r"\b(pull|push|chin|sit|step) (up|down)\b", r"\1\2"), (r"\bskull crusher\b", "skullcrusher")]


NAMES = {}  # names joined or split by hand: {name in small letters: key}. The store keeps them


def key(name) -> str:
    return NAMES.get(" ".join(name.lower().split())) or plain(name)


@lru_cache(4096)
def plain(name) -> str:
    """The same for "Lat pull-downs" and "Lat pulldown". Anything that makes a lift a
    different one (paused, close grip, 45°) stays, as LiftLog learned."""
    text = re.sub(r"[^a-z0-9]+", " ", name.lower().replace("°", " degree ").replace("&", " and "))
    words = [SHORT.get(w, w) for w in text.split()]
    words = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") and w not in KEEP_S else w for w in words]
    words = [SHORT.get(w, w) for w in words]  # "RDLs"
    text = " ".join(words)
    for a, b in JOIN:
        text = re.sub(a, b, text)
    return text


# First match wins, so the particular comes before the general.
# (words, mainly, also)
_RULES = [
    (r"tibial", ["calves"], []),
    (r"calf|calve", ["calves"], []),
    (r"leg curl|hamstring curl|nordic", ["hamstrings"], ["calves"]),
    (r"leg extension", ["quads"], []),
    (r"hip thrust|glute|abduct|pull through|clam", ["glutes"], ["hamstrings"]),
    (r"adduct", ["quads"], ["glutes"]),
    (r"good morning|romanian|stiff leg|straight leg|hyperextension|back extension", ["hamstrings", "glutes"], ["lower back"]),
    (r"deadlift", ["hamstrings", "glutes", "lower back"], ["quads", "upper back", "forearms"]),
    (r"squat|leg press|lunge|step ?up|hack", ["quads", "glutes"], ["hamstrings", "lower back"]),
    (r"leg raise|knee raise|plank|crunch|\bab\b|\babs\b|\bcore\b|pallof|dead bug|situp|wood ?chop|hollow", ["abs"], []),
    (r"dead hang|wrist|forearm|farmer|carry", ["forearms"], ["lats"]),
    (r"push ?up plus|serratus|wall slide", ["chest"], ["front shoulders"]),
    (r"face pull|rear delt|reverse .*fly|y raise|y t raise|pull apart", ["rear shoulders"], ["upper back"]),
    (r"skull|pushdown|tricep|overhead extension|close grip bench|jm press|kickback|\bdip\b", ["triceps"], ["chest", "front shoulders"]),
    (r"hammer curl|reverse curl", ["biceps", "forearms"], []),
    (r"curl", ["biceps"], ["forearms"]),
    (r"lateral|side raise|front raise|upright", ["front shoulders"], ["rear shoulders"]),
    (r"shrug", ["upper back"], ["forearms"]),
    (r"pulldown|pullup|chinup|pullover|\blat\b", ["lats"], ["biceps", "upper back"]),
    (r"\brow\b", ["upper back", "lats"], ["biceps", "rear shoulders"]),
    (r"bench|chest|\bfly\b|pec|press around|incline|pushup|floor press", ["chest"], ["front shoulders", "triceps"]),
    (r"dumbbell press|db press", ["chest"], ["front shoulders", "triceps"]),
    (r"press", ["front shoulders"], ["triceps", "upper back"]),
]
SMALL = re.compile(r"curl|raise|extension|fly|pushdown|face pull|plank|calf|abduct|adduct|crunch|slide|hang|pallof|bug|apart|kickback|shrug|tibial|around|plus")


def worked(name) -> tuple[list[str], list[str]]:
    k = plain(name)
    for words, main, also in _RULES:
        if re.search(words, k):
            return main, also
    return [], []


def big(name) -> bool:
    """One that needs a long rest."""
    return bool(worked(name)[0]) and not SMALL.search(plain(name))


def day(exercises) -> dict:
    """What a workout works, from [(name, sets)]: {"main": [...], "also": [...]}."""
    count = {}
    for name, n in exercises:
        main, also = worked(name)
        for m in main:
            count[m] = count.get(m, 0) + n
        for m in also:
            count[m] = count.get(m, 0) + n * .4
    order = sorted(count, key=lambda m: -count[m])
    # Mainly: worked directly, and at least half as much as the most worked.
    direct = {m for name, _ in exercises for m in worked(name)[0]}
    main = [m for m in order if m in direct and count[m] >= count[order[0]] / 2]
    return {"main": main, "also": [m for m in order if m not in main]}


# ── names that might be the same lift ──
_ALIKE = [(r"^(competition|back|barbell|flat) (squat|bench|deadlift)$", r"\2"), (r"\bhamstring curl\b", "leg curl"), (r"\bhyperextension\b", "back extension"), (r"\bmedium grip\b", "mid grip"), (r"\bbulgarian$", "bulgarian split squat"),
          (r"\b(chin|pull)up\b", "pullup"), (r"\beach arm\b|\b(lat|chest|barbell|bodyweight|bicep|tricep)s?\b", ""), (r"\s+", " ")]


def loose(k):
    for a, b in _ALIKE:
        k = re.sub(a, b, k)
    return sorted(k.split())


def alike(x, y) -> bool:
    """Could two lifts be one, spelt or said another way? From `loose`. Never when a number differs."""
    if x == y:
        return bool(x)
    if len(x) != len(y) or [w for w in x if w.isdigit()] != [w for w in y if w.isdigit()]:
        return False
    odd = set(x) ^ set(y)
    if len(odd) != 2:
        return False
    one, two = odd
    return min(len(one), len(two)) > 4 and SequenceMatcher(None, one, two).ratio() > .85
