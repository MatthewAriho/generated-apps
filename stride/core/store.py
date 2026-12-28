"""Everything Stride keeps, in one SQLite file in ~/.stride."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from . import lifts, muscles, sessions

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, name TEXT, plan TEXT NOT NULL,
  used TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, source TEXT NOT NULL, name TEXT NOT NULL, start TEXT NOT NULL,
  metres REAL NOT NULL, seconds REAL NOT NULL, heart REAL, heart_max REAL, climb REAL, streams TEXT);
CREATE INDEX IF NOT EXISTS runs_start ON runs(start);
CREATE TABLE IF NOT EXISTS workouts (id INTEGER PRIMARY KEY, date TEXT NOT NULL, title TEXT NOT NULL, slot TEXT, done TEXT,
  imported INTEGER NOT NULL DEFAULT 0, exercises TEXT NOT NULL, source TEXT);
CREATE TABLE IF NOT EXISTS weights (id TEXT PRIMARY KEY, source TEXT NOT NULL, at TEXT NOT NULL, kg REAL NOT NULL, fat REAL);
CREATE TABLE IF NOT EXISTS nights (day TEXT PRIMARY KEY, start TEXT NOT NULL, "end" TEXT NOT NULL, asleep REAL NOT NULL, pulse REAL);
CREATE TABLE IF NOT EXISTS naps (id TEXT PRIMARY KEY, start INTEGER NOT NULL, "end" INTEGER NOT NULL, asleep REAL NOT NULL, bed TEXT NOT NULL, up TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS beats (minute INTEGER PRIMARY KEY, bpm REAL NOT NULL, kept TEXT NOT NULL);
"""
NOW = "strftime('%Y-%m-%dT%H:%M:%f', 'now')"
WEIGHT_FIELDS = ("id", "source", "at", "kg", "fat")
NIGHT_FIELDS = ("day", "start", "end", "asleep", "pulse")
RUN_FIELDS = ("id", "source", "name", "start", "metres", "seconds", "heart", "heart_max", "climb")


def data_dir() -> Path:
    return Path(os.environ.get("STRIDE_DATA_DIR") or Path.home() / ".stride")


