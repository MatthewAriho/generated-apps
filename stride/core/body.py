"""Weight, body fat, sleep and resting heart rate: Progress, Body. Each is one page: a sentence,
a chart and its readings. "Usual" is where eight in ten of the 60 days before this week were."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from statistics import median

LB = 0.45359237
RECENT = 14      # readings listed before "Show older"
STEADY = 0.1     # kg a week: less than this isn't going anywhere
OLD = 14         # days since the last reading: too long ago to say "this week"
NAMES = {"weight": "Weight", "fat": "Body fat", "sleep": "Sleep", "pulse": "Resting heart rate"}


def said(kg, unit) -> str:
    return f"{kg / LB if unit == 'lb' else kg:.1f} {unit}"


def _number(value, wrong):
    try:
        n = float(str(value).strip().replace(",", "."))
    except ValueError:
        raise ValueError(wrong)
    if not math.isfinite(n):
        raise ValueError(wrong)
    return n


def typed(body, unit, today=None) -> dict:
    """One typed reading, checked. There's one for each day, so typing it again corrects it."""
    today = today or date.today()
    kg = _number(body.get("weight"), "Type your weight as a number.") * (LB if unit == "lb" else 1)
    if not 20 <= kg <= 400:
        raise ValueError(f"That weight doesn’t look right in {unit}.")
    fat = body.get("fat")
    if fat is not None and str(fat).strip():
        fat = _number(str(fat).replace("%", ""), "Type body fat as a number, or leave it empty.")
        if not 2 <= fat <= 75:
            raise ValueError("Body fat is a percentage, between 2 and 75.")
    else:
        fat = None
    try:
        day = date.fromisoformat(str(body.get("date") or today))
    except ValueError:
        raise ValueError("Choose a day.")
    if day > today + timedelta(days=1):   # the phone can be a day ahead of the NAS
        raise ValueError("That day hasn’t come yet.")
    return {"id": f"typed-{day}", "source": "typed", "at": f"{day}T00:00:00", "kg": round(kg, 4), "fat": fat}


def days(weights) -> dict:
    """One weight a day: the first from the scale, or else the typed one."""
    out = {}
    for w in sorted(weights, key=lambda w: (w["source"] == "typed", w["at"])):
        out.setdefault(w["at"][:10], w)
    return out


def _day(d) -> date:
    return date.fromisoformat(d[:10])


def _when(d, today) -> str:
    ago = (today - d).days
    return "today" if ago <= 0 else "yesterday" if ago == 1 else f"{d.day} {d:%B}" + (f" {d.year}" if d.year != today.year else "")


def _hm(hours) -> str:
    m = round(hours * 60)
    return f"{m // 60} h {m % 60} min" if m % 60 else f"{m // 60} h"


def _mins(hours) -> str:
    m = 5 * round(hours * 12)
    return "about an hour" if 55 <= m <= 65 else f"{m} min" if m < 60 else f"about {_hm(round(m / 15) / 4)}"


def _clock(x) -> str:
    """Hours after noon the day before, as a time."""
    m = (round(x * 60) + 720) % 1440
    return f"{m // 60:02}:{m % 60:02}"


