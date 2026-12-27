"""An interval session: what it's made of, and when everything in it happens."""
from __future__ import annotations

# kind -> (what the screen says, what the voice says)
KINDS = {
    "warmup": ("Warm up", "Warm up"),
    "fast": ("Run fast", "Run fast"),
    "easy": ("Run easy", "Run easy"),
    "walk": ("Walk", "Walk"),
    "rest": ("Rest", "Rest"),
    "cooldown": ("Cool down", "Cool down"),
}
IN_REPEAT = ["fast", "easy", "walk", "rest"]
HARD = "fast"

# The lengths the + and - buttons step through. Each has a recording in cues/.
LENGTHS = [*range(10, 60, 5), *range(60, 300, 15), *range(300, 900, 30), *range(900, 5401, 60)]
MAX_REPEATS, MAX_STEPS, MAX_TOTAL = 40, 6, 4 * 3600

COUNTDOWN = 3       # beeps before a change
VOICE_AFTER = 0.7   # seconds after the change that the voice starts
TAIL = 4            # sound after the end, for "All done"

EXAMPLE = {"warmup": 300, "repeats": 8, "steps": [{"kind": "fast", "seconds": 60}, {"kind": "walk", "seconds": 90}],
           "cooldown": 300}

ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def words(n: int) -> str:
    return ONES[n] if n < 20 else TENS[n // 10] + (f"-{ONES[n % 10]}" if n % 10 else "")


def say_length(s: int) -> str:
    m, rest = divmod(s, 60)
    if not m:
        return f"{words(rest)} seconds"
    if not rest:
        return "one minute" if m == 1 else f"{words(m)} minutes"
    return f"{words(m)} {words(rest)}"


def clock(s: float) -> str:
    s = int(round(s))
    h, m = s // 3600, s // 60 % 60
    return f"{h}:{m:02d}:{s % 60:02d}" if h else f"{m}:{s % 60:02d}"


def short(s: int) -> str:
    """60 -> "1 min", 90 -> "1:30", 45 -> "45 s"."""
    return f"{s} s" if s < 60 else f"{s // 60} min" if s % 60 == 0 else clock(s)


def check(plan: dict) -> dict:
    """A plan as saved: known kinds and lengths only. Raises ValueError in plain words."""
    def length(v, name, optional=False):
        if optional and v in (0, None):
            return 0
        if isinstance(v, bool) or v not in LENGTHS:
            raise ValueError(f"{name} can’t be that long.")
        return int(v)

    steps = plan.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise ValueError(f"The repeated part needs 1 to {MAX_STEPS} steps.")
    clean = []
    for s in steps:
        if not isinstance(s, dict) or s.get("kind") not in IN_REPEAT:
            raise ValueError("One of the steps isn’t something the timer knows.")
        clean.append({"kind": s["kind"], "seconds": length(s.get("seconds"), KINDS[s["kind"]][0])})
    repeats = plan.get("repeats")
    if isinstance(repeats, bool) or not isinstance(repeats, int) or not 1 <= repeats <= MAX_REPEATS:
        raise ValueError(f"Repeats must be 1 to {MAX_REPEATS}.")
    out = {"warmup": length(plan.get("warmup"), "The warm-up", True), "repeats": repeats, "steps": clean,
           "cooldown": length(plan.get("cooldown"), "The cool-down", True)}
    if total(out) > MAX_TOTAL:
        raise ValueError("That’s over four hours. Make it shorter.")
    return out


def total(plan: dict) -> int:
    return plan["warmup"] + plan["repeats"] * sum(s["seconds"] for s in plan["steps"]) + plan["cooldown"]


def title(plan: dict) -> str:
    """"8 × 1 min fast": the repeats and the part that matters."""
    main = next((s for s in plan["steps"] if s["kind"] == HARD), plan["steps"][0])
    word = {"fast": "fast", "easy": "easy", "walk": "walk", "rest": "rest"}[main["kind"]]
    return f"{plan['repeats']} × {short(main['seconds'])} {word}"


def describe(plan: dict) -> str:
    doing = {"fast": "fast", "easy": "easy", "walk": "walking", "rest": "resting"}
    inner = " and ".join(f"{short(s['seconds'])} {doing[s['kind']]}" for s in plan["steps"])
    n = plan["repeats"]
    parts = [f"{short(plan['warmup'])} warm-up"] if plan["warmup"] else []
    parts.append(inner + (f", {n} times" if n > 1 else ""))
    if plan["cooldown"]:
        parts.append(f"{short(plan['cooldown'])} cool-down")
    return ", ".join(parts)


def timeline(plan: dict) -> list[dict]:
    """Every part in order, with when it starts and what the screen says."""
    parts, at = [], 0

    def add(kind, seconds, rep=0):
        nonlocal at
        if seconds:
            parts.append({"kind": kind, "word": KINDS[kind][0], "start": at, "seconds": seconds, "rep": rep,
                          "hard": kind == HARD})
            at += seconds

    add("warmup", plan["warmup"])
    for rep in range(1, plan["repeats"] + 1):
        for s in plan["steps"]:
            add(s["kind"], s["seconds"], rep)
    add("cooldown", plan["cooldown"])
    for p, nxt in zip(parts, parts[1:] + [None]):
        p["next"] = f"Then {nxt['word'].lower()} for {clock(nxt['seconds'])}" if nxt else "Then you’re done"
        p["where"] = f"{p['rep']} of {plan['repeats']}" if p["rep"] and plan["repeats"] > 1 else ""
    return parts


def cues(plan: dict, beeps: bool, voice: bool) -> list[dict]:
    """What is heard and when: file names from cues/, in seconds from the start."""
    parts, out = timeline(plan), []
    end = total(plan)
    last = plan["repeats"] if plan["repeats"] > 1 else -1
    seen_last = False
    for p in parts:
        at = p["start"]
        if beeps:
            if at:
                out += [{"at": at - n, "play": ["beep"]} for n in range(COUNTDOWN, 0, -1)]
            out.append({"at": at, "play": ["beep-go"]})
        if voice:
            say = [p["kind"], f"for-{p['seconds']}"]
            if p["rep"] == last and not seen_last:
                say, seen_last = ["last"] + say, True
            out.append({"at": at + VOICE_AFTER, "play": say})
    if beeps:
        out += [{"at": end - n, "play": ["beep"]} for n in range(COUNTDOWN, 0, -1)] + [{"at": end, "play": ["beep-go"]}]
    if voice:
        out.append({"at": end + VOICE_AFTER, "play": ["done"]})
    return out


def view(row: dict) -> dict:
    """A saved session as the screens show it."""
    plan = row["plan"]
    parts = timeline(plan)
    hard = sum(p["seconds"] for p in parts if p["hard"])
    return {"id": row.get("id"), "title": row.get("name") or title(plan), "name": row.get("name") or "",
            "plan": plan, "about": describe(plan), "seconds": total(plan), "length": length_words(total(plan)),
            "hard": f"{length_words(hard)} hard" if hard else "no hard parts",
            "parts": [[p["seconds"], int(p["hard"])] for p in parts]}


def length_words(s: int) -> str:
    if s < 60:
        return f"{s} s"
    m, rest = divmod(s, 60)
    if rest:
        return clock(s) if m >= 60 else f"{clock(s)} min"
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min" if m % 60 else f"{m // 60} h"
