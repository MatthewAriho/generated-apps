"""Tally's rules about money. Each test is a mistake the app used to make, or a
promise a screen now relies on."""
import email.message
import imaplib
import json
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import main  # noqa: E402
from core import email_ingest, tips  # noqa: E402
from core.classifier import classify_keyword  # noqa: E402
from core.database import Database, month_name, month_shift, word_in  # noqa: E402

TODAY = date.today()
YM = TODAY.strftime("%Y-%m")
DAY = TODAY.isoformat()


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("TALLY_DATA_DIR", str(tmp_path))
    Database.reset()
    yield Database.get()
    Database.get().conn.close()
    Database.reset()


@pytest.fixture
def web(db):
    return TestClient(main.app)


# ── the alert emails ─────────────────────────────────────────────────────────
CC = "authorization without the credit card present for ${} at {} on account 3792*****716*** at 1:12 pm ET"
DEBIT = "Your ScotiaCard was used for an Interac Debit transaction of ${} at 2:51 am ET"
ETRANSFER = "An Interac e-Transfer for ${} was sent using account *****00*2428 at 2:16 am ET"


def alert(kind, amount, shop="UBER RIDES", id="<m1>", when=None):
    subject, body = {
        "cc": ("Authorization without credit card present on your credit card", CC.format(amount, shop)),
        "debit": ("Interac Debit transaction on your account", DEBIT.format(amount)),
        "etransfer": ("Interac e-Transfer sent", ETRANSFER.format(amount)),
        "minimum": ("Your minimum payment is due", "Pay $10.00 soon"),
    }[kind]
    m = email.message.EmailMessage()
    m["Subject"], m["Message-ID"] = subject, id
    m["Date"] = when or datetime.now(timezone.utc)
    m.set_content(body)
    return m.as_bytes()


class FakeInbox:
    mails: list = []
    selected: list = []
    refuse = False

    def __init__(self, host):
        pass

    def login(self, user, password):
        if self.refuse:
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    def select(self, mailbox, readonly=False):
        FakeInbox.selected.append((mailbox, readonly))
        return ("NO", []) if "Nowhere" in mailbox else ("OK", [b"1"])

    def search(self, *a):
        return "OK", [b" ".join(str(i).encode() for i in range(len(self.mails)))]

    def fetch(self, num, what):
        return "OK", [(b"", self.mails[int(num)])]

    def logout(self):
        pass


@pytest.fixture
def inbox(db, monkeypatch):
    monkeypatch.setattr(email_ingest.imaplib, "IMAP4_SSL", FakeInbox)
    FakeInbox.mails, FakeInbox.selected, FakeInbox.refuse = [], [], False
    db.set_setting("imap_user", "someone@example.com")
    db.set_setting("imap_app_password", "x")
    return FakeInbox


def test_parses_the_real_alert_wordings():
    at = datetime(2026, 12, 15)
    p = email_ingest.parse_alert
    assert p("Authorization without credit card present", CC.format("1,014.96", "UBER RIDES"), at)["amount"] == 1014.96
    assert p("Interac Debit transaction", DEBIT.format("71.59"), at)["description"] == "Interac Debit"
    assert p("Interac e-Transfer sent", ETRANSFER.format("700.00"), at)["type"] == "transfer"
    paid = p("Payment received for your credit card",
             "A payment of $228.67 to your 3792*****716*** account was received on December 14, 2026", at)
    assert (paid["date"], paid["account"]) == ("2026-12-14", "credit")
    assert p("Your minimum payment is due", "$10.00", at) is None


def test_sync_twice_adds_once_and_leaves_mail_unread(db, inbox):
    inbox.mails = [alert("cc", "14.96"), alert("debit", "71.59", id="<m2>"), alert("minimum", "", id="<m3>")]
    assert email_ingest.fetch_and_ingest(db)["added"] == 2
    assert email_ingest.fetch_and_ingest(db)["added"] == 0
    assert all(readonly for _, readonly in inbox.selected)


def test_debit_purchase_counts_as_spending_not_a_transfer(db, inbox):
    inbox.mails = [alert("debit", "71.59")]
    email_ingest.fetch_and_ingest(db)
    t = db.get_transactions()[0]
    assert (t["type"], t["category"]) == ("expense", "Other")
    assert db.count_unsorted() == 1


