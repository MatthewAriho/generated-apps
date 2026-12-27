"""Scotiabank alert-email ingest — Tally's live transaction feed.

Replaces the old Plaid aggregator. Scotiabank sends a `Scotia InfoAlerts`
(infoalerts@scotiabank.com) email seconds after most card activity. We read the
inbox over IMAP with an app-password (no OAuth, no refresh, no second server),
parse each alert by its subject type, and insert a transaction — deduped on the
Gmail Message-ID so re-running the sync never double-counts.

Hard limits of this source (verified against real alerts, see tests):
  * Interac Debit alerts carry amount + time ONLY — no merchant, no balance.
  * Credit-card "authorization" alerts DO carry the merchant.
  * NO alert type carries a running balance — balance is a manual anchor.
The parse logic lives in `parse_alert`, kept pure (no IMAP) so it is unit-tested.
"""
from __future__ import annotations

import email
import imaplib
import re
import socket
from datetime import datetime, timedelta
from email.header import decode_header
from email.utils import parsedate_to_datetime

SENDER = "infoalerts@scotiabank.com"

# $1,234.56  →  1234.56
_AMOUNT = r"\$?([\d,]+\.\d{2})"


def _money(raw: str) -> float:
    return float(raw.replace(",", ""))


def parse_alert(subject: str, body: str, email_dt: datetime) -> dict | None:
    """Turn one alert into a normalized transaction dict, or None if the email is
    informational (minimum-payment reminders, etc.) and not a transaction.

    Returns keys: amount, type, description, date (YYYY-MM-DD), source, account
    ('credit' | 'debit').
    """
    subject = (subject or "").strip()
    body = " ".join((body or "").split())  # collapse whitespace/newlines
    s = subject.lower()
    email_date = email_dt.strftime("%Y-%m-%d")

    # Credit-card authorization (card-not-present): HAS merchant.
    #   "...authorization without the credit card present for $14.96 at UBER RIDES
    #    on account 3792*****716*** at 1:12 pm ET"
    if "authorization without" in s and "credit card" in s:
        m = re.search(_AMOUNT + r"\s+at\s+(.+?)\s+on account", body)
        if not m:
            return None
        return {
            "amount": _money(m.group(1)),
            "type": "expense",
            "description": m.group(2).strip(),
            "date": email_date,
            "source": "email:cc",
            "account": "credit",
        }

    # Interac Debit: amount + time only, NO merchant.
    #   "Your ScotiaCard was used for an Interac Debit transaction of $71.59 at 2:51 am ET"
    if "interac debit transaction" in s:
        m = re.search(r"transaction of\s+" + _AMOUNT, body)
        if not m:
            return None
        return {
            "amount": _money(m.group(1)),
            "type": "expense",
            "description": "Interac Debit",
            "date": email_date,
            "source": "email:debit",
            "account": "debit",
        }

    # Interac e-Transfer sent: money out of the chequing account.
    #   "An Interac e-Transfer for $700.00 was sent using account *****00*2428 at 2:16 am ET"
    if "interac e-transfer sent" in s:
        m = re.search(r"e-transfer for\s+" + _AMOUNT, body, re.I)
        if not m:
            return None
        return {
            "amount": _money(m.group(1)),
            "type": "transfer",
            "description": "Interac e-Transfer sent",
            "date": email_date,
            "source": "email:etransfer",
            "account": "debit",
        }

    # Payment received on the credit card: inflow to the card (a transfer, not spend).
    #   "A payment of $228.67 to your 3792*****716*** account was received on December 15, 2026"
    if "payment received for your credit card" in s:
        m = re.search(r"payment of\s+" + _AMOUNT, body, re.I)
        if not m:
            return None
        txn_date = email_date
        dm = re.search(r"received on (\w+ \d{1,2}, \d{4})", body)
        if dm:
            try:
                txn_date = datetime.strptime(dm.group(1), "%B %d, %Y").strftime("%Y-%m-%d")
            except ValueError:
                pass
        return {
            "amount": _money(m.group(1)),
            "type": "transfer",
            "description": "Credit card payment",
            "date": txn_date,
            "source": "email:payment",
            "account": "credit",
        }

    # Minimum-payment-due and anything else: informational, not a transaction.
    return None


