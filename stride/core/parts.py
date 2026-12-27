"""One run taken apart from its second-by-second record: splits, fast and easy parts, and the chart."""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from statistics import median

from .sessions import clock

STILL_M, STILL_S = 3, 10  # under 3 m in 10 seconds is standing still


def pace(seconds, metres) -> str:
    return clock(seconds / metres * 1000) if metres else "–"


def readings(s) -> tuple[list, list]:
    """Metres and seconds, both starting from 0 and never going back."""
    dist, times, d, t = [], [], [], []
    dist, times = s.get("distance") or [], s.get("time") or []
    for a, b in zip(dist, times):
        if a is None or b is None or (t and b <= t[-1] + times[0]):
            continue
        d.append(max(a - (dist[0] or 0), d[-1] if d else 0))
        t.append(b - times[0])
    return d, t


def moving(d, t) -> list:
    """The clock with the time spent standing still taken out, as Strava's own times have."""
    out, i, lost = [0.0] * len(t), 0, 0.0
    while i < len(t) - 1:
        j = i
        while j < len(t) - 1 and d[j + 1] - d[i] <= STILL_M:
            j += 1
        if t[j] - t[i] >= STILL_S:
            for k in range(i + 1, j + 1):
                out[k] = out[i]
            lost += t[j] - t[i]
            i = j
        else:
            i += 1
            out[i] = t[i] - lost
    return out


def at(xs, ys, x):
    """Where ys is when xs gets to x, worked out between readings."""
    i = min(len(xs) - 1, max(1, bisect_left(xs, x)))
    step = xs[i] - xs[i - 1]
    return ys[i - 1] + (ys[i] - ys[i - 1]) * (min(1, max(0, (x - xs[i - 1]) / step)) if step else 1)


def _part(d, t, m, t0, t1, d0=None, d1=None, **more) -> dict:
    return {"metres": (at(t, d, t1) if d1 is None else d1) - (at(t, d, t0) if d0 is None else d0),
            "seconds": at(t, m, t1) - at(t, m, t0), "from": t0, "to": t1, **more}


def splits(s, every: float) -> list[dict]:
    """Moving time for each `every` metres, and what's left at the end."""
    d, t = readings(s)
    if len(d) < 2 or not d[-1]:
        return []
    m, out, before = moving(d, t), [], 0.0
    for n in range(1, int(d[-1] / every + 1e-6) + 1):
        now = at(d, t, n * every)
        out.append(_part(d, t, m, before, now, (n - 1) * every, n * every, whole=True))
        before = now
    if d[-1] - len(out) * every > every * 0.05:
        out.append(_part(d, t, m, before, t[-1], len(out) * every, d[-1], whole=False))
    return out


# ── fast and easy parts ──
def _levels(v, least=3, price=5.0, step=0.09) -> list[list]:
    """Cuts a list of speeds where the level really changes: the cuts that leave the least wobble
    inside each piece, when every cut has a price. Gives [start, end, speed]."""
    n = len(v)
    a, b = [0.0], [0.0]
    for x in v:
        a.append(a[-1] + x)
        b.append(b[-1] + x * x)
    noise = max(0.12, median(abs(v[i] - v[i - 2]) for i in range(2, n)) * 1.05)
    price *= noise ** 2 * math.log(n)
    best, cut, starts = [-price] + [math.inf] * n, [0] * (n + 1), []
    for j in range(least, n + 1):
        starts.append(j - least)
        costs = [(best[i] + b[j] - b[i] - (a[j] - a[i]) ** 2 / (j - i), i) for i in starts]
        low, cut[j] = min(costs)
        best[j] = low + price
        starts = [i for c, i in costs if c <= best[j]]  # these can never be the best again
    out, j = [], n
    while j:
        out.append([cut[j], j, (a[j] - a[cut[j]]) / (j - cut[j])])
        j = cut[j]
    out.reverse()
    while len(out) > 1:  # steps too small to have been meant
        i = min(range(1, len(out)), key=lambda k: abs(out[k][2] - out[k - 1][2]))
        one, two = out[i - 1], out[i]
        if abs(one[2] - two[2]) > step * max(one[2], two[2]):
            break
        out[i - 1:i + 1] = [[one[0], two[1], (a[two[1]] - a[one[0]]) / (two[1] - one[0])]]
    return out


def _uneven(xs) -> float:
    """How much they differ, as a share of the middle one."""
    mid = median(xs)
    return sum(abs(x - mid) for x in xs) / len(xs) / mid if mid else 1


