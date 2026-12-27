"""Progress in the gym: each lift's estimated max over time, training blocks, and sets
against strength for each muscle. LiftLog's pages, worked out from Stride's workouts.

A block is a tab of a spreadsheet, a plan followed in Stride, or, for anything
else, a month. Every number comes from working sets; warm-ups don't count."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from . import lifts, muscles
from .gym import day_words, key, monday, plural, pretty, short, times, working
from .lifts import convert, num

MAIN = ("squat", "bench", "deadlift")
ALSO = {"squat": ("squat", "back squat", "barbell squat", "low bar squat"), "bench": ("bench", "barbell bench", "flat bench", "flat barbell bench"),
        "deadlift": ("deadlift", "barbell deadlift", "conventional deadlift", "sumo deadlift")}
SAME = .02  # a smaller change in a max than this is no change
LATELY = 28  # days a lift's "now" is the best of


def _day(iso):
    return date.fromisoformat(iso)


def lb(n) -> str:
    return f"{round(n):,}"


def signed(n) -> str:
    n = round(n)
    return f"+{n:,}" if n > 0 else f"−{-n:,}" if n < 0 else "Same"


def cap(s):
    return s[:1].upper() + s[1:]


def tab_name(tab) -> str:
    """A tab's name without its date. Excel cuts names off at 31 letters."""
    name = re.sub(r"\s*20\d\d[.\-/]\d+[.\-/]\d+\s*", " ", tab).strip() or tab
    return name + ("…" if len(tab) >= 31 and not tab.endswith(")") else "")


class Record:
    """Every working set, and the block it belongs to. `books` are the spreadsheets brought
    in, `plans` {id: {"name", "start", "weeks"}} and `names` what blocks were renamed to."""

    def __init__(self, history, unit, books=None, plans=None, names=None):
        self.unit, self.history, self.sets, self.names = unit, history, [], {}
        blocks, books, plans, names, count = {}, books or {}, plans or {}, names or {}, defaultdict(lambda: defaultdict(int))
        for w in sorted(history, key=lambda w: (w["date"], w["id"])):
            pid, source = (w["slot"] or "").split(":")[0], w.get("source")
            if source:
                book, tab = source.split("|", 1)
                known, bid, name = books.get(book, {}).get("blocks", {}).get(tab, {}), source, tab_name(tab)
            elif pid in plans:
                known, bid, name = plans[pid], f"p{pid}", plans[pid]["name"] or "Your plan"
            else:
                known, bid, name = {}, w["date"][:7], f"{_day(w['date']):%B %Y}"
            b = blocks.setdefault(bid, {"id": bid, "name": names.get(bid) or name, "start": known.get("start") or monday(_day(w["date"])).isoformat(), "sets": 0, "days": set(), "muscles": defaultdict(int)})
            b["days"].add(w["date"])
            for e in w["exercises"]:
                k, sets = key(e), working(e)
                if not sets:
                    continue
                count[k][" ".join(e["name"].split())] += len(sets)
                b["sets"] += len(sets)
                for m in muscles.worked(e["name"])[0]:
                    b["muscles"][m] += len(sets)
                for s in sets:
                    if s.get("aw") and not s.get("time"):
                        weight = convert(s["aw"], s["au"], unit)
                        self.sets.append({"date": w["date"], "key": k, "w": weight, "r": s["ar"], "rpe": s.get("ae"), "block": bid, "max": lifts.estimate(weight, s["ar"], s.get("ae")) or 0})
        self.names = {k: max(v, key=v.get) for k, v in count.items()}
        self.count = {k: sum(v.values()) for k, v in count.items()}
        self.blocks = sorted((b for b in blocks.values() if b["sets"]), key=lambda b: (min(b["days"]), b["id"]))
        for b in self.blocks:
            b["first"], b["last"] = min(b["days"]), max(b["days"])
            b["start"] = min(b["start"], b["first"])
            b["weeks"] = len({monday(_day(d)) for d in b["days"]})
        self.at = {b["id"]: b for b in self.blocks}
        # A week on its own between blocks isn't one to compare with.
        self.real = [b for b in self.blocks if b["weeks"] > 1] or self.blocks
        self.by_key, self.by_block = defaultdict(list), defaultdict(list)
        for s in self.sets:
            self.by_key[s["key"]].append(s)
            self.by_block[s["key"], s["block"]].append(s)

    def best(self, sets):
        return max((s for s in sets if s["max"]), key=lambda s: s["max"], default=None)

    def now(self, k):
        """The best of a lift's latest four weeks."""
        good = [s for s in self.by_key[k] if s["max"]]
        since = (_day(good[-1]["date"]) - timedelta(days=LATELY)).isoformat() if good else ""
        return self.best(s for s in good if s["date"] > since)

    def before(self, b):
        i = next((i for i, x in enumerate(self.real) if x is b), 0)
        return self.real[i - 1] if i else None

    def main(self) -> list:
        """The squat, bench and deadlift that count: the competition ones if they're called that."""
        out = []
        for one in MAIN:
            mine = [k for k in ([f"competition {one}"] if self.now(f"competition {one}") else ALSO[one]) if self.now(k)]
            if mine:
                out.append((cap(one), max(mine, key=lambda k: self.count[k])))
        return out


