"""A gym plan, read from pasted text.

  - notes with what was lifted: "Monday 16th Oct", then "Back squat 255x5(8)/x5(9)"
  - a table of exercises for each day: "Exercise | Sets × reps | Effort"
  - a table with a row for each week and a column for each lift
  - lines: "Calf raise 3×12, 2 RIR"
Any of them, in the middle of a longer document.

A programme is {"name", "unit", "weeks", "start", "days": [day]}, and a day is
{"day": 0–6 or None, "title", "exercises": [...], "weekly": {week: [...]}}. An
exercise is {"name", "note", "sets"}, with the sets as lifts.planned gives them.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import lifts
from .plan import DAYS, PLAN_TABLES, day_of, month_day, table_rows  # noqa: F401  DAYS is used by gym.py

_DAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?s?"
_XY = re.compile(r"\d+\s*[x×]\s*(\d|AMRAP)", re.I)


def _is_list(row):
    return len(row) > 1 and bool(re.match(r"(exercise|movement|lift)s?$", row[0], re.I)) and bool(re.match(r"sets", row[1], re.I))


def _is_block(row):
    return len(row) > 2 and bool(re.match(r"(wk|week)$", row[0], re.I)) and not any(day_of(c) is not None for c in row[1:])


TABLES = [(_is_list, lambda c: bool(_XY.match(c[1]))),
          (_is_block, lambda c: bool(re.match(r"\d+$", c[0])) and any(_XY.search(x) for x in c[1:]))]


def exercises(name, text, how, unit, note="") -> list[dict]:
    """One line of a plan. "Dead bug + side plank" with "2×8 + 2×30 s" is two exercises."""
    sets = lifts.planned(text, how, unit)
    since = re.search(r"start(?:ing)? (?:in )?week (\d+)", f"{text} {note}", re.I)
    inner = re.search(r"\s*\(([^)]*)\)\s*$", name)
    if inner:
        name, note = name[:inner.start()], ". ".join(x for x in (inner[1], note) if x)
    name = name.strip(" *:–-")
    names, chunks = re.split(r"\s+\+\s+", name), re.split(r"\s+\+\s+", text)
    if len(names) > 1 and len(names) == len(chunks):
        return [x for n, c in zip(names, chunks) for x in exercises(n, c, how, unit, note)]
    warm = "warm" in note.lower()
    if re.fullmatch(r"easy|controlled|light", how.strip(), re.I):
        note = ". ".join(x for x in (how.strip().capitalize(), note) if x)
    return [{"name": name[:1].upper() + name[1:], "note": note[:1].upper() + note[1:], "sets": [{**s, "warm": True} if warm else s for s in sets],
             **({"since": int(since[1])} if since else {})}] if sets else []


def _cell(lift, cell, unit):
    """One lift in one week: "1×3 @ RPE 7 + 2×4", or "Pause DL 2×3" for another lift that week."""
    m = _XY.search(cell)
    if not m:
        return []
    before = re.sub(r"^(skip|deload|rest)\b[.:]?\s*", "", cell[:m.start()], flags=re.I).strip(" :")
    note = "Deload week" if re.match(r"deload", cell, re.I) else ""
    return exercises(before or lift, cell[m.start():], "", unit, note)


def notes_date(text, today):
    """"Monday 16th Oct" is the latest one that was really a Monday."""
    m = re.match(rf"({_DAY})\b", text, re.I)
    rest = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text[m.end():]) if m else text
    found = month_day(rest, today)
    if not found or re.search(r"\d{4}", rest):
        return found
    for back in range(0, 12):
        try:
            d = found.replace(year=today.year - back)
        except ValueError:
            continue
        if d <= today and (not m or d.weekday() == day_of(text)):
            return d
    return None


def _join(text):
    """Put back lines that were cut in the middle of the sets."""
    out = []
    for line in text.replace("\r", "").split("\n"):
        line = line.strip()
        if out and out[-1] and line and (re.match(r"\(\d", line) or out[-1].endswith("/") and re.match(r"[\dx×]", line)):
            out[-1] += line
        else:
            out.append(line)
    return "\n".join(out)


def _heading(line, today):
    """(day, title, date) if this line starts a day."""
    if len(line) > 60 or line.endswith(".") or _XY.search(line):
        return None
    m = re.match(rf"({_DAY})\b\s*(.*)$", line, re.I)
    if m:
        when = notes_date(line, today)
        title = "" if when else re.sub(r"\s*\(.*?\)", "", m[2]).strip(" :–-,")
        return day_of(line), title[:1].upper() + title[1:], when
    m = re.match(r"((?:day|workout|session)\s*[\dA-Z]\b)\s*[:–-]*\s*(.*)$", line, re.I)
    return (None, m[2].strip() or m[1].capitalize(), None) if m else None


def read(text, unit="lb", today=None, fixes=None, force=False) -> dict:
    """{"programme", "logged": [{"date", "title", "exercises"}], "ask", "skipped"}. Raises
    ValueError. `fixes` answers questions in `ask` by their place: {0: 9.0}. With `force`, `unit` is
    certain; otherwise the text can say."""
    today = today or date.today()
    text = _join(text)
    units = [u.lower() for u in re.findall(r"\d\s*(kg|lbs?)\b", text, re.I)]
    unit = ("kg" if units.count("kg") * 2 > len(units) else "lb") if units and not force else unit
    rules = _rules(text)
    star = "marked *" in text
    days, ask, skipped = [], [], []
    now = head = name = None
    start = None
    first_line, closed = True, False
    for row in table_rows(text, TABLES + PLAN_TABLES):
        if any(is_head(row) for is_head, _ in PLAN_TABLES) and not _is_block(row) and not _is_list(row):
            now, head, closed = None, None, True  # the running part of the document
            continue
        if _is_list(row) or _is_block(row):
            head = row
            continue
        if head and _is_list(head) and len(row) > 1 and _XY.match(row[1]):
            if now is None:
                now = {"day": None, "title": f"Day {len(days) + 1}", "date": None, "lines": [], "weekly": {}}
                days.append(now)
            now["lines"].append(("plan", exercises(row[0], row[1], row[2] if len(row) > 2 else "", unit)))
            for e in now["lines"][-1][1]:
                e.update({"star": True} if "*" in row[0] and star else {})
            now["table"] = True
            continue
        if head and _is_block(head) and re.match(r"\d+$", row[0]):
            if now is None:
                now = {"day": None, "title": "Main lifts", "date": None, "lines": [], "weekly": {}}
                days.append(now)
            week = now["weekly"].setdefault(int(row[0]), [])
            for title, cell in zip(head[1:], row[1:]):
                if re.match(r"week", title, re.I):
                    when = month_day(cell, today)
                    if when and not start:
                        start = when - timedelta(days=when.weekday() + 7 * (int(row[0]) - 1))
                else:
                    week += _cell(title, cell, unit)
            continue
        head = None
        if len(row) > 1:
            continue
        line = row[0]
        got = _heading(line, today)
        if got:
            closed = False
            now = {"day": got[0], "title": got[1], "date": got[2], "lines": [], "weekly": {}}
            days.append(now)
            continue
        log = lifts.is_log(line)
        if now and now.get("table") and not log:  # the document has moved on from the workouts
            now, closed = None, True
        if closed:
            continue
        if now is None:
            if first_line and not log and len(line) < 60:
                name = line
            first_line = False
            continue
        if log:
            try:
                sets, odd = lifts.written(log[1])
            except ValueError:
                skipped.append(line)
                continue
            for wrote, i in odd:
                if fixes and len(ask) in fixes:
                    sets[i]["rpe"] = fixes[len(ask)]
                ask.append({"exercise": log[0], "wrote": wrote, "rpe": sets[i]["rpe"]})
            now["lines"].append(("log", log[0], sets))
            continue
        m = re.match(r"^([A-Za-z0-9°][^,:;.→]{2,58}?)\s+(\d+\s*[x×]\s*(?:\d|AMRAP).{0,60})$", line, re.I)
        if m and not line.endswith("."):
            extra = re.search(r"\(([^)]*)\)\s*$", m[2])
            now["lines"].append(("plan", exercises(m[1], m[2], m[2], unit, extra[1] if extra and "~" not in extra[1] else "")))
        elif _XY.search(line):
            skipped.append(line)
        elif len(line.split()) <= 5 and re.fullmatch(r"[A-Za-z][\w' -]+", line):
            now["lines"].append(("name", line))
    out, logged = _days(days, today)
    if not any(d["exercises"] or d["weekly"] for d in out):
        raise ValueError("I couldn’t find any exercises in that. It needs days with exercises under them, like “Monday” and then “Back squat 255x5(8)/x5(9)” or “Back squat 3×5”.")
    weeks = max([1] + [w for d in out for w in d["weekly"]])
    return {"programme": {"name": name or "", "unit": unit, "weeks": weeks, "start": start.isoformat() if start else None, "rules": rules, "days": out},
            "logged": logged, "ask": ask, "skipped": skipped}


def _rules(text) -> list[dict]:
    """What a plan says about certain weeks: an extra set for the ones marked *, or half the sets."""
    out = []
    m = re.search(r"marked \*[^.]{0,40}?(one|an|\d) (?:extra|more) sets? in weeks? (\d+)(?:\s*[–-]\s*(\d+))?", text, re.I)
    if m:
        out.append({"from": int(m[2]), "to": int(m[3] or m[2]), "add": int(m[1]) if m[1].isdigit() else 1})
    m = re.search(r"week (\d+) deload[^.]{0,20}?halve the sets([^.]*)", text, re.I)
    if m:
        out.append({"from": int(m[1]), "to": int(m[1]), "half": True, **lifts.effort(m[2])})
    return out


def _days(days, today):
    """Days with something in them. Notes repeat the same day week after week: the latest is the plan, and all are history."""
    out, logged, last = [], [], None
    for d in days:
        logs = [x for x in d["lines"] if x[0] == "log"]
        done, plan = [], []
        for x in d["lines"]:
            if x[0] == "plan":
                plan += x[1]
            elif x[0] == "log":
                if done and done[-1]["name"].lower() == x[1].lower():  # its warm-ups were on a line of their own
                    done[-1]["sets"] += x[2]
                else:
                    done.append({"name": x[1], "sets": x[2]})
                    plan.append({"name": x[1], "note": "", "sets": done[-1]["sets"]})
            elif logs:
                plan.append({"name": x[1], "note": "", "sets": []})
        if d["date"]:
            last = d["date"]
        elif logs and last and d["day"] is not None:
            last += timedelta(days=(d["day"] - last.weekday()) % 7 or 7)
        if logs:
            if last and last <= today:
                logged.append({"date": last.isoformat(), "title": d["title"], "exercises": done})
            for p in plan:  # what was lifted is where to start from
                p["sets"] = [s if "lo" in s else {"reps": str(s["reps"]), "lo": s["reps"], "hi": s["reps"], "seed": s["w"],
                                                  **({"warm": True} if s["warm"] else {})} for s in p["sets"] if "lo" in s or s["reps"]]
        if not plan and not d["weekly"]:
            continue
        one = {"day": d["day"], "title": d["title"], "exercises": plan, "weekly": d["weekly"]}
        same = next((i for i, o in enumerate(out) if d["day"] is not None and o["day"] == d["day"]), None)
        if same is None:
            out.append(one)
        elif logs:
            old = {e["name"].lower(): e for e in out[same]["exercises"]}
            for e in plan:
                if not e["sets"] and e["name"].lower() in old:
                    e["sets"] = old[e["name"].lower()]["sets"]
            out[same] = one
        else:
            out[same]["exercises"] += plan
            out[same]["weekly"].update(d["weekly"])
            out[same]["title"] = out[same]["title"] or d["title"]
    out.sort(key=lambda d: 9 if d["day"] is None else d["day"])
    return out, logged


def label(day) -> str:
    return day["title"] or (["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][day["day"]] if day["day"] is not None else "Workout")

