"""Plaid environment detection and stale-connection reporting.

Root cause this guards: every bank account was stored with
`environment="plaid"` — a provider name, not a Plaid environment. So the column
could not distinguish a Sandbox link from a Production one, and a token minted
under different credentials failed at sync time with an opaque 502 instead of
the one actionable message: reconnect.

Plaid access tokens are scoped to (client_id, environment) and are NOT portable
across either — there is no migration endpoint. But the token string names its
own environment (`access-sandbox-…`), so a mismatch is detectable locally with
no network call and no credentials.
"""
import sqlite3
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from utils.plaid_env import (  # noqa: E402
    describe_mismatch, token_environment,
)


# ── token parsing ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("token,expected", [
    ("access-sandbox-a1b2c3d4-5678-90ab-cdef-1234567890ab", "sandbox"),
    ("access-production-a1b2c3d4-5678-90ab-cdef-1234567890ab", "production"),
    ("access-development-a1b2c3d4-5678", "development"),
])
def test_environment_is_read_from_the_token(token, expected):
    assert token_environment(token) == expected


@pytest.mark.parametrize("token", [
    None, "", "plaid", "mock_scotia_token_12345",
    "public-sandbox-abc-def",          # a public_token, not an access_token
    "access-staging-abc-def",          # not a real Plaid environment
])
def test_unrecognised_tokens_return_none_rather_than_guessing(token):
    assert token_environment(token) is None


# ── mismatch reporting ──────────────────────────────────────────────────────

def test_sandbox_token_against_production_server_is_reported():
    reason = describe_mismatch("access-sandbox-abc-def-ghi", "production")
    assert reason is not None
    assert "sandbox" in reason and "production" in reason
    assert "again" in reason  # tells the user the remedy


def test_matching_environment_is_not_a_mismatch():
    assert describe_mismatch("access-production-abc-def-ghi", "production") is None


def test_retired_development_environment_says_so():
    reason = describe_mismatch("access-development-abc-def", "production")
    assert "retired" in reason


def test_unknown_tokens_are_not_flagged():
    """Mock/demo accounts must not be reported as broken Plaid links."""
    assert describe_mismatch("mock_scotia_token_99", "production") is None
    assert describe_mismatch("access-production-abc-def", "") is None


# ── database migration ──────────────────────────────────────────────────────

@pytest.fixture
def db(tmp_path, monkeypatch):
    import models.database as database
    monkeypatch.setattr(database, "_get_db_path", lambda: str(tmp_path / "t.db"))
    database.Database._instance = None
    return database


def test_migration_backfills_environment_from_the_token(db):
    d = db.Database.get()
    d.conn.execute(
        """INSERT INTO bank_accounts
           (bank_name, account_name, account_number_masked, access_token,
            last_sync, item_id, environment)
           VALUES ('Plaid','Chequing','1234','access-sandbox-aa-bb-cc',
                   '2026-01-01','item-1','plaid')""")
    d.conn.commit()

    d._backfill_environments()
    row = d.get_bank_accounts()[0]
    assert row["environment"] == "sandbox"


def test_migration_marks_unrecognisable_tokens_unknown(db):
    d = db.Database.get()
    d.conn.execute(
        """INSERT INTO bank_accounts
           (bank_name, account_name, account_number_masked, access_token,
            last_sync, item_id, environment)
           VALUES ('Mock','Chequing','1234','mock_scotia_token_1',
                   '2026-01-01','','plaid')""")
    d.conn.commit()

    d._backfill_environments()
    assert d.get_bank_accounts()[0]["environment"] == "unknown"


def test_new_accounts_record_the_real_environment(db):
    d = db.Database.get()
    d.add_bank_account("Plaid", "Chequing", "1234",
                       access_token="access-production-xx-yy-zz",
                       item_id="item-9", environment="plaid")
    assert d.get_bank_accounts()[0]["environment"] == "production"


