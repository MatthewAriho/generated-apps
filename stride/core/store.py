"""Everything Stride keeps, in one SQLite file in ~/.stride."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import sessions

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, name TEXT, plan TEXT NOT NULL,
  used TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, source TEXT NOT NULL, name TEXT NOT NULL, start TEXT NOT NULL,
  metres REAL NOT NULL, seconds REAL NOT NULL, heart REAL, heart_max REAL, climb REAL, streams TEXT);
CREATE INDEX IF NOT EXISTS runs_start ON runs(start);
"""
NOW = "strftime('%Y-%m-%dT%H:%M:%f', 'now')"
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
            if new:
                db.execute("INSERT INTO sessions (name, plan) VALUES ('', ?)", (json.dumps(sessions.EXAMPLE),))
        os.chmod(str(self.path), 0o600)  # the Strava key is in here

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
