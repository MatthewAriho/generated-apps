"""Copies of everything: one a day on the NAS, and a file to keep somewhere else."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
import zipfile
from datetime import date, datetime, timedelta

from . import lifts
from .gym import pretty
from .store import NIGHT_FIELDS, RUN_FIELDS, WEIGHT_FIELDS

# Never in the download: the keys to your accounts (health_ was a code Stride briefly had), and half-finished work.
PRIVATE = re.compile(r"^strava|^withings|^health|^gym_(waiting|import)$")
COLUMNS = {"sessions": ("id", "name", "plan", "used", "created"), "runs": RUN_FIELDS + ("streams",),
           "workouts": ("id", "date", "title", "slot", "done", "imported", "source", "exercises")}
JSON_IN = {"sessions": ["plan"], "runs": ["streams"], "workouts": ["exercises"]}
BIG = 400 * 1024 * 1024  # unpacked: more than decades of running and lifting


def _keep(days, today) -> set:
    """Every day for two weeks, then the last of each month for a year."""
    keep = {d for d in days if (today - d).days < 14}
    return keep | set({(d.year, d.month): d for d in sorted(days) if (today - d).days < 366}.values())


def copy(store, name=None, today=None):
    """Today's copy, unless there's one. With a name, a copy that stays until you delete it."""
    today, folder = today or date.today(), store.path.parent / "backups"
    folder.mkdir(exist_ok=True)
    os.chmod(str(folder), 0o700)
    to = folder / f"stride-{name or today.isoformat()}.db"
    if to.exists() and not name:
        return None
    part = to.with_suffix(".part")
    part.unlink() if part.exists() else None
    src, dst = sqlite3.connect(str(store.path), timeout=20), sqlite3.connect(str(part))
    try:
        os.chmod(str(part), 0o600)
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise OSError("The copy isn’t whole.")
    finally:
        src.close()
        dst.close()
    os.replace(str(part), str(to))
    if not name:
        days = {date.fromisoformat(p.stem[7:]): p for p in folder.glob("stride-????-??-??.db")}
        for d in set(days) - _keep(days, today):
            days[d].unlink()
    return to


def last(store):
    """The day of the newest daily copy, or None."""
    return max((p.stem[7:] for p in (store.path.parent / "backups").glob("stride-????-??-??.db")), default=None)


def _table(rows) -> str:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return "\ufeff" + out.getvalue()  # so Excel reads ° and × right


def pack(store) -> bytes:
    """A zip: stride.json has everything and can be brought back; the two tables open in Excel or Sheets."""
    with store._db() as db:
        db.execute("BEGIN")
        all_ = {t: [dict(r) for r in db.execute(f"SELECT {', '.join(c)} FROM {t} ORDER BY id")] for t, c in COLUMNS.items()}
        weights = [dict(r) for r in db.execute("SELECT * FROM weights ORDER BY at")]
        nights = [dict(r) for r in db.execute("SELECT * FROM nights ORDER BY day")]
        settings = {k: json.loads(v) for k, v in db.execute("SELECT key, value FROM settings") if not PRIVATE.search(k)}
    for t, fields in JSON_IN.items():
        for r in all_[t]:
            r.update({f: json.loads(r[f]) if r[f] else None for f in fields})
    sets = [["date", "workout", "exercise", "set", "weight", "unit", "reps", "seconds", "rpe", "warm-up", "from"]]
    for w in sorted(all_["workouts"], key=lambda w: (w["date"], w["id"])):
        for e in w["exercises"]:
            for i, s in enumerate((s for s in e["sets"] if s.get("done")), 1):
                n = s.get("ar")
                sets.append([w["date"], w["title"], e["name"], i, lifts.num(s["aw"]) if s.get("aw") else "", s.get("au") if s.get("aw") else "", "" if s.get("time") else n, n if s.get("time") else "",
                             lifts.num(s["ae"]) if s.get("ae") else "", "yes" if s.get("warm") else "", (w["source"] or "").partition("|")[2]])
    ran = [["start", "name", "km", "seconds", "heart rate", "highest heart rate", "metres climbed"]] + [
        [r["start"], r["name"], round(r["metres"] / 1000, 3), round(r["seconds"]), r["heart"], r["heart_max"], r["climb"]] for r in sorted(all_["runs"], key=lambda r: r["start"])]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("stride.json", json.dumps({"app": "stride", "version": 1, "made": datetime.now().isoformat(timespec="seconds"), "settings": settings, **all_, "weights": weights, "nights": nights}, ensure_ascii=False))
        z.writestr("gym sets.csv", _table(sets))
        z.writestr("runs.csv", _table(ran))
        z.writestr("sleep.csv", _table([["woke up on", "asleep from", "to", "hours asleep", "resting heart rate"]] + [[n["day"], n["start"], n["end"], round(n["asleep"], 2), n["pulse"]] for n in nights]))
        z.writestr("weight.csv", _table([["date", "time", "kg", "body fat %", "from"]] + [
            [w["at"][:10], "" if w["source"] == "typed" else w["at"][11:16], round(w["kg"], 2), w["fat"], w["source"]] for w in weights]))
    return out.getvalue()


def unpack(data) -> dict:
    """What's in a download, checked. Raises ValueError."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo("stride.json").file_size > BIG:
                raise ValueError
            got = json.loads(z.read("stride.json").decode("utf-8"))
        if got["app"] != "stride" or not isinstance(got["settings"], dict):
            raise ValueError
        for w in got["workouts"]:
            date.fromisoformat(w["date"])
            if not isinstance(w["title"], str) or not all(isinstance(e["name"], str) and isinstance(e["note"], str) and all(isinstance(s, dict) for s in e["sets"]) for e in w["exercises"]):
                raise ValueError
        for r in got["runs"]:
            date.fromisoformat(r["start"][:10])
            if not (isinstance(r["id"], str) and isinstance(r["name"], str) and r["metres"] + r["seconds"] >= 0):
                raise ValueError
        for w in got.get("weights") or []:
            date.fromisoformat(w["at"][:10])
            datetime.fromisoformat(w["at"])
            if not (isinstance(w["id"], str) and w["source"] in ("typed", "withings") and 0 < w["kg"] < 1000 and (w["fat"] is None or 0 <= w["fat"] <= 100)):
                raise ValueError
        for n in got.get("nights") or []:
            date.fromisoformat(n["day"])
            datetime.fromisoformat(n["start"])
            datetime.fromisoformat(n["end"])
            if not (0 < n["asleep"] <= 24 and (n["pulse"] is None or 0 < n["pulse"] < 300)):
                raise ValueError
        if not all(isinstance(s["plan"], dict) for s in got["sessions"]):
            raise ValueError
    except (zipfile.BadZipFile, KeyError, TypeError, ValueError, AttributeError, OSError, RuntimeError):
        raise ValueError("That isn’t a file Stride made with “Download everything”.")
    if got.get("version") != 1:
        raise ValueError("That file is from a newer Stride. Update this one first.")
    return got


