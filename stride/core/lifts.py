"""Sets: how they're written, how they're planned, and what they say about strength."""
from __future__ import annotations

import math
import re

LB = 2.2046226218
UNITS = ("lb", "kg")
LIGHTER, CLIMB = .1, .07     # what "lighter" takes off, and each step up to a top set
STEP = {"lb": 5, "kg": 2.5}     # the smallest change worth suggesting
MOST = {"lb": 1400, "kg": 600}  # more than anyone has lifted: a typo

# How much of a one-rep max a set is, by RPE and reps. The same chart LiftLog uses.
_CHART = {
    10.0: [1, .955, .922, .892, .863, .837, .811, .786, .762, .739, .707, .680],
    9.5: [.978, .939, .907, .878, .850, .824, .799, .774, .751, .723, .694, .667],
    9.0: [.955, .922, .892, .863, .837, .811, .786, .762, .739, .707, .680, .653],
    8.5: [.939, .907, .878, .850, .824, .799, .774, .751, .723, .694, .667, .640],
    8.0: [.922, .892, .863, .837, .811, .786, .762, .739, .707, .680, .653, .626],
    7.5: [.907, .878, .850, .824, .799, .774, .751, .723, .694, .667, .640, .613],
    7.0: [.892, .863, .837, .811, .786, .762, .739, .707, .680, .653, .626, .599],
    6.5: [.878, .850, .824, .799, .774, .751, .723, .694, .667, .640, .613, .586],
    6.0: [.863, .837, .811, .786, .762, .739, .707, .680, .653, .626, .599, .572]}


def convert(w, unit, to):
    return w if unit == to else w * LB if to == "lb" else w / LB


def nearest(w, unit):
    """What can be loaded: to 5 lb or 2.5 kg."""
    step = STEP[unit]
    return max(step, round(w / step) * step)


def num(x) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def share(reps, rpe):
    """The part of a one-rep max that `reps` at `rpe` is, or None when it says nothing."""
    if not rpe or not 1 <= reps <= 12:
        return None
    low, high = (_CHART.get(math.floor(rpe * 2 + up) / 2) for up in (0, .999))  # 8.25 is halfway from 8 to 8.5
    return low[reps - 1] + (high[reps - 1] - low[reps - 1]) * (rpe * 2 % 1) if low and high else None


def one_rep_max(w, reps, rpe=None):
    """From RPE when there is one; without, as if the set was all you had (Epley)."""
    if not w or not reps or reps > 12:
        return None
    if rpe:
        part = share(reps, rpe)
        return w / part if part else None
    return w if reps == 1 else w * (1 + reps / 30)


# The ways to estimate a max: {key: (name, what it's like, how)}. RPE and reps is the default.
FORMULAE = {
    "rpe": ("RPE and reps", "Counts how hard it felt. Epley fills in when there’s no RPE.", None),
    "epley": ("Epley", "The most common. Reads high past 5 reps.", lambda w, r: w * (1 + r / 30)),
    "brzycki": ("Brzycki", "Reads lower than Epley up to 10 reps.", lambda w, r: w * 36 / (37 - r)),
    "lombardi": ("Lombardi", "Reads high for 2 or 3 reps, low past 6.", lambda w, r: w * r ** .1),
    "oconner": ("O’Conner", "Lower than Epley at every number of reps.", lambda w, r: w * (1 + r / 40)),
    "wathan": ("Wathan", "Between Brzycki and Epley for most sets.", lambda w, r: 100 * w / (48.8 + 53.8 * math.exp(-.075 * r))),
    "mayhew": ("Mayhew", "Made from bench press tests.", lambda w, r: 100 * w / (52.2 + 41.9 * math.exp(-.055 * r))),
}
FORMULA = ["rpe"]  # the one chosen in Settings. The store keeps it


def estimate(w, reps, rpe=None):
    """The max to show, by the chosen formula. What to put on the bar uses one_rep_max, as plans are written in RPE."""
    how = FORMULAE[FORMULA[0]][2]
    if not how:
        return one_rep_max(w, reps, rpe)
    if not w or not reps or reps > 12:
        return None
    return w if reps == 1 else how(w, reps)


# ── sets as written in notes: 255x5(8)/x5(9) ──
# Also "255x5x3" (three sets), "3x5x255", "255x5 @8" and "BWx10".
_SET = re.compile(r"^(?:(bw|body ?weight|\d+(?:\.\d+)?)?\s*(?:lbs?|kgs?)?\s*[x×*]\s*)?(\d+)(?:\s*[x×*]\s*(\d+(?:\.\d+)?)\s*(?:lbs?|kgs?)?)?\s*(?:\(([^)\s]{1,6})\)|@\s*(?:RPE\s*)?(\d+(?:\.\d+)?))?\s*[A-Za-z]?$", re.I)
_LINE = re.compile(r"^(.*?[A-Za-z).])\s*:?\s+((?:(?:bw|body ?weight|\d+(?:\.\d+)?)\s*(?:lbs?|kgs?)?\s*[x×*]\s*\d+|\d+\s*\(\d|\d+(?:\s*/\s*\d+)+).*)$", re.I)


