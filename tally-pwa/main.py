"""Tally PWA — FastAPI backend."""
from __future__ import annotations

import os
import hashlib
import math
import re
import threading
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from core.database import Database, month_name, month_shift
from core.classifier import auto_classify
from core.tips import generate_tips
from core import email_ingest
from core.cloud_sync import CloudSync

_BASE = Path(__file__).resolve().parent
_STATIC = _BASE / "static"

_app = FastAPI()


class StripPrefix:
    """Funnel strips /tally before forwarding. This does the same for anyone who
    opens the app directly on its port, so both addresses work."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] == "http" and (path == "/tally" or path.startswith("/tally/")):
            scope = {**scope, "path": path[len("/tally"):] or "/"}
        await self.inner(scope, receive, send)


app = StripPrefix(_app)
_cloud_sync = CloudSync()


def _db() -> Database:
    return Database.get()


# ------------------------------------------------------------------ input
def _money(value, name: str = "Amount", allow_any: bool = False) -> float:
    if isinstance(value, str):  # as typed: "$1,234.56", or "12,50"
        value = re.sub(r"[$\s]", "", value)
        value = value.replace(",", ".") if re.match(r"^-?\d+,\d{2}$", value) else value.replace(",", "")
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{name} must be a number.")
    if not math.isfinite(amount) or (amount <= 0 and not allow_any):
        raise HTTPException(400, f"{name} must be more than zero.")
    return round(amount, 2)


def _day(value, name: str = "Date") -> str:
    try:
        return datetime.strptime(str(value or ""), "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, f"{name} is not a valid date.")


def _month(value: str | None) -> str:
    if not value:
        return date.today().strftime("%Y-%m")
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", value):
        raise HTTPException(400, "Month is not valid.")
    return value


def _month_info(ym: str) -> dict:
    """A month as the screens show it. The browser never turns "2026-12" into a
    name itself: west of UTC that came out as November."""
    now = date.today().strftime("%Y-%m")
    return {"month": ym, "label": month_name(ym), "short": month_name(ym).split()[0],
            "prev": month_shift(ym, -1), "prev_label": month_name(month_shift(ym, -1)),
            "next": month_shift(ym, 1) if ym < now else None, "current": ym == now}


def _not_while_syncing():
    if _ingest_progress["running"]:
        raise HTTPException(409, "Wait for the sync to finish first.")


# ------------------------------------------------------------------ static
@_app.middleware("http")
async def always_check_for_updates(request: Request, call_next):
    """Browsers may keep a file as long as they like unless told to ask first,
    and a deploy would then show up late. Unchanged files still answer 304."""
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


_app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


@_app.get("/")
async def index():
    """The page, with each script and stylesheet named by its contents. A phone
    that saved app.js from an older Tally went on running it inside the new page,
    which left the screen blank; a changed file now has an address of its own."""
    def stamp(m):
        return f'{m[0]}?v={hashlib.sha256((_STATIC / m[1]).read_bytes()).hexdigest()[:12]}'
    page = (_STATIC / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(re.sub(r"/tally/static/([\w-]+\.(?:js|css))", stamp, page))


@_app.get("/manifest.json")
async def manifest():
    return FileResponse(
        str(_STATIC / "manifest.json"),
        media_type="application/manifest+json",
    )


@_app.get("/sw.js")
async def service_worker():
    code = (_STATIC / "sw.js").read_text(encoding="utf-8")
    return Response(
        code.replace('BUILD_ID = "dev"', f'BUILD_ID = "{os.environ.get("TALLY_BUILD", "dev")}"'),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


# ------------------------------------------------------------------ health
@_app.get("/api/health")
async def health():
    # The build tells deploy.sh that the copy it just started is the one answering.
    return {"status": "ok", "app": "tally", "build": os.environ.get("TALLY_BUILD", "")}


# ------------------------------------------------------------------ dashboard
@_app.get("/api/dashboard")
async def dashboard():
    db = _db()
    ym = date.today().strftime("%Y-%m")
    return {
        **_month_info(ym),
        "today": date.today().isoformat(),
        "summary": db.get_monthly_summary(ym),
        "compare": db.compare_to_last_month(),
        "stacks": db.coin_stacks(db.get_monthly_summaries(6)),
        "breakdown": db.get_category_breakdown(ym),
        "recent": db.get_transactions(limit=5),
        "tips": generate_tips(db),
        "inbox_set": bool(db.get_setting("imap_user") and db.get_setting("imap_app_password")),
    }


# ------------------------------------------------------------------ transactions
@_app.get("/api/transactions")
async def get_transactions(month: str | None = None, type: str | None = None,
                           category: str | None = None, search: str | None = None,
                           limit: int = 50, offset: int = 0):
    db = _db()
    month = _month(month) if month else None
    limit, offset = max(1, min(limit, 500)), max(0, offset)
    txns = db.get_transactions(year_month=month, type_=type, category=category,
                               search=search, limit=limit, offset=offset)
    totals = db.get_transaction_totals(month, type, category, search)
    return {"transactions": txns, **totals, "more": offset + len(txns) < totals["total"],
            "unsorted": db.count_unsorted(month), "today": date.today().isoformat()}


@_app.get("/api/transactions/{txn_id}")
async def get_transaction(txn_id: int):
    db = _db()
    txn = db.get_transaction(txn_id)
    if not txn:
        raise HTTPException(404, "Transaction not found")
    return {**txn, "event_id": db.get_transaction_event(txn_id)}


def _event_id(db: Database, value) -> int:
    if not str(value).isdigit() or not db.get_event(int(value)):
        raise HTTPException(400, "That event no longer exists.")
    return int(value)


@_app.post("/api/transactions")
async def add_transaction(req: Request):
    data = await req.json()
    db = _db()
    amount = _money(data.get("amount"))
    type_ = data.get("type", "expense")
    if type_ not in ("expense", "income", "transfer"):
        raise HTTPException(400, "Invalid type")
    category = data.get("category", "")
    description = data.get("description", "")

    # Auto-classify if no category
    if not category or category == "Other":
        api_key = db.get_setting("gemini_api_key")
        category = await run_in_threadpool(auto_classify, description, api_key)

    trans_date = _day(data["date"]) if data.get("date") else date.today().isoformat()
    txn_id = db.add_transaction(
        amount=amount, type_=type_, category=category,
        description=description, trans_date=trans_date,
    )
    if data.get("event_id"):
        db.set_transaction_event(txn_id, _event_id(db, data["event_id"]))
    return {"id": txn_id, "category": category}


@_app.put("/api/transactions/{txn_id}")
async def update_transaction(txn_id: int, req: Request):
    data = await req.json()
    db = _db()
    txn = db.get_transaction(txn_id)
    if not txn:
        raise HTTPException(404, "Transaction not found")
    type_ = data.get("type", txn["type"])
    if type_ not in ("expense", "income", "transfer"):
        raise HTTPException(400, "Invalid type")
    event_id = _event_id(db, data["event_id"]) if data.get("event_id") else None
    db.update_transaction(
        txn_id,
        amount=_money(data.get("amount", txn["amount"])),
        type_=type_,
        category=data.get("category", txn["category"]),
        description=data.get("description", txn["description"]),
        trans_date=_day(data.get("date", txn["date"])),
    )
    if "event_id" in data:
        db.set_transaction_event(txn_id, event_id)
    return {"ok": True}


@_app.delete("/api/transactions/{txn_id}")
async def delete_transaction(txn_id: int):
    _db().delete_transaction(txn_id)
    return {"ok": True}


@_app.post("/api/transactions/classify")
async def classify_transaction(req: Request):
    data = await req.json()
    description = data.get("description", "")
    api_key = _db().get_setting("gemini_api_key")
    category = await run_in_threadpool(auto_classify, description, api_key)
    return {"category": category}


# ------------------------------------------------------------------ categories
@_app.get("/api/categories")
async def get_categories():
    return {"categories": _db().get_categories()}


# ------------------------------------------------------------------ budgets
@_app.get("/api/budgets")
async def get_budgets(month: str | None = None):
    db = _db()
    month = _month(month)
    status = db.get_budget_status(month)
    return {**_month_info(month), "status": status,
            "budget": round(sum(b["budget"] for b in status), 2),
            "spent": round(sum(b["spent"] for b in status), 2),
            "can_copy": not status and bool(db.get_budgets(month_shift(month, -1)))}


@_app.post("/api/budgets")
async def set_budget(req: Request):
    data = await req.json()
    db = _db()
    month = _month(data.get("month"))
    category = data.get("category", "")
    if not category:
        raise HTTPException(400, "Category required")
    amount = _money(data.get("amount"))
    db.set_budget(month, category, amount)
    return {"ok": True}


@_app.delete("/api/budgets")
async def delete_budget(req: Request):
    data = await req.json()
    db = _db()
    month = _month(data.get("month"))
    category = data.get("category", "")
    if not category:
        raise HTTPException(400, "Category required")
    db.delete_budget(month, category)
    return {"ok": True}


@_app.post("/api/budgets/copy")
async def copy_budgets(req: Request):
    data = await req.json()
    db = _db()
    if not data.get("from_month") or not data.get("to_month"):
        raise HTTPException(400, "from_month and to_month required")
    count = db.copy_budgets(_month(data["from_month"]), _month(data["to_month"]))
    return {"copied": count}


# ------------------------------------------------------------------ goals
@_app.get("/api/goals")
async def get_goals():
    goals = _db().get_goals()
    for g in goals:
        g["pct"] = min(round(g["saved"] / g["target"] * 100), 100) if g["target"] > 0 else 0
        g["left"] = round(max(g["target"] - g["saved"], 0), 2)
    return {"goals": goals}


@_app.post("/api/goals")
async def add_goal(req: Request):
    data = await req.json()
    db = _db()
    name = data.get("name", "").strip()
    if not name:
        raise HTTPException(400, "Give the goal a name.")
    target = _money(data.get("target"), "Target")
    goal_id = db.add_goal(
        name=name, target=target,
        saved=_money(data.get("saved") or 0, "Saved", allow_any=True),
        deadline=_day(data["deadline"]) if data.get("deadline") else None,
        category=data.get("category", "Other"),
    )
    return {"id": goal_id}


@_app.post("/api/goals/{goal_id}/deposit")
async def deposit_goal(goal_id: int, req: Request):
    data = await req.json()
    amount = _money(data.get("amount"))
    result = _db().deposit_goal(goal_id, amount)
    if not result:
        raise HTTPException(404, "Goal not found")
    return result


@_app.delete("/api/goals/{goal_id}")
async def delete_goal(goal_id: int):
    _db().delete_goal(goal_id)
    return {"ok": True}


# ------------------------------------------------------------------ trends
@_app.get("/api/trends")
async def get_trends(month: str | None = None):
    db = _db()
    month = _month(month)
    breakdown = db.get_category_breakdown(month)
    total = sum(r["total"] for r in breakdown)
    for r in breakdown:
        r["pct"] = round(r["total"] / total * 100, 1) if total > 0 else 0
    summary = db.get_monthly_summary(month)
    return {**_month_info(month), "breakdown": breakdown, "total": round(total, 2),
            "income": summary["income"], "left": summary["balance"],
            "recurring": db.get_recurring_transactions()}


# ------------------------------------------------------------------ events
@_app.get("/api/events")
async def get_events():
    db = _db()
    events = db.get_events()
    for e in events:
        e["summary"] = db.get_event_summary(e["id"])
    return {"events": events}


@_app.post("/api/events")
async def create_event(req: Request):
    data = await req.json()
    db = _db()
    name = data.get("name", "").strip()
    if not name:
        raise HTTPException(400, "Give the event a name.")
    start, end = _day(data.get("start_date"), "Start"), _day(data.get("end_date"), "End")
    if end < start:
        raise HTTPException(400, "The end is before the start.")
    event_id = db.create_event(
        name=name,
        description=data.get("description", ""),
        start_date=start, end_date=end,
        location_keyword=data.get("location_keyword", ""),
        color_index=int(data.get("color_index", 0)),
    )
    return {"id": event_id}


@_app.get("/api/events/{event_id}")
async def get_event(event_id: int):
    db = _db()
    event = db.get_event(event_id)
    if not event:
        raise HTTPException(404, "Event not found")
    event["transactions"] = db.get_event_transactions(event_id)
    event["summary"] = db.get_event_summary(event_id)
    return event


@_app.delete("/api/events/{event_id}")
async def delete_event(event_id: int):
    _db().delete_event(event_id)
    return {"ok": True}


@_app.post("/api/events/{event_id}/transactions")
async def add_txn_to_event(event_id: int, req: Request):
    data = await req.json()
    txn_id = int(data.get("transaction_id", 0))
    if not txn_id:
        raise HTTPException(400, "transaction_id required")
    _db().add_transaction_to_event(event_id, txn_id)
    return {"ok": True}


@_app.delete("/api/events/{event_id}/transactions/{txn_id}")
async def remove_txn_from_event(event_id: int, txn_id: int):
    _db().remove_transaction_from_event(event_id, txn_id)
    return {"ok": True}


# ------------------------------------------------------------------ bank connect
@_app.get("/api/bank/accounts")
async def get_bank_accounts():
    return {"accounts": _db().get_bank_accounts()}


def _note_inbox(db: Database, error: str = ""):
    """Remember how the last contact with the inbox went, for Settings and Bank."""
    db.set_setting("imap_error", error)
    if not error:
        db.set_setting("imap_ok_at", datetime.now().isoformat(timespec="seconds"))


@_app.get("/api/bank/status")
async def bank_status():
    db = _db()
    ready = bool(db.get_setting("imap_user") and db.get_setting("imap_app_password"))
    error, ok_at = db.get_setting("imap_error"), db.get_setting("imap_ok_at")
    return {"state": "missing" if not ready else "error" if error else "ok" if ok_at else "new",
            "error": error, "last_sync": db.get_setting("last_sync_at"),
            "running": _ingest_progress["running"]}


@_app.post("/api/bank/check")
async def check_bank_inbox():
    """Sign in to the inbox once, so a wrong password shows up straight away."""
    db = _db()
    try:
        await run_in_threadpool(email_ingest.check_inbox, db)
    except Exception as e:
        _note_inbox(db, email_ingest.explain(e))
        raise HTTPException(400, email_ingest.explain(e))
    _note_inbox(db)
    return {"ok": True}


# Live progress for the sync bar. One sync at a time; the POST runs the blocking
# IMAP work in a threadpool (so it doesn't stall the event loop) while updating
# this dict, which GET /api/bank/ingest/progress polls.
_ingest_progress = {"scanned": 0, "total": 0, "added": 0, "skipped": 0, "running": False}
_ingest_lock = threading.Lock()


@_app.post("/api/bank/ingest")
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
    except Exception as e:  # not set up, refused, or no network
        _note_inbox(db, email_ingest.explain(e))
        raise HTTPException(400 if isinstance(e, RuntimeError) else 502, email_ingest.explain(e))
    finally:
        _ingest_progress["running"] = False
    _note_inbox(db)
    db.set_setting("last_sync_at", datetime.now().isoformat(timespec="seconds"))
    return result


@_app.get("/api/bank/ingest/progress")
async def ingest_progress():
    p = dict(_ingest_progress)
    p["pct"] = round(p["scanned"] / p["total"] * 100, 1) if p["total"] else 0.0
    return p


@_app.post("/api/bank/accounts/{account_id}/balance")
async def set_balance(account_id: int, req: Request):
    """Set a manual balance anchor. Alert emails never carry a running balance,
    so Tally derives the live balance from this anchor plus later transactions."""
    data = await req.json()
    # A card is asked for as what you owe, and kept as a negative balance.
    balance = (-_money(data["owed"], "What you owe", allow_any=True) if "owed" in data
               else _money(data.get("balance"), "Balance", allow_any=True)) + 0.0
    anchor_date = _day(data["date"]) if data.get("date") else date.today().isoformat()
    db = _db()
    if not any(a["id"] == account_id for a in db.get_bank_accounts()):
        raise HTTPException(404, "Account not found")
    db.set_balance_anchor(account_id, balance, anchor_date)
    return {"ok": True, "balance": db.get_account_balance(account_id)}


@_app.delete("/api/bank/accounts/{account_id}")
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
@_app.get("/api/classify/unclassified")
async def get_unclassified():
    return {"transactions": _db().get_unclassified_transactions()}


@_app.post("/api/classify/rule")
async def save_classification_rule(req: Request):
    data = await req.json()
    keyword = data.get("keyword", "").strip()
    category = data.get("category", "")
    type_ = data.get("type", "expense")
    if not keyword or not category:
        raise HTTPException(400, "keyword and category required")
    _db().save_user_rule(keyword, category, type_)
    return {"ok": True}


@_app.post("/api/classify/apply")
async def apply_rules():
    count = _db().apply_classification_rules()
    return {"updated": count}


# ------------------------------------------------------------------ settings
@_app.get("/api/settings")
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
        "cloud_backed_up_at": db.get_setting("cloud_backed_up_at"),
        "pin_hash": "set" if db.get_setting("pin_hash") else "",
        "demo": db.has_demo_data(),
    }


@_app.post("/api/settings")
async def save_settings(req: Request):
    data = await req.json()
    db = _db()
    allowed = ["gemini_api_key", "imap_host", "imap_user", "imap_app_password",
               "imap_mailbox", "imap_lookback_days", "cloud_api_key",
               "cloud_bin_id", "pin_hash"]
    if "imap_lookback_days" in data and not (str(data["imap_lookback_days"]).isdigit()
                                             and 1 <= int(data["imap_lookback_days"]) <= 3650):
        raise HTTPException(400, "Look back must be a number of days.")
    for key in allowed:
        if key in data:
            db.set_setting(key, str(data[key] or "").strip())
    return {"ok": True}


# ------------------------------------------------------------------ cloud sync
@_app.post("/api/cloud/backup")
async def cloud_backup():
    db = _db()
    api_key = db.get_setting("cloud_api_key")
    bin_id = db.get_setting("cloud_bin_id")
    if not api_key:
        raise HTTPException(400, "Add your JSONBin key first.")
    _cloud_sync.set_credentials(api_key, bin_id)
    result = await run_in_threadpool(_cloud_sync.backup, db.export_to_dict())
    if not result.get("success"):
        raise HTTPException(502, "The backup did not go through. Check the key and try again.")
    db.set_setting("cloud_bin_id", result["bin_id"])
    db.set_setting("cloud_backed_up_at", datetime.now().isoformat(timespec="seconds"))
    return result


def _restore(db: Database, data) -> dict:
    try:
        return db.import_from_dict(data)
    except ValueError as e:
        raise HTTPException(400, str(e))


@_app.post("/api/cloud/restore")
async def cloud_restore():
    db = _db()
    api_key = db.get_setting("cloud_api_key")
    bin_id = db.get_setting("cloud_bin_id")
    if not api_key or not bin_id:
        raise HTTPException(400, "Add your JSONBin key and bin ID first.")
    _cloud_sync.set_credentials(api_key, bin_id)
    _not_while_syncing()
    result = await run_in_threadpool(_cloud_sync.restore)
    if not result.get("success"):
        raise HTTPException(502, "The backup could not be read. Check the key and bin ID.")
    return {"success": True, **_restore(db, result["data"])}


# ------------------------------------------------------------------ data management
@_app.post("/api/data/demo")
async def seed_demo():
    _not_while_syncing()
    _db().seed_demo_data()
    return {"ok": True}


@_app.delete("/api/data/demo")
async def remove_demo():
    _not_while_syncing()
    _db().remove_demo_data()
    return {"ok": True}


@_app.get("/api/data/export")
async def export_data():
    return _db().export_to_dict()


@_app.post("/api/data/import")
async def import_data(req: Request):
    _not_while_syncing()
    try:
        data = await req.json()
    except ValueError:
        raise HTTPException(400, "That file is not a Tally copy.")
    return _restore(_db(), data)


@_app.post("/api/data/clear")
async def clear_data(req: Request):
    data = await req.json()
    db = _db()
    pin = db.get_setting("pin_hash")
    if pin and data.get("pin_hash") != pin:
        raise HTTPException(403, "Invalid PIN")
    _not_while_syncing()
    db.clear_everything()
    return {"ok": True}


# ------------------------------------------------------------------ months list
@_app.get("/api/months")
async def get_months():
    """Return list of months that have transactions."""
    db = _db()
    rows = db.conn.execute(
        """SELECT DISTINCT strftime('%Y-%m', date) as month
           FROM transactions ORDER BY month DESC"""
    ).fetchall()
    return {"months": [{"month": r["month"], "label": month_name(r["month"])} for r in rows if r["month"]]}
