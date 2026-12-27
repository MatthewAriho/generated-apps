"""A powerlifting workbook (.xlsx): the plan in it, and what was lifted.

Reads the two layouts LiftLog knows (liftlog/INGESTION.md has them in full). Both
put the weeks side by side, repeating the same columns:
  A  Main Movements | Sets | Reps | Load% of 1 RM | Actual Load | RPE | Notes
  B  Type | Exercise | Load | Actual Load | Sets | Reps | Perscribed RPE | Actual RPE | Daily E1RM
In B, later blocks leave Sets out: there every row is one set.
LiftLog keeps only what was lifted; this keeps what was planned as well.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime, timedelta

from . import gymread, lifts
from .plan import day_of

FIELDS = {"name": ["exercise", "movement", "main movements", "lift", "accessories"], "sets": ["sets", "set"], "reps": ["reps", "rep", "repetitions"],
          "plan": ["load", "load range", "guidance", "prescribed", "perscribed", "% of 1 rm", "percent"],
          "load": ["actual load", "load used", "weight", "actual weight", "weight used"], "rpe": ["rpe", "actual rpe", "rpe actual"],
          "plan_rpe": ["perscribed rpe", "prescribed rpe", "target rpe"], "max": ["e1rm", "1rm", "e1 rm"], "group": ["type", "category"], "notes": ["notes", "comments"]}
NOT_TRAINING = re.compile(r"^(master |stress |fatigue)|(overview|metrics|planning|meet card|warm-?up exercise)s?$", re.I)
NOT_A_LIFT = re.compile(r"^(main movements|accessories|mandatory.*|warm-?ups?|week \d+|type|exercise|load|sets|reps|notes|sum|\^|"
                        r".*(stress|soreness)|tiredness|motivation.*|per?ce?ie?ved.*|stress index.*|click the.*)$", re.I)
NOT_SETS = re.compile(r"fatigue metric|stress index|trac score", re.I)  # how the day felt, below its sets
BAD = {"", "-", "--", "—", "n/a", "na"}


def _text(v) -> str:
    if isinstance(v, (date, datetime)):  # Excel takes "10-12" for the 12th of October
        return f"{v.month}-{v.day}"
    t = re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""
    if re.fullmatch(r"-?\d+\.0", t):
        t = t[:-2]
    return "" if t.lower() in BAD or t.startswith("#") else t


def _field(v):
    """Which column this heading is: the longest name that fits, as "Actual RPE" isn't "RPE"."""
    t = _text(v).lower()
    fits = [(len(n), f) for f, names in FIELDS.items() for n in names if n in t] if t and len(t) < 40 else []
    return max(fits)[1] if fits else None


def _number(v):
    try:
        return float(_text(v).replace(",", ""))
    except ValueError:
        return None


def _header(grid):
    best = (0, 0)
    for r, row in enumerate(grid[:30]):
        got = {_field(c) for c in row} - {None}
        score = len(got) + 2 * ("name" in got) + 2 * ({"sets", "reps"} <= got)
        best = max(best, (score, -r))
    return -best[1] if best[0] >= 6 else None


def _blocks(grid, top):
    """[(week, {field: column})], one for each week across the sheet."""
    row = [_field(c) for c in grid[top]]
    by = "sets" if "sets" in row else "reps"  # what each week has one of
    sets = [c for c, f in enumerate(row) if f == by]
    name = next((c for c, f in enumerate(row) if f == "name"), None)
    if not sets or name is None:
        return []
    lead = min([name] + [c for c, f in enumerate(row[:sets[0]]) if f])
    gap = sets[1] - sets[0] if len(sets) > 1 else len(row) + 1
    out, first = [], None
    for i, s in enumerate(sets):
        start, cols = s - (sets[0] - lead), {}
        for c in range(max(0, start), min(start + gap, len(row))):
            if row[c] and row[c] not in cols:
                cols[row[c]] = c
        first = first or cols
        for f, c in first.items():  # later weeks can leave a heading out
            cols.setdefault(f, c + s - sets[0])
        week = i + 1
        for r in range(max(0, top - 8), top):
            for c in range(max(0, start), start + gap):
                m = re.match(r"week\s*(\d+)", _text(grid[r][c]) if c < len(grid[r]) else "", re.I)
                week = int(m[1]) if m else week
        out.append((week, cols))
    return out


