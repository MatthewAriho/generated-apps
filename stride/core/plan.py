"""A training plan: read from pasted text, then ticked off week by week.

What it can read, on its own or in the middle of a longer document:
  - a table with a row for each week and a column for each day
  - a table of days with columns like "Weeks 1–14", for what repeats (gym days)
  - lines: "Week 3", then "Tue: 25' easy" and so on
"""
from __future__ import annotations

import csv
import re
from datetime import date, datetime, timedelta
from statistics import median

from . import sessions

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_DAY = r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun)(?:day|sday|nesday|rsday|urday|s|rs)?"
NOTHING = re.compile(r"^(|[-–—]+|off\b.*|rest( day)?\b.*|mobility.*)$", re.I)
GYM = re.compile(r"\b(gym|squat|bench|deadlift|SBD|lift|weights|strength|upper|lower|push|pull|legs)\b", re.I)
RACE = re.compile(r"\b(marathon|half|10K|5K|race)\b", re.I)
RUN_WALK = re.compile(r"^(\d+)'\s*(?:run/walk\s*)?(\d+)/(\d+)\b")
REPS = re.compile(r"^(?:(\d+)'\s*easy,\s*)?(\d+)\s*[x×]\s*(\d+)'\s*([a-z]*)\s*/\s*(\d+)'\s*([a-z]*)(?:,\s*(\d+)'\s*easy)?\s*$", re.I)


def day_of(text):
    m = re.match(rf"\s*{_DAY}\b", text, re.I)
    return DAYS.index(m[1].title()) if m else None


def month_day(text, near: date):
    """"Oct 19", "19 October" or "2026-10-19". With no year, the nearest one."""
    m = re.search(r"\d{4}-\d\d-\d\d", text)
    if m:
        return datetime.strptime(m[0], "%Y-%m-%d").date()
    m = re.search(r"\b([A-Z][a-z]{2})[a-z]*\.? (\d{1,2})\b(?:,? (\d{4}))?", text) or None
    parts = m.groups() if m else None
    if not parts:
        m = re.search(r"\b(\d{1,2}) ([A-Z][a-z]{2})[a-z]*\.?(?: (\d{4}))?", text)
        parts = (m[2], m[1], m[3]) if m else None
    if not parts:
        return None
    found = []
    for year in [int(parts[2])] if parts[2] else range(near.year - 1, near.year + 2):
        try:
            found.append(datetime.strptime(f"{parts[0]} {parts[1]} {year}", "%b %d %Y").date())
        except ValueError:
            pass
    return min(found, key=lambda d: abs((d - near).days)) if found else None


def _cells(line):
    if "\t" in line:
        return [c.strip() for c in line.split("\t")]
    if "|" in line:
        return [c.strip() for c in line.strip().strip("|").split("|")]
    if line.count(",") > 2:
        return [c.strip() for c in next(csv.reader([line]))]
    return [line.strip()]


def _is_weeks(row):
    return len(row) > 1 and bool(re.match(r"(wk|week)\b", row[0], re.I)) and any(day_of(c) is not None for c in row[1:])


def _is_days(row):
    return len(row) > 1 and row[0].lower() in ("day", "") and all(re.match(r"weeks? \d+", c, re.I) for c in row[1:])


PLAN_TABLES = [(_is_weeks, lambda cells: bool(re.match(r"\d+$", cells[0]))), (_is_days, lambda cells: day_of(cells[0]) is not None)]


def table_rows(text, tables=PLAN_TABLES):
    """Lines as rows. Some apps copy a table with every cell on its own line: that's put back
    together. `tables` says what a heading looks like, and what a row under it does."""
    rows = [r for r in map(_cells, text.replace("\r", "").replace("’", "'").replace("′", "'").split("\n")) if any(r)]
    if any(is_head(r) for r in rows for is_head, _ in tables):
        return rows
    flat, out, i = [r[0] if len(r) == 1 else ", ".join(r) for r in rows], [], 0
    while i < len(flat):
        for n in range(2, 9):  # narrowest first: a wider one could swallow the first rows
            head, under = flat[i:i + n], flat[i + n:i + 2 * n]
            is_row = next((row for is_head, row in tables if is_head(head) and len(under) == n and row(under)), None)
            if is_row:
                out.append(head)
                i += n
                while i + n <= len(flat) and is_row(flat[i:i + n]):
                    out.append(flat[i:i + n])
                    i += n
                break
        else:
            out.append([flat[i]])
            i += 1
    return out