def rate(b, m) -> float:
    return b["muscles"].get(m, 0) / b["weeks"]


def _row(r, k) -> dict:
    top, last = r.best(r.by_key[k]), max((s["date"] for s in r.by_key[k]), default="")
    return {"name": r.names[k], "sub": ", ".join(x for x in (plural(r.count[k], "set"), last and f"last {pretty(last)}") if x), "best": lb(top["max"]) if top else ""}


def lifts_page(r, today=None) -> dict:
    today = today or date.today()
    main, out = r.main(), {"any": bool(r.blocks), "unit": r.unit, "main": [], "chart": None, "big": "", "sub": ""}
    if not r.blocks:
        return out
    now, best = [r.now(k) for _, k in main], [r.best(r.by_key[k]) for _, k in main]
    out["main"] = [{"short": n, "name": r.names[k], "now": lb(a["max"]), "best": f"Best {lb(b['max'])}, {pretty(b['date'])}"} for (n, k), a, b in zip(main, now, best)]
    last = max((r.by_key[k][-1]["date"] for _, k in main), default="")
    fresh = bool(last) and (today - _day(last)).days <= LATELY
    if len(main) == 3:
        out["big"] = f"{lb(sum(round(s['max']) for s in now))} {r.unit}"
        out["sub"] = f"{'Estimated total over your last four weeks' if fresh else f'Estimated total as of {pretty(last)}'}. Your best lifts add up to {lb(sum(round(s['max']) for s in best))}."
    elif main:
        out["big"], out["sub"] = f"{lb(now[0]['max'])} {r.unit}", f"Estimated {main[0][0].lower()} max{'' if fresh else f' as of {pretty(last)}'}"
    else:
        out["big"], out["sub"] = plural(len(r.history), "workout"), "Your total shows here once you squat, bench and deadlift"
    lines = []
    for n, k in main:
        points = [[_day(b["first"]).toordinal(), round(top["max"])] for b in r.real for top in [r.best(r.by_block[k, b["id"]])] if top]
        lines.append({"name": n, "points": points})
    if any(len(x["points"]) > 1 for x in lines):
        days = [p[0] for x in lines for p in x["points"]]
        out["chart"] = {"lines": lines, "from": f"{date.fromordinal(min(days)):%b %Y}", "to": f"{date.fromordinal(max(days)):%b %Y}"}
    mine = {k for _, k in main}
    rest = sorted((k for k in r.count if k not in mine), key=lambda k: max((s["date"] for s in r.by_key[k]), default=""), reverse=True)
    out["lifts"] = [_row(r, k) for k in rest]
    return out