def _unit(grid, blocks):
    """Sheets that plan "95 / 206" (kg / lb) show which of the two was written down."""
    votes = {"lb": 0, "kg": 0}
    for _, c in blocks:
        for row in grid:
            m = re.fullmatch(r"([\d.]+) ?/ ?([\d.]+)", _text(row[c["plan"]]) if c.get("plan", 999) < len(row) else "")
            got = _number(row[c["load"]]) if m and c.get("load", 999) < len(row) else None
            if got:
                lo, hi = sorted((float(m[1]), float(m[2])))
                if lo and 2 <= hi / lo <= 2.4:
                    votes["lb" if abs(got - hi) < abs(got - lo) else "kg"] += 1
    return "kg" if votes["kg"] >= 3 and votes["kg"] >= 3 * votes["lb"] else "lb"


def tab_date(name):
    m = re.search(r"(20\d\d)[.\-/](\d{1,2})[.\-/](\d{1,2})", name)
    for a, b in ((2, 3), (3, 2)) if m else ():
        try:
            return date(int(m[1]), int(m[a]), int(m[b]))
        except ValueError:
            pass
    return None


def _is_day(text):
    return len(text) < 40 and bool(re.match(r"day\s*\d+\b", text, re.I) or re.match(r"\w+day\b", text, re.I) and day_of(text) is not None)


def _tab(grid, name):
    """(programme, logged, {why: sets left out}) for one tab, or None if it isn't training."""
    top = _header(grid)
    blocks = _blocks(grid, top) if top is not None else []
    if not blocks:
        return None
    unit, days, logged = _unit(grid, blocks), {}, []
    home, by, left_out = blocks[0][1]["name"], "sets" if "sets" in blocks[0][1] else "reps", {}
    for week, c in blocks:
        def cell(row, f):
            return _text(row[c[f]]) if f in c and 0 <= c[f] < len(row) else ""
        own = sum(1 for row in grid[top + 1:] if cell(row, "name") and _number(cell(row, "name")) is None and not NOT_A_LIFT.match(cell(row, "name")))
        day, title, order, lift, skip, before, said = None, "", 1, None, False, "", ""
        # Weeks can sit a few rows apart, so one that names its days itself doesn't take the first week's.
        left = () if c["name"] != home and sum(_is_day(cell(row, "name")) for row in grid) > 1 else range(0, home + 1)
        for r, row in enumerate(grid):
            if r < top - 6:
                continue
            label = cell(row, "name") if own > 2 or r <= top else ""
            if (not label or _number(label) is not None) and own <= 2 and home < len(row):
                label = _text(row[home])
            # The day can be over the first column of the block, or only beside the first week.
            seen = [label] + [_text(row[i]) for i in left if i < len(row)]
            heads = [h for h in seen if _is_day(h)]
            if heads and _number(cell(row, "reps")) is None:
                if lift:  # the first one is over the headings
                    order, day, title = order + 1, None, ""
                named = re.search(r"(mon|tues|wednes|thurs|fri|satur|sun)day", " ".join(heads), re.I)
                day = day_of(named[0]) if named else day
                extra = re.split(r"\s*[-|–]\s*", max(heads, key=len))
                title = extra[2] if len(extra) > 2 else title
                lift, skip, before = None, False, ""
                continue
            if _field(cell(row, by)) == by:  # the headings again; what's just above them is the day's name
                title = title or (before if len(before) < 40 else "")
                lift = lift if r > top and not before else None
                before = ""
                continue
            if r <= top:
                before = label if label and not NOT_A_LIFT.match(label) else ""
                continue
            before = label if label and not cell(row, "reps") and not NOT_A_LIFT.match(label) else ""
            if re.match(r"metrics$", label, re.I) or any(NOT_SETS.search(_text(v)) for v in row[:max(c.values()) + 1] if isinstance(v, str)):
                skip = True
            if NOT_A_LIFT.match(label) and label:
                lift = None
                continue
            if label and _number(label) is None:
                lift, said = label, said if label == lift else ""
            if skip or not lift:
                continue
            reps, how, plan_rpe = cell(row, "reps"), cell(row, "plan"), cell(row, "plan_rpe")
            if re.match(r"\W*RPE", reps, re.I):  # a column early: "RPE 9 | Repeat Load"
                reps, how = said, f"{reps}, {how}"
            got = cell(row, "load")
            if not reps:
                if _number(got):
                    left_out["reps"] = left_out.get("reps", 0) + 1
                continue
            said = reps
            count = max(1, min(20, int(_number(cell(row, "sets")) or 1)))
            nums = [int(float(n)) for n in re.findall(r"\d+(?:\.\d+)?", reps)]
            target = {"reps": re.sub(r"\s*(sec\w*|s)\b.*|\s", "", reps.replace("-", "–"), flags=re.I), "lo": nums[0] if nums else None, "hi": nums[-1] if nums else None,
                      **({"time": True} if re.search(r"sec", reps, re.I) else {}),
                      **(lifts.effort(how) or lifts.effort("RPE " + plan_rpe if plan_rpe and _number(plan_rpe) != 0 else "")), **lifts.load(how, unit)}
            spot = days.setdefault(order, {"day": day, "title": title, "weekly": {}})
            spot["day"] = day if spot["day"] is None else spot["day"]
            into = spot["weekly"].setdefault(week, [])
            if not into or into[-1]["name"] != lift:
                into.append({"name": lift, "note": cell(row, "notes") if "notes" in c else "", "sets": []})
            into[-1]["sets"] += [dict(target) for _ in range(count)]
            rpe = lifts.effort("RPE " + cell(row, "rpe")).get("rpe") if cell(row, "rpe") else None
            each = [_number(x) for x in re.split(r"\s*[,/]\s*", got)]  # "140, 120, 130" for three sets
            pair, u = re.fullmatch(r"(\d+(?:\.\d+)?) ?(kg|lbs?)?\*?", got, re.I), unit
            if pair:
                each, u = [float(pair[1])] * count, (pair[2] or unit)[:2].lower()
            body = got.lower() in ("bw", "bodyweight", "body weight") or bool(each[0] == 0 and rpe)  # 0 with an RPE was done, with nothing on it
            if not got or got.lower() in ("no", "nd", "skip", "skipped") or each[0] == 0 and not body:
                continue  # planned, not done
            if not body and (len(each) != count or not all(w and 0 < w <= lifts.MOST[u] for w in each)):
                if re.search(r"\d", got) and len(got) < 30:
                    left_out["weight"] = left_out.get("weight", 0) + count
                continue
            if not nums:
                left_out["reps"] = left_out.get("reps", 0) + count
                continue
            log = next((x for x in logged if x["week"] == week and x["order"] == order), None)
            if not log:
                log = {"week": week, "order": order, "day": day, "title": title, "exercises": []}
                logged.append(log)
            if not log["exercises"] or log["exercises"][-1]["name"] != lift:
                log["exercises"].append({"name": lift, "sets": []})
            log["exercises"][-1]["sets"] += [{"w": None if body else w, "unit": u, "reps": nums[0], "rpe": rpe if rpe and 0 < rpe <= 10 else None, "warm": False,
                                              **({"time": True} if target.get("time") else {})} for w in (each if not body else [None] * count)]
    if not days:
        return None
    # A day named twice in a week is a slip: the later one was done after the one before it.
    used, before = {}, None
    for order, d in sorted(days.items()):
        if d["day"] is not None and d["day"] in used.values() and before is not None:
            d["day"] = next((n for n in range(before + 1, 7) if n not in used.values()), d["day"])
        used[order] = before = d["day"]
    for x in logged:
        x.pop("day")
        spot = used.get(x["order"])
        x["at"] = 7 * (x.pop("week") - 1) + (spot if spot is not None else min(6, x["order"] - 1))
        x.pop("order")
    programme = {"name": re.sub(r"\s*20\d\d[.\-/]\d+[.\-/]\d+\s*", " ", name).strip() or name, "unit": unit, "weeks": max(w for w, _ in blocks), "start": None,
                 "rules": [], "days": [{**d, "exercises": []} for _, d in sorted(days.items())]}
    return programme, logged, left_out


