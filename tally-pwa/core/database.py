"""SQLite database — all schema + CRUD for Tally PWA."""
from __future__ import annotations

import calendar
import math
import os
import re
import sqlite3
from datetime import datetime, date

# What the bank's own emails say about money moving. A built-in word list must
# not overrule them ("Interac" in a debit purchase does not make it a transfer).
BANK_SOURCES = ("email:debit", "email:etransfer", "email:payment")
UNSORTED = "Other"


def month_shift(ym: str, by: int) -> str:
    y, m = map(int, ym.split("-"))
    n = y * 12 + (m - 1) + by
    return f"{n // 12:04d}-{n % 12 + 1:02d}"


def month_name(ym: str) -> str:
    y, m = map(int, ym.split("-"))
    return f"{calendar.month_name[m]} {y}"


def word_in(keyword: str, text: str) -> bool:
    """True if the keyword starts a word in the text. Short ones must also end
    it, so "rent" is not found in "current", nor "gas" in "gasket"."""
    kw = (keyword or "").strip().lower()
    if not kw:
        return False
    end = r"(?![a-z0-9])" if len(kw) <= 5 else ""
    return re.search(r"(?<![a-z0-9])" + re.escape(kw) + end, (text or "").lower()) is not None


def _get_db_path() -> str:
    base = os.environ.get("TALLY_DATA_DIR", os.path.join(os.path.expanduser("~"), ".tally"))
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "tally.db")


