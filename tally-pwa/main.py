"""Tally PWA — FastAPI backend."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import threading

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.database import Database
from core.classifier import auto_classify, classify_keyword, CATEGORIES
from core.tips import generate_tips
from core.bank_api import ScotiabankAPI
from core import email_ingest
from core.cloud_sync import CloudSync

_BASE = Path(__file__).resolve().parent
_STATIC = _BASE / "static"

app = FastAPI()

_cloud_sync = CloudSync()


def _db() -> Database:
    return Database.get()


# ------------------------------------------------------------------ static
app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


@app.get("/")
async def index():
    return FileResponse(str(_STATIC / "index.html"))


@app.get("/manifest.json")
async def manifest():
    return FileResponse(
        str(_STATIC / "manifest.json"),
        media_type="application/manifest+json",
    )


@app.get("/sw.js")
async def service_worker():
    return FileResponse(
        str(_STATIC / "sw.js"),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


# ------------------------------------------------------------------ health
@app.get("/api/health")
async def health():
    return {"status": "ok", "app": "tally"}


# ------------------------------------------------------------------ dashboard
@app.get("/api/dashboard")
async def dashboard():
    db = _db()
    now = datetime.now()
    ym = now.strftime("%Y-%m")
    summary = db.get_monthly_summary(ym)
    trend = db.get_monthly_summaries(6)
    breakdown = db.get_category_breakdown(ym)
    recent = db.get_transactions(year_month=ym, limit=5)
    tips = generate_tips(db)

    # Previous month comparison
    pm = now.month - 1
    py = now.year
    if pm <= 0:
        pm = 12
        py -= 1
    prev = db.get_monthly_summary(f"{py:04d}-{pm:02d}")
    delta_pct = 0.0
    if prev["expense"] > 0:
        delta_pct = round((summary["expense"] - prev["expense"]) / prev["expense"] * 100, 1)

    return {
        "month": ym,
        "month_label": now.strftime("%B %Y"),
        "summary": summary,
        "prev_summary": prev,
        "delta_pct": delta_pct,
        "trend": trend,
        "breakdown": breakdown,
        "recent": recent,
        "tips": tips,
    }


# ------------------------------------------------------------------ transactions
@app.get("/api/transactions")
async def get_transactions(month: str | None = None, type: str | None = None,
                           category: str | None = None, search: str | None = None,
                           limit: int = 50, offset: int = 0):
    db = _db()
    txns = db.get_transactions(year_month=month, type_=type, category=category,
                               search=search, limit=limit, offset=offset)
    count = db.get_transaction_count(year_month=month)
    return {"transactions": txns, "total": count}


@app.get("/api/transactions/{txn_id}")
async def get_transaction(txn_id: int):
    db = _db()
    txn = db.get_transaction(txn_id)
    if not txn:
        raise HTTPException(404, "Transaction not found")
    return txn


@app.post("/api/transactions")
async def add_transaction(req: Request):
    data = await req.json()
    db = _db()
    amount = float(data.get("amount", 0))
    if amount <= 0:
        raise HTTPException(400, "Amount must be positive")
    type_ = data.get("type", "expense")
    if type_ not in ("expense", "income", "transfer"):
        raise HTTPException(400, "Invalid type")
    category = data.get("category", "")
    description = data.get("description", "")

    # Auto-classify if no category
    if not category or category == "Other":
        api_key = db.get_setting("gemini_api_key")
        category = auto_classify(description, api_key=api_key)

    trans_date = data.get("date", datetime.now().strftime("%Y-%m-%d"))
    txn_id = db.add_transaction(
        amount=amount, type_=type_, category=category,
        description=description, trans_date=trans_date,
    )
    return {"id": txn_id, "category": category}


@app.put("/api/transactions/{txn_id}")
async def update_transaction(txn_id: int, req: Request):
    data = await req.json()
    db = _db()
    txn = db.get_transaction(txn_id)
    if not txn:
        raise HTTPException(404, "Transaction not found")
    db.update_transaction(
        txn_id,
        amount=float(data.get("amount", txn["amount"])),
        type_=data.get("type", txn["type"]),
        category=data.get("category", txn["category"]),
        description=data.get("description", txn["description"]),
        trans_date=data.get("date", txn["date"]),
    )
    return {"ok": True}


@app.delete("/api/transactions/{txn_id}")
async def delete_transaction(txn_id: int):
    _db().delete_transaction(txn_id)
    return {"ok": True}


@app.post("/api/transactions/classify")
async def classify_transaction(req: Request):
    data = await req.json()
    description = data.get("description", "")
    api_key = _db().get_setting("gemini_api_key")
    category = auto_classify(description, api_key=api_key)
    return {"category": category}


# ------------------------------------------------------------------ categories
@app.get("/api/categories")
async def get_categories():
    return {"categories": _db().get_categories()}


# ------------------------------------------------------------------ budgets
@app.get("/api/budgets")
async def get_budgets(month: str | None = None):
    db = _db()
    if month is None:
        month = datetime.now().strftime("%Y-%m")
    budgets = db.get_budgets(month)
    status = db.get_budget_status(month)
    return {"month": month, "budgets": budgets, "status": status}


@app.post("/api/budgets")
async def set_budget(req: Request):
    data = await req.json()
    db = _db()
    month = data.get("month", datetime.now().strftime("%Y-%m"))
    category = data.get("category", "")
    amount = float(data.get("amount", 0))
    if not category:
        raise HTTPException(400, "Category required")
    if amount <= 0:
        raise HTTPException(400, "Amount must be positive")
    db.set_budget(month, category, amount)
    return {"ok": True}


@app.delete("/api/budgets")
async def delete_budget(req: Request):
    data = await req.json()
    db = _db()
    month = data.get("month", datetime.now().strftime("%Y-%m"))
    category = data.get("category", "")
    if not category:
        raise HTTPException(400, "Category required")
    db.delete_budget(month, category)
    return {"ok": True}


@app.post("/api/budgets/copy")
async def copy_budgets(req: Request):
    data = await req.json()
    db = _db()
    from_month = data.get("from_month", "")
    to_month = data.get("to_month", "")
    if not from_month or not to_month:
        raise HTTPException(400, "from_month and to_month required")
    count = db.copy_budgets(from_month, to_month)
    return {"copied": count}


# ------------------------------------------------------------------ goals
@app.get("/api/goals")
async def get_goals():
    return {"goals": _db().get_goals()}


@app.post("/api/goals")
async def add_goal(req: Request):
    data = await req.json()
    db = _db()
    name = data.get("name", "").strip()
    target = float(data.get("target", 0))
    if not name:
        raise HTTPException(400, "Name required")
    if target <= 0:
        raise HTTPException(400, "Target must be positive")
    goal_id = db.add_goal(
        name=name, target=target,
        saved=float(data.get("saved", 0)),
        deadline=data.get("deadline"),
        category=data.get("category", "Other"),
    )
    return {"id": goal_id}


@app.post("/api/goals/{goal_id}/deposit")
async def deposit_goal(goal_id: int, req: Request):
    data = await req.json()
    amount = float(data.get("amount", 0))
    if amount <= 0:
        raise HTTPException(400, "Amount must be positive")
    result = _db().deposit_goal(goal_id, amount)
    if not result:
        raise HTTPException(404, "Goal not found")
    return result


@app.delete("/api/goals/{goal_id}")
async def delete_goal(goal_id: int):
    _db().delete_goal(goal_id)
    return {"ok": True}


# ------------------------------------------------------------------ trends
@app.get("/api/trends")
async def get_trends(month: str | None = None):
    db = _db()
    if month is None:
        month = datetime.now().strftime("%Y-%m")
    breakdown = db.get_category_breakdown(month)
    recurring = db.get_recurring_transactions()
    total = sum(r["total"] for r in breakdown)
    for r in breakdown:
        r["pct"] = round(r["total"] / total * 100, 1) if total > 0 else 0
    return {"month": month, "breakdown": breakdown, "total": round(total, 2),
            "recurring": recurring}


# ------------------------------------------------------------------ events
@app.get("/api/events")
async def get_events():
    db = _db()
    events = db.get_events()
    for e in events:
        e["summary"] = db.get_event_summary(e["id"])
    return {"events": events}


@app.post("/api/events")
async def create_event(req: Request):
    data = await req.json()
    db = _db()
    name = data.get("name", "").strip()
    if not name:
        raise HTTPException(400, "Name required")
    event_id = db.create_event(
        name=name,
        description=data.get("description", ""),
        start_date=data.get("start_date", datetime.now().strftime("%Y-%m-%d")),
        end_date=data.get("end_date", datetime.now().strftime("%Y-%m-%d")),
        location_keyword=data.get("location_keyword", ""),
        color_index=int(data.get("color_index", 0)),
    )
    return {"id": event_id}


@app.get("/api/events/{event_id}")
async def get_event(event_id: int):
    db = _db()
    event = db.get_event(event_id)
    if not event:
        raise HTTPException(404, "Event not found")
    event["transactions"] = db.get_event_transactions(event_id)
    event["summary"] = db.get_event_summary(event_id)
    return event


@app.delete("/api/events/{event_id}")
async def delete_event(event_id: int):
    _db().delete_event(event_id)
    return {"ok": True}


@app.post("/api/events/{event_id}/transactions")
async def add_txn_to_event(event_id: int, req: Request):
    data = await req.json()
    txn_id = int(data.get("transaction_id", 0))
    if not txn_id:
        raise HTTPException(400, "transaction_id required")
    _db().add_transaction_to_event(event_id, txn_id)
    return {"ok": True}


@app.delete("/api/events/{event_id}/transactions/{txn_id}")
async def remove_txn_from_event(event_id: int, txn_id: int):
    _db().remove_transaction_from_event(event_id, txn_id)
    return {"ok": True}


# ------------------------------------------------------------------ bank connect
@app.get("/api/bank/accounts")
async def get_bank_accounts():
    return {"accounts": _db().get_bank_accounts()}


@app.post("/api/bank/connect/mock")
async def mock_bank_connect(req: Request):
    """Load mock Scotiabank data — demo only, no live connection."""
    data = await req.json()
    bank_api = ScotiabankAPI()
    result = bank_api.connect(username=data.get("username", ""), password=data.get("password", ""))
    if not result.get("success"):
        raise HTTPException(400, result.get("error", "Connection failed"))

    db = _db()
    accounts = result["accounts"]
    txns = bank_api.get_transactions()

    # Check for existing mock bank accounts to avoid duplicates
    existing = db.get_bank_accounts()
    existing_names = {(a["bank_name"], a["account_number_masked"]) for a in existing}

    new_count = 0
    for acc in accounts:
        key = ("Scotiabank (Mock)", acc["number"])
        if key in existing_names:
            continue
        acc_id = db.add_bank_account(
            bank_name="Scotiabank (Mock)", account_name=acc["name"],
            account_number_masked=acc["number"], source_type="mock",
        )
        for t in txns:
            db.add_transaction(
                amount=t["amount"], type_=t["type"], category=t["category"],
                description=t["description"], trans_date=t["date"],
                source="scotiabank", bank_account_id=acc_id,
            )
        new_count += 1

    db.apply_classification_rules()
    if new_count == 0:
        return {"success": True, "accounts": 0, "transactions": 0,
                "message": "Mock bank already loaded"}
    return {"success": True, "accounts": new_count, "transactions": len(txns)}


# Live progress for the sync bar. One sync at a time; the POST runs the blocking
# IMAP work in a threadpool (so it doesn't stall the event loop) while updating
# this dict, which GET /api/bank/ingest/progress polls.
_ingest_progress = {"scanned": 0, "total": 0, "added": 0, "skipped": 0, "running": False}
_ingest_lock = threading.Lock()


@app.post("/api/bank/ingest")
async def ingest_email(req: Request):
    """Pull new Scotiabank alert emails and turn them into transactions.

    Idempotent — deduped on Gmail Message-ID — so it is safe to call repeatedly
    (a cron hitting this endpoint is how "live" updates happen). Returns the final
    counts synchronously, so simple curl/cron callers are unaffected.

    Optional JSON body overrides for one-off backfills:
      {"lookback_days": 365, "limit": 5000}
    """
    db = _db()
    body: dict = {}
    try:
        body = await req.json()
    except Exception:
        body = {}
    with _ingest_lock:
        if _ingest_progress["running"]:
            raise HTTPException(409, "A sync is already running")
        _ingest_progress.update(scanned=0, total=0, added=0, skipped=0, running=True)
    try:
        lookback = int(body.get("lookback_days") or db.get_setting("imap_lookback_days", "30") or 30)
        limit = int(body.get("limit") or 2000)
        result = await run_in_threadpool(
            email_ingest.fetch_and_ingest, db, lookback, limit, _ingest_progress
        )
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # imaplib / auth / network errors
        raise HTTPException(502, f"Email sync failed: {e}")
    finally:
        _ingest_progress["running"] = False
    return result


@app.get("/api/bank/ingest/progress")
async def ingest_progress():
    p = dict(_ingest_progress)
    p["pct"] = round(p["scanned"] / p["total"] * 100, 1) if p["total"] else 0.0
    return p


@app.post("/api/bank/accounts/{account_id}/balance")
async def set_balance(account_id: int, req: Request):
    """Set a manual balance anchor. Alert emails never carry a running balance,
    so Tally derives the live balance from this anchor plus later transactions."""
    data = await req.json()
    try:
        balance = float(data.get("balance"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Numeric balance required")
    anchor_date = data.get("date") or datetime.now().strftime("%Y-%m-%d")
    db = _db()
    if not any(a["id"] == account_id for a in db.get_bank_accounts()):
        raise HTTPException(404, "Account not found")
    db.set_balance_anchor(account_id, balance, anchor_date)
    return {"ok": True, "balance": db.get_account_balance(account_id)}


@app.delete("/api/bank/accounts/{account_id}")
async def delete_bank_account(account_id: int):
    """Remove an account and its transactions. No external revocation needed —
    Tally holds no bank credential, only read access to your own inbox."""
    db = _db()
    if not any(a["id"] == account_id for a in db.get_bank_accounts()):
        raise HTTPException(404, "Account not found")
    db.conn.execute("DELETE FROM transactions WHERE bank_account_id = ?", (account_id,))
    db.conn.execute("DELETE FROM bank_accounts WHERE id = ?", (account_id,))
    db.conn.commit()
    return {"ok": True}


# ------------------------------------------------------------------ classification
@app.get("/api/classify/unclassified")
async def get_unclassified():
    return {"transactions": _db().get_unclassified_transactions()}


@app.post("/api/classify/rule")
async def save_classification_rule(req: Request):
    data = await req.json()
    keyword = data.get("keyword", "").strip()
    category = data.get("category", "")
    type_ = data.get("type", "expense")
    if not keyword or not category:
        raise HTTPException(400, "keyword and category required")
    _db().save_user_rule(keyword, category, type_)
    return {"ok": True}


@app.post("/api/classify/apply")
async def apply_rules():
    count = _db().apply_classification_rules()
    return {"updated": count}


# ------------------------------------------------------------------ settings
@app.get("/api/settings")
async def get_settings():
    db = _db()
    return {
        "gemini_api_key": "***" if db.get_setting("gemini_api_key") else "",
        "imap_host": db.get_setting("imap_host", "imap.gmail.com"),
        "imap_user": db.get_setting("imap_user"),
        "imap_app_password": "***" if db.get_setting("imap_app_password") else "",
        "imap_mailbox": db.get_setting("imap_mailbox", "INBOX"),
        "imap_lookback_days": db.get_setting("imap_lookback_days", "30"),
        "cloud_api_key": "***" if db.get_setting("cloud_api_key") else "",
        "cloud_bin_id": db.get_setting("cloud_bin_id"),
        "pin_hash": "set" if db.get_setting("pin_hash") else "",
        "dark_mode": db.get_setting("dark_mode", "0"),
    }


@app.post("/api/settings")
async def save_settings(req: Request):
    data = await req.json()
    db = _db()
    allowed = ["gemini_api_key", "imap_host", "imap_user", "imap_app_password",
               "imap_mailbox", "imap_lookback_days", "cloud_api_key",
               "cloud_bin_id", "pin_hash", "dark_mode"]
    for key in allowed:
        if key in data:
            db.set_setting(key, data[key])
    return {"ok": True}


# ------------------------------------------------------------------ cloud sync
@app.post("/api/cloud/backup")
async def cloud_backup():
    db = _db()
    api_key = db.get_setting("cloud_api_key")
    bin_id = db.get_setting("cloud_bin_id")
    if not api_key:
        raise HTTPException(400, "Cloud API key not configured")
    _cloud_sync.set_credentials(api_key, bin_id)
    result = _cloud_sync.backup(db.export_to_dict())
    if result.get("success") and result.get("bin_id"):
        db.set_setting("cloud_bin_id", result["bin_id"])
    return result


@app.post("/api/cloud/restore")
async def cloud_restore():
    db = _db()
    api_key = db.get_setting("cloud_api_key")
    bin_id = db.get_setting("cloud_bin_id")
    if not api_key or not bin_id:
        raise HTTPException(400, "Cloud credentials not configured")
    _cloud_sync.set_credentials(api_key, bin_id)
    result = _cloud_sync.restore()
    if result.get("success"):
        db.import_from_dict(result["data"])
    return result


# ------------------------------------------------------------------ data management
@app.post("/api/data/demo")
async def seed_demo():
    _db().seed_demo_data()
    return {"ok": True}


@app.get("/api/data/export")
async def export_data():
    return _db().export_to_dict()


@app.post("/api/data/import")
async def import_data(req: Request):
    data = await req.json()
    _db().import_from_dict(data)
    return {"ok": True}


@app.post("/api/data/clear")
async def clear_data(req: Request):
    data = await req.json()
    db = _db()
    pin = db.get_setting("pin_hash")
    if pin and data.get("pin_hash") != pin:
        raise HTTPException(403, "Invalid PIN")
    # Drop and recreate
    db.conn.executescript("""
        DELETE FROM event_transactions;
        DELETE FROM events;
        DELETE FROM transactions;
        DELETE FROM bank_accounts;
        DELETE FROM budgets;
        DELETE FROM goals;
        DELETE FROM notifications_log;
        DELETE FROM classification_rules WHERE source = 'user';
    """)
    db.conn.commit()
    return {"ok": True}


# ------------------------------------------------------------------ months list
@app.get("/api/months")
async def get_months():
    """Return list of months that have transactions."""
    db = _db()
    rows = db.conn.execute(
        """SELECT DISTINCT strftime('%Y-%m', date) as month
           FROM transactions ORDER BY month DESC"""
    ).fetchall()
    return {"months": [r["month"] for r in rows]}