def _parts(text):
    groups = re.split(r"\s+[-–]\s+", text.strip().strip("/"))
    return [[p.strip() for p in re.split(r"\s*[/,]\s*", g) if p.strip()] for g in groups]


def written(text) -> tuple[list[dict], list[tuple[str, int]]]:
    """(sets, [(what was written, which set)] to check). A set with no weight has the one before's. Raises ValueError."""
    sets, ask, w = [], [], None
    groups = _parts(text)
    for g, parts in enumerate(groups):
        for p in parts:
            m = _SET.match(p)
            if not m:
                raise ValueError(f"I couldn’t read “{p}”.")
            has_w, times, reps, body = re.search(r"[x×*]", p, re.I), 1, int(m[2]), bool(m[1]) and not m[1][0].isdigit()
            if m[3] and m[1] and not body and float(m[1]) <= 12 and float(m[3]) > 20:  # sets x reps x weight
                times, w = int(float(m[1])), float(m[3])
            else:
                times = min(20, int(float(m[3] or 1))) or 1
                w = None if body else float(m[1]) if m[1] else w
            rpe = None
            if m[4]:
                n = re.search(r"\d+(?:\.\d+)?", m[4])
                rpe = float(n[0]) if n and 0 < float(n[0]) <= 10 else None
                if not re.fullmatch(r"\s*(?:RPE\s*)?\d+(?:\.\d+)?\s*", m[4], re.I) or rpe is None:
                    ask.append((p, len(sets)))
            elif m[5] and 0 < float(m[5]) <= 10:
                rpe = float(m[5])
            sets += [{"w": w if has_w else None, "reps": reps, "rpe": rpe, "warm": len(groups) > 1 and g < len(groups) - 1} for _ in range(times)]
    heavy = max((s["w"] or 0 for s in sets), default=0)
    first = next((i for i, s in enumerate(sets) if s["rpe"]), None)
    climbing = len(sets) > 2 and all((a["w"] or 0) < (b["w"] or 0) for a, b in zip(sets, sets[1:]))
    for i, s in enumerate(sets):
        if len(groups) == 1 and s["w"]:
            # Building up: no RPE, and lighter than what it leads to.
            s["warm"] = s["w"] < heavy and i < first if first is not None else climbing and s["w"] < .85 * heavy
    return sets, ask


def is_log(text):
    """Is "Name 255x5(8)/x5" on this line? (name, sets) or None. "Curl 3x12" is a plan, not a set."""
    m = _LINE.match(text.strip())
    if not m:
        return None
    parts = [p for g in _parts(m[2]) for p in g]
    if not all(_SET.match(p) for p in parts):
        return None
    lead = re.match(r"(\d+(?:\.\d+)?)\s*(?:lbs?|kg)?\s*[x×*]", m[2], re.I)
    heavy = re.search(r"[x×*]\s*(\d+(?:\.\d+)?)\s*(?:lbs?|kgs?)?\s*$", parts[0], re.I)
    if len(parts) == 1 and lead and float(lead[1]) <= 12 and "(" not in m[2] and not (len(re.findall(r"[x×*]", parts[0], re.I)) == 2 and float(heavy[1]) > 20):
        return None
    return m[1].strip(), m[2]


def write(sets) -> str:
    """Sets back in the same shorthand."""
    out, w = [], None
    for s in sets:
        text = "" if s["w"] is None else ("x" if s["w"] == w else f"{num(s['w'])}x")
        w = s["w"] if s["w"] is not None else w
        out.append(f"{text}{s['reps'] or 0}" + (f"({num(s['rpe'])})" if s.get("rpe") else ""))
    return "/".join(out)


# ── sets as planned: 1×3 @ RPE 7 (~97.5) + 3×5 @ −12% ──
_PLAN = re.compile(r"(\d+)\s*[x×]\s*(AMRAP|\d+(?:\s*[–-]\s*\d+)?)\s*(s\b|sec\w*|min\w*|m\b|met(?:er|re)s?\b)?(\s*(?:/|per|each|a)\s*(?:side|leg|arm)\b)?", re.I)