def test_my_edits_survive_the_next_sync(web, db, inbox):
    inbox.mails = [alert("debit", "71.59"), alert("cc", "20.00", "UBER RIDES", "<m2>")]
    email_ingest.fetch_and_ingest(db)
    for t in db.get_transactions():
        assert web.put(f"/api/transactions/{t['id']}", json={"category": "Food & Dining"}).status_code == 200
    inbox.mails.append(alert("cc", "5.00", "SPOTIFY", "<m3>"))
    email_ingest.fetch_and_ingest(db)
    assert sorted(t["category"] for t in db.get_transactions()) == ["Food & Dining", "Food & Dining", "Subscriptions"]


def test_deleted_transaction_does_not_come_back(web, db, inbox):
    inbox.mails = [alert("cc", "14.96")]
    email_ingest.fetch_and_ingest(db)
    web.delete(f"/api/transactions/{db.get_transactions()[0]['id']}")
    assert email_ingest.fetch_and_ingest(db)["added"] == 0
    assert db.get_transactions() == []


def test_shop_names_are_filed_without_false_hits(db):
    assert db.file_under("DISNEY PLUS ADY", "expense", "email:cc")[0] == "Subscriptions"
    assert db.file_under("ABC FITNESS", "expense", "email:cc")[0] == "Healthcare"
    assert not word_in("rent", "CURRENT CAFE") and not word_in("gas", "GASKET WORLD")
    assert word_in("gas", "BIG GAS BAR") and word_in("mcdonald", "MCDONALD'S #12")
    assert classify_keyword("VEGAS CABLE") is None


def test_my_own_rule_can_say_what_an_etransfer_is(db):
    assert db.file_under("Interac e-Transfer sent", "transfer", "email:etransfer") == ("Transfer", "transfer")
    db.save_user_rule("e-transfer sent", "Rent / Housing", "expense")
    assert db.file_under("Interac e-Transfer sent", "transfer", "email:etransfer") == ("Rent / Housing", "expense")


def test_wrong_password_is_explained(web, db, inbox):
    inbox.refuse = True
    for path in ("/api/bank/check", "/api/bank/ingest"):
        r = web.post(path, json={})
        assert r.status_code >= 400 and "app password" in r.json()["detail"]
    assert web.get("/api/bank/status").json()["state"] == "error"
    inbox.refuse = False
    assert web.post("/api/bank/check").status_code == 200
    assert web.get("/api/bank/status").json()["state"] == "ok"
    db.set_setting("imap_mailbox", "Nowhere")
    assert "Nowhere" in web.post("/api/bank/check").json()["detail"]


# ── balances ─────────────────────────────────────────────────────────────────
def test_balance_follows_money_out_and_card_payments(db):
    debit, credit = db.get_or_create_email_account("debit"), db.get_or_create_email_account("credit")
    yesterday = (TODAY - timedelta(days=1)).isoformat()
    for a, balance in ((debit, 1000), (credit, -300)):
        db.set_balance_anchor(a, balance, yesterday)
    db.add_transaction(700, "transfer", "Transfer", "Interac e-Transfer sent", DAY, "email:etransfer", debit, "<a>")
    db.add_transaction(20, "expense", "Shopping", "SHOP", DAY, "email:cc", credit, "<b>")
    db.add_transaction(100, "transfer", "Transfer", "Credit card payment", DAY, "email:payment", credit, "<c>")
    assert db.get_account_balance(debit) == 300
    assert db.get_account_balance(credit) == -220


def test_balance_set_after_todays_purchase_does_not_count_it_twice(db):
    a = db.get_or_create_email_account("debit")
    db.add_transaction(50, "expense", "Other", "Interac Debit", DAY, "email:debit", a, "<a>")
    db.set_balance_anchor(a, 500)
    assert db.get_account_balance(a) == 500
    db.add_transaction(20, "expense", "Other", "Interac Debit", DAY, "email:debit", a, "<b>")
    assert db.get_account_balance(a) == 480


# ── plan and trends ──────────────────────────────────────────────────────────
def test_budget_can_be_over(db):
    db.add_transaction(500, "expense", "Shopping", "Store", DAY)
    db.set_budget(YM, "Shopping", 100)
    b = db.get_budget_status(YM)[0]
    assert (b["pct"], b["state"], b["remaining"]) == (5.0, "over", -400)
    last = month_shift(YM, -1)
    db.set_budget(last, "Shopping", 100)
    assert db.get_budget_status(last)[0]["forecast"] is None


