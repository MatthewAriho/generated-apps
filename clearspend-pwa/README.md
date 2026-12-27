# ClearSpend

Personal budgeting PWA with bank-account syncing via Plaid.

> **Note:** ClearSpend's live-data path (Plaid) is fragile — broken OAuth
> callback, tokens that die on environment changes, and a second Flask proxy to
> hold secrets. Its successor **Tally** (`../tally-pwa`) replaces Plaid with
> Scotiabank alert-email ingest. Keep ClearSpend only if you still need Plaid.

## What it is

Converted from an older Kivy app. Tabs: Home, Transactions, Budget, Goals,
Trends, Events, Bank, Settings. Auto-classification via keyword rules with a
Gemini fallback. Bank connections run through Plaid; accounts are deduped by
`item_id`.

## Stack

- **Backend:** FastAPI (`main.py`, `core/`), SQLite.
- **Plaid proxy:** a separate Flask server (`../clearspend/server/`) on :5000
  holds the Plaid secrets and handles the OAuth legs.
- **Frontend:** vanilla-JS PWA (`static/`).

## Run / Deploy

```bash
./deploy.sh          # app on :8300 + Plaid proxy on :5000, Funnel at /clearspend
```

The proxy is only reachable on NAS localhost (not exposed through Funnel).

## Notes

See `STATUS.md` for the detailed build state and the open Plaid-callback routing
issue. Secrets live in environment variables / the proxy — never commit them.
