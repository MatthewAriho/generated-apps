"""A powerlifting workbook (.xlsx): the plan in it, and what was lifted.

Reads the two layouts LiftLog knows (liftlog/INGESTION.md has them in full). Both
put the weeks side by side, repeating the same columns:
  A  Main Movements | Sets | Reps | Load% of 1 RM | Actual Load | RPE | Notes
  B  Type | Exercise | Load | Actual Load | Sets | Reps | Perscribed RPE | Actual RPE | Daily E1RM
LiftLog keeps only what was lifted; this keeps what was planned as well.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date, timedelta

from . import lifts
from .plan import day_of

FIELDS = {"name": ["exercise", "movement", "main movements", "lift", "accessories"], "sets": ["sets", "set"], "reps": ["reps", "rep", "repetitions"],
          "plan": ["load", "load range", "guidance", "prescribed", "perscribed", "% of 1 rm", "percent"],
          "load": ["actual load", "load used", "weight", "actual weight", "weight used"], "rpe": ["rpe", "actual rpe", "rpe actual"],
          "plan_rpe": ["perscribed rpe", "prescribed rpe", "target rpe"], "max": ["e1rm", "1rm", "e1 rm"], "group": ["type", "category"], "notes": ["notes", "comments"]}
NOT_TRAINING = re.compile(r"^(pivot|master |stress |fatigue)|(overview|metrics|planning|meet card|warm-?up exercise)s?$", re.I)
NOT_A_LIFT = re.compile(r"^(main movements|accessories|mandatory.*|warm-?ups?|week \d+|type|exercise|load|sets|reps|notes|sum|\^|"
                        r".*(stress|soreness)|tiredness|motivation.*|per?ce?ie?ved.*|stress index.*|click the.*)$", re.I)
BAD = {"", "-", "--", "—", "n/a", "na"}


def _text(v) -> str:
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
    sets = [c for c, f in enumerate(row) if f == "sets"]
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


def _tab(grid, name, start):
    """(programme, logged) for one tab, or None if it isn't training."""
    top = _header(grid)
    blocks = _blocks(grid, top) if top is not None else []
    if not blocks:
        return None
    unit, days, logged = _unit(grid, blocks), {}, []
    home = blocks[0][1]["name"]
    for week, c in blocks:
        def cell(row, f):
            return _text(row[c[f]]) if f in c and 0 <= c[f] < len(row) else ""
        own = sum(1 for row in grid[top + 1:] if cell(row, "name") and _number(cell(row, "name")) is None and not NOT_A_LIFT.match(cell(row, "name")))
        day, title, order, lift, skip, before = None, "", 1, None, False, ""
        left = range(0, home + 1)
        for r, row in enumerate(grid):
            if r < top - 6:
                continue
            label = cell(row, "name") if own > 2 or r <= top else ""
            if (not label or _number(label) is not None) and own <= 2 and home < len(row):
                label = _text(row[home])
            # The day can be over the first column of the block, or only beside the first week.
            seen = [label] + [_text(row[i]) for i in left if i < len(row)]
            heads = [h for h in seen if len(h) < 40 and (re.match(r"day\s*\d+\b", h, re.I) or day_of(h) is not None and re.match(r"\w+day\b", h, re.I))]
            if heads and not cell(row, "reps"):
                if lift:  # the first one is over the headings
                    order, day, title = order + 1, None, ""
                named = re.search(r"(mon|tues|wednes|thurs|fri|satur|sun)day", " ".join(heads), re.I)
                day = day_of(named[0]) if named else day
                extra = re.split(r"\s*[-|–]\s*", max(heads, key=len))
                title = extra[2] if len(extra) > 2 else title
                lift, skip, before = None, False, ""
                continue
            if _field(cell(row, "sets")) == "sets":  # the headings again; what's just above them is the day's name
                title = title or (before if len(before) < 40 else "")
                lift = lift if r > top and not before else None
                before = ""
                continue
            if r <= top:
                before = label if label and not NOT_A_LIFT.match(label) else ""
                continue
            before = label if label and not cell(row, "reps") and not NOT_A_LIFT.match(label) else ""
            if re.match(r"metrics$", label, re.I):  # a summary of the week, not sets
                skip = True
            if NOT_A_LIFT.match(label) and label:
                lift = None
                continue
            if label and _number(label) is None:
                lift = label
            if skip or not lift:
                continue
            reps, how, plan_rpe = cell(row, "reps"), cell(row, "plan"), cell(row, "plan_rpe")
            if not reps:
                continue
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
            got, done = cell(row, "load"), _number(cell(row, "load"))
            pair = re.fullmatch(r"([\d.]+) ?(kg|lbs?)", got, re.I)
            body = got.lower() in ("bw", "bodyweight", "body weight")
            w, u = (float(pair[1]), pair[2][:2].lower()) if pair else (done, unit)
            if not body and (not w or w <= 0 or w > lifts.MOST[u]) or not nums or target.get("time"):
                continue
            rpe = lifts.effort("RPE " + cell(row, "rpe")).get("rpe") if cell(row, "rpe") else None
            log = next((x for x in logged if x["week"] == week and x["order"] == order), None)
            if not log:
                log = {"week": week, "order": order, "day": day, "title": title, "exercises": []}
                logged.append(log)
            if not log["exercises"] or log["exercises"][-1]["name"] != lift:
                log["exercises"].append({"name": lift, "sets": []})
            log["exercises"][-1]["sets"] += [{"w": None if body else w, "unit": u, "reps": nums[0], "rpe": rpe if rpe and 0 < rpe <= 10 else None, "warm": False} for _ in range(count)]
    if not days:
        return None
    # A block dated on a Sunday starts the next day.
    monday = start + timedelta(days=1 if start.weekday() == 6 else -start.weekday()) if start else None
    for x in logged:
        spot = x.pop("day")
        x["date"] = (monday + timedelta(days=7 * (x.pop("week") - 1) + (spot if spot is not None else min(6, x["order"] - 1)))).isoformat() if monday else None
        x.pop("order")
    programme = {"name": re.sub(r"\s*20\d\d[.\-/]\d+[.\-/]\d+\s*", " ", name).strip() or name, "unit": unit, "weeks": max(w for w, _ in blocks),
                 "start": monday.isoformat() if monday else None,
                 "rules": [], "days": [{**d, "exercises": []} for _, d in sorted(days.items())]}
    return programme, logged