def test_months_are_named_by_the_server(web):
    assert month_name("2026-12") == "December 2026"
    assert (month_shift("2026-12", 1), month_shift("2026-01", -1)) == ("2027-01", "2025-12")
    d = web.get("/api/trends?month=2026-01").json()
    assert (d["label"], d["prev"], d["next"]) == ("January 2026", "2025-12", "2026-02")
    assert web.get("/api/trends").json()["next"] is None
    assert web.get("/api/trends?month=2026-13").status_code == 400


def test_repeating_costs_are_a_month_not_a_purchase(db):
    now = date(2026, 12, 20)
    for m in ("2026-10", "2026-11"):
        for d in range(1, 6):
            db.add_transaction(20, "expense", "Rides (Uber/Lyft)", "UBER RIDES", f"{m}-0{d}")
        db.add_transaction(30, "expense", "Other", "Interac Debit", f"{m}-09", "email:debit")
    db.add_transaction(20, "expense", "Rides (Uber/Lyft)", "UBER RIDES", "2026-12-02")
    for m in ("2026-01", "2026-02"):
        db.add_transaction(9, "expense", "Subscriptions", "Old club", f"{m}-01")
    found = db.get_recurring_transactions(now)
    assert [(r["description"], r["per_month"], r["times"]) for r in found] == [("UBER RIDES", 100, 5)]


def test_part_month_is_compared_with_the_same_days(db):
    db.add_transaction(100, "expense", "Other", "a", "2026-11-05")
    db.add_transaction(900, "expense", "Other", "b", "2026-11-28")
    db.add_transaction(150, "expense", "Other", "c", "2026-12-04")
    assert db.compare_to_last_month(date(2026, 12, 10)) == {"month": "November", "before": 100, "now": 150, "pct": 50}
    assert db.compare_to_last_month(date(2026, 11, 10)) is None


def test_coins_fit_the_stack(db):
    out = db.coin_stacks([{"expense": x} for x in (0, 3, 2498.63, 4900)])
    assert out["worth"] == 500
    assert [m["coins"] for m in out["months"]] == [0, 1, 5, 10]
    assert max(m["coins"] for m in db.coin_stacks([{"expense": 987654}])["months"]) <= 10


def test_list_pages_and_totals_follow_the_filters(web, db):
    for i in range(130):
        db.add_transaction(1, "expense", "Other", f"shop {i}", DAY)
    db.add_transaction(5, "income", "Freelance", "job", DAY)
    d = web.get("/api/transactions?limit=100&type=expense").json()
    assert (d["total"], d["spent"], d["more"], d["unsorted"]) == (130, 130, True, 130)
    assert not web.get("/api/transactions?limit=100&offset=100&type=expense").json()["more"]


def test_event_picks_up_purchases_that_arrive_later(web, db):
    e = web.post("/api/events", json={"name": "Trip", "start_date": DAY, "end_date": DAY,
                                      "location_keyword": "Montreal"}).json()["id"]
    db.add_transaction(12, "expense", "Other", "CAFE MONTREAL", DAY, "email:cc", None, "<a>")
    plain = db.add_transaction(30, "expense", "Other", "Interac Debit", DAY)
    web.put(f"/api/transactions/{plain}", json={"event_id": e})
    assert web.get(f"/api/transactions/{plain}").json()["event_id"] == e
    assert web.get(f"/api/events/{e}").json()["summary"]["total"] == 42
    web.put(f"/api/transactions/{plain}", json={"event_id": None})
    assert db.get_event_summary(e)["total"] == 12
    assert web.post("/api/events", json={"name": "x", "start_date": "2026-02-02", "end_date": "2026-02-01"}).status_code == 400


def test_goal_deposit(web):
    g = web.post("/api/goals", json={"name": "Bike", "target": 100}).json()["id"]
    assert web.post(f"/api/goals/{g}/deposit", json={"amount": 40}).json()["saved"] == 40
    assert web.post(f"/api/goals/{g}/deposit", json={"amount": 60}).json()["completed"] == 1