# --------------------------------------------------------------------- IMAP I/O
def _decode(raw: str | None) -> str:
    if not raw:
        return ""
    out = []
    for part, enc in decode_header(raw):
        if isinstance(part, bytes):
            out.append(part.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(part)
    return "".join(out)


def _extract_text(msg: email.message.Message) -> str:
    """Best-effort plaintext body: prefer text/plain, fall back to stripped HTML."""
    plain, html = "", ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if part.get("Content-Disposition", "").startswith("attachment"):
                continue
            try:
                payload = part.get_payload(decode=True)
            except Exception:
                continue
            if not payload:
                continue
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            if ctype == "text/plain":
                plain += text
            elif ctype == "text/html":
                html += text
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            text = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
            if msg.get_content_type() == "text/html":
                html = text
            else:
                plain = text
    if plain.strip():
        return plain
    return re.sub(r"<[^>]+>", " ", html)


def _connect(host: str) -> imaplib.IMAP4_SSL:
    # The timeout argument arrived in Python 3.9 and the NAS runs 3.8.
    before = socket.getdefaulttimeout()
    socket.setdefaulttimeout(30)
    try:
        return imaplib.IMAP4_SSL(host)
    finally:
        socket.setdefaulttimeout(before)


def explain(error: Exception) -> str:
    """What went wrong, in words that say what to do about it."""
    if isinstance(error, RuntimeError):
        return str(error)
    if isinstance(error, (socket.gaierror, ConnectionRefusedError)):
        return "The mail server could not be found. Check its address."
    if isinstance(error, socket.timeout):
        return "The mail server took too long to answer. Try again."
    if isinstance(error, imaplib.IMAP4.error):
        text = str(error).lower()
        if "auth" in text or "credential" in text or "login" in text or "password" in text:
            return "The mail server refused the sign-in. Check the address and app password."
    return "The inbox could not be read. Try again."


def check_inbox(db) -> None:
    """Sign in and open the mailbox, or raise."""
    user, password = db.get_setting("imap_user"), db.get_setting("imap_app_password")
    mailbox = db.get_setting("imap_mailbox", "INBOX")
    if not user or not password:
        raise RuntimeError("Add your email address and app password first.")
    conn = _connect(db.get_setting("imap_host", "imap.gmail.com"))
    try:
        conn.login(user, password)
        typ, _ = conn.select('"' + mailbox.replace('"', "") + '"', readonly=True)
        if typ != "OK":
            raise RuntimeError(f"There is no mailbox called {mailbox}.")
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def fetch_and_ingest(db, lookback_days: int = 30, limit: int = 300,
                     progress: dict | None = None) -> dict:
    """Connect over IMAP, parse Scotiabank alerts since `lookback_days` ago, and
    insert any not already seen. Idempotent: dedup is by Gmail Message-ID.

    If `progress` (a mutable dict) is passed, it is updated live as the scan runs
    — keys scanned/total/added/skipped — so a concurrent poll can drive a bar.
    """
    def _bump(**kw):
        if progress is not None:
            progress.update(kw)
    host = db.get_setting("imap_host", "imap.gmail.com")
    user = db.get_setting("imap_user")
    password = db.get_setting("imap_app_password")
    mailbox = db.get_setting("imap_mailbox", "INBOX")
    if not user or not password:
        raise RuntimeError("Add your email address and app password first.")

    since = (datetime.now() - timedelta(days=lookback_days)).strftime("%d-%b-%Y")
    conn = _connect(host)
    added = skipped = 0
    touched: set[int] = set()
    try:
        conn.login(user, password)
        # readonly: opening an alert here must not mark it as read in the inbox.
        typ, _ = conn.select('"' + mailbox.replace('"', "") + '"', readonly=True)
        if typ != "OK":
            raise RuntimeError(f"There is no mailbox called {mailbox}.")
        typ, data = conn.search(None, "FROM", SENDER, "SINCE", since)
        if typ != "OK":
            raise RuntimeError("The inbox could not be searched.")
        ids = data[0].split()[-limit:]
        _bump(total=len(ids), scanned=0, added=0, skipped=0)
        for num in ids:
            _bump(scanned=added + skipped + 1)
            typ, msgdata = conn.fetch(num, "(RFC822)")
            if typ != "OK" or not msgdata or not msgdata[0]:
                continue
            msg = email.message_from_bytes(msgdata[0][1])
            msgid = (msg.get("Message-ID") or f"{host}:{mailbox}:{num.decode()}").strip()
            if db.transaction_exists_external(msgid):
                skipped += 1
                _bump(skipped=skipped)
                continue
            try:
                dt = parsedate_to_datetime(msg.get("Date"))
                if dt.tzinfo:  # often UTC, which is already tomorrow on a Toronto evening
                    dt = dt.astimezone()
            except Exception:
                dt = datetime.now()
            parsed = parse_alert(_decode(msg.get("Subject")), _extract_text(msg), dt)
            if not parsed:
                continue
            acct_id = db.get_or_create_email_account(parsed["account"])
            # Local rules only: nothing is sent to Gemini during a sync.
            category, type_ = db.file_under(parsed["description"], parsed["type"], parsed["source"])
            db.add_transaction(
                amount=parsed["amount"], type_=type_, category=category,
                description=parsed["description"], trans_date=parsed["date"],
                source=parsed["source"], bank_account_id=acct_id, external_id=msgid,
            )
            touched.add(acct_id)
            added += 1
            _bump(added=added)
        _bump(scanned=len(ids))
        for acct_id in touched:
            db.update_bank_sync_time(acct_id)
        db.apply_classification_rules()
        return {"added": added, "skipped": skipped, "scanned": len(ids)}
    finally:
        try:
            conn.logout()
        except Exception:
            pass