def lift_page(r, name, today=None) -> dict:
    k = muscles.key(name)
    out = {"name": r.names.get(k, name), "unit": r.unit, "now": "", "sub": "", "weeks": [], "blocks": [], "records": [], "moved": [], "formula": lifts.FORMULAE[lifts.FORMULA[0]][0],
           "times": [{"when": day_words(_day(d), today or date.today(), True), "sets": short(working(e), r.unit)} for d, e in times(name, r.history)[:40]]}
    sets, top, now = r.by_key[k], r.best(r.by_key[k]), r.now(k)
    if not sets:
        return out
    if top:
        out["now"], out["sub"] = f"{lb(now['max'])} {r.unit}", f"Estimated max in your latest four weeks of it. Best {lb(top['max'])}, {pretty(top['date'])}."
    weeks = defaultdict(list)
    for s in sets:
        weeks[monday(_day(s["date"]))].append(s)
    index = {b["id"]: i for i, b in enumerate(r.blocks)}
    for w, ss in sorted(weeks.items()):
        s = r.best(ss)
        if s:
            out["weeks"].append({"day": w.toordinal(), "max": round(s["max"]), "when": f"Week of {pretty(w.isoformat())}", "block": index[s["block"]],
                                 "from": f"From {num(round(s['w'] * 2) / 2)} × {s['r']}" + (f" at RPE {num(s['rpe'])}" if s["rpe"] else "")})
    out["blocks"] = [{"name": b["name"], "from": _day(b["first"]).toordinal(), "to": _day(b["last"]).toordinal() + 1} for b in r.blocks]
    for n in range(1, 7):
        s = max((s for s in sets if s["r"] == n), key=lambda s: s["w"], default=None)
        out["records"].append({"reps": n, "weight": f"{num(round(s['w'] * 2) / 2)} {r.unit}" if s else "", "when": f"{pretty(s['date'])}, {r.at[s['block']]['name']}" if s else "", "rpe": f"RPE {num(s['rpe'])}" if s and s["rpe"] else ""})
    tops = [(b, s) for b in r.real for s in [r.best(r.by_block[k, b["id"]])] if s]
    gains = sorted(((b["max"] - a["max"], x) for (_, a), (x, b) in zip(tops, tops[1:])), key=lambda g: -g[0])
    out["moved"] = [{"id": b["id"], "name": b["name"], "when": pretty(b["first"]), "by": f"{signed(g)} {r.unit}"} for g, b in gains[:3] if round(g) > 0]
    return out


def blocks_page(r) -> dict:
    """The latest first, with the ones where a main lift went higher than ever."""
    tops, rows = {}, []
    for i, b in enumerate(r.blocks):
        new = []
        for n, k in r.main():
            s = r.best(r.by_block[k, b["id"]])
            if s and s["max"] > tops.get(k, 0):
                new += [n.lower()] if k in tops else []
                tops[k] = s["max"]
        said = " and ".join([", ".join(new[:-1])] * (len(new) > 1) + new[-1:])
        rows.append({"id": b["id"], "name": b["name"], "small": b["weeks"] < 2, "sub": f"{pretty(b['first'])}, {plural(b['weeks'], 'week')}, {plural(b['sets'], 'set')}", "best": f"Best {said} yet" if new else ""})
    return {"any": bool(rows), "big": plural(sum(not x["small"] for x in rows) or len(rows), "block"), "sub": f"{plural(sum(b['sets'] for b in r.blocks), 'set').replace(str(sum(b['sets'] for b in r.blocks)), lb(sum(b['sets'] for b in r.blocks)))} since {pretty(r.blocks[0]['first'])}" if rows else "", "blocks": rows[::-1]}


def block_page(r, bid) -> dict:
    b = r.at[bid]
    before = r.before(b) if b in r.real else None
    moved = []
    for k in r.count:
        ss = [s for s in r.by_block[k, bid] if s["max"]]
        if not ss or not muscles.big(r.names[k]):
            continue
        first, last = monday(_day(ss[0]["date"])), monday(_day(ss[-1]["date"]))
        if first != last:
            a, z = (r.best(s for s in ss if monday(_day(s["date"])) == w)["max"] for w in (first, last))
            moved.append({"name": r.names[k], "sub": f"{lb(a)} to {lb(z)}", "by": signed(round(z) - round(a)), "gain": round(z) - round(a)})
    order = sorted(b["muscles"], key=lambda m: -b["muscles"][m])
    most = max([rate(b, m) for m in order] or [1])
    return {"id": bid, "name": b["name"], "big": plural(b["sets"], "set"), "sub": f"{pretty(b['first'])} to {pretty(b['last'])}, {plural(len(b['days']), 'workout')}", "unit": r.unit,
            "best": [{"name": n, "max": lb(s["max"]), "by": signed(round(s["max"]) - round(p["max"])) if p else ""} for n, k in r.main() for s in [r.best(r.by_block[k, bid])] if s
                     for p in [before and r.best(r.by_block[k, before["id"]])]],
            "moved": sorted(moved, key=lambda m: -m["gain"]), "before": before["name"] if before else "",
            "muscles": [{"name": cap(m), "sets": _sets(rate(b, m)), "before": _sets(rate(before, m)) if before else "", "width": round(rate(b, m) / most * 100)} for m in order]}