@pytest.mark.parametrize("amount", ["abc", None, -1, 0, "nan", "inf"])
def test_bad_amounts_are_refused(web, amount):
    assert web.post("/api/transactions", json={"amount": amount}).status_code == 400
    assert web.post("/api/budgets", json={"category": "Other", "amount": amount}).status_code == 400


def test_amounts_as_people_type_them(web, db):
    for typed in ("$1,234.50", "1234,50", " 1 234.5 "):
        web.post("/api/transactions", json={"amount": typed, "description": "x"})
    assert [t["amount"] for t in db.get_transactions()] == [1234.5] * 3
    card = db.get_or_create_email_account("credit")
    assert web.post(f"/api/bank/accounts/{card}/balance", json={"owed": "300"}).json()["balance"] == -300


# ── copies, demo, old databases ──────────────────────────────────────────────
def fill(db):
    a = db.get_or_create_email_account("debit")
    db.add_transaction(3, "expense", "Food & Dining", "Coffee", DAY)
    db.add_transaction(3, "expense", "Food & Dining", "Coffee", DAY)
    db.add_transaction(71.59, "expense", "Other", "Interac Debit", DAY, "email:debit", a, "<m1>")
    gone = db.add_transaction(9, "expense", "Other", "Interac Debit", DAY, "email:debit", a, "<gone>")
    db.delete_transaction(gone)
    db.set_balance_anchor(a, 800)
    db.add_transaction(100, "expense", "Other", "Interac Debit", DAY, "email:debit", a, "<m2>")
    db.set_budget(YM, "Shopping", 100)
    db.add_goal("Bike", 500, 20)
    e = db.create_event("Trip", "", DAY, DAY)
    db.add_transaction_to_event(e, 3)
    db.save_user_rule("corner", "Shopping", "expense")


def test_restore_brings_everything_back_once(web, db, tmp_path, monkeypatch):
    fill(db)
    copy = json.loads(json.dumps(web.get("/api/data/export").json()))
    monkeypatch.setenv("TALLY_DATA_DIR", str(tmp_path / "new"))
    Database.reset()
    for _ in range(2):  # the second time must change nothing
        assert web.post("/api/data/import", json=copy).status_code == 200
        d = Database.get()
        assert len(d.get_transactions()) == 4
        assert len(d.get_budgets(YM)) == len(d.get_goals()) == len(d.get_events()) == 1
        assert [a["balance"] for a in d.get_bank_accounts()] == [700]
        assert d.get_event_summary(1)["total"] == 71.59
        assert d.transaction_exists_external("<m1>") and d.transaction_exists_external("<gone>")
        assert d.classify_description("Corner shop") == ("Shopping", "expense")


def test_damaged_copy_changes_nothing(web, db):
    for bad in ([], {"transactions": 3}, {"transactions": [{"date": DAY, "amount": 1, "type": "expense"}, {"x": 1}]}):
        assert web.post("/api/data/import", json=bad).status_code == 400
    assert web.post("/api/data/import", content="nope").status_code == 400
    assert db.get_transactions() == []


def test_demo_data_comes_out_again(web, db):
    db.add_transaction(3, "expense", "Food & Dining", "Coffee", DAY)
    db.set_budget(YM, "Shopping", 77)
    before = {k: v for k, v in db.export_to_dict().items() if k != "exported_at"}
    web.post("/api/data/demo")
    assert web.get("/api/settings").json()["demo"] and len(db.get_transactions()) > 50
    assert {b["category"]: b["amount"] for b in db.get_budgets(YM)}["Shopping"] == 77
    web.delete("/api/data/demo")
    assert {k: v for k, v in db.export_to_dict().items() if k != "exported_at"} == before


