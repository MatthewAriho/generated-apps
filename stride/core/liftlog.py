"""The lifting history LiftLog already has, when it's on the same NAS. Only ever read."""
from __future__ import annotations

import json
import os
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from .gymsheet import NOT_A_LIFT

NAME = "liftlog_sets.json"


def find():
    """Its file, or None. There can be a second copy of these apps, so the newest wins."""
    if os.environ.get("LIFTLOG_DATA"):
        places = [Path(os.environ["LIFTLOG_DATA"]) / NAME]
    else:
        here = Path(__file__).resolve().parents[2]
        places = [here / "liftlog/data" / NAME, here / "liftlog/backend" / NAME]
        for deep in ("*/liftlog/data/", "*/*/liftlog/data/"):
            try:
                places += Path.home().glob(deep + NAME)
            except OSError:
                pass
    found = []
    for p in places:
        try:
            found.append((p.stat().st_mtime, str(p)))
        except OSError:
            pass
    return Path(max(found)[1]) if found else None


OLD = ("This comes from LiftLog’s first version. It marked pounds as kilos, which is put right here, but it could also miss some weeks. "
       "For everything, go back and open the spreadsheet itself.")


def _old(sets, first) -> tuple:
    """(sets, workouts without a date) from LiftLog's first version, put right. It called every
    weight kilos though the sheets are in pounds, left a mistyped year in a tab's name alone, and
    gave blocks without a date one from the year 2000 on, 12 weeks apart."""
    sheets = {}
    for s in sets:
        try:
            day = date.fromisoformat(str(s["date"])[:10])
            tab = sheets.setdefault(s.get("source_sheet"), {}).setdefault(s.get("source_tab") or s.get("mesocycle"), [])
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if not NOT_A_LIFT.match(str(s.get("exercise") or "")):
            tab.append((day, s))
    out, undated = [], 0
    for tabs in sheets.values():
        units = Counter(s.get("unit") for t in tabs.values() for _, s in t)
        pounds = units["lb"] <= units["kg"]  # a sheet that's already mostly in pounds was read by a later version
        before = follows = None
        for t in tabs.values():
            if not t:
                continue
            start, end = min(d for d, _ in t), max(d for d, _ in t)
            shift, guess = timedelta(0), any(s.get("date_is_estimated") for _, s in t)
            if guess and start.year < 2015:
                begin = follows or first
                if not begin:
                    undated += len({d for d, _ in t})
                    continue
                shift = begin - timedelta(days=begin.weekday()) - (start - timedelta(days=start.weekday()))
            elif not guess:
                if before and start < before and start + timedelta(days=364) >= before:  # the tabs are in order
                    shift = timedelta(days=364)  # whole weeks, so the weekdays stay
                before = start + shift
            follows = end + shift + timedelta(days=7 - end.weekday())
            out += [{**s, "date": (d + shift).isoformat(), "unit": "lb" if pounds else s.get("unit")} for d, s in t]
    return out, undated


def read(first=None) -> dict:
    """The same shape as gymread.read gives, without a plan. `first` is when the first block
    without a date started. Raises ValueError."""
    path = find()
    if not path:
        raise ValueError("I couldn’t find LiftLog’s history on this NAS.")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        sets, meta, undated = raw["sets"], raw.get("meta") or {}, 0
        old = bool(sets) and meta.get("schema", 1) < 2
        if old:
            sets, undated = _old(sets, first)
    except PermissionError:
        raise ValueError("Stride isn’t allowed to read LiftLog’s file. Open your spreadsheet here instead.")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("LiftLog’s history couldn’t be read. Open your spreadsheet here instead.")
    days = {}
    for s in sets:
        try:
            weight, reps, unit = float(s["weight"]), int(s["reps"]), s["unit"]
            day = days.setdefault(str(s["date"])[:10], {"date": str(s["date"])[:10], "title": "", "guessed": False, "exercises": []})
            name, rpe = str(s["exercise"]), s.get("rpe")
        except (KeyError, TypeError, ValueError):
            continue
        if unit not in ("lb", "kg"):
            continue
        day["guessed"] = day["guessed"] or bool(s.get("date_is_estimated"))
        one = next((e for e in day["exercises"] if e["name"] == name), None)
        if not one:
            one = {"name": name, "sets": []}
            day["exercises"].append(one)
        one["sets"].append({"w": weight or None, "unit": unit, "reps": reps, "rpe": rpe, "warm": bool(s.get("is_warmup"))})
    logged = [d for _, d in sorted(days.items()) if d["exercises"]]
    if not logged and not undated:
        raise ValueError("LiftLog doesn’t have any sets yet.")
    return {"tabs": [], "logged": logged, "undated": undated, "note": OLD if old else ""}
