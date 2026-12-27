"""Workouts: what to do today, what to put on the bar, and what was lifted before.

A workout is {"id", "date", "title", "slot", "done", "exercises": [{"name", "note", "sets"}]}.
A set keeps its plan as lifts.planned made it, and what was done beside it:
"aw" weight, "au" its unit, "ar" reps, "ae" RPE and "done".
"""
from __future__ import annotations

from datetime import date, timedelta

from . import gymread, lifts, muscles
from .lifts import convert, nearest, num

EMPTY = {"reps": "", "lo": None, "hi": None}
FRESH = 120  # days a one-rep max is trusted for


def key(e):
    return muscles.key(e["name"])


def working(e):
    return [s for s in e["sets"] if s.get("done") and not s.get("warm") and s.get("ar")]


def logged_set(s, unit):
    """A set read from notes or a sheet, as one that's been done."""
    return {"reps": str(s["reps"]), "lo": s["reps"], "hi": s["reps"], **({"warm": True} if s["warm"] else {}),
            "aw": s["w"], "au": s.get("unit") or unit, "ar": s["reps"], "ae": s["rpe"], "done": True, **({"time": True} if s.get("time") else {})}


# ── the programme ──
def monday(d):
    return d - timedelta(days=d.weekday())


def week_now(p, today):
    """The week today falls in, counted from 1. It can be past the end."""
    return (monday(today) - date.fromisoformat(p["start"])).days // 7 + 1 if p["start"] else 1


def slot(p, week, i, today):
    """Names one planned workout, so it's ticked off once done."""
    first = date.fromisoformat(p["start"]) + timedelta(days=7 * (week - 1)) if p["start"] else monday(today)
    return f"{p['id']}:{first}:{i}"


