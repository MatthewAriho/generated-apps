"""The Today screen: runs and gym together, one day at a time."""
from __future__ import annotations

from datetime import date, timedelta

from . import gym, gymread, plan, runs, sessions
from .gym import monday, plural

FEELINGS = {"great": "Great", "good": "Good", "tired": "Tired", "sore": "Sore", "unwell": "Unwell"}
LOW = ("tired", "sore", "unwell")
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

    def __init__(self, run_plan, ticks, all_runs, programme, history, today):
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
            es = gym.planned(self.programme, i, week)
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
        r, timed = i.get("run") if i["done"] else None, plan.timer(i["text"])
        if r:
            sub = f"{runs.km(r['metres'])} km in {runs.clock(r['seconds'])}, {runs.pace(r['seconds'], r['metres'])} per km"
        return {"kind": "run", "title": title, "sub": sub, "done": i["done"], "race": i["race"], "key": i["key"], "at": r["start"][:10] if r else None,
                "run": runs.row(r, self.today) if r else None, "id": r["id"] if r else None, "timer": bool(timed) and not i["done"],
                "parts": sessions.view({"plan": timed})["parts"] if timed else None}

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


def _hours(m) -> str:
    m = round(m / 5) * 5
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min" if m % 60 else f"{m // 60} h"


def load(diary, feelings) -> dict | None:
    """The last seven days against the four weeks before them. It says how much you've done, not how fit you are."""
    today = diary.today
    each = [diary.minutes(today - timedelta(days=n)) for n in range(35)]
    now, before = sum(each[:7]), [sum(each[7 * k:7 * k + 7]) for k in range(1, 5)]
    if sum(x > 0 for x in before) < 2:
        title, text, share = ("Too early to compare", "After two or three weeks this shows if you’re doing more than usual.", None) if any(each) else ("", "", None)
        usual = 0
    else:
        usual = sum(before) / 4
        share = now / usual
        title = "Much more than usual" if share > 1.5 else "More than usual" if share > 1.2 else "Less than usual" if share < 0.8 else "About your usual amount"
        text = f"{_hours(now)} in the last 7 days. Your last four weeks averaged {_hours(usual)}." if now else f"Nothing in the last 7 days. Your last four weeks averaged {_hours(usual)}."
    if not title:
        return None
    row = next((n for n in range(len(each)) if not each[n]), len(each))  # days in a row, today included if it's done
    if not each[0]:
        row = next((n for n in range(1, len(each)) if not each[n]), len(each)) - 1
    low = [feelings.get((today - timedelta(days=n)).isoformat()) in LOW for n in range(3)]
    tip = ""
    if feelings.get(today.isoformat()) == "unwell":
        tip = "You’re unwell today. It’s fine to skip this one."
    elif low[0] and low[1]:
        tip = "You’ve felt low two days in a row. An easier day or a rest would make sense."
    elif low[0] and share and share > 1.2:
        tip = "You’ve done more than usual and you’re feeling it. Take today easy."
    elif row >= 6:
        tip = f"{row} days in a row without a rest day."
    return {"title": title, "text": text, "tip": tip, "bar": None if share is None else round(min(share, 2) / 2 * 100)}


def view(run_plan, ticks, all_runs, programme, history, going, feelings, day=None, today=None) -> dict:
    today = today or date.today()
    day = day or today
    d, first = Diary(run_plan, ticks, all_runs, programme, history, today), monday(day)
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
            "load": load(d, feelings) if day == today else None, "next": ahead[:2],
            "weeks": [{"name": n, **d.week(this + timedelta(days=k))} for n, k in (("Last week", -7), ("This week", 0), ("Next week", 7))]}
