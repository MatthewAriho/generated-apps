"""The Today screen: runs and gym together, one day at a time."""
from __future__ import annotations

from datetime import date, timedelta

from . import gym, gymread, plan, recovery, runs, sessions
from .gym import monday, plural

FEELINGS = {"great": "Great", "good": "Good", "tired": "Tired", "sore": "Sore", "unwell": "Unwell"}
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _gym_week(p, when):
    """The programme's week on a date, or None when it isn't running then."""
    n = gym.week_now(p, when)
    return 1 if p["weeks"] == 1 else n if 1 <= n <= p["weeks"] else None


def workout_for(p, when):
    """(day, week) of the gym programme for a date, or None."""
    week = _gym_week(p, when) if p else None
    if not week:
        return None
    i = next((i for i, d in enumerate(p["days"]) if d["day"] == when.weekday() and gym.planned(p, i, week)), None)
    return None if i is None else (i, week)


class Diary:
    """Everything planned and done, by date."""

    def __init__(self, run_plan, ticks, all_runs, programme, history, today, eased=None):
        self.eased = eased or {}
        self.today, self.runs, self.history, self.programme = today, all_runs, history, programme
        self.pace = plan.pace_of(all_runs)
        self.items = plan.ticked(run_plan, ticks, all_runs) if run_plan else []
        self.slots = {w["slot"]: w for w in history if w["slot"]}
        self.dated = bool(programme) and any(d["day"] is not None for d in programme["days"])

    def day(self, when) -> list[dict]:
        out = []
        mine = [i for i in self.items if i["date"] == when]
        for i in mine:
            if i["kind"] == "run":
                out.append(self._run(i))
        here = workout_for(self.programme, when)
        noted = [i for i in mine if i["kind"] == "gym"]
        if here:
            i, week = here
            w = self.slots.get(gym.slot(self.programme, week, i, when))
            es = recovery.for_day(gym.planned(self.programme, i, week), self.eased, when, i, week)
            out.append({"kind": "gym", "title": gymread.label(self.programme["days"][i]), "sub": f"{plural(len(es), 'exercise')}, about {gym.minutes(es)} min",
                        "done": bool(w) or any(x["done"] for x in noted), "key": noted[0]["key"] if noted else None, "id": w["id"] if w else None, "at": w["date"] if w else None,
                        "workout": {"i": i, "week": week}})
        elif not (self.dated and _gym_week(self.programme, when)):  # the programme says which days, when it has any
            for x in noted:
                title, sub = plan.words(x)
                out.append({"kind": "gym", "title": title, "sub": sub, "done": x["done"], "key": x["key"], "id": None, "at": None, "workout": None})
        return out

    def _run(self, i):
        title, sub = plan.words(i)
        sub = f"Instead of {i['was']}" if i.get("was") else sub
        r, timed = i.get("run") if i["done"] else None, plan.timer(i["text"])
        if r:
            sub = f"{runs.km(r['metres'])} km in {runs.clock(r['seconds'])}, {runs.pace(r['seconds'], r['metres'])} per km"
        return {"kind": "run", "title": title, "sub": sub, "done": i["done"], "race": i["race"], "key": i["key"], "at": r["start"][:10] if r else None,
                "run": runs.row(r, self.today) if r else None, "id": r["id"] if r else None, "timer": bool(timed) and not i["done"],
                "parts": sessions.view({"plan": timed})["parts"] if timed else None, "hard": recovery.hard(i), "eased": "was" in i}

    def extra(self, when) -> list[dict]:
        """What was recorded that day without being the plan for it."""
        known = {(x["kind"], x["id"]) for x in self.day(when) if x["id"]}
        out = [{"kind": "run", "title": r["name"], "sub": f"{runs.km(r['metres'])} km in {runs.clock(r['seconds'])}", "run": runs.row(r, self.today), "id": r["id"]}
               for r in self.runs if r["start"][:10] == when.isoformat() and ("run", r["id"]) not in known]
        return out + [{"kind": "gym", "title": w["title"], "sub": plural(sum(len(gym.working(e)) for e in w["exercises"]), "set"), "id": w["id"]}
                      for w in self.history if w["date"] == when.isoformat() and ("gym", w["id"]) not in known]

    def week(self, first) -> dict:
        """What was done and planned. Without a plan for it, only what was done."""
        days = [first + timedelta(days=n) for n in range(7)]
        a, b = days[0].isoformat(), days[-1].isoformat()
        items = [x for d in days for x in self.day(d)]
        out = {}
        for kind, did in (("run", [r for r in self.runs if a <= r["start"][:10] <= b]), ("gym", [w for w in self.history if a <= w["date"] <= b])):
            some = [x for x in items if x["kind"] == kind]
            # A programme that repeats every week doesn't say when it began.
            if kind == "gym" and first < monday(self.today) and self.programme and self.programme["weeks"] == 1:
                some = []
            out[kind] = {"done": sum(x["done"] for x in some) if some else len(did), "of": len(some)}
        planned = sum(plan.distance(i["text"], self.pace) for i in self.items if i["kind"] == "run" and first <= i["date"] <= days[-1])
        out["km"] = {"done": round(sum(r["metres"] for r in self.runs if a <= r["start"][:10] <= b) / 1000), "of": round(planned)}
        return out

    def minutes(self, when) -> float:
        iso = when.isoformat()
        return sum(r["seconds"] for r in self.runs if r["start"][:10] == iso) / 60 + sum(
            gym.minutes([{**e, "sets": gym.working(e)} for e in w["exercises"]]) for w in self.history if w["date"] == iso)


