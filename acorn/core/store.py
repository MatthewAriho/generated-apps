"""Everything Acorn keeps, in one SQLite file in ~/.acorn."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS parts (market TEXT PRIMARY KEY, as_of TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stocks (symbol TEXT PRIMARY KEY, market TEXT NOT NULL, name TEXT NOT NULL, worth REAL NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (symbol TEXT PRIMARY KEY, asked TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trades (id INTEGER PRIMARY KEY, who TEXT NOT NULL, kind TEXT NOT NULL, pair INTEGER, market TEXT NOT NULL,
  symbol TEXT NOT NULL, name TEXT NOT NULL, picked TEXT NOT NULL, top REAL, risk REAL, out_by TEXT, state TEXT NOT NULL DEFAULT 'waiting',
  entered TEXT, entry REAL, seen TEXT NOT NULL, last REAL, fund_in REAL, fund REAL, why TEXT);
CREATE TABLE IF NOT EXISTS watching (symbol TEXT PRIMARY KEY, since TEXT NOT NULL, price REAL, leave REAL, out_by TEXT);
CREATE TABLE IF NOT EXISTS lessons (id TEXT PRIMARY KEY, shown TEXT NOT NULL, answer INTEGER);
CREATE TABLE IF NOT EXISTS notices (key TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
  link TEXT NOT NULL, made REAL NOT NULL, sent REAL);
CREATE TABLE IF NOT EXISTS phones (endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL, auth TEXT NOT NULL, made REAL NOT NULL);
"""


def data_dir() -> Path:
    return Path(os.environ.get("ACORN_DATA_DIR") or Path.home() / ".acorn")


class Store:
    def __init__(self, folder=None):
        folder = Path(folder or data_dir())
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(str(folder), 0o700)
        self.path = folder / "acorn.db"
        with self.db() as db:
            db.executescript(SCHEMA)
        os.chmod(str(self.path), 0o600)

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
        self.run("INSERT OR REPLACE INTO settings VALUES (?, ?)", key, json.dumps(value))

    def stock(self, symbol):
        row = self.row("SELECT data FROM stocks WHERE symbol = ?", symbol)
        return json.loads(row["data"]) if row else None

    def backup(self, keep=7):
        """One copy a day, for a week: the scores can't be worked out again."""
        folder = self.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        to = folder / f"acorn-{date.today().isoformat()}.db"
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
        for old in sorted(folder.glob("acorn-*.db"))[:-keep]:
            old.unlink()