def _calendar(grid):
    """[(first day, weeks)] when a tab lists its weeks with dates: Week 1, Week 2, Pivot, Week 1..."""
    out = []
    for row in grid:
        for a, b in zip(row, row[1:]):
            m = re.match(r"week (\d+)$", _text(a), re.I)
            if m and isinstance(b, (date, datetime)):
                if int(m[1]) == 1:
                    out.append([date(b.year, b.month, b.day), 0])
                if out:
                    out[-1][1] += 1
    return out


def read_book(data: bytes) -> dict:
    """Everything in a workbook that doesn't depend on when it was done, which is `place`'s
    part: {"tabs": [{"name", "programme", "logged", "left_out", "date"}]}, all fit for JSON."""
    try:
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise ValueError("That doesn’t open as an Excel workbook. In Google Sheets, use Download, then Microsoft Excel.")
    tabs, calendar, plain = [], [], []
    for name in book.sheetnames:
        grid = [list(r) for r in book[name].iter_rows(values_only=True, max_row=1000, max_col=min(book[name].max_column or 250, 250))]
        got = None if NOT_TRAINING.search(name.strip()) else _tab(grid, name)
        if not got:
            calendar = max(calendar, _calendar(grid), key=len)
            plain.append((name, grid))
            continue
        when = tab_date(name)
        tabs.append({"name": name, "programme": got[0], "logged": got[1], "left_out": got[2], "date": when and when.isoformat(), "how": "tab" if when else ""})
    for name, grid in plain if not tabs else []:  # not laid out like either: read it as if it were pasted
        lines = [[_text(c) for c in row] for row in grid]
        lines = [next(c for c in r if c) if sum(map(bool, r)) == 1 else "\t".join(r).rstrip() for r in lines if any(r)]
        try:
            p = gymread.read("\n".join(lines))["programme"]
        except ValueError:
            continue
        tabs.append({"name": name, "programme": {**p, "name": p["name"] or name}, "logged": [], "left_out": {}, "date": None, "how": ""})
    if not tabs:
        raise ValueError("I couldn’t find a training plan in that workbook. It needs columns for exercise, sets and reps.")
    # The calendar's blocks, when they can only be one run of the tabs without a date.
    main = [t for t in tabs if not t["name"].lower().startswith("pivot")]
    fits = [i for i in range(len(main) - len(calendar) + 1) if all(not t["date"] and t["programme"]["weeks"] == n for t, (_, n) in zip(main[i:], calendar))]
    if len(calendar) > 2 and len(fits) == 1:
        for t, (day, _) in zip(main[fits[0]:], calendar):
            t.update(date=day.isoformat(), how="calendar")
    return {"tabs": tabs}