def intervals(s, sure=False) -> list[dict]:
    """The fast and easy parts in order. Empty unless it's clearly an interval session: most runs aren't.
    `sure` is when the runner says it was one, so smaller changes count too."""
    if not sure:
        return _intervals(s)
    for price, step in ((5.0, 0.09), (5.0, 0.05), (2.5, 0.04), (1.2, 0.03)):
        found = _intervals(s, True, price, step)
        if found:
            return found
    return []


def _intervals(s, sure=False, price=5.0, step=0.09) -> list[dict]:
    d, t = readings(s)
    if len(d) < 30 or t[-1] < 240:
        return []
    size = max(5, math.ceil(t[-1] / 1000))  # seconds in each step
    n = int(t[-1] / size)
    marks = [at(t, d, i * size) for i in range(n + 1)]
    raw = [min(8, (y - x) / size) for x, y in zip(marks, marks[1:])]
    v = [median(raw[max(0, i - 1):i + 2]) for i in range(n)]
    parts = _levels(v, 3, price, step)
    if len(parts) < 2:
        return []
    # A peak is faster than the parts on both sides of it. What's between peaks is the recovery.
    peaks = [i for i in range(1, len(parts) - 1) if parts[i][2] > parts[i - 1][2] and parts[i][2] >= parts[i + 1][2]]
    # No warm-up or cool-down recorded: the ends can be fast parts too.
    if parts[0][2] > parts[1][2] and (not peaks or parts[0][2] > 0.9 * median(parts[i][2] for i in peaks)):
        peaks.insert(0, 0)
    if parts[-1][2] > parts[-2][2] and (not peaks or parts[-1][2] > 0.9 * median(parts[i][2] for i in peaks)):
        peaks.append(len(parts) - 1)
    if not peaks:
        return []
    top = max(parts[i][2] for i in peaks)
    fast = median(parts[i][2] for i in peaks if parts[i][2] > 0.85 * top)
    lows = [min(parts[a + 1:b], key=lambda p: p[2])[2] for a, b in zip(peaks, peaks[1:]) if b - a > 1]
    rest = median(lows) if lows else max(parts[0][2], parts[-1][2])
    if rest > (0.93 if sure else 0.75) * fast:
        return []
    line = max((fast + rest) / 2, 0.86 * fast)
    lower = (fast + rest) / 2
    hard = [p[2] >= line or (i in peaks and 0 < i < len(parts) - 1 and p[2] >= max(lower, 0.85 * fast)) for i, p in enumerate(parts)]
    joined = []
    for p, h in zip(parts, hard):
        if joined and joined[-1][0] == h:
            joined[-1][2] = p[1]
        else:
            joined.append([h, p[0], p[1]])
    edges = [0] + [_edge(d, t, a, b, c, size) for (_, a, b), (_, _, c) in zip(joined, joined[1:])] + [t[-1]]
    m = moving(d, t)
    out = [{**_part(d, t, m, a, b, hard=h), "seconds": b - a} for (h, _, _), a, b in zip(joined, edges, edges[1:])]
    out = [p for p in out if p["seconds"] > 0]
    work = [p for p in out if p["hard"]]
    if not work:
        return []
    if sure:
        return out
    if len(work) == 1:  # one long faster stretch is a tempo run
        return []
    first, last = out.index(work[0]), out.index(work[-1])
    easy = [p for p in out[first:last] if not p["hard"]]
    length = work[-1]["to"] - work[0]["from"]
    uneven = min(_uneven([p["seconds"] for p in work]), _uneven([p["metres"] for p in work]))
    stops = sum(p["metres"] / p["seconds"] < 0.8 for p in easy) > len(easy) / 2
    # Crossings and hills slow a run down too, but not so evenly, and not for so much of it.
    if sum(p["seconds"] for p in easy) < 0.05 * length or (uneven > 0.2 and (stops or len(work) < 4 or rest > 0.6 * fast)) or (stops and len(work) < 3):
        return []
    return out


def _edge(d, t, a, b, c, size) -> int:
    """The second where one part really becomes the next, near step b."""
    level = lambda x, y: (at(t, d, y) - at(t, d, x)) / (y - x)  # noqa: E731
    one, two = level(a * size, b * size), level(b * size, c * size)
    lo, hi = max(a * size + 1, (b - 2) * size), min(c * size - 1, (b + 2) * size)
    secs = [level(x, x + 1) for x in range(lo, hi)]
    off = [((v - one) ** 2, (v - two) ** 2) for v in secs]
    return lo + min(range(len(off) + 1), key=lambda i: sum(x for x, _ in off[:i]) + sum(y for _, y in off[i:]))


def _round(xs, steps, near=0.03) -> float:
    """The middle one, to the nearest tidy number if it's close to one."""
    mid = median(xs)
    tidy = min(steps, key=lambda x: abs(x - mid))
    return tidy if abs(tidy - mid) < near * tidy else mid


