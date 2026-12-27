"""A gym plan, read from pasted text.

  - notes with what was lifted: "Monday 16th Oct", then "Back squat 255x5(8)/x5(9)"
  - a table of exercises for each day: "Exercise | Sets × reps | Effort"
  - a table with a row for each week and a column for each lift
  - lines: "Calf raise 3×12, 2 RIR", in any of the ways gymwords knows. Nothing has to say how hard it was
Any of them, in the middle of a longer document.

A programme is {"name", "unit", "weeks", "start", "days": [day]}, and a day is
{"day": 0–6 or None, "title", "exercises": [...], "weekly": {week: [...]}}. An
exercise is {"name", "note", "sets"}, with the sets as lifts.planned gives them.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import gymwords, lifts
from .plan import DAYS, PLAN_TABLES, day_of, month_day, table_rows  # noqa: F401  DAYS is used by gym.py

_DAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?s?"
SHORT = re.compile(r"(\d+\s*[x×]|\d+ sets)[^.]{0,30}$", re.I)  # "Curl | 3x12", two cells of a table without a heading
_XY = re.compile(r"\d+\s*[x×]\s*(\d|AMRAP)", re.I)


def _is_list(row):
    return len(row) > 1 and bool(re.match(r"(exercise|movement|lift)s?$", row[0], re.I)) and bool(re.match(r"sets", row[1], re.I))


def _is_block(row):
    return len(row) > 2 and bool(re.match(r"(wk|week)$", row[0], re.I)) and not any(day_of(c) is not None for c in row[1:])


TABLES = [(_is_list, lambda c: bool(_XY.match(c[1]))),
          (gymwords.is_table, lambda c: bool(re.match(r"[A-Za-z]", c[0])) and sum(bool(re.match(r"\d", x)) for x in c[1:]) > 1),
          (_is_block, lambda c: bool(re.match(r"\d+$", c[0])) and any(_XY.search(x) for x in c[1:]))]


def exercises(name, text, how, unit, note="") -> list[dict]:
    """One line of a plan. "Dead bug + side plank" with "2×8 + 2×30 s" is two exercises."""
    sets = lifts.planned(text, how, unit)
    since = re.search(r"(?:from|start(?:ing|s)?(?: in)?) week (\d+)", f"{text} {note}", re.I)
    inner = re.search(r"\s*\(([^)]*)\)\s*$", name)
    if inner:
        name, note = name[:inner.start()], ". ".join(x for x in (inner[1], note) if x)
    name = name.strip(" *:–-")
    names, chunks = re.split(r"\s+\+\s+", name), re.split(r"\s+\+\s+", text)
    if len(names) > 1 and len(names) == len(chunks):
        return [x for n, c in zip(names, chunks) for x in exercises(n, c, how, unit, note)]
    if len(names) > 1 and re.search(r"\beach\b(?! (?:side|leg|arm))", text, re.I):
        return [x for n in names for x in exercises(n, re.sub(r"\s*\beach\b", "", text, flags=re.I), how, unit, note)]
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


def notes_date(text, today, month_first=False):
    """"Monday 16th Oct" is the latest one that was really a Monday. Also "16/10/23"."""
    m = re.match(rf"({_DAY})\b", text, re.I)
    rest = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text[m.end():] if m else text, flags=re.I)
    year = re.search(r"\b\d{4}\b", rest)
    n = re.search(r"(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})(?:\2(\d{4}|\d{2}))?(?![\d/.-])", rest)
    found = None
    if n:
        d, mo = (int(n[3]), int(n[1])) if (month_first or int(n[3]) > 12) and int(n[1]) <= 12 else (int(n[1]), int(n[3]))
        year = n[4]
        try:
            found = date(int(year) + (2000 if len(year) == 2 else 0) if year else today.year, mo, d)
        except ValueError:
            return None
    found = found or month_day(rest.title(), today)
    if not found or year:
        return found
    for back in range(0, 12):
        try:
            d = found.replace(year=today.year - back)
        except ValueError:
            continue
        if d <= today and (not m or d.weekday() == day_of(text)):
            return d
    return None


_DATE = re.compile(r"(\d{4}-\d\d-\d\d|\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?(?![\d%])|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?[A-Za-z]{3,9}\.?(?:,?\s+\d{4})?\b|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?\b(?:,?\s+\d{4})?)\s*[:–-]*\s*(.*)$")


def _dated(line, today, month_first):
    """(day, title, date) when a line starts with a date alone, as "16 Oct" or "16/10/23 Push"."""
    m = _DATE.match(line) if len(line) < 60 else None
    when = notes_date(m[1].replace(" of ", " "), today, month_first) if m else None
    return (when.weekday(), m[2][:1].upper() + m[2][1:], when) if when else None


def _join(text):
    """Put back lines that were cut in the middle of the sets."""
    out = []
    for line in text.replace("\r", "").split("\n"):
        line = line.strip(" ") if "\t" in line.strip() else line.strip()  # an empty first cell counts
        if out and out[-1] and line and (re.match(r"\(\d", line) or out[-1].endswith("/") and re.match(r"[\dx×]", line)):
            out[-1] += line
        else:
            out.append(line)
    return "\n".join(out)


def _heading(line, today, month_first=False):
    """(day, title, date) if this line starts a day."""
    if len(line) > 60 or line.endswith(".") or _XY.search(line):
        return None
    m = re.match(rf"({_DAY})\b\s*(.*)$", line, re.I)
    if m:
        when = notes_date(line, today, month_first)
        title = "" if when else re.sub(r"\s*\(.*?\)", "", m[2]).strip(" :–-,")
        return day_of(line), title[:1].upper() + title[1:], when
    m = re.match(r"((?:day|workout|session)\s*[\dA-Z]\b)\s*[:–-]*\s*(.*)$", line, re.I)
    return (None, m[2].strip() or m[1].capitalize(), None) if m else None


def read(text, unit="lb", today=None, fixes=None, force=False, first=None) -> dict:
    """{"programme", "logged": [{"date", "title", "exercises"}], "ask", "skipped",
    "undated"}. Raises ValueError. `first` is the day of the first workout, for notes that never say. `fixes` answers questions in `ask` by their place: {0: 9.0}. With `force`, `unit` is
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
    # 4/16 can only be April: then every date here has the month first.
    month_first = any(int(b) > 12 and int(a) <= 12 for a, b in re.findall(r"^\D{0,12}(\d{1,2})[/.-](\d{1,2})\b", text, re.M))
    rows = [r for r in table_rows(text, TABLES + PLAN_TABLES) if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
    said = [gymwords.bare(r[0]) if len(r) == 1 else "" for r in rows]
    # With no days named, "Push" over some exercises is a day.
    named = any(x and _heading(x, today, month_first) for x in said) or any(lifts.is_log(x) for x in said)
    loose = lambda x: bool(x) and not lifts.is_log(x) and bool(gymwords.exercise(x))  # noqa: E731
    said = [x or (y if len(r) < 5 and SHORT.match(r[-1]) and loose(y) else "") for x, r, y in ((x, r, " ".join(c for c in r if c)) for x, r in zip(said, rows))]
    for at, row in enumerate(rows):
        if gymwords.is_table(row) and not (len(row) > 1 and _is_list(row) and at + 1 < len(rows) and len(rows[at + 1]) > 1 and _XY.match(rows[at + 1][1])):
            head = row
            continue
        got = gymwords.table_row(head, row) if head and gymwords.is_table(head) and len(row) > 1 else None
        if got:
            title, sets, note, day = got
            if day and (now is None or now.get("called") != day):
                h = _heading(day, today, month_first) or (None, day, None)
                now = {"day": h[0], "title": h[1], "date": h[2], "lines": [], "weekly": {}, "called": day}
                days.append(now)
            elif now is None:
                now = {"day": None, "title": f"Day {len(days) + 1}", "date": None, "lines": [], "weekly": {}}
                days.append(now)
            now["lines"].append(("plan", exercises(title, sets, "", unit, note)))
            now["table"] = True
            continue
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
        if len(row) > 1 and not said[at]:
            continue
        line = said[at]
        got = _heading(line, today, month_first)
        if not got and any(len(r) == 1 and lifts.is_log(r[0]) for r in rows[at + 1:at + 3]):
            got = _dated(line, today, month_first)
        nxt = at + 1 < len(rows) and (loose(said[at + 1]) or gymwords.is_table(rows[at + 1]))
        if not got and not named and nxt and not loose(line) and len(line) <= 40 and re.match(r"[A-Za-z]", line) and not re.search(r"[.!?,]$", line):
            got = (None, re.sub(r"\s*\(.*?\)|:$", "", line).strip(), None)
        if got:
            closed = False
            now = {"day": got[0], "title": got[1], "date": got[2], "lines": [], "weekly": {}}
            days.append(now)
            continue
        log = lifts.is_log(line)
        if now and now.get("table") and not log and not loose(line):  # the document has moved on from the workouts
            now, closed = None, True
        if closed:
            continue
        if now is None:
            if not named and loose(line):  # a list with no days at all is one workout
                now = {"day": None, "title": "Workout", "date": None, "lines": [], "weekly": {}}
                days.append(now)
            else:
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
        m = gymwords.exercise(line)
        if m:
            extra = re.search(r"\(([^)]*)\)\s*$", m[1])
            now["lines"].append(("plan", exercises(m[0], m[1], m[1], unit, extra[1] if extra and "~" not in extra[1] else "")))
        elif _XY.search(line):
            skipped.append(line)
        elif re.match(r"(week|phase|block|cycle|deload|rest)\b", line, re.I):
            continue
        elif len(line.split()) <= 5 and re.fullmatch(r"[A-Za-z][\w' -]+", line):
            now["lines"].append(("name", line))
    if not any(x[0] != "name" for d in days for x in d["lines"]) and not any(d["weekly"] for d in days):
        # Only names under each day: three sets of each, to fill in as they're done.
        for d in days:
            d["lines"] = [("plan", [{"name": x[1][:1].upper() + x[1][1:], "note": "", "sets": [{"reps": "", "lo": None, "hi": None} for _ in range(3)]}])
                          for x in d["lines"] if len(d["lines"]) > 1 and not re.match(r"(rest|off|walk|run|warm|cool|stretch|cardio)", x[1], re.I)]
    out, logged, undated = _days(days, today, first)
    if not any(d["exercises"] or d["weekly"] for d in out):
        raise ValueError("I couldn’t find any exercises in that. Write each exercise on its own line with its sets, like “Bench press 3x10” or “Curl: 3 sets of 12”.")
    more, lost, last = gymwords.weeks_said(said, out)
    rules = rules or more
    skipped += lost
    weeks = max([last] + [w for d in out for w in d["weekly"]] + [e.get("since", 1) for d in out for e in d["exercises"]])
    return {"programme": {"name": name or "", "unit": unit, "weeks": weeks, "start": start.isoformat() if start else None, "rules": rules, "days": out},
            "logged": logged, "ask": ask, "skipped": skipped, "undated": undated}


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


def when_done(days, today, first=None) -> list:
    """The date of each day in the notes. Ones without their own follow on from the one before, or
    lead up to the one after. None for all of them when no day has one and `first` isn't given."""
    known = [d["date"] for d in days if d["date"]]
    if not known and first and days:
        # The first one, or the same week if that day has another name.
        days = [{**days[0], "date": first if days[0]["day"] is None else first + timedelta(days=(days[0]["day"] - first.weekday()) % 7)}] + days[1:]
        known = [days[0]["date"]]
    if not known:
        return [None] * len(days)
    turned = sum(a > b for a, b in zip(known, known[1:])) > sum(a < b for a, b in zip(known, known[1:]))  # the newest at the top
    if turned:
        days = days[::-1]
    out = [d["date"] for d in days]
    for i in range(1, len(days)):
        if not out[i] and out[i - 1]:
            out[i] = out[i - 1] + timedelta(days=2 if days[i]["day"] is None else (days[i]["day"] - out[i - 1].weekday()) % 7 or 7)
    for i in range(len(days) - 2, -1, -1):
        if not out[i]:
            out[i] = out[i + 1] - timedelta(days=2 if days[i]["day"] is None else (out[i + 1].weekday() - days[i]["day"]) % 7 or 7)
    return out[::-1] if turned else out


def _days(days, today, first=None):
    """Days with something in them. Notes repeat the same day week after week: the latest is the plan, and all are history."""
    out, logged = [], []
    did = [d for d in days if any(x[0] == "log" for x in d["lines"])]
    dates = when_done(did, today, first)
    whens = {id(d): w for d, w in zip(did, dates)}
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
        if logs:
            when = whens[id(d)]
            if when and when <= today:
                logged.append({"date": when.isoformat(), "title": d["title"], "guessed": not d["date"], "exercises": done})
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
    return out, logged, sum(w is None for w in dates)


def label(day) -> str:
    return day["title"] or (["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][day["day"]] if day["day"] is not None else "Workout")