def _split(cell, day):
    """One cell as [(day, kind, text, named)]. It can name other days: "Sat 15' easy. Sun: the race"."""
    out = []
    for piece in re.split(rf"(?:^|(?<=\. )|(?<=\n))(?={_DAY}\b)", cell):
        if not piece or re.fullmatch(_DAY, piece):
            continue
        m = re.match(rf"{_DAY}\b(?: [A-Z][a-z]{{2}} \d+)?:? +(?=\S)", piece)
        # "Sun Run 10K" is the name of a race, not something to do on Sunday.
        named = bool(m) and not (day is not None and re.match(r"[A-Z]", piece[m.end():]) and ":" not in m[0])
        d, body = (DAYS.index(m[1]), piece[m.end():]) if named else (day, piece)
        for part in re.split(r"\s*(?:\+|,|;)?\s*(?=\bGym:)", body.strip()):
            part = part.strip().rstrip(".").strip()
            if d is None or NOTHING.match(part):
                continue
            gym = part.lower().startswith("gym")
            out.append((d, "gym" if gym or GYM.search(part) and "'" not in part and " km" not in part and "run" not in part.lower() else "run",
                        re.sub(r"^gym:?\s*", "", part, flags=re.I) or "Gym", named))
    return out


def read(text: str, start: date | None = None, today: date | None = None) -> dict:
    """{"start": first Monday, "weeks": [[item, ...], ...]}. Raises ValueError in plain words."""
    today = today or date.today()
    weeks, spans, first, head, now = {}, [], None, None, None
    for row in table_rows(text):
        if _is_weeks(row) or _is_days(row):
            head = row
            continue
        if head and _is_weeks(head) and re.match(r"(?:week |wk )?\d+$", row[0], re.I):
            n = int(re.search(r"\d+", row[0])[0])
            items = weeks.setdefault(n, [])
            for title, cell in zip(head[1:], row[1:]):
                d = day_of(title)
                if d is None or re.match(r"week", title, re.I):
                    when = month_day(cell, today)
                    if when and first is None:
                        first = when - timedelta(days=when.weekday() + 7 * (n - 1))
                else:
                    items += [(*i, "long" in title.lower()) for i in _split(cell, d)]
            continue
        if head and _is_days(head) and day_of(row[0]) is not None:
            for title, cell in zip(head[1:], row[1:]):
                a, b = (re.findall(r"\d+", title.split("(")[0]) * 2)[:2]
                spans.append((int(a), int(b), _split(cell, day_of(row[0]))))
            continue
        head = None
        line = row[0] if len(row) == 1 else ", ".join(row)
        m = re.match(r"(?:week|wk)\s*(\d+)\b(.*)$", line, re.I)
        if m and len(line) < 60:
            now = int(m[1])
            weeks.setdefault(now, [])
            when = month_day(m[2], today)
            if when and first is None:
                first = when - timedelta(days=when.weekday() + 7 * (now - 1))
            continue
        m = re.match(rf"{_DAY}\s*(?::|-|–)\s*(.+)$", line, re.I)
        if m and now is not None:
            weeks[now] += [(*i, "long" in m[2].lower()) for i in _split(m[2], DAYS.index(m[1].title()))]
    has_runs = any(i[1] == "run" for w in weeks.values() for i in w)
    # The table of what repeats: only its gym days when the runs are given week by week.
    for a, b, found in spans:
        for n in range(a, min(b, a + 104) + 1):
            if weeks and has_runs and n not in weeks:
                continue
            weeks.setdefault(n, []).extend((*i, "long" in i[2].lower()) for i in found if i[1] == "gym" or not has_runs)
    weeks = {n: w for n, w in weeks.items() if 0 < n <= 104}
    if not any(weeks.values()):
        raise ValueError("I couldn’t find any weeks in that. It needs a row for each week with a column for each day, or lines like “Week 1” and “Tue: easy 30 min”.")
    first = first or (start - timedelta(days=start.weekday()) if start else None)
    out = []
    for n in range(1, max(weeks) + 1):
        items = sorted(weeks.get(n, []), key=lambda i: (i[0], i[1] == "gym"))
        out.append([{"day": d, "kind": k, "text": t, "long": bool(long and k == "run"), "race": bool(named and d == 6 and RACE.search(t))}
                    for d, k, t, named, long in items])
    return {"start": first.isoformat() if first else None, "weeks": out}


