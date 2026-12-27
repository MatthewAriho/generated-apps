# Tally

Personal budgeting PWA whose live bank feed comes from **parsing Scotiabank
alert emails over IMAP** — no Plaid, no aggregator, no second server.

## What it is

A fork of ClearSpend that drops the Plaid integration entirely. Tabs: Home,
Transactions, Budget, Goals, Trends, Events, Bank, Settings. The Bank tab pulls
Scotiabank `InfoAlerts` emails, parses each alert into a transaction, and dedups
on the Gmail Message-ID so re-syncing never double-counts.

Known limits (by design, documented in `STATUS.md`): debit alerts carry no
merchant, and no alert carries a running balance — balance is a manual anchor
that Tally derives forward from later transactions.

## Stack

- **Backend:** FastAPI (`main.py`, `core/`), SQLite.
- **Ingest:** `core/email_ingest.py` — stdlib `imaplib` + app-password, pure
  `parse_alert()` per alert subject.
- **Frontend:** vanilla-JS PWA (`static/`), service worker, installable.
- No external paid API; the only dependency is read-only IMAP to your own inbox.

## Run / Deploy

```bash
./deploy.sh          # uvicorn on :8310, Tailscale Funnel at /tally
```

Runs uvicorn directly (no Docker — the DS224+ Celeron is too slow to build).
Port **8310** is deliberate (8300 is ClearSpend's); the health check asserts
`/api/health` returns `"app":"tally"`.

## Setup

1. Gmail: enable 2-step verification, mint a 16-char **app password**.
2. Settings → Email Inbox: host `imap.gmail.com`, your address, the app password.
3. Bank → **Sync Alert Emails** (pick a window), then set a balance per account.
4. For "live" updates, cron `POST /api/bank/ingest`.

## Tests

`/workspace/tests/test_tally_email_ingest.py` — parser fixtures from real alerts,
dedup, and balance derivation. Run with `python3 -m pytest tests/ -v`.