def planned(p, i, week) -> list[dict]:
    """The exercises of day `i`: the ones for this week, then the ones that stay the same."""
    d, out = p["days"][i], []
    weekly = {int(w): x for w, x in d["weekly"].items()}
    for e in weekly.get(week, []) + [e for e in d["exercises"] if e.get("since", 1) <= week]:
        out.append({"name": e["name"], "note": e["note"], "sets": [dict(s) for s in e["sets"]]})
        if e in weekly.get(week, []):
            continue
        for rule in p.get("rules", []):
            if rule["from"] <= week <= rule["to"] and out[-1]["sets"]:
                sets = out[-1]["sets"]
                if rule.get("half"):
                    out[-1]["sets"] = [{**s, **{k: rule[k] for k in ("rpe", "effort") if k in rule}} for s in sets[:(len(sets) + 1) // 2]]
                    out[-1]["note"] = "Deload week"
                elif e.get("star"):
                    sets += [dict(sets[-1]) for _ in range(rule["add"])]
    return out


# ── what was done before ──
def times(name, history) -> list[tuple[str, dict]]:
    """[(date, exercise)] with sets done, the latest first."""
    k = muscles.key(name)
    return [(w["date"], e) for w in history for e in w["exercises"] if key(e) == k and working(e)]


def best_max(e, unit):
    found = [lifts.one_rep_max(convert(s["aw"], s["au"], unit), s["ar"], s.get("ae")) for s in working(e) if s.get("aw")]
    return max((m for m in found if m), default=None)


def strength(name, history, unit, today):
    """The one-rep max to work percentages from: the best of the last few times."""
    since = (today - timedelta(days=FRESH)).isoformat()
    return max((m for m in (best_max(e, unit) for d, e in times(name, history)[:6] if d >= since) if m), default=None)


def short(sets, unit) -> str:
    """"70 lb for 8, 8, 6", or "185 × 5, 195 × 3 lb" when the weight changed."""
    if not sets:
        return ""
    reps = [f"{s['ar']}{' s' if s.get('time') else ''}" for s in sets]
    ws = [s["aw"] and num(round(convert(s["aw"], s["au"], unit) * 2) / 2) for s in sets]
    if len(set(ws)) == 1:
        return f"{ws[0]} {unit} for {', '.join(reps)}" if ws[0] else ", ".join(reps)
    runs = []
    for w, r in zip(ws, reps):
        if runs and runs[-1][0] == w:
            runs[-1][1].append(r)
        else:
            runs.append((w, [r]))
    return "; ".join(f"{w} {unit} for {', '.join(r)}" if w else ", ".join(r) for w, r in runs)


# ── what to put on the bar ──
def suggest(e, history, unit, today) -> list[dict]:
    """For each set: {"w", "r", "tip"}. What was done today counts for the sets after it."""
    before = times(e["name"], history)
    last = before[0][1] if before else None
    last_sets, last_warm = working(last) if last else [], [s for s in last["sets"] if s.get("done") and s.get("warm")] if last else []
    one, one_known = strength(e["name"], history, unit, today), False
    # Every set at the top of its range last time, without going all out: a little more.
    plan = [s for s in e["sets"] if not s.get("warm")]
    ready = bool(last_sets) and bool(plan) and len(last_sets) >= len(plan) - 1 and all(
        s["ar"] >= (t["hi"] or 10**6) for s, t in zip(last_sets, plan)) and max(s.get("ae") or 0 for s in last_sets) < 9.5
    out, top, today_w, n, warm = [], None, None, 0, 0
    for s in e["sets"]:
        w, r, tip = None, s["lo"], ""
        if s.get("warm"):
            if len(last_warm) == len(e["sets"]) - len(plan) and last_warm[warm].get("aw"):
                w = convert(last_warm[warm]["aw"], last_warm[warm]["au"], unit)
            elif s.get("seed"):
                w = convert(s["seed"], s["seed_unit"], unit)
            warm += 1
        elif "off" in s and top:
            w = top * (1 - s["off"])
            tip = f"{round(s['off'] * 100)}% off your top set" if s["off"] else "The same as your top set"
        elif s.get("load"):
            w = convert(s["load"], s["unit"], unit)
        elif "pct" in s and one:
            w, tip = one * s["pct"], f"{round(s['pct'] * 100)}% of your one-rep max"
        elif today_w:  # the weight you settled on in the last set
            w = today_w
        elif s.get("rpe") and s["lo"] == s["hi"] and muscles.big(e["name"]) and one and lifts.share(s["hi"] or 0, s["rpe"]):
            w = one * lifts.share(s["hi"], s["rpe"])
        elif last_sets:
            old = last_sets[min(n, len(last_sets) - 1)]
            if old.get("aw"):
                w = convert(old["aw"], old["au"], unit) + (lifts.STEP[unit] if ready else 0)
            if not ready and s["lo"] and old["ar"]:
                r = max(s["lo"], min(s["hi"], old["ar"]))
        elif s.get("seed"):
            w = convert(s["seed"], s["seed_unit"], unit)
        if w:
            w = nearest(w, unit) if abs(w * 4 - round(w * 4)) > .02 or tip or s.get("load") and s["unit"] != unit else round(w * 4) / 4
        out.append({"w": w, "r": r, "tip": tip})
        if s.get("warm"):
            continue
        n += 1
        got = convert(s["aw"], s["au"], unit) if s.get("done") and s.get("aw") else None
        if "off" not in s and "pct" not in s:
            top = got or w or top
            rpe = s.get("ae") or s.get("rpe")
            m = rpe and (lifts.one_rep_max(got, s["ar"], rpe) if got and s.get("ar") else None if one or not w else lifts.one_rep_max(w, s["lo"], rpe))
            if m:  # today says more than last month
                one, one_known = max(one, m) if one_known else m, bool(got)
            today_w = got if got and w and abs(got - w) > .3 or got and not w or today_w and got else today_w
    first = next((x["w"] for x, s in zip(out, e["sets"]) if not s.get("warm") and x["w"]), None)
    for x, s in zip(out, e["sets"]):  # warm-ups lead up to it, never past it
        if s.get("warm") and first and x["w"] and x["w"] >= first:
            x["w"] = nearest(first * .9, unit)
    return out


def rest(e, s) -> int:
    return 60 if s.get("warm") else 180 if muscles.big(e["name"]) else 90


def minutes(exercises) -> int:
    """About how long it takes, to 5 minutes."""
    total = sum(40 + rest(e, s) for e in exercises for s in e["sets"])
    return max(5, round(total / 300) * 5)


# ── one workout ──
def day_words(d, today, first=False):
    gap = (today - d).days
    return (("Today", "Yesterday") if first else ("today", "yesterday"))[gap] if gap in (0, 1) else f"{d:%a} {d.day} {d:%b}" + (f" {d.year}" if d.year != today.year else "")


def view(w, history, unit, today=None) -> dict:
    today = today or date.today()
    history = [h for h in history if h["id"] != w["id"] and (h["date"], h["id"]) < (w["date"], w["id"])]
    now, out, done, total = None, [], 0, 0
    for i, e in enumerate(w["exercises"]):
        ideas, rows, n, warm_only = suggest(e, history, unit, today), [], 0, all(s.get("warm") for s in e["sets"])
        for j, (s, idea) in enumerate(zip(e["sets"], ideas)):
            n += not s.get("warm")
            known = s.get("done") or "aw" in s
            weight = convert(s["aw"], s["au"], unit) if s.get("aw") else None if known else idea["w"]
            reps = s["ar"] if s.get("ar") is not None else idea["r"]
            tip = "" if s.get("warm") or rows and rows[-1]["tip"] == idea["tip"] else idea["tip"]
            rows.append({"n": "Warm up" if s.get("warm") else str(n), "w": num(round(weight * 100) / 100) if weight else "", "r": "" if reps is None else str(reps),
                         "rpe": num(s["ae"]) if s.get("ae") else "", "done": bool(s.get("done")), "tip": idea["tip"], "say": tip,
                         "unit": "s" if s.get("time") else "reps", "rest": rest(e, s)})
            total += 1
            done += bool(s.get("done"))
            if not s.get("done") and now is None:
                now = [i, j]
        before = times(e["name"], history)
        today_max = best_max(e, unit)
        ds = working(e)
        out.append({"name": e["name"], "note": e["note"], "plan": lifts.scheme(e["sets"]) if any(s["reps"] for s in e["sets"]) else "",
                    "last": f"Last time {short(working(before[0][1]), unit)}" if before else "", "sets": rows,
                    "over": bool(rows) and all(r["done"] for r in rows), "short": short(ds, unit) if ds else plural(sum(r["done"] for r in rows), "set"),
                    "max": f"{num(round(today_max))} {unit}" if today_max and muscles.big(e["name"]) else "",
                    "text": lifts.write([{"w": s.get("aw") and round(convert(s["aw"], s["au"], unit) * 100) / 100, "reps": s["ar"], "rpe": s.get("ae")}
                                         for s in e["sets"] if s.get("done") and s.get("ar") is not None]), "warm": warm_only and bool(rows)})
    return {"id": w["id"], "title": w["title"], "when": day_words(date.fromisoformat(w["date"]), today), "date": w["date"], "finished": bool(w["done"]),
            "done": done, "total": total, "now": now, "unit": unit, "step": lifts.STEP[unit], "exercises": out}


def plural(n, one):
    return f"{n} {one}{'' if n == 1 else 's'}"


def _number(v, low, high, what):
    try:
        x = float(str(v).replace(",", "."))
    except ValueError:
        x = None
    if x is None or not low <= x <= high:
        raise ValueError(f"That {what} doesn’t look right.")
    return x


def change(w, c, unit):
    """One thing done to a workout. Raises ValueError."""
    es = w["exercises"]
    if "add_exercise" in c:
        name = str(c["add_exercise"]).strip()[:80]
        if not name:
            raise ValueError("Type the exercise first.")
        es.append({"name": name[:1].upper() + name[1:], "note": "", "sets": [dict(EMPTY) for _ in range(3)]})
        return
    i = c.get("e")
    if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(es):
        raise ValueError("That exercise isn’t in this workout.")
    e = es[i]
    if c.get("remove"):
        del es[i]
    elif c.get("add"):
        e["sets"].append({k: v for k, v in (e["sets"][-1] if e["sets"] else EMPTY).items() if k not in ("aw", "au", "ar", "ae", "done", "warm")})
    elif c.get("drop"):
        if e["sets"]:
            e["sets"].pop()
    elif "text" in c:
        got, _ = lifts.written(str(c["text"])[:500])
        for s in got:
            if s["w"] and s["w"] > lifts.MOST[unit]:
                raise ValueError(f"{num(s['w'])} {unit} doesn’t look right.")
        # Keep each set's plan where there is one; warm-ups and working sets are matched apart.
        plans = {True: [s for s in e["sets"] if s.get("warm")], False: [s for s in e["sets"] if not s.get("warm")]}
        out = []
        for s in got:
            mine = plans[s["warm"]].pop(0) if plans[s["warm"]] else {**EMPTY, **({"warm": True} if s["warm"] else {})}
            out.append({**mine, "aw": s["w"], "au": unit, "ar": s["reps"], "ae": s["rpe"], "done": True})
        rest_of = [{k: v for k, v in s.items() if k not in ("aw", "au", "ar", "ae", "done")} for s in plans[False]]
        e["sets"] = out + rest_of
    else:
        j = c.get("s")
        if not isinstance(j, int) or isinstance(j, bool) or not 0 <= j < len(e["sets"]):
            raise ValueError("That set isn’t in this workout.")
        s, new = e["sets"][j], {}
        if "w" in c:
            u = c.get("unit") if c.get("unit") in lifts.UNITS else unit
            new.update(aw=_number(c["w"], .1, lifts.MOST[u], "weight") if str(c["w"] or "").strip() else None, au=u)
        if "r" in c:
            new["ar"] = int(_number(c["r"], 0, 3600 if s.get("time") else 999, "number")) if str(c["r"] if c["r"] is not None else "").strip() else None
        if "rpe" in c:
            new["ae"] = _number(c["rpe"], 1, 10, "RPE") if str(c["rpe"] or "").strip() else None
        if "done" in c:
            if c["done"] and new.get("ar", s.get("ar")) is None:
                raise ValueError("How many seconds?" if s.get("time") else "How many reps?")
            new["done"] = bool(c["done"])
        s.update(new)


# ── the Gym page ──
def day_view(p, i, week, history, unit, today=None) -> dict:
    today = today or date.today()
    es = planned(p, i, week)
    m = muscles.day([(e["name"], len(e["sets"]) or 3) for e in es])
    rows = []
    for e in es:
        ideas = [x for x, s in zip(suggest(e, history, unit, today), e["sets"]) if not s.get("warm")]
        heavy = max((x["w"] for x in ideas if x["w"]), default=None)
        rows.append({"name": e["name"], "plan": lifts.scheme(e["sets"]), "note": e["note"], "load": f"{num(heavy)} {unit}" if heavy else ""})
    return {"i": i, "week": week, "title": gymread.label(p["days"][i]), "exercises": rows, "minutes": minutes(es), **m}


def home(p, history, going, unit, week=None, today=None) -> dict:
    today = today or date.today()
    out = {"unit": unit, "going": {"id": going["id"], "title": going["title"], "sets": sum(bool(s.get("done")) for e in going["exercises"] for s in e["sets"])} if going else None,
           "recent": [recent(w, unit, today) for w in history[:5]], "past": len(history), "none": not p}
    if not p:
        return out
    now = week_now(p, today)
    shown = min(p["weeks"], max(1, now if week is None else week)) if p["weeks"] > 1 else 1
    by_slot = {w["slot"]: w["id"] for w in history if w["slot"]}
    days = []
    for i, d in enumerate(p["days"]):
        es = planned(p, i, shown)
        if not es:
            continue
        days.append({"i": i, "title": gymread.label(d), "day": gymread.DAYS[d["day"]] if d["day"] is not None else str(i + 1), "count": len(es), "minutes": minutes(es),
                     "sets": sum(len(e["sets"]) for e in es), "workout": by_slot.get(slot(p, shown, i, today)),
                     "today": d["day"] == today.weekday() and (p["weeks"] == 1 or now == shown)})
    left = [d for d in days if not d["workout"]]
    late = [d for d in left if p["days"][d["i"]]["day"] is None or p["days"][d["i"]]["day"] >= today.weekday()]
    nxt = (late or left or [None])[0]
    first = date.fromisoformat(p["start"]) + timedelta(days=7 * (shown - 1)) if p["start"] else None
    last = first + timedelta(days=6) if first else None
    return {**out, "name": p["name"], "weeks": p["weeks"], "week": shown, "current": now == shown, "over": p["weeks"] > 1 and now > p["weeks"], "early": now < 1,
            "dates": (f"{first.day} to {last.day} {last:%B}" if first.month == last.month else f"{first.day} {first:%b} to {last.day} {last:%b}") if first else "",
            "days": days, "next": nxt, "did": len(days) - len(left)}


def recent(w, unit, today):
    sets = [s for e in w["exercises"] for s in working(e)]
    lifted = sum(convert(s["aw"], s["au"], unit) * s["ar"] for s in sets if s.get("aw") and not s.get("time"))
    return {"id": w["id"], "title": w["title"], "when": day_words(date.fromisoformat(w["date"]), today, True),
            "sub": ", ".join(x for x in (plural(len(sets), "set"), f"{round(lifted):,} {unit} lifted" if lifted else "") if x)}


def past(history, unit, today=None) -> list[dict]:
    """Every workout, by month."""
    today, out = today or date.today(), []
    for w in history:
        d = date.fromisoformat(w["date"])
        label = f"{d:%B}" + (f" {d.year}" if d.year != today.year else "")
        if not out or out[-1]["label"] != label:
            out.append({"label": label, "workouts": []})
        out[-1]["workouts"].append({**recent(w, unit, today), "names": ", ".join(e["name"] for e in w["exercises"][:3])})
    return out


def shares(a, b) -> bool:
    """Two records of one day are the same workout when they have an exercise in common."""
    return bool({key(e) for e in a["exercises"]} & {key(e) for e in b["exercises"]})


# ── getting stronger ──
def lift_view(name, history, unit, today=None) -> dict:
    today = today or date.today()
    did = times(name, history)
    points = [{"date": d, "label": f"{date.fromisoformat(d).day} {date.fromisoformat(d):%b}", "max": round(m)} for d, m in
              ((d, best_max(e, unit)) for d, e in reversed(did[:24])) if m]
    heavy = max(((convert(s["aw"], s["au"], unit), s["ar"], d) for d, e in did for s in working(e) if s.get("aw")), default=None)
    main, also = muscles.worked(name)
    return {"name": did[0][1]["name"] if did else name, "unit": unit, "points": points, "main": main, "also": also,
            "now": points[-1]["max"] if points else None,
            "heaviest": f"{num(round(heavy[0] * 2) / 2)} {unit} for {heavy[1]}, {day_words(date.fromisoformat(heavy[2]), today)}" if heavy else "",
            "times": [{"when": day_words(date.fromisoformat(d), today, True), "sets": short(working(e), unit)} for d, e in did[:40]]}


def progress(history, unit, today=None) -> dict:
    """Each lift's estimated one-rep max now against eight weeks ago, and sets for each muscle this week."""
    today = today or date.today()
    names, week = {}, {}
    since, mid = (today - timedelta(days=56)).isoformat(), (today - timedelta(days=28)).isoformat()
    for w in history:
        for e in w["exercises"]:
            sets = working(e)
            if not sets:
                continue
            if w["date"] >= since:
                m = best_max(e, unit)
                if m:
                    one = names.setdefault(key(e), {"name": e["name"], "times": 0, "new": 0, "old": 0})
                    one["times"] += 1
                    half = "new" if w["date"] >= mid else "old"
                    one[half] = max(one[half], m)
            if w["date"] > (today - timedelta(days=7)).isoformat():
                for m in muscles.worked(e["name"])[0]:
                    week[m] = week.get(m, 0) + len(sets)
    rows = []
    for one in sorted(names.values(), key=lambda o: (not muscles.big(o["name"]), -o["times"])):
        by = round(one["new"]) - round(one["old"]) if one["new"] and one["old"] else None
        rows.append({"name": one["name"], "max": f"{round(one['new'] or one['old'])} {unit}", "by": by,
                     "change": "" if by is None else f"up {by} {unit}" if by > 0 else f"down {-by} {unit}" if by < 0 else "the same"})
    up = max((r for r in rows if r["by"]), key=lambda r: r["by"], default=None)
    most = max(week.values(), default=0)
    return {"any": bool(history), "unit": unit, "lifts": rows[:20], "workouts": sum(w["date"] > (today - timedelta(days=7)).isoformat() for w in history),
            "headline": f"{up['name']} {up['change']}" if up and up["by"] > 0 else "",
            "muscles": [{"name": m.capitalize(), "sets": n, "width": round(n / most * 100)} for m, n in sorted(week.items(), key=lambda x: -x[1])]}


# ── looking a programme over before it's used ──
def summary(found, unit) -> dict:
    """found is what gymread and gymsheet give, with every programme under "tabs"."""
    tabs = []
    for t in found["tabs"]:
        p = t["programme"]
        days = []
        for i, d in enumerate(p["days"]):
            first = min([int(w) for w in d["weekly"]], default=1)
            es = planned({**p, "rules": []}, i, first) if d["weekly"] else planned({**p, "rules": []}, i, 99)
            rows = []
            for e in es:
                loads = [s.get("load") or s.get("seed") for s in e["sets"] if not s.get("warm")]
                u = next((s["unit"] for s in e["sets"] if s.get("load")), p["unit"])
                heavy = max((x for x in loads if x), default=None)
                rows.append({"name": e["name"], "plan": lifts.scheme(e["sets"]) or "No sets written, kept as planned", "load": f"{num(heavy)} {u}" if heavy else ""})
            days.append({"title": gymread.label(d), "day": gymread.DAYS[d["day"]] if d["day"] is not None else "", "week": first if d["weekly"] and p["weeks"] > 1 else None, "exercises": rows})
        tabs.append({"name": t["name"], "weeks": p["weeks"], "start": p["start"], "unit": p["unit"], "days": days, "exercises": sum(len(d["exercises"]) for d in days)})
    dates, logs = sorted(x["date"] for x in found["logged"]), sorted(found["logged"], key=lambda x: x["date"])
    own = found["tabs"][0]["programme"]["unit"] if tabs else unit
    look = [{"when": f"{date.fromisoformat(x['date']):%a} {pretty(x['date'])}", "title": x["title"], "guessed": x.get("guessed", False), "exercises": [
        {"name": e["name"], "sets": short([logged_set(s, own) for s in e["sets"] if not s["warm"]] or [logged_set(s, own) for s in e["sets"]], own if not e["sets"][0].get("unit") else e["sets"][0]["unit"])}
        for e in x["exercises"] if e["sets"]]} for x in (logs if len(logs) <= 6 else logs[:2] + logs[-3:])]
    return {"look": look, "guessed": sum(x.get("guessed", False) for x in logs), "sets": sum(len(e["sets"]) for x in logs for e in x["exercises"]), "tabs": tabs, "ask": found.get("ask", []), "skipped": found.get("skipped", [])[:10], "undated": found.get("undated", 0), "blocks": [{**b, "from": b["start"] and pretty(b["start"])} for b in found.get("blocks", [])], "left_out": {k: sum(b["left_out"].get(k, 0) for b in found.get("blocks", []) if b["on"]) for k in ("reps", "weight")}, "logged": len(dates),
            "from": pretty(dates[0]) if dates else "", "to": pretty(dates[-1]) if dates else ""}


def pretty(iso):
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%b} {d.year}"


def with_seeds(p):
    """Notes give the weight each exercise starts from, in the programme's unit."""
    for d in p["days"]:
        for e in d["exercises"]:
            for s in e["sets"]:
                if s.get("seed"):
                    s["seed_unit"] = p["unit"]
    return p


def as_history(found) -> list[dict]:
    """What was already lifted, as finished workouts: one for each day of each block."""
    unit, by_day = found["tabs"][0]["programme"]["unit"] if found["tabs"] else "lb", {}
    for x in found["logged"]:
        w = by_day.setdefault((x["date"], x.get("source")), {"date": x["date"], "title": x["title"], "exercises": [], **({"source": x["source"]} if x.get("source") else {})})
        w["title"] = w["title"] or x["title"]
        w["exercises"] += [{"name": e["name"], "note": "", "sets": [logged_set(s, unit) for s in e["sets"]]} for e in x["exercises"]]
    for w in by_day.values():
        w["title"] = w["title"] or f"{date.fromisoformat(w['date']):%A}"
    return list(by_day.values())


# ── one lift, several names ──
def names_view(history, apart) -> dict:
    """Every lift with the names it goes by, and pairs that may be one lift. `apart` are pairs that aren't."""
    groups = {}
    for w in history:
        for e in w["exercises"]:
            g = groups.setdefault(key(e), {})
            name = " ".join(e["name"].split())
            g[name] = g.get(name, 0) + len(working(e))
    lifts_ = []
    for k, g in groups.items():
        same = {}
        for n, c in g.items():  # capitals aren't another name
            old = next((o for o in same if o.lower() == n.lower()), None)
            same[old or n] = same.get(old or n, 0) + c
        names = sorted(same.items(), key=lambda x: -x[1])
        lifts_.append({"key": k, "name": names[0][0], "sets": sum(same.values()), "names": [{"name": n, "sets": c} for n, c in names]})
    lifts_.sort(key=lambda x: -x["sets"])
    loose = [muscles.loose(muscles.plain(x["name"])) for x in lifts_]
    ask = [{"a": x, "b": y} for i, x in enumerate(lifts_) for j, y in enumerate(lifts_[i + 1:], i + 1) if muscles.alike(loose[i], loose[j]) and sorted((x["key"], y["key"])) not in apart]
    return {"ask": ask, "joined": [x for x in lifts_ if len(x["names"]) > 1], "lifts": [{"key": x["key"], "name": x["name"], "sets": x["sets"]} for x in lifts_]}