def test_stale_accounts_are_listed_with_a_reason(db):
    d = db.Database.get()
    d.add_bank_account("Plaid", "Old", "1111",
                       access_token="access-sandbox-aa-bb-cc", item_id="i1")
    d.add_bank_account("Plaid", "Current", "2222",
                       access_token="access-production-aa-bb-cc", item_id="i2")

    stale = d.stale_bank_accounts("production")
    assert [s["account_name"] for s in stale] == ["Old"]
    assert "linked again" in stale[0]["reason"] or "made again" in stale[0]["reason"]


def test_no_stale_accounts_when_everything_matches(db):
    d = db.Database.get()
    d.add_bank_account("Plaid", "Current", "2222",
                       access_token="access-production-aa-bb-cc", item_id="i2")
    assert d.stale_bank_accounts("production") == []


# ── server endpoint ─────────────────────────────────────────────────────────

def test_server_detects_environment_mismatch_without_calling_plaid(monkeypatch):
    """The mismatch check must not need network or valid credentials."""
    pytest.importorskip("flask")
    sys.path.insert(0, str(APP / "server"))
    import app as server_app

    monkeypatch.setenv("PLAID_ENV", "production")
    monkeypatch.setenv("CLEARSPEND_API_KEY", "")

    def explode(*a, **k):
        raise AssertionError("must not call Plaid for an environment mismatch")

    monkeypatch.setattr(server_app, "urlopen", explode)
    client = server_app.app.test_client()
    r = client.post("/api/item-status",
                    json={"access_token": "access-sandbox-aa-bb-cc"})
    body = r.get_json()
    assert body["ok"] is False
    assert body["reconnect_required"] is True
    assert body["token_environment"] == "sandbox"


# ── item removal and callback routing ───────────────────────────────────────

def test_item_remove_is_idempotent(monkeypatch):
    """An Item that is already gone is a success.

    Otherwise a retry after a half-failed delete leaves the user stuck, unable
    to clear a connection that no longer exists.
    """
    pytest.importorskip("flask")
    sys.path.insert(0, str(APP / "server"))
    import app as server_app
    import urllib.error

    monkeypatch.setenv("CLEARSPEND_API_KEY", "")

    def already_gone(*a, **k):
        raise urllib.error.HTTPError(
            "u", 400, "Bad Request", {},
            __import__("io").BytesIO(b'{"error_code":"ITEM_NOT_FOUND"}'))

    monkeypatch.setattr(server_app, "urlopen", already_gone)
    body = server_app.app.test_client().post(
        "/api/item-remove", json={"access_token": "access-production-a-b-c"}).get_json()
    assert body["ok"] is True
    assert body["already_removed"] is True


def test_item_remove_requires_a_token(monkeypatch):
    pytest.importorskip("flask")
    sys.path.insert(0, str(APP / "server"))
    import app as server_app

    monkeypatch.setenv("CLEARSPEND_API_KEY", "")
    assert server_app.app.test_client().post("/api/item-remove", json={}).status_code == 400


def test_config_reports_the_exact_redirect_uri(monkeypatch):
    """The redirect URI must match the Plaid dashboard character for character.

    A mismatch fails at the END of the Link flow — after the bank has
    authenticated and after Plaid has created and counted the Item. Reading the
    real value off the server beats reconstructing it by hand.
    """
    pytest.importorskip("flask")
    sys.path.insert(0, str(APP / "server"))
    import app as server_app

    monkeypatch.setenv("CLEARSPEND_API_KEY", "")
    monkeypatch.setattr(server_app, "PUBLIC_URL", "https://nas.example.ts.net/plaid")
    body = server_app.app.test_client().get("/api/config").get_json()
    assert body["redirect_uri"] == "https://nas.example.ts.net/plaid/plaid-callback"
    assert body["webhook_uri"] == "https://nas.example.ts.net/plaid/api/plaid-webhook"
    assert body["public_url_set"] is True
