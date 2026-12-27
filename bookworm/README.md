# Bookworm

Self-hosted book library and acquisition pipeline.

## What it is

A web app for browsing a personal e-book library and requesting new titles.
It stitches together a bookshelf UI, a self-hosted metadata source, a Torznab
bridge for search, and a download client with path mapping into the library —
so a requested book flows from search to shelf without manual file shuffling.

## Stack

- **Frontend:** Vite SPA (`frontend/`), served as a built bundle via nginx
  (`nginx/dist/`).
- **Backend / services:** containerized; wired through the bridge network (see
  deploy). Covers UI are served under the app path.
- PWA with a service worker (network-first HTML + hashed assets — the reference
  caching pattern for this repo).

## Run / Deploy

```bash
./deploy.sh          # app on :3080, Tailscale Funnel at /bookworm
```

Bookworm runs on **bridge networking**, unlike the other apps — `100.x`/
`localhost` addresses silently fail inside its containers; use the bridge
gateway/service names instead.

## Notes

- `REQUIREMENTS.md` and `BUGS.md` track scope and known issues.
- All inter-service addresses must respect the bridge-networking constraint
  above — getting this wrong has caused repeated outages.
