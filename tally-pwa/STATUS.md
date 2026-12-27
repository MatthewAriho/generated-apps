# Tally PWA — Status (2026-12-18)

Forked from `clearspend-pwa` and reworked to drop Plaid. Same budgeting app
(Home / Txns / Budget / Goals / Trends / Events / Bank / Settings), but the live
bank feed now comes from **parsing Scotiabank alert emails over IMAP** instead
of the Plaid aggregator + Flask proxy.

## Why the rework
Plaid was the entire source of ClearSpend's "API issues": broken OAuth callback
(redirect URI at the tailnet root 404'd), access tokens that die on any
`(client_id, environment)` change, a second Flask server on :5000 just to hold
secrets, and Docker builds that hang on the DS224+ Celeron. Scotiabank is
Canadian, so US self-host aggregators (SimpleFIN/Teller) are out. Email alerts
are the simplest live source that needs no aggregator.

## What changed vs ClearSpend
- **Removed:** Plaid proxy, `PlaidAPI`, `plaid_sync_cursors`, OAuth/link/complete
  endpoints, `scripts/remove_plaid_items.py`, all Plaid secrets/settings.
- **Added:** `core/email_ingest.py` — IMAP app-password fetch + `parse_alert()`
  per Scotiabank alert subject, deduped on Gmail Message-ID (`external_id`).
- **New endpoints:** `POST /api/bank/ingest` (pull + parse now; idempotent),
  `POST /api/bank/accounts/{id}/balance` (manual balance anchor).
- **Balance:** no alert carries a running balance, so it's a manual anchor and
  Tally derives it forward from later transactions (shown with an "as of" date).
- **Data dir:** `TALLY_DATA_DIR` (default `~/.tally`), db `tally.db`.

## Alert → transaction mapping (verified against real inbox)
| Alert subject | account | merchant? | mapped to |
|---|---|---|---|
| Authorization without credit card present | credit | **yes** | expense (merchant → classifier) |
| Interac Debit transaction | debit | no | expense "Interac Debit" |
| Interac e-Transfer sent | debit | no | transfer |
| Payment received for your credit card | credit | n/a | transfer "Credit card payment" |
| Minimum payment due / other | — | — | ignored (informational) |

## Setup (user)
1. Gmail: enable 2-step verification, mint a 16-char **app password**.
2. Settings tab → Email Inbox: host `imap.gmail.com`, your address, the app
   password, mailbox `INBOX`.
3. Bank tab → **Sync Alert Emails**. Set a balance per account once.
4. For "live" updates, cron `POST /api/bank/ingest` every N minutes.

## Deploy
`./deploy.sh` — runs uvicorn directly on **:8310** (no Docker; Celeron too slow),
Funnel under `/tally`. No proxy, no secrets to inject. Port is 8310, NOT 8300 —
8300 is ClearSpend's (its Docker container holds it); sharing it made `/tally`
serve ClearSpend. The deploy health check now asserts `"app":"tally"` to catch
a wrong-app-on-port regression.

## Known limits
- Debit alerts have no merchant — those rows need manual tagging.
- Balance is derived from the manual anchor; a missed/filtered alert email makes
  it drift until you re-anchor.
- Card-present (in-store) credit purchases may not alert at all.