def read(data: bytes, first=None) -> dict:
    """{"tabs": [{"name", "programme"}], "logged": [...], "undated": how many workouts have no
    date}. `first` is when the first tab without a date started; the ones after it follow on."""
    try:
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise ValueError("That doesn’t open as an Excel workbook. In Google Sheets, use Download, then Microsoft Excel.")
    tabs, logged, undated, before, follows = [], [], 0, None, None
    for name in book.sheetnames:
        if NOT_TRAINING.search(name.strip()):
            continue
        grid = [list(r) for r in book[name].iter_rows(values_only=True, max_row=1000, max_col=min(book[name].max_column or 250, 250))]
        when = tab_date(name)
        if when and before and when < before:  # a year typed wrong: the tabs are in order
            try:
                later = when.replace(year=when.year + 1)
                when = later if later >= before else when
            except ValueError:
                pass
        start = when or follows or first
        got = _tab(grid, name, start)
        if not got:
            continue
        before = when or before
        if start:
            follows = date.fromisoformat(got[0]["start"]) + timedelta(days=7 * got[0]["weeks"])
        tabs.append({"name": name, "programme": got[0]})
        undated += 0 if start else len(got[1])
        for x in got[1]:
            x["guessed"] = not when
        logged += [x for x in got[1] if x["date"]]
    if not tabs:
        raise ValueError("I couldn’t find a training plan in that workbook. It needs columns for exercise, sets and reps.")
    return {"tabs": tabs, "logged": logged, "undated": undated}