# ── what one line of the plan means ──
def timer(text):
    """The interval session a line describes, if it can be done by time."""
    m = RUN_WALK.match(text)
    if m:
        whole, a, b = map(int, m.groups())
        plan = {"warmup": 0, "repeats": max(1, round(whole / (a + b))) if a + b else 0, "cooldown": 0,
                "steps": [{"kind": "easy", "seconds": a * 60}, {"kind": "walk", "seconds": b * 60}]}
    else:
        m = REPS.match(re.sub(r"\s*\(.*?\)", "", text))
        if not m:
            return None
        warm, reps, on, how, off, rest, cool = m.groups()
        plan = {"warmup": int(warm or 0) * 60, "repeats": int(reps), "cooldown": int(cool or 0) * 60,
                "steps": [{"kind": "easy" if how.lower() == "easy" else "fast", "seconds": int(on) * 60},
                          {"kind": {"walk": "walk", "rest": "rest"}.get(rest.lower(), "easy"), "seconds": int(off) * 60}]}
    try:
        return sessions.check(plan)
    except ValueError:
        return None


def minutes(text):
    return re.sub(r"(\d)\s*[x×]\s*(?=\d)", r"\1 × ", re.sub(r"(\d+)'", r"\1 min", text))


def words(item) -> tuple[str, str]:
    """(title, the rest) as the plan page shows it."""
    text = item["text"].strip()
    if item["kind"] == "gym":
        text = re.sub(r"\s*\+\s*", ", ", text)
        return text[:1].upper() + text[1:], ""
    if item["race"]:
        return text, "Race day"
    kind = "Long run" if item["long"] else "Easy run"
    m = RUN_WALK.match(text)
    if m:
        more = re.sub(r"[()]", "", text[m.end():]).strip()
        return f"Run and walk {m[1]} min", f"{m[2]} min run, {m[3]} min walk" + (f", {more}" if more else "")
    plan = timer(text)
    if plan:
        return sessions.title(plan), sessions.describe(plan)
    m = re.match(r"^(\d+(?:[–-]\d+)?)(?:'| ?(km)\b)\s*(?:easy|continuous)?\s*(.*)$", text)
    if m and not re.match(r"(?!easy)[a-z]", m[3]):
        more = m[3].strip(" ,")
        more = more[1:-1] if more.startswith("(") and more.endswith(")") else more
        more = minutes(re.sub(r"^\+\s*", "then ", more))
        return f"{kind} {m[1]} {m[2] or 'min'}", more[:1].upper() + more[1:]
    text = minutes(text)
    return text[:1].upper() + text[1:], ""


def distance(text, pace) -> float:
    """About how many km a line is. `pace` is seconds per km, for the parts given in minutes."""
    plan = timer(text)
    if plan:
        return sessions.total(plan) / pace
    t = re.sub(r"\(.*?\)|last [\d.]+ km|@[^,/+]*|/[^,+]*", "", text)
    km = (42.2 if "full" in t.lower() or re.search(r"^(?!.*half).*marathon", t, re.I) else 21.1) if re.search(r"^[^\d]*(half|marathon)\b", t, re.I) else 0.0
    for n, a, b, unit in re.findall(r"(?:(\d+)\s*[x×]\s*)?([\d.]+)(?:[–-]([\d.]+))?\s*(km|K\b|')", t):
        size = (float(a) + float(b)) / 2 if b else float(a)
        km += int(n or 1) * (size * 60 / pace if unit == "'" else size)
    return km


# ── ticking off ──
def dated(plan) -> list[dict]:
    first, out = date.fromisoformat(plan["start"]), []
    for n, week in enumerate(plan["weeks"]):
        seen = {}
        for i in week:
            when = first + timedelta(days=7 * n + i["day"])
            k = (when, i["kind"])
            seen[k] = seen.get(k, 0) + 1
            out.append({**i, "week": n, "date": when, "key": f"{when}:{i['kind']}:{seen[k]}"})
    return out


