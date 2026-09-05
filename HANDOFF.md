# Handoff — session of 2026-08-07 → 09-05

Everything is committed (HEAD `2bbd434`, clean tree). This is what a fresh agent
needs to know that isn't obvious from the code.

Read alongside `FEATURE_TRACKER.md` (per-feature detail) and the memory files
in `~/.claude/projects/-workspace/memory/`.

---

## 1. Immediate actions

| # | action | why |
|---|---|---|
| 1 | **Redeploy CineQueue, then re-sync Letterboxd** | Commit `49aa630` fixes a watchlist truncation bug I introduced. The live install still has a **15-film watchlist that should be ~296**. Until it's deployed and re-synced, the friends overlap feature compares against near-nothing. |
| 2 | Decide Guardrail's backend language | See §4. Blocks milestone 1. |

Bookworm is deployed and healthy (6 books, metadata working). CineQueue C1–C4
are deployed and verified; only the watchlist fix is outstanding.

---

## 2. How to verify anything (do this before believing a bug report)

The sandbox **cannot** reach the NAS on `localhost` and has no `docker`/`sudo`.
It can reach the LAN (`192.168.4.201`) and the public Funnel URL.

```bash
BASE=https://supersecretnas.tailc3a431.ts.net
# Bookworm needs auth; seeded test user:
TOK=$(curl -s -X POST "$BASE/bookworm/api/auth/login" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  -d 'username=alice&password=password123' | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
curl -s "$BASE/bookworm/api/books" -H "Authorization: Bearer $TOK"
curl -s "$BASE/cinequeue/api/movies/search?q=dune"
```

**"The fix didn't work" is usually a stale PWA cache, not a bad fix.** Compare
the live bundle hash against `nginx/dist/assets/`, and grep the live JS for a
marker from the change. Full recipe: memory `reference-probe-deployed-pwas`.

A real browser works in this sandbox — Playwright + Chromium, once you extract
two .debs (no root needed). Recipe: memory `reference-headless-browser-sandbox`.
For CineQueue you must rewrite `/cinequeue/*` → `/*`, because `index.html`
hardcodes the Funnel path that Tailscale strips in production.

---

## 3. Traps that cost real time this session

**Bookworm is the only app on a Docker bridge network.** Every other app uses
`network_mode: host`. Four separate outages came from this one deviation:
a Tailscale `100.x` address is unreachable from inside its containers, and so is
`localhost`. Container→container must use the service name and *internal* port
(`http://bookshelf:8787`, not the `8788` host mapping). Memory:
`reference-bookworm-bridge-networking`.

**`raise_for_status()` hides the only useful part of an \*arr error.** The body
carries the actual reason; the status line doesn't. Fixed in
`services/bookshelf.py` and `services/prowlarr.py` — don't reintroduce it
(there's an AST-based test guarding this).

**A file-wide rename broke four endpoints at runtime.** `NameError` only fires
when the line executes, so the app booted fine and `list_books`/`get_book`/
`update_book`/`update_shelf` all 500'd. Symptom was "library is empty" while
a scan simultaneously reported "2 already in your library".
`tests/test_no_undefined_names.py` runs pyflakes over the backend to stop a
repeat. Unit tests will not catch this class of bug.

**Letterboxd: Cloudflare serves `/watchlist/` and `/rss/`, and 403s
`/following/`, `/films/` and the profile page.** Not IP-specific — it fails the
same way from the NAS. That's why friends are added manually and there's no
watched-history overlap. `/{user}/rss/` is unblocked and returns *better* data
than scraping (real years, ratings, ~50 recent films) if that feature is ever
wanted. Memory: `reference-letterboxd-scraping`.

**Always join Letterboxd↔Letterboxd on `lb_slug`, never the title.** Titles are
reconstructed from slugs (`wall-e` → "Wall E"). Plex has no slug, so Plex↔LB
stays title-based and lossy — the UI labels those results as approximate, and
should keep doing so.

---

## 4. Guardrail — open decision, blocks milestone 1

`guardrail/packages/domain` is done: TypeScript rule engine, 45 tests, no UI,
no Google, no DB. `npm install && npm test` from that directory.

**RESOLVED 2026-09-05: port to Python + FastAPI.** The user weighed the
sharing argument against repo commonality and chose commonality. The MVP plan
(`plan.md`) was written without knowledge of this repo, which is why it
recommended a Node stack.

Consequence to accept knowingly: Plan Check either round-trips to the API or
gets a small JS mirror of the rules. If a mirror is ever written, the Python
engine stays authoritative and the mirror must be treated as a cache, not a
second source of truth.

The 45 tests and rule semantics port directly — the logic is language-agnostic.
Keep the design notes from `guardrail/README.md`: local-time bucketing via zone
info (not UTC), one day-projection pass, deterministic ordering, fingerprints
that exclude message text.

Milestone 1 is Google OAuth + calendar sync, and needs a Google Cloud project
with OAuth credentials and the `calendar.readonly` scope — the user doesn't have
these yet.

---

## 5. Loose ends (known, not defects I introduced)

- Bookshelf: 3 queue items stuck on `downloadClientUnavailable` (queued before
  qBittorrent was attached). Should clear; else remove and re-add.
- Bookshelf matched "Howling Dark" to a same-named textbook. File is correct,
  metadata match is wrong.
- 23 Frank Herbert books auto-monitored from an author import. User accepted
  for now; unmonitor via `PUT /api/v1/book/{id}` if it gets noisy.
- CineQueue analytics still reads `MOCK_WATCHED` even though real watched data
  now exists (82 films). Straightforward cleanup, not started.
- qBittorrent password is in `docker-compose.yml` **and in git history**. User
  chose to leave it — repo is local/private. Don't re-raise unless it's ever
  pushed somewhere.

---

## 6. Working agreements observed this session

- **Verify against live data before claiming a fix.** Several "obvious" fixes
  were wrong; several "broken" features were stale caches. Both were only
  settled by probing the deployed system.
- **Say when something is unverified.** The user pushed back usefully when I
  overstated confidence (Chrome's selection bar, the first B6 diagnosis).
- Add a regression test for every debugged bug, with the root cause in the
  docstring — this is a standing rule in `~/.claude/CLAUDE.md`.
- Ask before destructive or outward-facing actions. The user has declined
  things (bitmagnet, reading `.env` files) and redirected scope (C4 → Letterboxd)
  when asked.
