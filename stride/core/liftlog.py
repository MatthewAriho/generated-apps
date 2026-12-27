"""The lifting history LiftLog already has, when it's on the same NAS. Only ever read."""
from __future__ import annotations

import json
import os
from pathlib import Path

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


def read() -> dict:
    """The same shape as gymread.read gives, without a plan. Raises ValueError."""
    path = find()
    if not path:
        raise ValueError("I couldn’t find LiftLog’s history on this NAS.")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        sets, meta = raw["sets"], raw.get("meta") or {}
    except PermissionError:
        raise ValueError("Stride isn’t allowed to read LiftLog’s file. Open your spreadsheet here instead.")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("LiftLog’s history couldn’t be read. Open your spreadsheet here instead.")
    if meta.get("schema", 1) < 2:  # it stored pounds as kilos back then
        raise ValueError("LiftLog’s history is from an old version with the wrong units. Bring your spreadsheet into LiftLog again first, or open it here.")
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
    if not logged:
        raise ValueError("LiftLog doesn’t have any sets yet.")
    return {"tabs": [], "logged": logged}