def _monday(day):
    """A block dated on a Sunday starts the next day."""
    return day + timedelta(days=1 if day.weekday() == 6 else -day.weekday())


def when(tabs, first=None, starts=None) -> list:
    """[(the Monday each tab starts, or None, how that's known)]. `starts` is what was chosen, by the tab's name."""
    starts, days, how, before = starts or {}, [], [], None
    span = [timedelta(days=7 * t["programme"]["weeks"]) for t in tabs]
    for t in tabs:
        day, why = date.fromisoformat(t["date"]) if t["date"] else None, t["how"]
        if day and why == "tab" and before and day < before:  # a year typed wrong: the tabs are in order
            try:
                later = day.replace(year=day.year + 1)
                day, why = (later, "year") if later >= before else (day, why)
            except ValueError:
                pass
        if day and why == "tab" and day == before:
            why = "twice"
        before = day or before
        if t["name"] in starts:
            day, why = starts[t["name"]], "chosen"
        days.append(day and _monday(day))
        how.append(why)
    for i in reversed(range(len(tabs))):
        after = next((d for d in days[i + 1:] if d), None)
        # Two tabs with one date, or a week back after a break: it led up to the one after.
        if after and (how[i] == "twice" or not days[i] and re.search(r"\breturn\b", tabs[i]["name"], re.I)):
            days[i], how[i] = after - span[i], how[i] or "before"
    follows = _monday(first) if first else None
    for i in range(len(tabs)):
        if how[i] == "twice" and days[i] < (follows or days[i]) and not any(days[i + 1:]):
            days[i] = follows
        if not days[i] and follows:
            days[i], how[i] = follows, "after"
        follows = days[i] + span[i] if days[i] else follows
    return list(zip(days, how))


def place(book, first=None, starts=None, out=()) -> dict:
    """{"tabs": [{"name", "programme"}], "logged": [...], "undated": workouts with no date yet, "blocks":
    [...]}. `first` is when the first tab without a date started; the ones after it follow on. `out` isn't wanted."""
    tabs, logged, undated, blocks = [], [], 0, []
    for t, (day, how) in zip(book["tabs"], when(book["tabs"], first, starts)):
        tabs.append({"name": t["name"], "programme": {**t["programme"], "start": day and day.isoformat()}})
        if not t["logged"]:
            continue
        blocks.append({"name": t["name"], "start": day and day.isoformat(), "how": how, "weeks": t["programme"]["weeks"], "workouts": len(t["logged"]), "on": t["name"] not in out,
                       "sets": sum(len(e["sets"]) for x in t["logged"] for e in x["exercises"]), "left_out": t["left_out"]})
        if t["name"] in out:
            continue
        undated += 0 if day else len(t["logged"])
        logged += [{"date": (day + timedelta(days=x["at"])).isoformat(), "title": x["title"], "exercises": x["exercises"], "tab": t["name"], "guessed": how not in ("tab", "chosen")}
                   for x in t["logged"] if day]
    return {"tabs": tabs, "logged": logged, "undated": undated, "blocks": blocks}


def read(data: bytes, first=None) -> dict:
    return place(read_book(data), first)
