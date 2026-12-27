# Kindling

A dating-assistant PWA — conversation help, icebreakers, and light coaching.

## What it is

Chat-based assistant with saved conversation history (new/resume/clear),
icebreaker generation, and a motivation module (quotes / pep-talk). A small
amount of lightweight usage tracking backs the in-app progress features.

## Stack

- **Backend:** FastAPI (`main.py`, `core/`).
- **Frontend:** vanilla-JS PWA (`static/`), installable.
- LLM-backed chat/icebreaker generation.

## Run / Deploy

```bash
./deploy.sh          # FastAPI on :8200, Tailscale Funnel at /kindling
```

## Notes

- Any usage data is kept minimal and local to the app for its own features; it
  is not a general analytics pipeline.
- API keys for the LLM provider are configured at runtime — never commit them.