def _sets(n) -> str:
    return "Under 1" if 0 < n < .5 else str(round(n))


def _for(r, m) -> list:
    """The lifts that mainly work a muscle, the most done first."""
    return sorted((k for k in r.count if m in muscles.worked(r.names[k])[0]), key=lambda k: -r.count[k])


def _says(r, m) -> dict:
    """How a muscle's sets and strength compare with the block before, by the lift done most in both."""
    b, p = r.real[-1], r.before(r.real[-1])
    if not p:
        return {"text": plural(round(rate(b, m)), "set") + " a week", "look": False, "lift": None}
    n, was = rate(b, m), rate(p, m)
    sets = "More sets" if n > was * 1.1 else "Fewer sets" if n < was * .9 else "Same sets"
    k = next((k for k in _for(r, m) if r.best(r.by_block[k, b["id"]]) and r.best(r.by_block[k, p["id"]])), None)
    if not k:
        return {"text": sets, "look": False, "lift": None}
    change = r.best(r.by_block[k, b["id"]])["max"] / r.best(r.by_block[k, p["id"]])["max"] - 1
    return {"text": f"{sets}, {'stronger' if change > SAME else 'weaker' if change < -SAME else 'same strength'}", "look": sets != "Fewer sets" and change <= SAME and n >= 4, "lift": k}


def muscles_page(r) -> dict:
    if not r.blocks:
        return {"any": False}
    b, p = r.real[-1], r.before(r.real[-1])
    names = sorted({m for x in r.blocks for m in x["muscles"]}, key=lambda m: (-rate(b, m), m))
    said = {m: _says(r, m) for m in names}
    look = [m for m in names if said[m]["look"]]
    big = f"{cap(look[0])} {'need' if look[0].endswith('s') else 'needs'} a look" if look else "Nothing has stalled" if p else plural(b["sets"], "set")
    return {"any": True, "big": big, "sub": f"{b['name']} against {p['name']}, the block before" if p else f"In {b['name']}",
            "muscles": [{"key": m, "name": cap(m), "text": said[m]["text"], "sets": f"{_sets(rate(b, m))} a week", "shade": 0 if not rate(b, m) else 1 if rate(b, m) < 5 else 2 if rate(b, m) < 10 else 3 if rate(b, m) < 15 else 4} for m in names]}


def muscle_page(r, m, lift=None) -> dict:
    mine, said = _for(r, m), _says(r, m)
    choice = [k for k in mine if sum(bool(r.best(r.by_block[k, b["id"]])) for b in r.real) > 1]
    k = muscles.key(lift) if lift and muscles.key(lift) in mine else said["lift"] or (choice or mine)[0]
    p = r.before(r.real[-1])
    out = []
    for b in r.real:
        s = r.best(r.by_block[k, b["id"]])
        out.append({"name": b["name"], "when": pretty(b["first"]), "sets": round(rate(b, m), 1), "max": round(s["max"]) if s else None,
                    "say": f"{_sets(rate(b, m))} sets a week" + (f", {lb(s['max'])} {r.unit}" if s else "")})
    return {"key": m, "name": cap(m), "big": said["text"], "sub": f"{r.real[-1]['name']} against {p['name']}, the block before" if p else f"In {r.real[-1]['name']}", "unit": r.unit,
            "lift": r.names[k], "choice": [r.names[c] for c in (choice if k in choice else [k] + choice)], "blocks": out, "lifts": [_row(r, c) for c in mine]}