def ticked(plan, ticks, runs) -> list[dict]:
    """Every item with `done`, and `run` when a real run did it. Your own tick always wins."""
    items = dated(plan)
    by_day = {}
    for r in runs:
        by_day.setdefault(date.fromisoformat(r["start"][:10]), []).append(r)
    for shift in (0, -1, 1):  # the same day first, then a day either side
        for i in items:
            if i["kind"] == "run" and "run" not in i and ticks.get(i["key"]) is not False:
                spare = by_day.get(i["date"] + timedelta(days=shift))
                if spare:
                    i["run"] = spare.pop(max(range(len(spare)), key=lambda j: spare[j]["metres"]))
    for i in items:
        i["done"] = ticks.get(i["key"], "run" in i)
    return items


def pace_of(runs) -> float:
    paces = [r["seconds"] / r["metres"] * 1000 for r in runs[:20] if r["metres"] > 1000]
    return median(paces) if paces else 420


def _until(days):
    if days < 0:
        return ""
    if days < 14:
        return ("today", "tomorrow")[days] if days < 2 else f"in {days} days"
    return f"in {round(days / 7)} weeks"


def view(plan, ticks, runs, week=None, today=None) -> dict:
    today = today or date.today()
    first, count = date.fromisoformat(plan["start"]), len(plan["weeks"])
    items = ticked(plan, ticks, runs)
    current = (today - first).days // 7
    week = min(count - 1, max(0, current if week is None else week))
    mine = [i for i in items if i["week"] == current]
    race = next((i for i in items if i["race"] and i["date"] >= today), None)
    a, b = first + timedelta(days=7 * week), first + timedelta(days=7 * week + 6)
    if current < 0:
        title, sub = f"{count} weeks", f"Starts {_until((first - today).days)}"
    elif current >= count:
        title, sub = "Plan finished", f"{count} weeks"
    else:
        title, sub = f"Week {current + 1} of {count}", f"{race['text']} {_until((race['date'] - today).days)}" if race else ""
    days = []
    for i in (x for x in items if x["week"] == week):
        t, more = words(i)
        more = f"Instead of {i['was']}" if i.get("was") else more
        r = i.get("run")
        if r and i["done"]:
            more = f"{r['metres'] / 1000:.1f} km, ticked from {'Strava' if r['source'] == 'strava' else 'your runs'}"
        row = {"key": i["key"], "kind": i["kind"], "title": t, "sub": more, "done": i["done"], "race": i["race"],
               "timer": i["kind"] == "run" and not i["done"] and bool(timer(i["text"]))}
        if not days or days[-1]["date"] != i["date"].isoformat():
            days.append({"date": i["date"].isoformat(), "day": f"{i['date']:%a}", "today": i["date"] == today, "items": []})
        days[-1]["items"].append(row)
    dates = f"{a.day} to {b.day} {b:%B}" if a.month == b.month else f"{a.day} {a:%b} to {b.day} {b:%b}"
    return {"title": title, "sub": sub, "weeks": count, "week": week, "number": f"Week {week + 1}", "dates": dates, "current": week == current,
            "at": max(0, min(count, current + (sum(i["done"] for i in mine) / len(mine) if mine and 0 <= current < count else 0))), "days": days}


def summary(plan) -> dict:
    """What was understood, to look over before saving."""
    items = [i for w in plan["weeks"] for i in w]
    count = lambda k: sum(i["kind"] == k for i in items)  # noqa: E731
    first = date.fromisoformat(plan["start"]) if plan["start"] else None
    return {"weeks": len(plan["weeks"]), "runs": count("run"), "gym": count("gym"), "needs_start": not first,
            "from": f"{first.day} {first:%B %Y}" if first else "", "races": [i["text"] for i in items if i["race"]],
            "list": [{"week": n + 1, "days": [[DAYS[i["day"]], words(i)[0], i["kind"]] for i in w]} for n, w in enumerate(plan["weeks"])]}


def progress(plan, ticks, runs, today=None) -> dict:
    """How the plan is going, for the progress page."""
    today = today or date.today()
    items = [i for i in ticked(plan, ticks, runs) if i["kind"] == "run"]
    due = [i for i in items if i["date"] < today or i["date"] == today and i["done"]]
    pace, week = pace_of(runs), today - timedelta(days=today.weekday())
    planned = sum(distance(i["text"], pace) for i in items if week <= i["date"] < week + timedelta(days=7))
    return {"done": sum(i["done"] for i in due), "due": len(due), "km": round(planned)}
