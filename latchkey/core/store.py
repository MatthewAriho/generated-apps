"""Everything Latchkey keeps: locked vaults it can't open, in one SQLite file in ~/.latchkey."""
from __future__ import annotations

import base64
import binascii
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

KEEP = 200               # earlier copies, in case one is saved wrongly
BIGGEST = 3_000_000      # characters of locked text
ROUNDS = (600_000, 10_000_000)
SCHEMA = "CREATE TABLE IF NOT EXISTS vaults (version INTEGER PRIMARY KEY, saved TEXT NOT NULL, data TEXT NOT NULL)"


class Refused(ValueError):
    """What came isn't a locked vault."""


class Changed(Exception):
    """Another phone saved first."""


def data_dir() -> Path:
    return Path(os.environ.get("LATCHKEY_DATA_DIR") or Path.home() / ".latchkey")


def _size(text) -> int:
    if not isinstance(text, str) or len(text) > BIGGEST:
        raise Refused
    try:
        return len(base64.b64decode(text.encode("ascii"), validate=True))
    except (binascii.Error, UnicodeEncodeError) as e:
        raise Refused from e


def check(vault) -> dict:
    """Only a locked vault gets through, piece by piece. A mistake in the page
    can then never leave a password on the NAS in plain sight."""
    if not isinstance(vault, dict) or set(vault) != {"v", "rounds", "pass", "recovery", "data"} or vault["v"] != 1 or isinstance(vault["v"], bool):
        raise Refused
    rounds = vault["rounds"]
    if not isinstance(rounds, int) or isinstance(rounds, bool) or not ROUNDS[0] <= rounds <= ROUNDS[1]:
        raise Refused
    for part in ("pass", "recovery"):
        p = vault[part]
        # The key is 32 bytes, and its seal 16 more.
        if not isinstance(p, dict) or set(p) != {"salt", "iv", "text"} or (_size(p["salt"]), _size(p["iv"]), _size(p["text"])) != (16, 12, 48):
            raise Refused
    d = vault["data"]
    # The page pads what it locks to a multiple of 4096.
    if not isinstance(d, dict) or set(d) != {"iv", "text"} or _size(d["iv"]) != 12 or _size(d["text"]) % 4096 != 16:
        raise Refused
    return vault


class Store:
    def __init__(self, folder=None):
        folder = Path(folder or data_dir())
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(str(folder), 0o700)
        self.path = folder / "latchkey.db"
        with self.db() as db:
            db.execute(SCHEMA)
        os.chmod(str(self.path), 0o600)

    @contextmanager
    def db(self):
        """One piece of work: all of it is kept, or none."""
        db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def newest(self) -> dict:
        with self.db() as db:
            row = db.execute("SELECT version, saved, data FROM vaults ORDER BY version DESC LIMIT 1").fetchone()
        return {"version": row[0], "saved": row[1], "vault": json.loads(row[2])} if row else {"version": 0, "saved": None, "vault": None}

    def save(self, was, vault) -> dict:
        """Keeps a new one, if it was made from the newest here."""
        check(vault)
        saved = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.db() as db:
            now = db.execute("SELECT COALESCE(MAX(version), 0) FROM vaults").fetchone()[0]
            if isinstance(was, bool) or was != now:
                raise Changed
            db.execute("INSERT INTO vaults VALUES (?, ?, ?)", (now + 1, saved, json.dumps(vault)))
            db.execute("DELETE FROM vaults WHERE version <= ?", (now + 1 - KEEP,))
        self.backup()
        return {"version": now + 1, "saved": saved}

    def backup(self, keep=14):
        """A copy of the file on each day something changed, in case the file itself is damaged."""
        folder = self.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        to = folder / f"latchkey-{date.today().isoformat()}.db"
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
        for old in sorted(folder.glob("latchkey-*.db"))[:-keep]:
            old.unlink()