class Series:
    """One number a day: {date: value}."""

    def __init__(self, by):
        self.by = {_day(d): v for d, v in by.items() if v is not None}
        self.days = sorted(self.by)
        self.last = self.days[-1] if self.days else None

    def between(self, first, last) -> list:
        return [self.by[d] for d in self.days if first <= d <= last]

    def week(self, last):
        got = self.between(last - timedelta(days=6), last)
        return sum(got) / len(got) if got else None

    def before(self) -> list:
        """The 60 days before the latest week."""
        return self.between(self.last - timedelta(days=66), self.last - timedelta(days=7)) if self.last else []

    def usual(self):
        """(low, middle, high), or None until there's two weeks of it."""
        got = sorted(self.before())
        return (got[len(got) // 10], median(got), got[-1 - len(got) // 10]) if len(got) >= 14 else None

    def pace(self):
        """How much it changes a week, over the last six. None until there's enough to say."""
        got = [((d - self.last).days, self.by[d]) for d in self.days if (self.last - d).days < 42]
        if len(got) < 5 or got[-1][0] - got[0][0] < 14:
            return None
        mx, my = (sum(x[i] for x in got) / len(got) for i in (0, 1))
        return 7 * sum((x - mx) * (y - my) for x, y in got) / sum((x - mx) ** 2 for x, _ in got)


def _weight(s, unit, today):
    last = f"Last weigh-in {said(s.by[s.last], unit)}, {_when(s.last, today)}"
    pace = s.pace()
    if (today - s.last).days > OLD:
        return said(s.by[s.last], unit), f"Last weigh-in {_when(s.last, today)}", "Not weighed lately"
    if pace is None:
        return said(s.by[s.last], unit), f"Weighed {_when(s.last, today)}. After two weeks of weigh-ins, this says where it’s going.", f"Weighed {_when(s.last, today)}"
    if abs(pace) < STEADY:
        return "Holding steady", last, "Holding steady"
    way = f"{'Gaining' if pace > 0 else 'Losing'} about {said(abs(pace), unit)} a week"
    return way, last, way


def _fat(s, unit, today):
    big = f"{s.week(s.last):.1f}% body fat"
    if (today - s.last).days > OLD:
        return f"{s.by[s.last]:.1f}% body fat", f"Last measured {_when(s.last, today)}", "Not measured lately"
    then = s.week(s.last - timedelta(days=28))
    if then is None:
        return big, f"Measured {_when(s.last, today)}", f"Measured {_when(s.last, today)}"
    gap = round(s.week(s.last) - then, 1)
    change = "The same as four weeks before" if not gap else f"{'Up' if gap > 0 else 'Down'} {abs(gap):.1f} points in four weeks"
    return big, f"This week’s average. {change}.", change


def _sleep(s, nights, today):
    big = f"{_hm(s.week(s.last))} a night"
    if (today - s.last).days > OLD:
        return big, f"In the week to {_when(s.last, today)}", "Nothing lately"
    usual = s.usual()
    if not usual:
        return big, "This week’s average. Your usual shows after three weeks.", "This week’s average"
    gap = s.week(s.last) - sum(s.before()) / len(s.before())
    than = "About as much as usual" if abs(gap) < 1 / 3 else f"{_mins(abs(gap)).capitalize()} {'more' if gap > 0 else 'less'} than usual"
    bed = Series({n["day"]: _hours(n["start"], n["day"]) for n in nights})
    late = bed.week(bed.last) - sum(bed.before()) / len(bed.before())
    went = "" if abs(late) < 1 / 3 else f" You’ve gone to bed {_mins(abs(late))} {'later' if late > 0 else 'earlier'}."
    return big, f"{than} this week.{went}", than


def _pulse(s, unit, today):
    now, usual = s.week(s.last), s.usual()
    if (today - s.last).days > OLD:
        return f"{round(now)} bpm", f"In the week to {_when(s.last, today)}", "Nothing lately"
    if not usual:
        return f"{round(now)} bpm", "This week’s average. Your usual shows after three weeks.", "This week’s average"
    lo, hi = round(usual[0]), round(usual[2])
    than = "Lower than usual" if round(now) < lo else "Higher than usual" if round(now) > hi else "In your usual range"
    return f"{round(now)} bpm", f"{than}, {lo} to {hi}" if than.startswith("In") else f"{than.replace('usual', 'your usual')} {lo} to {hi}", than


def _hours(at, day) -> float:
    """Hours after noon the day before `day`, so a night never crosses midnight."""
    return (datetime.fromisoformat(at) - datetime.fromisoformat(day) + timedelta(hours=12)).total_seconds() / 3600


def view(weights, nights, unit, today=None, of="weight", every=False) -> dict:
    today = today or date.today()
    k = 1 / LB if unit == "lb" else 1
    fats = [w for w in weights if w["fat"]]
    by, fat_by, night_by = days(weights), days(fats), {n["day"]: n for n in nights}
    series = {"weight": Series({d: w["kg"] for d, w in by.items()}), "fat": Series({d: w["fat"] for d, w in fat_by.items()}),
              "sleep": Series({n["day"]: n["asleep"] for n in nights}), "pulse": Series({n["day"]: n["pulse"] for n in nights})}
    tell = {"weight": lambda s: _weight(s, unit, today), "fat": lambda s: _fat(s, unit, today), "sleep": lambda s: _sleep(s, nights, today), "pulse": lambda s: _pulse(s, unit, today)}
    say = {"weight": lambda v: said(v, unit), "fat": lambda v: f"{v:.1f}%", "sleep": _hm, "pulse": lambda v: f"{round(v)} bpm"}
    out = {"of": of, "unit": unit, "today": today.isoformat(), "tabs": [[key, "Resting HR" if key == "pulse" else name] for key, name in NAMES.items()], "any": bool(series[of].days)}
    out["others"] = [{"key": key, "name": NAMES[key], "sub": tell[key](s)[2], "value": say[key](s.week(s.last))} for key, s in series.items() if key != of and s.days]
    s = series[of]
    if not s.days:
        return {**out, "points": [], "months": [], "more": 0}
    out["big"], out["sub"], _ = tell[of](s)

    points = []
    for d in s.days:
        name, v = f"{d:%a} {d.day} {d:%b}" + (f" {d.year}" if d.year != today.year else ""), s.by[d]
        p = {"day": d.toordinal(), "y": v, "avg": s.week(d), "told": say[of](s.week(d)), "when": f"Week to {name}", "about": f"{say[of](v)} that day"}
        if of == "weight":
            p["y"], p["avg"] = v * k, p["avg"] * k
        elif of == "sleep":
            n = night_by[d.isoformat()]
            start, end = _hours(n["start"], n["day"]), _hours(n["end"], n["day"])
            p = {"day": p["day"], "y": v, "avg": v, "from": start, "to": end, "told": f"{_clock(start)} to {_clock(end)}", "when": name, "about": f"{_hm(v)} asleep"}
        elif of == "pulse":
            p["about"] = f"{round(v)} that night"
        points.append(p)
    out["points"] = points
    if of == "pulse" and s.usual():
        out["usual"] = [s.usual()[0], s.usual()[2]]
    if of == "sleep" and s.usual():
        old = [p for p in points if s.last.toordinal() - 66 <= p["day"] <= s.last.toordinal() - 7]
        out["usual"] = [median(p["from"] for p in old), median(p["to"] for p in old)]

    if of in ("weight", "fat"):
        got = sorted(weights if of == "weight" else fats, key=lambda w: (w["at"], w["source"] != "typed"), reverse=True)
        rows = [{"id": w["id"], "typed": w["source"] == "typed", "date": w["at"][:10], "value": say[of](w["kg" if of == "weight" else "fat"]),
                 "sub": ", ".join(x for x in ["Typed in" if w["source"] == "typed" else "", f"{w['fat']:.1f}% body fat" if of == "weight" and w["fat"] else said(w["kg"], unit) if of == "fat" else ""] if x),
                 "number": f"{w['kg'] * k:.1f}", "fat_number": f"{w['fat']:g}" if w["fat"] else ""} for w in got]
    else:
        rows = [{"date": p_day.isoformat(), "value": say[of](s.by[p_day]), "sub": p["told"] if of == "sleep" else ""} for p_day, p in reversed(list(zip(s.days, points)))]
    months = []
    for r in rows if every else rows[:RECENT]:
        d = _day(r["date"])
        if not months or months[-1]["name"] != f"{d:%B %Y}":
            months.append({"name": f"{d:%B %Y}", "rows": []})
        months[-1]["rows"].append({**r, "day": f"{d:%a} {d.day}"})
    return {**out, "months": months, "more": 0 if every else max(0, len(rows) - RECENT)}
