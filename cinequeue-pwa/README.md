# CineQueue

Movie watchlist and download-queue PWA.

## What it is

Tracks films you want to watch and drives acquisition through a Radarr backend.
A Downloads tab monitors Radarr's queue (with filtering and sorting), and
watchlists can be seeded from Letterboxd. Business logic lives in `core/`;
`main.py` only wires endpoints.

## Stack

- **Backend:** FastAPI (`main.py`, `core/`).
- **Suggest:** `core/suggest.py` finds films on TMDB and `core/taste.py` orders them
  by what you've watched, saved and passed on. Swipes are kept in `cinequeue_decisions.json`.
- **Design:** `static/family.css` and `family.js` are shared with Tally and Bookworm;
  `static/style.css` holds CineQueue's own colours and screens.
- **Integrations:** Radarr (queue/downloads), Letterboxd (watchlist import).
- **Frontend:** vanilla-JS PWA (`static/`), installable.

## Run / Deploy

```bash
./deploy.sh          # FastAPI on :8100, Tailscale Funnel at /cinequeue
```

## Notes

- Settings, films, swipes and posters live in `~/.cinequeue`, not in this folder,
  so any copy or branch of the repo uses them. The first `./deploy.sh` brings them
  over from wherever the running copy kept them. To use another folder, set
  `CINEQUEUE_DATA_DIR` when deploying.
- Letterboxd scraping is limited: the public watchlist and RSS are fetchable;
  other profile pages are not. Joins key on slug, not title.