def effort(text) -> dict:
    """RPE from "RPE 7–8", "2 RIR" (reps in reserve) or a bare number from an RPE column."""
    m = re.search(r"RPE\s*(\d+(?:\.\d+)?)(?:\s*[–-]\s*(\d+(?:\.\d+)?))?", text, re.I)
    if m:
        a, b = float(m[1]), float(m[2] or m[1])
        return {"rpe": (a + b) / 2, "effort": f"RPE {num(a)}" + (f"–{num(b)}" if b != a else "")}
    m = re.search(r"(\d+)(?:\s*[–-]\s*(\d+))?\s*(?:RIR|reps? (?:left|in reserve|short|from failure|shy))", text, re.I)
    if m:
        a, b = int(m[1]), int(m[2] or m[1])
        many = f"{a}–{b}" if b != a else str(a)
        return {"rpe": 10 - (a + b) / 2, "effort": f"{many} rep{'' if many == '1' else 's'} left in the tank"}
    return {}


def load(text, unit) -> dict:
    """The weight part of a plan: "@ −12%", "80%", "(~130 kg)", "95 / 206", "same load"."""
    out = {}
    t = text.replace("−", "-").replace("–", "-")
    m = re.search(r"(-)?\s*(\d+(?:\.\d+)?)\s*%", t)
    if m:
        out["off" if m[1] or re.search(r"\b(off|less|back)", t, re.I) else "pct"] = float(m[2]) / 100
    elif re.search(r"\b(lighter|back-?off)\b", t, re.I):
        out["off"] = LIGHTER
    if re.search(r"same (load|weight)|repeat", t, re.I):
        out["off"] = 0.0
    m = re.search(r"~\s*(\d+(?:\.\d+)?)\s*(kg|lb)?", t)
    if m:
        out.update(load=float(m[1]), unit=(m[2] or unit))
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*", t)
    if m:
        lo, hi = sorted((float(m[1]), float(m[2])))
        if lo and 2 <= hi / lo <= 2.4:
            out.update(load=lo, unit="kg")
    m = re.fullmatch(r"\s*@?\s*(\d+(?:\.\d+)?)\s*(kg|lbs?)?\s*", t)
    if m and float(m[1]) > 10:
        out.update(load=float(m[1]), unit=(m[2] or unit)[:2].lower())
    return out


def planned(text, how="", unit="lb") -> list[dict]:
    """Every set of "1×5 @ RPE 6 (~85) + 2×5 same load", one by one. Empty if there are none."""
    found = list(_PLAN.finditer(text))
    out = []
    for m, nxt in zip(found, found[1:] + [None]):
        rest = text[m.end():nxt.start() if nxt else len(text)]
        nums, unit_of = [int(n) for n in re.findall(r"\d+", m[2])], (m[3] or "").lower()
        reps = re.sub(r"\s*[–-]\s*", "–", m[2])
        if unit_of.startswith("min"):
            nums = [n * 60 for n in nums]
            reps = "–".join(map(str, nums))
        one = {"reps": reps, "lo": nums[0] if nums else None, "hi": nums[-1] if nums else None,
               **({"time": True} if m[3] else {}), **({"far": True} if unit_of in ("m",) or unit_of.startswith("met") else {}), **({"side": True} if m[4] else {}), **(effort(rest) or effort(how)), **load(rest, unit)}
        n = min(20, int(m[1]))
        # Building up: "up" is how many steps below the top set one is.
        up = n > 1 and re.search(r"\b(building|ascending|ramping|climbing)\b", rest, re.I)
        out += [{**one, **({"up": n - 1 - i} if up else {})} for i in range(n)]
    return out


def unit_of(s) -> str:
    """What a set counts: "s" or "m", or "" for reps. Metres are kept as "time" too, as neither says how strong you are."""
    return "m" if s.get("far") else "s" if s.get("time") else ""


def scheme(sets) -> str:
    """"1 × 3 at RPE 7, then 3 × 5 at 12% less", or "3 × 8–10, 2 reps left in the tank"."""
    out = []
    working = [s for s in sets if not s.get("warm")] or sets
    for s in working:
        reps = (s.get("reps") or "") + (f" {unit_of(s)}" if s.get("time") else "") + (" a side" if s.get("side") else "")
        share_of = f"at {round(s['off'] * 100)}% less" if s.get("off") else f"at {round(s['pct'] * 100)}%" if s.get("pct") else "building up" if "up" in s else ""
        if out and out[-1][1:3] == [reps, share_of] and (out[-1][3] == s.get("effort", "") or s.get("up") == 0):
            out[-1][0] += 1
            out[-1][3] = s.get("effort", "")
        else:
            out.append([1, reps, share_of, s.get("effort", "")])
    if len({x[3] for x in out}) == 1:  # the same all through: say it once
        return ", then ".join(f"{n} × {r} {a}".strip() if r else f"{n} set{'' if n == 1 else 's'}" for n, r, a, _ in out) + (f", {out[0][3]}" if out[0][3] else "")
    return ", then ".join(f"{n} × {r} {a}".strip() + (f" at {e}" if e.startswith("RPE") else f", {e}" if e else "") for n, r, a, e in out)
