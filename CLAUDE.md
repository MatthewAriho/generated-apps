# Generated Apps — Global Rules

## Default: PWA-First

All new apps in this repo are **PWAs** (FastAPI backend + thin web frontend) unless they
require offline-only operation or deep Android integration (intents, background services).

Use the **kivy-to-pwa** skill (`/workspace/.claude/skills/kivy-to-pwa/SKILL.md`) as the
authoritative reference for building and deploying PWAs.

Legacy Kivy/KivyMD rules are preserved in `claude_kivy.md` (same directory) for
maintaining older Android apps.

## Architecture

- **Backend = FastAPI (Python).** All business logic lives server-side.
- **Frontend = thin PWA** (vanilla JS, HTMX, or Vite+React). Only calls API and renders.
- **Never move logic into JS.** Latchkey is the one exception: it locks passwords in the browser, so the
  server can't see them, and that code is all in `latchkey/static/vault.js`.

## Deployment

- All apps deploy on the **Synology DS224+** behind **Tailscale Funnel**.
- Attic and Acorn are the exceptions: Attic can move and delete files, and Acorn is about your
  money, so they're on `tailscale serve` (port 8443, your devices only), never Funnel. See
  `attic/README.md`.
- Latchkey holds passwords, so it's also on `tailscale serve`, on **port 8444, which nothing else may use**:
  pages at the same address and port can read each other.
- Path-based routing: each app gets `--set-path /<app>` on Funnel port 10000.
- Docker with `network_mode: host` for localhost service access.
- Every app has a `deploy.sh` in its root.

## Routing Contracts (hard-won lessons)

1. **Tailscale Funnel DOES strip the `--set-path` prefix.** Backend receives `/api/foo`, not `/<app>/api/foo`.
2. **Nginx locations must be UNPREFIXED** (`/api/`, not `/<app>/api/`).
3. **Vite `base` must include the prefix** (`"/<app>/"`) so browser URLs route through Funnel.
4. **Frontend `fetch()` must use prefixed URLs** (`/<app>/api/...`) — these are browser-side.
5. **manifest.json** `scope` and `start_url` use `/<app>/` (browser-side).
6. **Service worker** precache paths use the prefix; API calls use network-first.

## Service Worker & Cache (hard-won — Tally stale-button bug)

A cache-first SW on a **fixed asset path** (e.g. `/<app>/static/app.js`) serves a
stale bundle forever — a redeploy changes the file on disk but the SW keeps
handing out the cached copy, so UI changes never appear. Bookworm's SW is the
reference (`bookworm/frontend/public/sw.js`). Copy its three moves:

1. **Build-stamped cache name** — `CACHE_NAME = "<app>-<buildid>"` (timestamp or
   git sha), NOT a hand-bumped `v1`/`v2`. `activate` deletes every cache that
   starts with `<app>-` and isn't the current one, so each deploy wipes old caches
   automatically. Never delete the rest: every app here shares one origin, so the
   others' caches, workers and `localStorage` are visible too. Prefix all three.
2. **Network-first for HTML/navigations** — `request.mode === "navigate"` or the
   document → always `fetch()` fresh, fall back to cache only offline. This keeps
   `index.html` current so it references the latest asset URLs.
3. **Cache-first ONLY for content-hashed assets** (`app.<hash>.js`). If the app
   has NO build hashing (plain `/static/app.js`, vanilla-JS apps), that path must
   also be **network-first** or versioned (`app.js?v=<buildid>`) — otherwise it
   goes stale. Never cache-first a stable-named JS/CSS file.
4. Add a **`message` → `"clear-cache"`** handler so the app can nuke caches at
   runtime, plus `skipWaiting()` + `clients.claim()` for immediate takeover.

Stale UI after a deploy is almost always this, not the server. Verify server
first (`curl localhost:<port>/static/app.js | grep <new-symbol>`); if the server
has it, it's the SW cache.

## Icons

- Separate `any` and `maskable` icon entries in manifest (never reuse same file).
- Maskable icons: content inset to inner 80% safe zone.
- Both 192 and 512 sizes for each purpose.

## Deploy Scripts

- Must `sudo chown` before `npm run build` (Docker creates dirs as root).
- Must include frontend build step before `docker compose up --build`.
- Health check hits container directly: `/api/health`, NOT `/<app>/api/health`.

## Settings and Data Live Outside the Repo

A new clone or another branch must start with everything the last one had.

- Each app keeps its settings and data in `~/.<app>` (`~/.tally`, `~/.cinequeue`,
  `~/.bookworm`, `~/.stride`, `~/.attic`, `~/.acorn`, `~/.latchkey`), never in the code folder. The code finds it through
  `<APP>_DATA_DIR` or `.env`, and `deploy.sh` sets that.
- `deploy.sh` refuses to run under `sudo`: what it made belonged to root, and `git pull` failed.
- `deploy.sh` never changes a file that's in git: the next `git pull` would refuse.
- `deploy.sh` never overwrites what's there. It brings old in-repo settings over once.
- To move to another machine, copy those folders (and Bookworm's `DATA_PATH`).
- `deploy.sh` must stop the running copy *whichever folder it came from*, and check
  that the copy answering `/api/health` is the one it just started. Tally's looked
  for `--port=8310` while starting `--port 8310`, so redeploys silently kept the old one.
  Find it by who holds the port (`tally-pwa/stop_running.py`), not with `pgrep`.
- `tests/test_deploys.py` runs all the scripts from one folder and then another.

## Upgrades on a Phone That Has the Old Version

A phone can keep `app.js` from an older version and run it inside the new page
(Tally went blank). Un-hashed scripts and stylesheets need an address that changes
with their contents (`?v=` in Tally's `index()`), and the service worker fetches
code with `cache: "no-cache"`. Test an upgrade in a browser profile that has
already opened the old version, not only in a clean one.

## Testing

- Each app has `tests/`; `tests/` at the top covers deploying.
- Run `python3 -m pytest tests/ -v` after any routing/config/deploy changes.
- Add regression tests for every debugged issue.

## Port Registry

| App       | Port | Path        |
|-----------|------|-------------|
| Bookworm  | 3080 | /bookworm   |
| TapLord   | 3090 | /taplord    |
| CineQueue | 8100 | /cinequeue  |
| Kindling  | 8200 | /kindling   |
| ClearSpend| 8300 | /clearspend |
| Tally      | 8310 | /tally      |
| Stride     | 8320 | /stride     |
| Attic      | 8330 | /attic (Tailscale only, port 8443) |
| Acorn      | 8340 | /acorn (Tailscale only, port 8443) |
| Latchkey   | 8350 | /latchkey (Tailscale only, port 8444, alone) |
| Letters   | 8400 | /letters    |

**Each app's port MUST be unique** — a fork that reuses a sibling's port (Tally
cloned ClearSpend's 8300) will funnel to the wrong app when the sibling still
holds the port (ClearSpend's Docker container did). `deploy.sh` health checks
must assert `/api/health` returns the right `"app"`, not just HTTP 200.
