# Taplord

A competitive drinking tracker — log rounds, compare, keep score.

## What it is

A social scorekeeping app for tracking drinks across a group over a session.
Lightweight usage tracking backs the leaderboard/progress views; it is local to
the app and kept minimal.

## Stack

- **Frontend:** Vite SPA (`frontend/`), installable PWA.
- **Backend:** FastAPI (`taplord-api`, internal port 8000).

## Run / Deploy

```bash
./deploy.sh          # app on :3090, Tailscale Funnel at /taplord
```

## Notes

- Drink anywhere near responsibly; this is a toy scorekeeper, not health advice.
- Runtime/session data is app-local and not exported anywhere.
