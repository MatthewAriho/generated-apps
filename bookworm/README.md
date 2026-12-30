# Bookworm

Self-hosted book library and acquisition pipeline.

## What it is

A web app for browsing a personal e-book library and requesting new titles.
It stitches together a bookshelf UI, a self-hosted metadata source, a Torznab
bridge for search, and a download client with path mapping into the library —
so a requested book flows from search to shelf without manual file shuffling.

## Stack

- **Frontend:** Vite and plain TypeScript (`frontend/`), served as a built bundle
  via nginx (`nginx/dist/`). It looks like Tally and CineQueue; `../design.md`
  says how, and what's Bookworm's own (eight themes, the worm).
- **Backend / services:** containerized; wired through the bridge network (see
  deploy). Covers UI are served under the app path.
- PWA with a service worker (network-first HTML + hashed assets — the reference
  caching pattern for this repo).

## Run / Deploy

```bash
./deploy.sh          # rebuilds only what changed; app on :3080, Tailscale Funnel at /bookworm
./deploy.sh --all    # rebuilds everything and restarts every container
```

A change to the pages rebuilds `bookworm-web`, and one to `backend/` rebuilds `bookworm-api`; Bookshelf, the
book lookup and its database keep running. New settings, a new `docker-compose.yml`, another folder, or a last
deploy that didn't finish make it do everything. What's live is noted in `~/.bookworm/deployed`. Newer versions of
the Bookshelf images aren't fetched by either: run `sudo docker compose pull`, then `./deploy.sh --all`.

Bookworm runs on **bridge networking**, unlike the other apps — `100.x`/
`localhost` addresses silently fail inside its containers; use the bridge
gateway/service names instead.

## Settings and data

`./deploy.sh` keeps both outside this folder, so any copy or branch of the repo
uses them: settings in `~/.bookworm/settings.env` (`.env` here is a link to it) and
the library where `DATA_PATH` in that file says. The first run moves them there.

## Tests

```bash
pip install -r backend/requirements.txt pytest httpx
python3 -m pytest tests -q
cd frontend && npx tsc --noEmit
```

## Notes

- Highlights are kept in the browser they were made in. *Settings > Export reading
  data* includes them.

- Reading speed: the reader times how long words are on the screen (`src/readingClock.ts`) and the
  server decides what was reading (the numbers at the top of `services/analytics.py`). Timings are
  kept as measured in `page_reads`, so changing a rule changes past reading too. `reading_sessions`
  is reading from before that: still counted, no longer added to.
- Reading done without a connection waits on the phone (`src/unsent.ts`) and is sent when there is one.
- The pacer (`src/components/pacer.ts`) moves a marker along under the words, in EPUBs only. It starts at the
  target from Stats, waits at the last word showing, and never turns the page.
- `REQUIREMENTS.md` and `BUGS.md` track scope and known issues.
- All inter-service addresses must respect the bridge-networking constraint
  above — getting this wrong has caused repeated outages.