def about(got) -> dict:
    made = str(got.get("made", ""))[:10]
    try:
        made = pretty(made)
    except ValueError:
        made = "on a day it doesn’t say"
    return {"made": made, "workouts": len(got["workouts"]), "runs": len(got["runs"])}


def restore(store, got):
    """Puts back what's in a download in place of what's here, after keeping a copy of that. Strava stays connected."""
    kept = copy(store, f"before-restore-{datetime.now():%Y-%m-%d-%H%M%S}")
    with store._db() as db:
        db.execute("BEGIN IMMEDIATE")
        for t, columns in COLUMNS.items():
            db.execute(f"DELETE FROM {t}")
            for r in got[t]:
                r = {**r, **{f: json.dumps(r[f]) if r.get(f) is not None else None for f in JSON_IN[t]}}
                use = [c for c in columns if r.get(c) is not None]
                db.execute(f"INSERT INTO {t} ({', '.join(use)}) VALUES ({', '.join('?' * len(use))})", [r[c] for c in use])
        if got.get("weights") is not None:  # older downloads have none
            db.execute("DELETE FROM weights")
            db.executemany("INSERT OR REPLACE INTO weights (id, source, at, kg, fat) VALUES (?, ?, ?, ?, ?)", [[w[f] for f in WEIGHT_FIELDS] for w in got["weights"]])
        if got.get("nights") is not None:
            db.execute("DELETE FROM nights")
            db.executemany('INSERT OR REPLACE INTO nights (day, start, "end", asleep, pulse) VALUES (?, ?, ?, ?, ?)', [[n[f] for f in NIGHT_FIELDS] for n in got["nights"]])
        for (k,) in db.execute("SELECT key FROM settings").fetchall():
            if not PRIVATE.search(k) or k.startswith("gym_"):
                db.execute("DELETE FROM settings WHERE key = ?", (k,))
        db.executemany("INSERT INTO settings VALUES (?, ?)", [(k, json.dumps(v)) for k, v in got["settings"].items() if v is not None and not PRIVATE.search(k)])
    store.names_changed()
    return kept
