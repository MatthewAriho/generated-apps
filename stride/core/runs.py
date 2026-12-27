"""What the run screens show: the list, splits, detected intervals and progress."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from statistics import median

from . import parts
from .parts import pace
from .sessions import clock

SPLITS = {"1000": ("1 km", 1000), "1609": ("mile", 1609.344), "500": ("500 m", 500), "805": ("half mile", 804.672), "250": ("250 m", 250), "100": ("100 m", 100)}
SORTS = {"new": "Newest", "fast": "Fastest", "long": "Longest"}


def km(metres, places=2) -> str:
    return f"{metres / 1000:.{places}f}"


def day_name(start: str, today: date | None = None) -> str:
    d, today = datetime.fromisoformat(start).date(), today or date.today()
    ago = (today - d).days
    if ago in (0, 1):
        return ("Today", "Yesterday")[ago]
    return f"{d:%a} {d.day} {d:%b}" + (f" {d.year}" if d.year != today.year else "")


def row(r, today=None) -> dict:
    return {"id": r["id"], "name": r["name"], "day": day_name(r["start"], today), "km": km(r["metres"]),
            "time": clock(r["seconds"]), "pace": pace(r["seconds"], r["metres"]),
            "heart": round(r["heart"]) if r["heart"] else None}


def by_month(runs, today=None, sort="new") -> list[dict]:
    if sort in ("fast", "long") and runs:
        order = sorted((r for r in runs if r["metres"]), key=lambda r: r["seconds"] / r["metres"] if sort == "fast" else -r["metres"])
        return [{"label": f"{SORTS[sort]} first", "km": km(sum(r["metres"] for r in order), 1), "runs": [row(r, today) for r in order]}]
    today = today or date.today()
    out = []
    for r in runs:
        d = datetime.fromisoformat(r["start"])
        label = f"{d:%B}" + (f" {d.year}" if d.year != today.year else "")
        if not out or out[-1]["label"] != label:
            out.append({"label": label, "metres": 0, "runs": []})
        out[-1]["metres"] += r["metres"]
        out[-1]["runs"].append(row(r, today))
    return [{"label": m["label"], "km": km(m["metres"], 1), "runs": m["runs"]} for m in out]


def bars(found, names) -> list[dict]:
    """Longer is faster. The slowest is 40% so every bar can be seen."""
    paces = [p["seconds"] / p["metres"] if p["metres"] > 1 and p["seconds"] else 0 for p in found]
    real = [x for i, x in enumerate(paces) if x and x < 1.5]  # standing still would squash the rest
    if not real:
        return []
    lo, hi = min(real), max(real)
    whole = [i for i, p in enumerate(found) if p.get("whole", True) and p.get("hard", True) and paces[i]]
    best = min(whole, key=lambda i: paces[i]) if len(whole) > 1 else None
    return [{"name": n, "pace": "–" if not x else "stood" if x > 3 else clock(x * 1000), "best": i == best,
             "width": round(100 - 60 * ((min(x, hi) - lo) / (hi - lo) if hi > lo else 0)) if x else 0}
            for i, (n, x) in enumerate(zip(names, paces))]


def _facts(s, p) -> list:
    """What a part says when it's opened."""
    beat, up = parts.heart(s, p["from"], p["to"]), parts.climbed(s, p["from"], p["to"])
    out = [["distance", f"{p['metres']:.0f} m" if p["metres"] < 1000 else f"{km(p['metres'])} km"], ["time", clock(p["seconds"])]]
    if beat:
        out.append(["heart rate", str(beat)])
    if up is not None:
        out.append(["climbed", f"{up} m"])
    return out


def _summary(found) -> list:
    """The fast parts and the easy ones between them, side by side."""
    work = [p for p in found if p["hard"]]
    easy = [p for p in found[found.index(work[0]):found.index(work[-1])] if not p["hard"]]
    out = []
    for name, some in (("Fast", work), ("Easy between", easy)):
        if some:
            secs, metres = sum(p["seconds"] for p in some), sum(p["metres"] for p in some)
            out.append({"name": f"{name}, {len(some)}", "sub": f"about {clock(secs / len(some))} and {metres / len(some):.0f} m each",
                        "pace": pace(secs, metres) if metres / secs > 0.4 else "stood"})
    return out


