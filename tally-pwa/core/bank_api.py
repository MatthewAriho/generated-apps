"""Bank API abstraction layer — Scotiabank mock for demo data.

Live data no longer comes through here: Tally ingests Scotiabank alert emails
(see core/email_ingest.py). This module only provides the mock used by the
"Load demo bank" button so the UI has something to show offline.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta


class BankAPI:
    def connect(self, **credentials) -> dict:
        raise NotImplementedError

    def get_accounts(self) -> list[dict]:
        raise NotImplementedError

    def get_transactions(self, **kwargs) -> dict | list[dict]:
        raise NotImplementedError


class ScotiabankAPI(BankAPI):
    """Mock Scotiabank API — returns realistic fixture data."""

    _MOCK_EXPENSE_PATTERNS = [
        ("Tim Hortons",         "Food & Dining",      4.85,  1.50),
        ("Metro Grocery",       "Food & Dining",     92.50, 30.00),
        ("Shoppers Drug Mart",  "Healthcare",        28.40, 15.00),
        ("TTC Fare",            "Transportation",     3.25,  0.50),
        ("Netflix",             "Subscriptions",     16.99,  0.00),
        ("Spotify",             "Subscriptions",     10.99,  0.00),
        ("LCBO",                "Nightlife / Bars",  42.15, 20.00),
        ("Uber",                "Rides (Uber/Lyft)", 18.50,  8.00),
        ("Uber Eats",           "Food & Dining",     35.20, 12.00),
        ("Restaurant Terroni",  "Restaurants",       75.00, 25.00),
        ("ATM Withdrawal",      "ATM / Cash",       100.00, 50.00),
        ("Amazon.ca",           "Shopping",          52.40, 30.00),
        ("H&M",                 "Shopping",          65.00, 20.00),
        ("Bell Canada",         "Utilities",         85.00,  5.00),
        ("Toronto Hydro",       "Utilities",         95.00, 15.00),
        ("Goodlife Fitness",    "Healthcare",        49.99,  0.00),
        ("Cineplex",            "Entertainment",     25.00,  5.00),
        ("Steam Purchase",      "Entertainment",     29.99, 15.00),
    ]

    def __init__(self):
        self.access_token: str | None = None
        self._accounts: list[dict] = []

    def connect(self, username: str = "", password: str = "", **_) -> dict:
        self.access_token = "mock_scotia_token_" + str(random.randint(10000, 99999))
        self._accounts = [
            {"id": "acc_chq_001", "name": "Everyday Chequing", "number": "****1234",
             "balance": round(random.uniform(800, 4000), 2), "type": "chequing"},
            {"id": "acc_sav_002", "name": "MomentumPLUS Savings", "number": "****5678",
             "balance": round(random.uniform(5000, 20000), 2), "type": "savings"},
        ]
        return {"success": True, "accounts": self._accounts}

    def get_accounts(self) -> list[dict]:
        return self._accounts

    def get_transactions(self, account_id: str = "acc_chq_001",
                         from_date: str | None = None, **_) -> list[dict]:
        today = datetime.now()
        txns: list[dict] = []
        count = random.randint(15, 25)
        for _ in range(count):
            name, cat, base_amt, variance = random.choice(self._MOCK_EXPENSE_PATTERNS)
            amt = round(base_amt + random.uniform(-variance, variance), 2)
            days_ago = random.randint(0, 30)
            txns.append({"description": name, "category": cat, "amount": max(0.01, amt),
                         "type": "expense", "date": (today - timedelta(days=days_ago)).strftime("%Y-%m-%d"),
                         "source": "scotiabank", "bank_account_id": None})
        for i, days in enumerate([7, 21]):
            txns.append({"description": "Payroll Direct Deposit", "category": "Salary / Income",
                         "amount": round(random.uniform(2800, 3500), 2), "type": "income",
                         "date": (today - timedelta(days=days)).strftime("%Y-%m-%d"),
                         "source": "scotiabank", "bank_account_id": None})
        if from_date:
            txns = [t for t in txns if t["date"] >= from_date]
        return sorted(txns, key=lambda x: x["date"], reverse=True)


def get_bank_api(bank_name: str = "scotiabank", **kwargs) -> BankAPI:
    return ScotiabankAPI(**kwargs)