class Database:
    _instance = None

    @classmethod
    def get(cls) -> "Database":
        if cls._instance is None:
            cls._instance = Database()
        return cls._instance

    @classmethod
    def reset(cls):
        """Drop singleton (for testing)."""
        cls._instance = None

    def __init__(self):
        path = _get_db_path()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._create_tables()
        self._seed_categories()
        self._seed_classification_rules()
        self._migrate()

    # ------------------------------------------------------------------ schema
    def _create_tables(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS transactions (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                amount              REAL    NOT NULL,
                type                TEXT    NOT NULL CHECK(type IN ('expense','income','transfer')),
                category            TEXT,
                description         TEXT,
                date                TEXT    NOT NULL,
                source              TEXT    DEFAULT 'manual',
                bank_account_id     INTEGER,
                external_id         TEXT    DEFAULT ''
            );

            -- Dedup key for ingested rows (e.g. the Gmail Message-ID of an alert).
            -- Partial so the many manual rows with '' external_id don't collide.
            CREATE UNIQUE INDEX IF NOT EXISTS idx_txn_external
                ON transactions(external_id) WHERE external_id != '';

            CREATE TABLE IF NOT EXISTS bank_accounts (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                bank_name             TEXT NOT NULL,
                account_name          TEXT,
                account_number_masked TEXT,
                source_type           TEXT DEFAULT 'email',
                balance_anchor        REAL DEFAULT 0,
                balance_anchor_date   TEXT DEFAULT '',
                last_sync             TEXT
            );

            CREATE TABLE IF NOT EXISTS categories (
                id   INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                icon TEXT
            );

            CREATE TABLE IF NOT EXISTS budgets (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                month    TEXT    NOT NULL,
                category TEXT,
                amount   REAL    NOT NULL,
                UNIQUE(month, category)
            );

            CREATE TABLE IF NOT EXISTS goals (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                name       TEXT    NOT NULL,
                target     REAL    NOT NULL,
                saved      REAL    NOT NULL DEFAULT 0,
                deadline   TEXT,
                category   TEXT    DEFAULT 'Other',
                completed  INTEGER NOT NULL DEFAULT 0,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS notifications_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                message    TEXT,
                created_at TEXT,
                read       INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS events (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                name             TEXT NOT NULL,
                description      TEXT DEFAULT '',
                start_date       TEXT NOT NULL,
                end_date         TEXT NOT NULL,
                location_keyword TEXT DEFAULT '',
                color_index      INTEGER DEFAULT 0,
                created_at       TEXT
            );

            CREATE TABLE IF NOT EXISTS event_transactions (
                event_id       INTEGER NOT NULL,
                transaction_id INTEGER NOT NULL,
                PRIMARY KEY (event_id, transaction_id),
                FOREIGN KEY (event_id)       REFERENCES events(id)       ON DELETE CASCADE,
                FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS classification_rules (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword  TEXT    NOT NULL COLLATE NOCASE,
                category TEXT    NOT NULL,
                type     TEXT    NOT NULL DEFAULT 'expense',
                source   TEXT    NOT NULL DEFAULT 'builtin',
                UNIQUE(keyword, source)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            -- Bank emails whose transaction was deleted here. Without this the
            -- next sync would bring it straight back.
            CREATE TABLE IF NOT EXISTS deleted_external (
                external_id TEXT PRIMARY KEY
            );
        """)
        for table, column in (("transactions", "edited INTEGER NOT NULL DEFAULT 0"),
                              ("bank_accounts", "balance_anchor_txn INTEGER NOT NULL DEFAULT 0")):
            have = [c["name"] for c in self.conn.execute(f"PRAGMA table_info({table})")]
            if column.split()[0] not in have:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        self.conn.commit()

    def _migrate(self):
        """Put right what older versions stored wrongly. Runs once per database."""
        if self.conn.execute("PRAGMA user_version").fetchone()[0] >= 1:
            return
        # "interac" was a built-in transfer rule, so every debit purchase was filed
        # as a transfer, and one you had re-filed also dropped out of your spending.
        self.conn.execute(
            "DELETE FROM classification_rules WHERE keyword='interac' AND source='builtin'")
        self.conn.execute(
            "UPDATE transactions SET category=?, type='expense' "
            "WHERE source='email:debit' AND category='Transfer'", (UNSORTED,))
        self.conn.execute("PRAGMA user_version = 1")
        self.conn.commit()
        self.apply_classification_rules()

    # Built-in classification rules
    _BUILTIN_RULES = [
        ("e-transfer",          "Transfer",        "transfer"),
        ("transfer to",         "Transfer",        "transfer"),
        ("transfer from",       "Transfer",        "income"),
        ("tfsa",                "Investment",      "transfer"),
        ("rrsp",                "Investment",      "transfer"),
        ("resp",                "Investment",      "transfer"),
        ("wealthsimple",        "Investment",      "transfer"),
        ("questrade",           "Investment",      "transfer"),
        ("fidelity",            "Investment",      "transfer"),
        ("robinhood",           "Investment",      "transfer"),
        ("rent",                "Rent / Housing",  "expense"),
        ("lease",               "Rent / Housing",  "expense"),
        ("mortgage",            "Rent / Housing",  "expense"),
        ("strata",              "Rent / Housing",  "expense"),
        ("payroll",             "Salary / Income", "income"),
        ("direct deposit",      "Salary / Income", "income"),
        ("salary",              "Salary / Income", "income"),
        ("paycheque",           "Salary / Income", "income"),
        ("paycheck",            "Salary / Income", "income"),
        ("netflix",             "Subscriptions",   "expense"),
        ("spotify",             "Subscriptions",   "expense"),
        ("apple.com/bill",      "Subscriptions",   "expense"),
        ("google play",         "Subscriptions",   "expense"),
        ("amazon prime",        "Subscriptions",   "expense"),
        ("disney+",             "Subscriptions",   "expense"),
        ("disney plus",         "Subscriptions",   "expense"),
        ("tim hortons",         "Food & Dining",   "expense"),
        ("starbucks",           "Food & Dining",   "expense"),
        ("mcdonalds",           "Food & Dining",   "expense"),
        ("uber eats",           "Food & Dining",   "expense"),
        ("doordash",            "Food & Dining",   "expense"),
        ("skip the dishes",     "Food & Dining",   "expense"),
        ("ttc",                 "Transportation",  "expense"),
        ("presto",              "Transportation",  "expense"),
        ("uber",                "Rides (Uber/Lyft)", "expense"),
        ("lyft",                "Rides (Uber/Lyft)", "expense"),
        ("bell canada",         "Utilities",       "expense"),
        ("rogers",              "Utilities",       "expense"),
        ("telus",               "Utilities",       "expense"),
        ("toronto hydro",       "Utilities",       "expense"),
        ("enbridge",            "Utilities",       "expense"),
        ("shoppers drug",       "Healthcare",      "expense"),
        ("goodlife",            "Healthcare",      "expense"),
        ("goodlife fitness",    "Healthcare",      "expense"),
        ("atm withdrawal",      "ATM / Cash",      "expense"),
        ("cash withdrawal",     "ATM / Cash",      "expense"),
    ]

    def _seed_classification_rules(self):
        self.conn.executemany(
            "INSERT OR IGNORE INTO classification_rules(keyword, category, type, source) VALUES(?,?,?,'builtin')",
            [(kw, cat, typ) for kw, cat, typ in self._BUILTIN_RULES],
        )
        self.conn.commit()

    def _seed_categories(self):
        defaults = [
            ("Food & Dining",      "utensils"),
            ("Transportation",     "car"),
            ("Entertainment",      "music"),
            ("Shopping",           "cart"),
            ("Utilities",          "zap"),
            ("Healthcare",         "heart"),
            ("ATM / Cash",         "banknote"),
            ("Restaurants",        "utensils"),
            ("Rides (Uber/Lyft)",  "car"),
            ("Nightlife / Bars",   "wine"),
            ("Subscriptions",      "repeat"),
            ("Salary / Income",    "briefcase"),
            ("Freelance",          "laptop"),
            ("Rent / Housing",     "home"),
            ("Investment",         "trending-up"),
            ("Transfer",           "arrow-right-left"),
            ("Travel",             "plane"),
            ("Other",              "circle"),
        ]
        self.conn.executemany(
            "INSERT OR IGNORE INTO categories(name, icon) VALUES (?, ?)", defaults
        )
        self.conn.commit()

    # --------------------------------------------------------- classification
    def classify_description(self, description: str) -> tuple[str, str] | None:
        found = self._match_rule(description)
        return found[:2] if found else None

    def _match_rule(self, description: str) -> tuple[str, str, bool] | None:
        """(category, type, whether the rule is the user's own)."""
        if not description:
            return None
        rows = self.conn.execute(
            """SELECT keyword, category, type, source FROM classification_rules
               ORDER BY CASE source WHEN 'user' THEN 0 ELSE 1 END, LENGTH(keyword) DESC"""
        )
        for row in rows:
            if row["source"] == "user":
                hit = row["keyword"].lower() in description.lower()
            else:
                hit = word_in(row["keyword"], description)
            if hit:
                return row["category"], row["type"], row["source"] == "user"
        return None

    def file_under(self, description: str, type_: str, source: str) -> tuple[str, str]:
        """Category and type for a transaction that came from the bank."""
        from .classifier import classify_keyword
        found = self._match_rule(description)
        if found and (found[2] or source not in BANK_SOURCES):
            return found[0], found[1]
        if type_ == "transfer":
            return "Transfer", type_
        if source in BANK_SOURCES:
            return UNSORTED, type_
        return classify_keyword(description) or UNSORTED, type_

    def save_user_rule(self, keyword: str, category: str, type_: str):
        self.conn.execute(
            """INSERT OR REPLACE INTO classification_rules(keyword, category, type, source)
               VALUES(?, ?, ?, 'user')""",
            (keyword.lower().strip(), category, type_),
        )
        self.conn.commit()

    def get_unclassified_transactions(self) -> list[dict]:
        rows = self.conn.execute(
            """SELECT * FROM transactions
               WHERE type = 'expense' AND (category IS NULL OR category IN ('', ?)) AND edited = 0
               ORDER BY date DESC LIMIT 50""", (UNSORTED,)).fetchall()
        return [dict(r) for r in rows]

    def apply_classification_rules(self) -> int:
        """File bank transactions by the current rules. Anything the user has
        changed by hand stays exactly as they left it."""
        rows = self.conn.execute(
            "SELECT id, description, category, type, source FROM transactions "
            "WHERE source LIKE 'email:%' AND edited = 0").fetchall()
        updated = 0
        for row in rows:
            category, type_ = self.file_under(row["description"] or "", row["type"], row["source"])
            # Only a rule may move something already filed; a guess fills gaps.
            filed = row["category"] not in (None, "", UNSORTED)
            if category == UNSORTED or (filed and not self._match_rule(row["description"] or "")):
                continue
            if (category, type_) != (row["category"], row["type"]):
                self.conn.execute("UPDATE transactions SET category=?, type=? WHERE id=?",
                                  (category, type_, row["id"]))
                updated += 1
        self.conn.commit()
        return updated

    # --------------------------------------------------------- transactions
    def add_transaction(
        self,
        amount: float,
        type_: str,
        category: str,
        description: str,
        trans_date: str | None = None,
        source: str = "manual",
        bank_account_id: int | None = None,
        external_id: str = "",
    ) -> int:
        if trans_date is None:
            trans_date = date.today().isoformat()
        cur = self.conn.execute(
            """INSERT INTO transactions
               (amount, type, category, description, date, source,
                bank_account_id, external_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (amount, type_, category, description, trans_date, source,
             bank_account_id, external_id),
        )
        self._link_events(cur.lastrowid, description, trans_date)
        self.conn.commit()
        return cur.lastrowid

    def _link_events(self, transaction_id: int, description: str, day: str):
        """A purchase that arrives after its event was made still belongs to it."""
        for e in self.conn.execute(
            "SELECT id, location_keyword FROM events "
            "WHERE location_keyword != '' AND ? BETWEEN start_date AND end_date", (day,)).fetchall():
            if e["location_keyword"] in (description or "").lower():
                self.conn.execute("INSERT OR IGNORE INTO event_transactions VALUES(?,?)",
                                  (e["id"], transaction_id))

    def transaction_exists_external(self, external_id: str) -> bool:
        """True if this email was already read, even if its row was deleted since."""
        if not external_id:
            return False
        row = self.conn.execute(
            "SELECT 1 FROM transactions WHERE external_id = ? "
            "UNION SELECT 1 FROM deleted_external WHERE external_id = ? LIMIT 1",
            (external_id, external_id)).fetchone()
        return row is not None

    def update_transaction(self, transaction_id: int, amount: float, type_: str,
                           category: str, description: str, trans_date: str):
        self.conn.execute(
            """UPDATE transactions
               SET amount=?, type=?, category=?, description=?, date=?, edited=1
               WHERE id=?""",
            (amount, type_, category, description, trans_date, transaction_id),
        )
        self.conn.commit()

    def delete_transaction(self, transaction_id: int):
        self.conn.execute(
            "INSERT OR IGNORE INTO deleted_external "
            "SELECT external_id FROM transactions WHERE id = ? AND external_id != ''", (transaction_id,))
        self.conn.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))
        self.conn.commit()

    def get_transaction(self, transaction_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _filters(year_month=None, type_=None, category=None, search=None) -> tuple[str, list]:
        where, params = "WHERE 1=1", []
        for clause, value in ((" AND date LIKE ?", f"{year_month}%" if year_month else None),
                              (" AND type = ?", type_)):
            if value:
                where += clause
                params.append(value)
        if category:
            # "Other" is also where rows without any category show up.
            where += " AND COALESCE(NULLIF(category, ''), ?) = ?"
            params += [UNSORTED, category]
        if search:
            where += " AND (description LIKE ? OR category LIKE ?)"
            params += [f"%{search}%", f"%{search}%"]
        return where, params

    def get_transactions(self, year_month: str | None = None, type_: str | None = None,
                         category: str | None = None, search: str | None = None,
                         limit: int = 100, offset: int = 0) -> list[dict]:
        where, params = self._filters(year_month, type_, category, search)
        cur = self.conn.execute(
            f"SELECT * FROM transactions {where} ORDER BY date DESC, id DESC LIMIT ? OFFSET ?",
            params + [limit, offset])
        return [dict(r) for r in cur]

    def get_transaction_totals(self, year_month: str | None = None, type_: str | None = None,
                               category: str | None = None, search: str | None = None) -> dict:
        where, params = self._filters(year_month, type_, category, search)
        row = self.conn.execute(
            f"""SELECT COUNT(*) AS total,
                       COALESCE(SUM(CASE WHEN type='expense' THEN amount END), 0) AS spent,
                       COALESCE(SUM(CASE WHEN type='income' THEN amount END), 0) AS income,
                       COALESCE(SUM(CASE WHEN type='transfer' THEN amount END), 0) AS moved
                FROM transactions {where}""", params).fetchone()
        return {"total": row["total"], "spent": round(row["spent"], 2),
                "income": round(row["income"], 2), "moved": round(row["moved"], 2)}

    def count_unsorted(self, year_month: str | None = None) -> int:
        where, params = self._filters(year_month, "expense", UNSORTED)
        return self.conn.execute(
            f"SELECT COUNT(*) FROM transactions {where} AND edited = 0", params).fetchone()[0]

    def spent_by_day(self, year_month: str, day: int) -> float:
        """Spending in a month up to and including a day of it."""
        return round(self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE type='expense' AND date BETWEEN ? AND ?",
            (f"{year_month}-01", f"{year_month}-{day:02d}")).fetchone()[0], 2)

    def compare_to_last_month(self, today: date | None = None) -> dict | None:
        """This month against the same days of last month. A part month is never
        set against a whole one. None when last month has nothing to compare."""
        today = today or date.today()
        ym = today.strftime("%Y-%m")
        last = month_shift(ym, -1)
        before = self.spent_by_day(last, today.day)
        if before <= 0:
            return None
        now = self.spent_by_day(ym, today.day)
        return {"month": month_name(last).split()[0], "before": before, "now": now,
                "pct": round((now - before) / before * 100)}

    def get_monthly_summary(self, year_month: str | None = None) -> dict:
        if year_month is None:
            year_month = datetime.now().strftime("%Y-%m")
        cur = self.conn.execute(
            "SELECT type, SUM(amount) as total FROM transactions "
            "WHERE date LIKE ? AND type IN ('income','expense') GROUP BY type",
            (f"{year_month}%",),
        )
        result: dict = {"month": year_month, "income": 0.0, "expense": 0.0}
        for row in cur:
            result[row["type"]] = round(row["total"] or 0.0, 2)
        result["balance"] = round(result["income"] - result["expense"], 2)
        return result

    def get_monthly_summaries(self, num_months: int = 6) -> list[dict]:
        results = []
        now = datetime.now()
        for offset in range(num_months - 1, -1, -1):
            m = now.month - offset
            y = now.year
            while m <= 0:
                m += 12
                y -= 1
            ym = f"{y:04d}-{m:02d}"
            s = self.get_monthly_summary(ym)
            s["label"] = date(y, m, 1).strftime("%b")
            results.append(s)
        return results

    def get_daily_spending(self, year_month: str) -> list[dict]:
        cur = self.conn.execute(
            """SELECT date, SUM(amount) as total
               FROM transactions
               WHERE type='expense' AND date LIKE ?
               GROUP BY date ORDER BY date""",
            (f"{year_month}%",),
        )
        return [dict(r) for r in cur]

    def get_category_breakdown(self, year_month: str | None = None) -> list[dict]:
        if year_month is None:
            year_month = datetime.now().strftime("%Y-%m")
        cur = self.conn.execute(
            """SELECT COALESCE(NULLIF(category, ''), 'Other') AS category, ROUND(SUM(amount), 2) AS total
               FROM transactions
               WHERE type='expense' AND date LIKE ?
               GROUP BY 1 ORDER BY total DESC""",
            (f"{year_month}%",),
        )
        return [dict(r) for r in cur]

    # --------------------------------------------------------- categories
    def get_categories(self) -> list[dict]:
        cur = self.conn.execute("SELECT name, icon FROM categories ORDER BY name")
        return [dict(r) for r in cur]

    # --------------------------------------------------------- bank accounts
    def add_bank_account(self, bank_name: str, account_name: str,
                         account_number_masked: str,
                         source_type: str = "email") -> int:
        cur = self.conn.execute(
            """INSERT INTO bank_accounts
               (bank_name, account_name, account_number_masked, source_type, last_sync)
               VALUES (?, ?, ?, ?, ?)""",
            (bank_name, account_name, account_number_masked, source_type,
             datetime.now().isoformat()),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_bank_accounts(self) -> list[dict]:
        cur = self.conn.execute("SELECT * FROM bank_accounts ORDER BY id DESC")
        accounts = [dict(r) for r in cur]
        for a in accounts:
            a["balance"] = self.get_account_balance(a["id"])
            a["is_card"] = "credit" in (a["account_name"] or "").lower()
        return accounts

    def get_or_create_email_account(self, kind: str, masked: str = "") -> int:
        """Return the bank_account id for an email-ingested stream ('credit'/'debit'),
        creating it on first sight. Alerts carry no account linkage, so Tally groups
        them into these two logical accounts to hang balance anchors off."""
        name = {"credit": "Scotiabank Credit", "debit": "Scotiabank Debit"}.get(kind, f"Scotiabank {kind}")
        row = self.conn.execute(
            "SELECT id FROM bank_accounts WHERE source_type='email' AND account_name=? LIMIT 1",
            (name,),
        ).fetchone()
        if row:
            return row["id"]
        return self.add_bank_account("Scotiabank", name, masked, source_type="email")

    def update_bank_sync_time(self, account_id: int):
        self.conn.execute(
            "UPDATE bank_accounts SET last_sync = ? WHERE id = ?",
            (datetime.now().isoformat(), account_id),
        )
        self.conn.commit()

    def set_balance_anchor(self, account_id: int, balance: float, anchor_date: str | None = None):
        """Pin a known balance. Alert emails never carry one, so the live balance
        is this plus whatever came in afterwards. A card's balance is negative
        when money is owed on it."""
        newest = self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM transactions").fetchone()[0]
        self.conn.execute(
            "UPDATE bank_accounts SET balance_anchor=?, balance_anchor_date=?, balance_anchor_txn=? WHERE id=?",
            (balance, anchor_date or date.today().isoformat(), newest, account_id),
        )
        self.conn.commit()

    def get_account_balance(self, account_id: int) -> float | None:
        row = self.conn.execute(
            "SELECT balance_anchor, balance_anchor_date, balance_anchor_txn FROM bank_accounts WHERE id=?",
            (account_id,),
        ).fetchone()
        if not row or not row["balance_anchor_date"]:
            return None
        # A transfer leaves the account, except a payment arriving on the card.
        # On the day the balance was set, only what came in afterwards counts:
        # the figure the user typed already included the rest.
        net = self.conn.execute(
            """SELECT COALESCE(SUM(CASE WHEN type='income' OR source='email:payment' THEN amount
                                        ELSE -amount END), 0) AS net
               FROM transactions
               WHERE bank_account_id=? AND (date > ? OR (date = ? AND id > ?))""",
            (account_id, row["balance_anchor_date"], row["balance_anchor_date"], row["balance_anchor_txn"]),
        ).fetchone()
        return round((row["balance_anchor"] or 0) + (net["net"] or 0), 2)

    # --------------------------------------------------------- budgets
    def set_budget(self, month: str, category: str, amount: float):
        self.conn.execute(
            "INSERT OR REPLACE INTO budgets(month, category, amount) VALUES (?, ?, ?)",
            (month, category, amount),
        )
        self.conn.commit()

    def delete_budget(self, month: str, category: str):
        self.conn.execute(
            "DELETE FROM budgets WHERE month = ? AND category = ?",
            (month, category),
        )
        self.conn.commit()

    def get_budgets(self, month: str | None = None) -> list[dict]:
        if month is None:
            month = datetime.now().strftime("%Y-%m")
        cur = self.conn.execute("SELECT * FROM budgets WHERE month = ?", (month,))
        return [dict(r) for r in cur]

    def get_budget_status(self, month: str | None = None) -> list[dict]:
        if month is None:
            month = datetime.now().strftime("%Y-%m")
        budgets = {b["category"]: b["amount"] for b in self.get_budgets(month)}
        breakdown = {r["category"]: r["total"] for r in self.get_category_breakdown(month)}
        today = date.today()
        y, m = map(int, month.split("-"))
        # A forecast only means something while the month is under way, and the
        # first few days are too little to go on.
        running = month == today.strftime("%Y-%m") and today.day >= 5
        result = []
        for cat, budget_amt in budgets.items():
            spent = breakdown.get(cat, 0.0)
            forecast = spent / today.day * calendar.monthrange(y, m)[1] if running else None
            state = "over" if spent > budget_amt else "near" if spent > budget_amt * 0.8 else "ok"
            result.append({
                "category": cat,
                "budget": budget_amt,
                "spent": round(spent, 2),
                "remaining": round(budget_amt - spent, 2),
                "pct": round(spent / budget_amt, 3) if budget_amt > 0 else 0.0,
                "state": state,
                "forecast": round(forecast, 2) if forecast is not None else None,
            })
        return sorted(result, key=lambda b: -b["pct"])

    def copy_budgets(self, from_month: str, to_month: str) -> int:
        existing = self.get_budgets(to_month)
        if existing:
            return 0
        prev = self.get_budgets(from_month)
        for b in prev:
            self.set_budget(to_month, b["category"], b["amount"])
        return len(prev)

    # --------------------------------------------------------- trends
    def get_recurring_transactions(self, today: date | None = None) -> list[dict]:
        """Places that turn up month after month, with what they cost a month."""
        today = today or date.today()
        this_month = today.strftime("%Y-%m")
        rows = self.conn.execute(
            """SELECT MAX(description) AS description, MAX(category) AS category,
                      strftime('%Y-%m', date) AS month, SUM(amount) AS total, COUNT(*) AS times,
                      MAX(date) AS last_date
               FROM transactions
               WHERE type='expense' AND TRIM(COALESCE(description, '')) != ''
                 AND source != 'email:debit'
               GROUP BY LOWER(TRIM(description)), month ORDER BY month"""
        ).fetchall()
        places: dict = {}
        for r in rows:
            places.setdefault((r["description"] or "").strip().lower(), []).append(r)
        result = []
        for months in places.values():
            last = months[-1]
            # Two months or more, and not something that has since stopped.
            if len(months) < 2 or last["month"] < month_shift(this_month, -1):
                continue
            # This month is not over yet, so it would pull the average down.
            whole = [m for m in months if m["month"] < this_month] or months
            result.append({
                "description": last["description"].strip(), "category": last["category"] or UNSORTED,
                "month_count": len(months), "last_date": last["last_date"],
                "per_month": round(sum(m["total"] for m in whole) / len(whole), 2),
                "times": round(sum(m["times"] for m in whole) / len(whole)),
            })
        return sorted(result, key=lambda r: -r["per_month"])[:20]

    # --------------------------------------------------------- goals
    def add_goal(self, name: str, target: float, saved: float = 0.0,
                 deadline: str | None = None, category: str = "Other") -> int:
        cur = self.conn.execute(
            """INSERT INTO goals(name, target, saved, deadline, category, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (name, target, saved, deadline, category, datetime.now().isoformat()),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_goals(self) -> list[dict]:
        cur = self.conn.execute(
            "SELECT * FROM goals ORDER BY completed ASC, created_at DESC"
        )
        return [dict(r) for r in cur]

    def get_goal(self, goal_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
        return dict(row) if row else None

    def deposit_goal(self, goal_id: int, amount: float) -> dict | None:
        cur = self.conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,))
        row = cur.fetchone()
        if not row:
            return None
        new_saved = row["saved"] + amount
        completed = 1 if new_saved >= row["target"] else 0
        self.conn.execute(
            "UPDATE goals SET saved = ?, completed = ? WHERE id = ?",
            (new_saved, completed, goal_id),
        )
        self.conn.commit()
        return {**dict(row), "saved": new_saved, "completed": completed}

    def delete_goal(self, goal_id: int):
        self.conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
        self.conn.commit()

    # --------------------------------------------------------- events
    EVENT_COLORS = ["#3399ff", "#33cc73", "#ff8c1a", "#d93370", "#8c4de6", "#1abfbf"]

    def create_event(self, name: str, description: str, start_date: str,
                     end_date: str, location_keyword: str = "",
                     color_index: int = 0) -> int:
        cur = self.conn.execute(
            """INSERT INTO events(name, description, start_date, end_date,
               location_keyword, color_index, created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (name, description, start_date, end_date,
             location_keyword.lower().strip(), color_index,
             datetime.now().isoformat()),
        )
        self.conn.commit()
        event_id = cur.lastrowid
        if location_keyword:
            self._auto_assign_event(event_id, start_date, end_date, location_keyword)
        return event_id

    def _auto_assign_event(self, event_id: int, start_date: str,
                           end_date: str, keyword: str):
        kw = keyword.lower().strip()
        rows = self.conn.execute(
            "SELECT id, description FROM transactions WHERE date BETWEEN ? AND ?",
            (start_date, end_date),
        ).fetchall()
        for row in rows:
            if kw in (row[1] or "").lower():
                self.conn.execute(
                    "INSERT OR IGNORE INTO event_transactions VALUES(?,?)",
                    (event_id, row[0]),
                )
        self.conn.commit()

    def get_events(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM events ORDER BY start_date DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_event(self, event_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM events WHERE id=?", (event_id,)
        ).fetchone()
        return dict(row) if row else None

    def delete_event(self, event_id: int):
        self.conn.execute("DELETE FROM event_transactions WHERE event_id=?", (event_id,))
        self.conn.execute("DELETE FROM events WHERE id=?", (event_id,))
        self.conn.commit()

    def get_event_transactions(self, event_id: int) -> list[dict]:
        rows = self.conn.execute(
            """SELECT t.* FROM transactions t
               JOIN event_transactions et ON et.transaction_id = t.id
               WHERE et.event_id = ?
               ORDER BY t.date DESC""",
            (event_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_event_summary(self, event_id: int) -> dict:
        rows = self.get_event_transactions(event_id)
        total = sum(r["amount"] for r in rows if r["type"] == "expense")
        income = sum(r["amount"] for r in rows if r["type"] == "income")
        by_cat: dict[str, float] = {}
        for r in rows:
            if r["type"] == "expense":
                by_cat[r["category"] or "Other"] = by_cat.get(r["category"] or "Other", 0) + r["amount"]
        return {"total": round(total, 2), "income": round(income, 2),
                "count": len(rows), "by_category": by_cat}

    def get_transaction_event(self, transaction_id: int) -> int | None:
        row = self.conn.execute(
            "SELECT event_id FROM event_transactions WHERE transaction_id=? LIMIT 1", (transaction_id,)).fetchone()
        return row["event_id"] if row else None

    def set_transaction_event(self, transaction_id: int, event_id: int | None):
        self.conn.execute("DELETE FROM event_transactions WHERE transaction_id=?", (transaction_id,))
        if event_id:
            self.conn.execute("INSERT INTO event_transactions VALUES(?,?)", (event_id, transaction_id))
        self.conn.commit()

    def add_transaction_to_event(self, event_id: int, transaction_id: int):
        self.conn.execute(
            "INSERT OR IGNORE INTO event_transactions VALUES(?,?)",
            (event_id, transaction_id),
        )
        self.conn.commit()

    def remove_transaction_from_event(self, event_id: int, transaction_id: int):
        self.conn.execute(
            "DELETE FROM event_transactions WHERE event_id=? AND transaction_id=?",
            (event_id, transaction_id),
        )
        self.conn.commit()

    # --------------------------------------------------------- settings (key-value)
    def get_setting(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        self.conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)",
            (key, value),
        )
        self.conn.commit()

    # --------------------------------------------------------- export / backup
    def _dump(self, sql: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql)]

    def export_to_dict(self) -> dict:
        return {
            "transactions": self._dump("SELECT * FROM transactions ORDER BY id"),
            "bank_accounts": self._dump("SELECT * FROM bank_accounts ORDER BY id"),
            "budgets": self._dump("SELECT * FROM budgets"),
            "goals": self._dump("SELECT * FROM goals"),
            "events": self._dump("SELECT * FROM events"),
            "event_transactions": self._dump("SELECT * FROM event_transactions"),
            "rules": self._dump("SELECT keyword, category, type FROM classification_rules WHERE source='user'"),
            "deleted_external": [r["external_id"] for r in self._dump("SELECT * FROM deleted_external")],
            "exported_at": datetime.now().isoformat(),
            "schema_version": 3,
        }

    def _copy_row(self, table: str, row: dict, **changes) -> int:
        """Insert a row from a backup under a new id, ignoring columns we don't have."""
        have = [c["name"] for c in self.conn.execute(f"PRAGMA table_info({table})")]
        values = {k: v for k, v in {**row, **changes}.items() if k in have and k != "id"}
        cur = self.conn.execute(
            f"INSERT INTO {table}({', '.join(values)}) VALUES({', '.join('?' * len(values))})",
            list(values.values()))
        return cur.lastrowid

    def import_from_dict(self, data: dict) -> dict:
        """Bring a copy back without doubling what is already here. All of it
        goes in, or none of it does."""
        if not isinstance(data, dict) or not isinstance(data.get("transactions"), list):
            raise ValueError("That file is not a Tally copy.")
        try:
            added = self._import(data)
            self.conn.commit()
            return added
        except (KeyError, TypeError, AttributeError, sqlite3.Error) as e:
            self.conn.rollback()
            raise ValueError("That copy is damaged, so nothing was restored.") from e

    def _import(self, data: dict) -> dict:
        accounts, new_accounts, txns, events = {}, [], {}, {}
        for a in data.get("bank_accounts", []):
            row = self.conn.execute(
                "SELECT id FROM bank_accounts WHERE bank_name=? AND COALESCE(account_name,'')=? "
                "AND COALESCE(account_number_masked,'')=?",
                (a["bank_name"], a.get("account_name") or "", a.get("account_number_masked") or "")).fetchone()
            accounts[a.get("id")] = row["id"] if row else self._copy_row("bank_accounts", a)
            if not row:
                new_accounts.append(a)
        # Two identical coffees on one day are two rows, so count, don't just look.
        seen: dict = {}
        added = 0
        for t in data["transactions"]:
            ext = t.get("external_id") or ""
            key = (t["date"], t["amount"], t.get("description") or "")
            if ext:
                match = self.conn.execute("SELECT id FROM transactions WHERE external_id=?", (ext,)).fetchone()
            else:
                n = seen[key] = seen.get(key, -1) + 1
                match = self.conn.execute(
                    "SELECT id FROM transactions WHERE date=? AND amount=? AND COALESCE(description,'')=? "
                    "AND external_id='' ORDER BY id LIMIT 1 OFFSET ?", key + (n,)).fetchone()
            if match:
                txns[t.get("id")] = match["id"]
                continue
            txns[t.get("id")] = self._copy_row(
                "transactions", t, external_id=ext, source=t.get("source") or "restore",
                bank_account_id=accounts.get(t.get("bank_account_id")))
            added += 1
        for a in new_accounts:
            old = a.get("balance_anchor_txn") or 0
            newest = max([new for was, new in txns.items() if was and was <= old] or [0])
            self.conn.execute("UPDATE bank_accounts SET balance_anchor_txn=? WHERE id=?",
                              (newest, accounts[a.get("id")]))
        for b in data.get("budgets", []):
            self.conn.execute("INSERT OR REPLACE INTO budgets(month, category, amount) VALUES(?,?,?)",
                              (b["month"], b["category"], b["amount"]))
        for g in data.get("goals", []):
            if not self.conn.execute("SELECT 1 FROM goals WHERE name=? AND COALESCE(created_at,'')=?",
                                     (g["name"], g.get("created_at") or "")).fetchone():
                self._copy_row("goals", g)
        for e in data.get("events", []):
            row = self.conn.execute(
                "SELECT id FROM events WHERE name=? AND start_date=? AND end_date=?",
                (e["name"], e["start_date"], e["end_date"])).fetchone()
            events[e.get("id")] = row["id"] if row else self._copy_row("events", e)
        for link in data.get("event_transactions", []):
            if link["event_id"] in events and link["transaction_id"] in txns:
                self.conn.execute("INSERT OR IGNORE INTO event_transactions VALUES(?,?)",
                                  (events[link["event_id"]], txns[link["transaction_id"]]))
        for rule in data.get("rules", []):
            self.conn.execute(
                "INSERT OR REPLACE INTO classification_rules(keyword, category, type, source) VALUES(?,?,?,'user')",
                (rule["keyword"], rule["category"], rule["type"]))
        for ext in data.get("deleted_external", []):
            self.conn.execute("INSERT OR IGNORE INTO deleted_external VALUES(?)", (ext,))
        return {"transactions": added, "accounts": len(new_accounts)}

    # --------------------------------------------------------- demo data
    def has_demo_data(self) -> bool:
        return self.conn.execute("SELECT 1 FROM transactions WHERE source='demo' LIMIT 1").fetchone() is not None

    def seed_demo_data(self):
        """Made-up entries to look around with. They are marked, so they can be
        taken out again, and a budget you already set is left alone."""
        import random
        if self.has_demo_data():
            return
        today = date.today()
        this_month = today.strftime("%Y-%m")
        rng = random.Random(42)
        chequing, card = [
            self._copy_row("bank_accounts", {
                "bank_name": "Demo bank", "account_name": name, "account_number_masked": "", "source_type": "demo",
                "balance_anchor": balance, "balance_anchor_date": f"{month_shift(this_month, -5)}-01",
                "last_sync": datetime.now().isoformat()})
            for name, balance in (("Demo chequing", 2400.0), ("Demo credit", -120.0))]
        shops = [("Food & Dining", "Corner Grocer", 32, 88), ("Food & Dining", "Coffee Stop", 4, 8),
                 ("Restaurants", "Noodle House", 18, 46), ("Restaurants", "Taqueria Sol", 14, 38),
                 ("Transportation", "Transit pass top-up", 20, 40), ("Rides (Uber/Lyft)", "Uber trip", 11, 27),
                 ("Entertainment", "Cinema", 14, 24), ("Shopping", "Bookshop", 15, 60),
                 ("Shopping", "Clothing store", 35, 90), ("Healthcare", "Pharmacy", 9, 40)]
        bills = [("Subscriptions", "Netflix", 16.99, 3), ("Subscriptions", "Spotify", 10.99, 8),
                 ("Utilities", "Internet bill", 65.0, 12), ("Utilities", "Hydro bill", 74.0, 18)]

        def add(ym, day, amount, type_, category, description, account):
            when = f"{ym}-{day:02d}"
            if when <= today.isoformat():
                self.add_transaction(round(amount, 2), type_, category, description, when, "demo", account)
        for back in range(5, -1, -1):
            ym = month_shift(this_month, -back)
            for cat, desc, amount, day in bills:
                add(ym, day, amount, "expense", cat, desc, card)
            for _ in range(rng.randint(13, 21)):
                cat, desc, low, high = rng.choice(shops)
                add(ym, rng.randint(1, 28), rng.uniform(low, high), "expense", cat, desc, rng.choice((chequing, card)))
            add(ym, 1, 2350.0, "income", "Salary / Income", "Paycheque", chequing)
            add(ym, 15, 300.0, "transfer", "Transfer", "To savings", chequing)
        mine = []
        for cat, amount in (("Food & Dining", 250.0), ("Restaurants", 120.0), ("Rides (Uber/Lyft)", 60.0),
                            ("Shopping", 150.0)):
            cur = self.conn.execute("INSERT OR IGNORE INTO budgets(month, category, amount) VALUES(?,?,?)",
                                    (this_month, cat, amount))
            if cur.rowcount:
                mine.append(str(cur.lastrowid))
        self.set_setting("demo_budgets", ",".join(mine))

    def remove_demo_data(self):
        self.conn.execute("DELETE FROM transactions WHERE source='demo'")
        self.conn.execute("DELETE FROM bank_accounts WHERE source_type='demo'")
        for budget_id in filter(None, self.get_setting("demo_budgets").split(",")):
            self.conn.execute("DELETE FROM budgets WHERE id=?", (int(budget_id),))
        self.set_setting("demo_budgets", "")

    def clear_everything(self):
        """Every entry, plan and account goes. Settings and the inbox stay."""
        for table in ("event_transactions", "events", "transactions", "bank_accounts", "budgets", "goals",
                      "notifications_log", "deleted_external"):
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.execute("DELETE FROM classification_rules WHERE source='user'")
        self.conn.commit()

    # --------------------------------------------------------- coins
    def coin_stacks(self, months: list[dict]) -> dict:
        """Months of spending as stacks of coins: what one coin is worth, and how
        many each month gets. The tallest stack is at most ten."""
        most = max([m["expense"] for m in months] or [0])
        worth = next((v for v in (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000)
                      if most <= v * 10), None) or math.ceil(most / 10)
        return {"worth": worth, "months": [
            {**m, "coins": max(1, round(m["expense"] / worth)) if m["expense"] > 0 else 0} for m in months]}