def test_old_database_is_put_right(tmp_path, monkeypatch):
    con = sqlite3.connect(str(tmp_path / "tally.db"))
    con.executescript("""
        CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, amount REAL NOT NULL, type TEXT NOT NULL,
          category TEXT, description TEXT, date TEXT NOT NULL, source TEXT DEFAULT 'manual', bank_account_id INTEGER,
          external_id TEXT DEFAULT '');
        CREATE TABLE bank_accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, bank_name TEXT NOT NULL, account_name TEXT,
          account_number_masked TEXT, source_type TEXT, balance_anchor REAL DEFAULT 0, balance_anchor_date TEXT DEFAULT '', last_sync TEXT);
        CREATE TABLE classification_rules (id INTEGER PRIMARY KEY AUTOINCREMENT, keyword TEXT NOT NULL COLLATE NOCASE,
          category TEXT NOT NULL, type TEXT NOT NULL DEFAULT 'expense', source TEXT NOT NULL DEFAULT 'builtin', UNIQUE(keyword, source));
        INSERT INTO classification_rules(keyword, category, type) VALUES('interac', 'Transfer', 'transfer');
        INSERT INTO transactions(amount, type, category, description, date, source, external_id) VALUES
          (10, 'expense', 'Transfer', 'Interac Debit', '2026-12-01', 'email:debit', '1'),
          (20, 'transfer', 'Transfer', 'Interac Debit', '2026-12-01', 'email:debit', '2'),
          (40, 'transfer', 'Transfer', 'Interac e-Transfer sent', '2026-12-01', 'email:etransfer', '3'),
          (15, 'expense', 'Other', 'DISNEY PLUS ADY', '2026-12-01', 'email:cc', '4'),
          (30, 'expense', 'Entertainment', 'ABC FITNESS', '2026-12-01', 'email:cc', '5'),
          (5, 'expense', 'Transfer', 'my own', '2026-12-01', 'manual', '');
    """)
    con.commit()
    con.close()
    monkeypatch.setenv("TALLY_DATA_DIR", str(tmp_path))
    Database.reset()
    d = Database.get()
    got = {t["id"]: (t["type"], t["category"]) for t in d.get_transactions()}
    assert got == {1: ("expense", "Other"), 2: ("expense", "Other"), 3: ("transfer", "Transfer"),
                   4: ("expense", "Subscriptions"), 5: ("expense", "Entertainment"), 6: ("expense", "Transfer")}
    d.conn.close()
    Database.reset()


# ── the app shell ────────────────────────────────────────────────────────────
def test_works_with_and_without_the_prefix(web):
    for path in ("/", "/tally/", "/static/app.js", "/tally/static/app.js", "/tally/api/health"):
        assert web.get(path).status_code == 200, path
    assert web.get("/api/health").json()["app"] == "tally"
    assert web.get("/static/app.js").headers["cache-control"] == "no-cache"


def test_page_never_runs_code_saved_from_an_older_version(web, tmp_path, monkeypatch):
    """After an upgrade the phone ran its saved old app.js in the new page: blank."""
    import re
    import shutil
    shutil.copytree(os.path.join(ROOT, "static"), str(tmp_path / "static"))
    monkeypatch.setattr(main, "_STATIC", tmp_path / "static")

    def files():
        return re.findall(r'(?:src|href)="(/tally/static/[^"]+\.(?:js|css)[^"]*)"', web.get("/tally/").text)
    before = files()
    assert len(before) == 4 and all("?v=" in f and web.get(f).status_code == 200 for f in before)
    with open(str(tmp_path / "static/app.js"), "a") as fh:
        fh.write("// changed")
    assert [a == b for a, b in zip(before, files())] == [True, True, True, False]
    assert 'cache: "no-cache"' in open(os.path.join(ROOT, "static", "sw.js")).read()


def test_service_worker_only_clears_its_own_caches():
    # All the apps share one address, so "every other cache" includes theirs.
    sw = open(os.path.join(ROOT, "static", "sw.js")).read()
    assert "caches.keys()" in sw and sw.count("startsWith(OURS)") == 2


def test_shared_design_files_match_cinequeue():
    other = os.path.join(ROOT, "..", "cinequeue-pwa", "static")
    if not os.path.isdir(other):
        pytest.skip("only checked inside the repository")
    for name in ("family.css", "family.js"):
        assert open(os.path.join(ROOT, "static", name)).read() == open(os.path.join(other, name)).read(), name


def test_dashboard_loads_empty_and_full(web, db):
    d = web.get("/api/dashboard").json()
    assert d["compare"] is None and d["tips"] == [] and not d["inbox_set"]
    web.post("/api/data/demo")
    d = web.get("/api/dashboard").json()
    assert len(d["stacks"]["months"]) == 6 and d["label"] == month_name(YM)
    assert tips.generate_tips(db)
    for path in ("budgets", "goals", "events", "trends", "bank/accounts", "months", "categories", "bank/status"):
        assert web.get(f"/api/{path}").status_code == 200