def _ahead(when, today) -> str:
    gap = (when - today).days
    return "Tomorrow" if gap == 1 else DAYS[when.weekday()] if gap < 7 else f"{when:%a} {when.day} {when:%b}"


def _swap(d, items, loose, rec, going) -> dict | None:
    """What could be made easier today, or put back."""
    now = d.eased.get(d.today.isoformat()) or {}
    left = [x for x in items if not x["done"]]
    todo = [x["workout"] for x in left if x["kind"] == "gym" and x["workout"]] + ([loose["workout"]] if loose else [])
    todo = [] if going else todo  # it has begun
    eased = [x for x in left if x.get("eased")] or [w for w in todo if now.get("gym") == [w["i"], w["week"]]]
    run, lift = any(x.get("hard") for x in left), next(([w["i"], w["week"]] for w in todo), None)
    if eased:
        return {"on": True, "label": "Put today’s plan back", "say": "Today’s plan is eased."}
    if rec["level"] != "easier" or not (run or lift):
        return None
    return {"on": False, "label": "Ease today’s run and workout" if run and lift else "Swap for an easy run" if run else "Do one set fewer of each", "say": "", "run": run, "gym": lift}


def view(run_plan, ticks, all_runs, programme, history, going, feelings, day=None, today=None, nights=(), eased=None) -> dict:
    today = today or date.today()
    day = day or today
    d, first = Diary(run_plan, ticks, all_runs, programme, history, today, eased), monday(day)
    strip = []
    for n in range(7):
        when = first + timedelta(days=n)
        items, extra = d.day(when), d.extra(when)
        marks = [{"kind": x["kind"], "done": x["done"]} for x in items] + [{"kind": x["kind"], "done": True} for x in extra]
        said = ", ".join([f"{x['title']}{', done' if x['done'] else ''}" for x in items] + [f"{x['title']}, done" for x in extra]) or "rest"
        strip.append({"date": when.isoformat(), "letter": DAYS[n][0], "number": when.day, "today": when == today, "on": when == day, "marks": marks[:3],
                      "label": f"{DAYS[n]} {when.day} {when:%B}: {said}"})
    items, extra = d.day(day), d.extra(day)
    loose = None
    if programme and not d.dated and day == today and not any(x["kind"] == "gym" for x in extra) and _gym_week(programme, today):  # "Day 1, Day 2" with no weekdays
        nxt = gym.home(programme, history, None, "lb", None, today)["next"]
        if nxt:
            loose = {"title": nxt["title"], "sub": f"{plural(nxt['count'], 'exercise')}, about {nxt['minutes']} min", "workout": {"i": nxt["i"], "week": gym.home(programme, history, None, "lb", None, today)["week"]}}
            if (d.eased.get(today.isoformat()) or {}).get("gym") == [loose["workout"]["i"], loose["workout"]["week"]]:
                es = recovery.fewer(gym.planned(programme, loose["workout"]["i"], loose["workout"]["week"]))
                loose["sub"] = f"{plural(len(es), 'exercise')}, about {gym.minutes(es)} min"
            for x in items:
                if x["kind"] == "gym" and not x["done"]:
                    x.update(loose)
                    loose = None
                    break
    main = next((x for x in items if not x["done"]), None)
    others = [x for x in items if x is not main]
    ahead = []
    for n in range(1, 15):
        when = max(day, today) + timedelta(days=n)
        ahead += [{"when": _ahead(when, today), "date": when.isoformat(), "kind": x["kind"], "title": x["title"], "sub": x["sub"]} for x in d.day(when) if not x["done"]]
        if ahead:
            break
    this = monday(today)
    rec = recovery.view(d, feelings, list(nights)) if day == today else None
    name = "Today" if day == today else "Yesterday" if day == today - timedelta(days=1) else "Tomorrow" if day == today + timedelta(days=1) else DAYS[day.weekday()]
    any_plan = bool(run_plan or programme)
    did = [x for x in items if x["done"]] + extra
    if main:
        head = {"title": main["title"], "sub": main["sub"]}
    elif did:
        head = {"title": "Done for today" if day == today else "All done", "sub": ", ".join(x["title"] for x in did)}
    elif any_plan:
        head = {"title": "Rest day", "sub": "Nothing planned" + (", so take it easy" if day == today else "")}
    else:
        head = {"title": "No plan yet", "sub": "Add your running plan or your gym plan and each day shows up here."}
    return {"name": name, "date": day.isoformat(), "when": f"{DAYS[day.weekday()]} {day.day} {day:%B}", "is_today": day == today, "past": day < today, "ahead": day > today,
            "before": (first - timedelta(days=7)).isoformat(), "after": (first + timedelta(days=7)).isoformat(), "strip": strip, "head": head, "main": main, "others": others, "extra": extra,
            "loose": loose, "going": {"id": going["id"], "title": going["title"]} if going else None, "any": any_plan or bool(all_runs or history), "planned": any_plan,
            "has": {"run": bool(run_plan), "gym": bool(programme)}, "feel": feelings.get(day.isoformat()), "feelings": list(FEELINGS.items()),
            "recovery": rec, "swap": _swap(d, items, loose, rec, going) if rec else None, "next": ahead[:2],
            "weeks": [{"name": n, **d.week(this + timedelta(days=k))} for n, k in (("Last week", -7), ("This week", 0), ("Next week", 7))]}