def in_words(found) -> str:
    """"8 × 1:00 fast, 1:30 easy between", or by distance when that's what they have in common."""
    work = [p for p in found if p["hard"]]
    if len(work) == 1:
        return f"{clock(work[0]['seconds'])} faster in the middle"
    first, last = found.index(work[0]), found.index(work[-1])
    easy = clock(_round([p["seconds"] for p in found[first:last] if not p["hard"]], range(15, 1200, 15)))
    secs, metres = [p["seconds"] for p in work], [p["metres"] for p in work]
    spread = lambda xs: (max(xs) - min(xs)) / median(xs)  # noqa: E731
    if min(spread(secs), spread(metres)) > 0.3:
        return f"{len(work)} fast parts of different lengths, about {easy} easy between"
    lengths = (200, 300, 400, 500, 600, 800, 1000, 1200, 1500, 1609, 2000, 3000, 5000)
    far, tidy_time = _round(metres, lengths), _round(secs, range(15, 3600, 15), 0.015)
    if far in lengths and (tidy_time % 15 or _uneven(metres) < _uneven(secs)):
        return f"{len(work)} × {'1 mile' if far == 1609 else f'{far:g} m' if far < 1000 else f'{far / 1000:g} km'} fast, {easy} easy between"
    return f"{len(work)} × {clock(tidy_time)} fast, {easy} easy between"


# ── the chart ──
def _between(s, key, t0, t1) -> list:
    base = (s.get("time") or [0])[0]
    xs = s.get(key) or []
    times = s.get("time") or []
    if len(xs) != len(times):
        return []
    return [x for x in xs[bisect_left(times, t0 + base):bisect_right(times, t1 + base)] if x is not None]


def heart(s, t0, t1):
    xs = [x for x in _between(s, "heartrate", t0, t1) if x]
    return round(sum(xs) / len(xs)) if xs else None


def climbed(s, t0, t1):
    """Metres up, ignoring wobbles of under 2 m."""
    xs = _between(s, "altitude", t0, t1)
    if len(xs) < 2:
        return None
    up, low = 0, xs[0]
    for x in xs[1:]:
        if x - low >= 2:
            up += x - low
            low = x
        low = min(low, x)
    return round(up)


def _ticks(lo, hi, steps, most=4) -> list:
    step = next((s for s in steps if (hi - lo) / s <= most), steps[-1])
    first = math.ceil(lo / step - 1e-9)
    return [k * step for k in range(first, int(hi / step + 1e-9) + 1)]


def _panel(values, ticks_at, room=0.06) -> dict | None:
    """Heights from 0 to 1 for a line, and its few labelled levels."""
    real = [v for v in values if v is not None]
    if len(real) < 2:
        return None
    lo, hi = min(real), max(real)
    gap = max(hi - lo, ticks_at)
    lo, hi = (lo + hi - gap) / 2 - gap * room, (lo + hi + gap) / 2 + gap * room
    place = lambda v: round((v - lo) / (hi - lo), 4)  # noqa: E731
    return {"lo": lo, "hi": hi, "place": place, "y": [None if v is None else place(v) for v in values]}