class Store:
    def __init__(self, folder=None):
        folder = Path(folder or data_dir())
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "stride.db"
        new = not self.path.exists()
        with self._db() as db:
            db.executescript(SCHEMA)
            if "source" not in {r["name"] for r in db.execute("PRAGMA table_info(workouts)")}:
                db.execute("ALTER TABLE workouts ADD COLUMN source TEXT")  # which block of which spreadsheet
            if new:
                db.execute("INSERT INTO sessions (name, plan) VALUES ('', ?)", (json.dumps(sessions.EXAMPLE),))
        os.chmod(str(self.path), 0o600)  # the keys to Strava and Withings are in here
        self.names_changed()

    def names_changed(self):
        muscles.NAMES = self.get("lift_names") or {}
        formula = self.get("formula")
        lifts.FORMULA[0] = formula if formula in lifts.FORMULAE else "rpe"

    @contextmanager
    def _db(self):
        db = sqlite3.connect(str(self.path), timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # ── settings ──
    def get(self, key, default=None):
        with self._db() as db:
            row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self._db() as db:
            if value is None:
                db.execute("DELETE FROM settings WHERE key = ?", (key,))
            else:
                db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(value)))
        if key in ("lift_names", "formula"):
            self.names_changed()

    # ── sessions ──
    def sessions(self) -> list[dict]:
        """Last used or made first."""
        with self._db() as db:
            rows = db.execute("SELECT * FROM sessions ORDER BY used DESC, id DESC").fetchall()
        return [{**dict(r), "plan": json.loads(r["plan"])} for r in rows]

    def session(self, sid):
        return next((s for s in self.sessions() if s["id"] == sid), None)

    def save_session(self, plan, name="", sid=None) -> int:
        with self._db() as db:
            if sid is not None and db.execute("UPDATE sessions SET name = ?, plan = ? WHERE id = ?",
                                              (name, json.dumps(plan), sid)).rowcount:
                return sid
            return db.execute(f"INSERT INTO sessions (id, name, plan, used) VALUES (?, ?, ?, {NOW})",
                              (sid, name, json.dumps(plan))).lastrowid

    def use_session(self, sid):
        with self._db() as db:
            db.execute(f"UPDATE sessions SET used = {NOW} WHERE id = ?", (sid,))

    def delete_session(self, sid):
        with self._db() as db:
            return db.execute("DELETE FROM sessions WHERE id = ?", (sid,)).rowcount

    # ── runs ──
    def runs(self) -> list[dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute(f"SELECT {', '.join(RUN_FIELDS)} FROM runs ORDER BY start DESC")]

    def run(self, rid):
        with self._db() as db:
            row = db.execute("SELECT * FROM runs WHERE id = ?", (rid,)).fetchone()
        return {**dict(row), "streams": json.loads(row["streams"]) if row["streams"] else None} if row else None

    def save_runs(self, runs) -> int:
        """Adds new ones and updates those already here. Returns how many were new."""
        keep = ", ".join(f"{f} = excluded.{f}" for f in RUN_FIELDS[1:])
        with self._db() as db:
            before = db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            db.executemany(f"INSERT INTO runs ({', '.join(RUN_FIELDS)}) VALUES ({', '.join('?' * len(RUN_FIELDS))}) "
                           f"ON CONFLICT(id) DO UPDATE SET {keep}", [[r.get(f) for f in RUN_FIELDS] for r in runs])
            return db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] - before

    def save_streams(self, rid, streams):
        with self._db() as db:
            db.execute("UPDATE runs SET streams = ? WHERE id = ?", (json.dumps(streams), rid))

    def delete_runs(self, ids):
        with self._db() as db:
            db.executemany("DELETE FROM runs WHERE id = ?", [(i,) for i in ids])

    # ── weight ──
    def weights(self) -> list[dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM weights ORDER BY at DESC")]

    def save_weight(self, w):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO weights (id, source, at, kg, fat) VALUES (?, ?, ?, ?, ?)", [w[f] for f in WEIGHT_FIELDS])

    def sync_weights(self, source, since, found) -> int:
        """`found` is all `source` has since then: what's no longer in it goes. Returns how many are new."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            had = {r["id"] for r in db.execute("SELECT id FROM weights WHERE source = ?", (source,))}
            db.execute("DELETE FROM weights WHERE source = ? AND at >= ?", (source, since))
            db.executemany("INSERT OR REPLACE INTO weights (id, source, at, kg, fat) VALUES (?, ?, ?, ?, ?)", [[w[f] for f in WEIGHT_FIELDS] for w in found])
        return len({w["id"] for w in found} - had)

    def delete_typed_weight(self, wid) -> int:
        with self._db() as db:
            return db.execute("DELETE FROM weights WHERE id = ? AND source = 'typed'", (wid,)).rowcount

    # ── sleep ──
    def nights(self) -> list[dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM nights ORDER BY day")]

    def save_sleep(self, naps, beats, gone, work_out) -> int:
        """Keep what a phone sent, and work out every night it touches again. Returns how many nights are new."""
        today = datetime.now().date()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            ids = [n["id"] for n in naps] + list(gone)
            old = [r for i in ids for r in db.execute("SELECT * FROM naps WHERE id = ?", (i,))]
            db.executemany("DELETE FROM naps WHERE id = ?", [(i,) for i in gone])
            db.executemany('INSERT OR REPLACE INTO naps (id, start, "end", asleep, bed, up) VALUES (:id, :start, :end, :asleep, :bed, :up)', naps)
            db.executemany("INSERT OR REPLACE INTO beats VALUES (?, ?, ?)", [(m, bpm, today.isoformat()) for m, bpm in beats])
            # A heart rate is only for working out its night. A week is long enough for the rest of it to come.
            db.execute("DELETE FROM beats WHERE kept < ?", ((today - timedelta(days=7)).isoformat(),))
            times = [t for n in [*naps, *old] for t in (n["start"], n["end"])] + [m * 60 for m, _ in beats]
            if not times:
                return 0
            low, high, near = min(times), max(times), 2 * 86400
            found = work_out([dict(r) for r in db.execute('SELECT * FROM naps WHERE "end" >= ? AND start <= ?', (low - near, high + near))],
                             [tuple(r) for r in db.execute("SELECT minute, bpm FROM beats WHERE minute BETWEEN ? AND ? ORDER BY minute", ((low - near) // 60, (high + near) // 60))])
            had = {r[0] for r in db.execute("SELECT day FROM nights")}
            days = {n["up"][:10] for n in [*naps, *old]}
            db.executemany("DELETE FROM nights WHERE day = ?", [(d,) for d in days - {n["day"] for n in found}])
            found = [n for n in found if n["day"] in days or n["to"] >= low and n["from"] <= high]
            # Without heart rates, the resting one worked out before stays.
            db.executemany('INSERT INTO nights (day, start, "end", asleep, pulse) VALUES (:day, :start, :end, :asleep, :pulse) ON CONFLICT(day) DO UPDATE SET '
                           'start = excluded.start, "end" = excluded."end", asleep = excluded.asleep, pulse = COALESCE(excluded.pulse, pulse)', found)
            return len({n["day"] for n in found} - had)

    # ── workouts ──
    def workouts(self, finished=True) -> list[dict]:
        """The latest first."""
        with self._db() as db:
            rows = db.execute(f"SELECT * FROM workouts WHERE done IS {'NOT ' if finished else ''}NULL ORDER BY date DESC, id DESC").fetchall()
        return [{**dict(r), "exercises": json.loads(r["exercises"])} for r in rows]

    def workout(self, wid):
        with self._db() as db:
            row = db.execute("SELECT * FROM workouts WHERE id = ?", (wid,)).fetchone()
        return {**dict(row), "exercises": json.loads(row["exercises"])} if row else None

    def add_workout(self, w) -> int:
        with self._db() as db:
            return db.execute("INSERT INTO workouts (id, date, title, slot, done, imported, exercises, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                              (w.get("id"), w["date"], w["title"], w.get("slot"), w.get("done"), w.get("imported", 0), json.dumps(w["exercises"]), w.get("source"))).lastrowid

    def change_workout(self, wid, work):
        """Read, change and write in one go, so two quick taps can't undo each other."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM workouts WHERE id = ?", (wid,)).fetchone()
            if not row:
                return None
            w = {**dict(row), "exercises": json.loads(row["exercises"])}
            work(w)
            # Changed by hand, it's yours: a newer copy of the spreadsheet leaves it alone.
            db.execute("UPDATE workouts SET date = ?, title = ?, done = ?, exercises = ?, imported = 0 WHERE id = ?",
                       (w["date"], w["title"], w["done"], json.dumps(w["exercises"]), wid))
            return w

    def delete_workout(self, wid):
        with self._db() as db:
            return db.execute("DELETE FROM workouts WHERE id = ?", (wid,)).rowcount

    def import_workouts(self, ws, same, sources=()) -> dict:
        """Adds old workouts, and gives what's needed to undo it. A newer copy replaces the older
        one; `same` says if two are copies. What was logged or changed in Stride always stays.
        `sources` are spreadsheet blocks these replace, whatever days they were on."""
        added, removed, new = [], [], 0
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = [{**dict(r), "exercises": json.loads(r["exercises"])} for r in db.execute("SELECT * FROM workouts WHERE done IS NOT NULL")]
            by_day, block = {}, [r for r in rows if r["imported"] and r["source"] in sources]
            still = {(w["source"], w["date"], json.dumps([w["title"], w["exercises"]])) for w in ws if w.get("source")}
            gone = [r for r in block if (r["source"], r["date"], json.dumps([r["title"], r["exercises"]])) not in still]
            db.executemany("DELETE FROM workouts WHERE id = ?", [(r["id"],) for r in gone])
            removed += gone
            had = {(r["source"], r["date"]) for r in gone}
            for r in rows:
                if r in gone:
                    continue
                by_day.setdefault(r["date"], []).append(r)
            for w in ws:
                old = [r for r in by_day.get(w["date"], []) if same(r, w)]
                if any(not r["imported"] or r["exercises"] == w["exercises"] for r in old):
                    continue
                db.executemany("DELETE FROM workouts WHERE id = ?", [(r["id"],) for r in old])
                removed += old
                new += not old and (w.get("source"), w["date"]) not in had
                added.append(db.execute("INSERT INTO workouts (date, title, done, imported, exercises, source) VALUES (?, ?, ?, 1, ?, ?)",
                                        (w["date"], w["title"], w["date"], json.dumps(w["exercises"]), w.get("source"))).lastrowid)
        return {"added": added, "removed": removed, "new": new}
