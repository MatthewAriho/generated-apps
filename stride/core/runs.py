"""What the run screens show: the list, splits, detected intervals and progress."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from statistics import median

from .sessions import clock

SPLITS = {"500": 500, "1000": 1000}


def pace(seconds, metres) -> str:
    return clock(seconds / metres * 1000) if metres else "–"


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


def by_month(runs, today=None) -> list[dict]:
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


def splits(s, every: float) -> list[dict]:
    """Time for each `every` metres, worked out between readings, and what's left at the end."""
    dist, times = s.get("distance") or [], s.get("time") or []
    n = min(len(dist), len(times))
    if n < 2:
        return []
    out, last_d, last_t, target = [], dist[0], times[0], dist[0] + every
    for i in range(1, n):
        while dist[i] >= target:
            step = dist[i] - dist[i - 1]
            t = times[i - 1] + (times[i] - times[i - 1]) * ((target - dist[i - 1]) / step if step else 1)
            out.append({"metres": every, "seconds": t - last_t, "whole": True})
            last_d, last_t, target = target, t, target + every
    left = dist[n - 1] - last_d
    if left > every * 0.05:
        out.append({"metres": left, "seconds": times[n - 1] - last_t, "whole": False})
    return out


def intervals(s) -> list[dict]:
    """The fast and slow parts in order, found from the speed. Empty for a steady run."""
    dist, times = s.get("distance") or [], s.get("time") or []
    n = min(len(dist), len(times))
    if n < 30:
        return []
    # Speed over the 20 seconds around each reading.
    speed, a, b = [], 0, 0
    for i in range(n):
        while times[i] - times[a] > 10:
            a += 1
        while b < n - 1 and times[b] - times[i] < 10:
            b += 1
        speed.append((dist[b] - dist[a]) / ((times[b] - times[a]) or 1))
    order = sorted(speed)
    slow, fast = order[int(n * 0.12)], order[int(n * 0.88)]
    if fast <= 0 or slow > 0.8 * fast:
        return []
    line = (slow + fast) / 2
    parts = []
    for i in range(n):
        hard = speed[i] > line
        if parts and parts[-1][0] == hard:
            parts[-1][2] = i
        else:
            parts.append([hard, parts[-1][2] if parts else 0, i])
    # Anything under 20 seconds is a wobble, not a part. Shortest first.
    while len(parts) > 1:
        i = min(range(len(parts)), key=lambda j: times[parts[j][2]] - times[parts[j][1]])
        if times[parts[i][2]] - times[parts[i][1]] >= 20:
            break
        if 0 < i < len(parts) - 1:
            parts[i - 1:i + 2] = [[parts[i - 1][0], parts[i - 1][1], parts[i + 1][2]]]
        else:
            j = 1 if i == 0 else i - 1
            lo = min(i, j)
            parts[lo:lo + 2] = [[parts[j][0], parts[lo][1], parts[lo + 1][2]]]
    if sum(p[0] for p in parts) < 2:
        return []
    return [{"hard": h, "metres": dist[e] - dist[a], "seconds": times[e] - times[a]} for h, a, e in parts if times[e] > times[a]]


def bars(parts, names) -> list[dict]:
    """Longer is faster. The slowest is 40% so every bar can be seen."""
    paces = [p["seconds"] / p["metres"] if p["metres"] > 0 else 0 for p in parts]
    real = [x for x in paces if x]
    if not real:
        return []
    lo, hi = min(real), max(real)
    whole = [i for i, p in enumerate(parts) if p.get("whole", True) and p.get("hard", True) and paces[i]]
    best = min(whole, key=lambda i: paces[i]) if len(whole) > 1 else None
    return [{"name": n, "pace": clock(x * 1000) if x else "–", "best": i == best,
             "width": round(100 - 60 * ((x - lo) / (hi - lo) if hi > lo else 0)) if x else 0}
            for i, (n, x) in enumerate(zip(names, paces))]


def detail(r, by="1000", today=None) -> dict:
    s = r.get("streams")
    found = intervals(s) if s else []
    title, shown = "", []
    if s and by == "intervals" and found:
        names, n = [], 0
        for p in found:
            n += p["hard"]
            names.append(f"{n} fast" if p["hard"] else "easy")
        shown = bars(found, names)
        title = f"{n} fast parts, {pace(sum(p['seconds'] for p in found if p['hard']), sum(p['metres'] for p in found if p['hard']))} on average"
        shown = [{**b, "note": clock(p["seconds"]), "soft": not p["hard"]} for b, p in zip(shown, found)]
    elif s:
        by = by if by in SPLITS else "1000"
        every = SPLITS[by]
        parts = splits(s, every)
        names = [f"{(i + 1) * every / 1000:g}" if p["whole"] else f"+{p['metres'] / 1000:.2f}" for i, p in enumerate(parts)]
        shown = bars(parts, names)
        best = next((b for b in shown if b["best"]), None)
        title = f"Fastest: kilometre {best['name']}, {best['pace']}" if best and by == "1000" else \
            f"Fastest 500 m ends at {best['name']} km, {best['pace']}" if best else "Splits"
    facts = [["time", clock(r["seconds"])], ["min per km", pace(r["seconds"], r["metres"])]]
    if r["heart"]:
        facts.append(["heart rate", str(round(r["heart"]))])
    elif r["climb"]:
        facts.append(["m climbed", str(round(r["climb"]))])
    return {**row(r, today), "source": r["source"], "facts": facts, "by": by, "title": title, "bars": shown,
            "choices": ([["500", "500 m"], ["1000", "1 km"]] + ([["intervals", "Intervals"]] if found else [])) if s else []}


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
