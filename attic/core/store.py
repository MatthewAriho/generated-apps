"""Everything Attic keeps, in one SQLite file in ~/.attic."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (id TEXT PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL, folder TEXT NOT NULL UNIQUE,
  refresh TEXT, access TEXT, until REAL NOT NULL DEFAULT 0, used INTEGER, "limit" INTEGER, drive INTEGER, trash INTEGER,
  scanned REAL, problem TEXT, lost REAL);
CREATE TABLE IF NOT EXISTS files (account TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL, kind TEXT NOT NULL,
  size INTEGER NOT NULL, quota INTEGER NOT NULL, md5 TEXT, sha256 TEXT, head TEXT, modified TEXT, viewed TEXT, touched TEXT NOT NULL,
  parent TEXT, path TEXT NOT NULL, shared INTEGER NOT NULL, people TEXT NOT NULL, trashed INTEGER NOT NULL, can INTEGER NOT NULL,
  PRIMARY KEY (account, id));
CREATE INDEX IF NOT EXISTS files_size ON files(quota);
CREATE TABLE IF NOT EXISTS later (key TEXT PRIMARY KEY, until TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, asked REAL NOT NULL, approved REAL,
  finished REAL, problem TEXT, rate REAL);
CREATE TABLE IF NOT EXISTS items (job INTEGER NOT NULL, seq INTEGER NOT NULL, account TEXT NOT NULL, file TEXT NOT NULL,
  was TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'waiting', done INTEGER NOT NULL DEFAULT 0, problem TEXT, PRIMARY KEY (job, seq));
CREATE TABLE IF NOT EXISTS archive (id INTEGER PRIMARY KEY, account TEXT NOT NULL, file TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
  mime TEXT NOT NULL, size INTEGER NOT NULL, md5 TEXT NOT NULL, place TEXT NOT NULL UNIQUE, folder TEXT NOT NULL, parent TEXT,
  touched TEXT NOT NULL, saved REAL NOT NULL, trashed REAL, gone INTEGER NOT NULL DEFAULT 0, back TEXT, swapped TEXT);
CREATE TABLE IF NOT EXISTS usage (account TEXT NOT NULL, day TEXT NOT NULL, used INTEGER NOT NULL, PRIMARY KEY (account, day));
CREATE TABLE IF NOT EXISTS notices (key TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
  link TEXT NOT NULL, made REAL NOT NULL, sent REAL);
CREATE TABLE IF NOT EXISTS pieces (id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, size INTEGER NOT NULL, source TEXT NOT NULL,
  origin TEXT NOT NULL, state TEXT NOT NULL, got INTEGER NOT NULL DEFAULT 0, problem TEXT, info TEXT, saves TEXT NOT NULL DEFAULT '[]', made REAL NOT NULL);
CREATE TABLE IF NOT EXISTS chores (id INTEGER PRIMARY KEY, what TEXT NOT NULL, state TEXT NOT NULL, files TEXT NOT NULL, opt TEXT NOT NULL,
  outs TEXT NOT NULL DEFAULT '[]', lefts TEXT NOT NULL DEFAULT '[]', share REAL, problem TEXT, asked REAL NOT NULL, started REAL, finished REAL);
CREATE TABLE IF NOT EXISTS phones (endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL, auth TEXT NOT NULL, made REAL NOT NULL);
"""


def data_dir() -> Path:
    return Path(os.environ.get("ATTIC_DATA_DIR") or Path.home() / ".attic")


class Store:
    def __init__(self, folder=None):
        folder = Path(folder or data_dir())
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(str(folder), 0o700)
        self.path = folder / "attic.db"
        with self.db() as db:
            db.executescript(SCHEMA)
            if "swapped" not in [c["name"] for c in db.execute("PRAGMA table_info(archive)")]:  # from before file tools
                db.execute("ALTER TABLE archive ADD COLUMN swapped TEXT")
        os.chmod(str(self.path), 0o600)  # the keys to your Google accounts are in here

    @contextmanager
    def db(self):
        """One piece of work: all of it is kept, or none."""
        db = sqlite3.connect(str(self.path), timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def rows(self, sql, *args) -> list[dict]:
        with self.db() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def row(self, sql, *args):
        return next(iter(self.rows(sql, *args)), None)

    def run(self, sql, *args) -> int:
        with self.db() as db:
            return db.execute(sql, args).rowcount

    def get(self, key, default=None):
        row = self.row("SELECT value FROM settings WHERE key = ?", key)
        return json.loads(row["value"]) if row else default

    def put(self, key, value):
        if value is None:
            self.run("DELETE FROM settings WHERE key = ?", key)
        else:
            self.run("INSERT OR REPLACE INTO settings VALUES (?, ?)", key, json.dumps(value))

    def accounts(self) -> list[dict]:
        return self.rows("SELECT * FROM accounts ORDER BY rowid")

    def account(self, aid):
        return self.row("SELECT * FROM accounts WHERE id = ?", aid)

    # ── "Not now" ──
    def hidden(self) -> set:
        return {r["key"] for r in self.rows("SELECT key FROM later WHERE until > ?", date.today().isoformat())}

    def backup(self, keep=14):
        """One copy a day of the list of what was moved where, for two weeks."""
        folder = self.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        to = folder / f"attic-{date.today().isoformat()}.db"
        if to.exists():
            return
        part = to.with_suffix(".part")
        src, dst = sqlite3.connect(str(self.path), timeout=30), sqlite3.connect(str(part))
        try:
            os.chmod(str(part), 0o600)
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        os.replace(str(part), str(to))
        for old in sorted(folder.glob("attic-*.db"))[:-keep]:
            old.unlink()


def now() -> float:
    return time.time()