def chart(s, show="pace") -> dict | None:
    """Pace against distance, or speed against time, with heart rate and height under it.
    `say` is what to read out at each point, so the page only looks it up."""
    d, t = readings(s)
    if len(d) < 10 or d[-1] < 100:
        return None
    speedy = show == "speed"
    n = min(240, len(d))
    end = t[-1] if speedy else d[-1]
    secs = [end * i / (n - 1) for i in range(n)]
    if not speedy:
        secs = [at(d, t, x) for x in secs]
    v = []
    for x in secs:
        a, b = max(0, x - 8), min(t[-1], x + 8)
        v.append((at(t, d, b) - at(t, d, a)) / (b - a))
    order = sorted(v)
    # Standing still would squash everything else, so the bottom of the chart is the slow walk.
    floor = max(order[int(n * 0.03)], 0.45 * order[n // 2], 0.6)
    shown = [min(max(x, floor), order[min(n - 1, int(n * 0.995))]) for x in v]
    main = _panel(shown, 0.6)
    if speedy:
        ticks = [[main["place"](k / 3.6), f"{k:g}"] for k in _ticks(main["lo"] * 3.6, main["hi"] * 3.6, (1, 2, 5, 10))]
        along = [[x * 60 / end, f"{x:g} min"] for x in _ticks(0, end / 60, (1, 2, 5, 10, 15, 20, 30, 60), 5) if x]
    else:
        ticks = [[main["place"](1000 / k), clock(k)] for k in _ticks(1000 / main["hi"], 1000 / max(main["lo"], 0.5), (15, 30, 60, 120, 300))]
        along = [[x * 1000 / end, f"{x:g} km"] for x in _ticks(0, end / 1000, (0.25, 0.5, 1, 2, 5, 10, 20), 5) if x]
    base = (s.get("time") or [0])[0]

    def near(key):
        xs, times = s.get(key) or [], s["time"]
        if len(xs) != len(times) or not any(xs):
            return [None] * n
        return [xs[min(len(xs) - 1, bisect_left(times, x + base))] for x in secs]
    beat, high = near("heartrate"), near("altitude")
    beat = [x or None for x in beat]
    lines = [{"key": "speed" if speedy else "pace", "name": "Speed, km an hour" if speedy else "Pace, min per km", "y": main["y"], "ticks": ticks}]
    p = _panel(beat, 20)
    if p:
        lines.append({"key": "heart", "name": "Heart rate", "y": p["y"], "ticks": [[p["place"](k), str(k)] for k in _ticks(p["lo"], p["hi"], (10, 20, 40), 3)]})
    p = _panel(high, 20)
    if p:
        lines.append({"key": "height", "name": "Height, m", "y": p["y"], "ticks": [[p["place"](k), f"{k:g}"] for k in _ticks(p["lo"], p["hi"], (10, 20, 50, 100, 200, 500), 2)]})
    say = []
    for i, x in enumerate(secs):
        one = [f"{at(t, d, x) / 1000:.2f} km", clock(x), "Standing" if v[i] < 0.4 else f"{v[i] * 3.6:.1f} km/h" if speedy else f"{clock(1000 / v[i])} per km"]
        say.append(one + [f"{beat[i]:.0f}" if beat[i] else "", f"{high[i]:.0f} m" if high[i] is not None else ""])
    return {"map": route(s, d, t, secs), "show": "speed" if speedy else "pace", "lines": lines, "along": along, "say": say,
            "where": lambda x: round((x if speedy else at(t, d, x)) / end, 4)}


# ── the map ──
MAP = (350, 220, 26)  # width, height and the room around the route
SHADES = 5


def route(s, d, t, secs) -> dict | None:
    """The shape of the run, in pieces shaded by pace (0 slowest). `at` is where each point of the
    chart is on it. None without one, as on a treadmill."""
    places, times = s.get("route") or [], s.get("time") or []
    if len(places) < 10 or len(places) != len(times):
        return None
    known = sorted({b - times[0]: p for p, b in zip(places, times) if b is not None}.items())
    clocks, xs, ys = [k for k, _ in known], [p[0] for _, p in known], [p[1] for _, p in known]
    wide, high, room = MAP
    across, up = max(xs) - min(xs), max(ys) - min(ys)
    if max(across, up) < 50:
        return None
    scale = min((wide - 2 * room) / max(across, 1), (high - 2 * room) / max(up, 1))
    left, low = (wide - across * scale) / 2 - min(xs) * scale, (high - up * scale) / 2 - min(ys) * scale

    def place(sec):
        return [round(left + at(clocks, xs, sec) * scale, 1), round(high - low - at(clocks, ys, sec) * scale, 1)]
    # Even steps of distance, so standing still doesn't pile up points.
    n = min(600, max(60, int(d[-1] / 10)))
    marks = [at(d, t, d[-1] * i / n) for i in range(n + 1)]
    speed = []
    for a, b in zip(marks, marks[1:]):
        mid = (a + b) / 2
        a, b = max(0, min(a, mid - 12)), min(t[-1], max(b, mid + 12))
        speed.append((at(t, d, b) - at(t, d, a)) / (b - a))
    order = sorted(speed)
    lo, hi = order[int(n * 0.05)], order[int(n * 0.95)]
    # On a steady run small wobbles shouldn't get the whole range of colours.
    least = 0.2 * order[n // 2]
    if hi - lo < least:
        lo, hi = (lo + hi - least) / 2, (lo + hi + least) / 2
    pieces = []
    for i, v in enumerate(speed):
        shade = max(0, min(SHADES - 1, int((v - lo) / (hi - lo) * SHADES)))
        if not pieces or pieces[-1]["shade"] != shade:
            pieces.append({"shade": shade, "line": [place(marks[i])]})
        pieces[-1]["line"].append(place(marks[i + 1]))
    every = next(k for k in (1, 2, 5, 10, 20, 50) if d[-1] / 1000 / k <= 8 or k == 50)
    signs = []
    for k in range(every, int(d[-1] / 1000) + 1, every):
        x, y = place(at(d, t, k * 1000))
        if all(math.hypot(x - a["x"], y - a["y"]) > 22 for a in signs):  # laps would stack them up
            signs.append({"x": x, "y": y, "km": k})
    return {"wide": wide, "high": high, "pieces": pieces, "signs": signs, "at": [place(x) for x in secs]}