def detail(r, by="", show="pace", today=None, said=None) -> dict:
    """`by` is how it's cut up. Left empty: by its fast and easy parts if it has them, or else by kilometre.
    `said` is True or False when the runner has said if it was an interval session."""
    s = r.get("streams")
    s = s if s and s.get("time") else None
    found = parts.intervals(s, said is True) if s and said is not False else []
    by = by if by in SPLITS else "intervals" if found else "1000"
    title, shown, cut, summary, drawn = "", [], [], [], None
    if s and by == "intervals":
        cut, names, n = found, [], 0
        for i, p in enumerate(found):
            n += p["hard"]
            names.append(f"Fast {n}" if p["hard"] else "Warm-up" if i == 0 else "Cool-down" if i == len(found) - 1 else "Easy")
        title = parts.in_words(found)
        summary = _summary(found)
        shown = [{**b, "soft": not p["hard"]} for b, p in zip(bars(found, names), found)]
    elif s:
        name, every = SPLITS[by]
        cut, mile = parts.splits(s, every), by in ("805", "1609")
        unit = 1609.344 if mile else 1000 if every >= 500 else 1
        names = [f"{(i + 1) * every / unit:g}" if p["whole"] else f"+{p['metres'] / unit:.2f}" if unit > 1 else f"+{p['metres']:.0f}" for i, p in enumerate(cut)]
        shown = bars(cut, names)
        best = next((b for b in shown if b["best"]), None)
        title = f"Fastest {name} ended at {best['name']} {'mi' if mile else 'km' if unit > 1 else 'm'}, {best['pace']}" if best else "Splits"
    if s:
        drawn = parts.chart(s, show)
    if drawn:
        where = drawn.pop("where")
        shown = [{**b, "from": where(p["from"]), "to": where(p["to"])} for b, p in zip(shown, cut)]
    shown = [{**b, "facts": _facts(s, p)} for b, p in zip(shown, cut)]
    top = r.get("heart_max")
    climb = r["climb"] if r["climb"] is not None else parts.climbed(s, 0, 1e9) if s else None
    facts = [["time", clock(r["seconds"])], ["min per km", pace(r["seconds"], r["metres"])],
             ["heart rate", str(round(r["heart"])) if r["heart"] else ""], ["highest heart", str(round(top)) if top else ""],
             ["m climbed", str(round(climb)) if climb is not None else ""]]
    return {**row(r, today), "source": r["source"], "facts": [f for f in facts if f[1]], "by": by, "title": title, "bars": shown,
            "summary": summary, "chart": drawn, "choices": ([["intervals", "Intervals"]] if found else []) + [[k, n] for k, (n, _) in SPLITS.items()] if s else [], "intervals": bool(found)}


# ── progress ──
def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def progress(runs, today=None, weeks=8) -> dict:
    today = today or date.today()
    this = monday(today)
    dated = [(datetime.fromisoformat(r["start"]).date(), r) for r in runs]
    starts = [this - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    dist = [{"label": f"{w.day} {w:%b}", "km": round(sum(r["metres"] for d, r in dated if monday(d) == w) / 1000, 1),
             "now": w == this} for w in starts]
    before = [w["km"] for w in dist[-5:-1]]
    usual = sum(before) / len(before)
    longest = max((r["metres"] for d, r in dated if d >= starts[0]), default=0)
    done = sum(1 for d, _ in dated if monday(d) == this)
    return {"weeks": dist, "most": max(w["km"] for w in dist), "this": f"{dist[-1]['km']:g}", "usual": f"{usual:.0f}" if usual else "",
            "longest": km(longest, 1) if longest else "", "runs_this_week": done, "speed": speed(dated, this)}


def speed(dated, this) -> dict | None:
    """Is running getting easier? Pace at one heart rate, week by week.

    Raw pace says how hard you tried. Metres per heartbeat doesn't depend on that
    much, so it's turned back into a pace at your own usual heart rate."""
    weeks = 12
    first = this - timedelta(weeks=weeks - 1)
    good = [(monday(d), r) for d, r in dated if d >= first and r["heart"] and r["heart"] > 80
            and r["seconds"] >= 600 and 180 < r["seconds"] / (r["metres"] / 1000 or 1) < 720]
    by_week = {}
    for w, r in good:
        by_week.setdefault(w, []).append(r["metres"] / r["seconds"] / r["heart"])
    if len(by_week) < 3:
        return None
    heart = round(median(r["heart"] for _, r in good))
    points = [{"at": (w - first).days // 7, "label": f"{w.day} {w:%b}", "sec": 1000 / (median(v) * heart)} for w, v in sorted(by_week.items())]
    third = max(1, len(points) // 3)
    then, now = median(p["sec"] for p in points[:third]), median(p["sec"] for p in points[-third:])
    change = round(then - now)
    ago = points[-1]["at"] - points[0]["at"]
    if abs(change) < 5:
        title, text = "Holding steady", f"About the same pace as {ago} weeks ago, at the same heart rate"
    elif change > 0:
        title, text = "You’re getting faster", f"{change} seconds a kilometre quicker than {ago} weeks ago, at the same heart rate"
    else:
        title, text = "A bit slower lately", f"{-change} seconds a kilometre slower than {ago} weeks ago, at the same heart rate"
    return {"title": title, "text": text, "heart": heart, "weeks": weeks,
            "points": [{"at": p["at"], "label": p["label"], "sec": round(p["sec"], 1), "pace": clock(p["sec"])} for p in points]}
