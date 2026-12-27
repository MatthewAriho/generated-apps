"""
CineQueue PWA — FastAPI backend
All business logic lives in core/; this file wires endpoints.
"""

import os
import random
import re
import threading
import time
import traceback
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, BackgroundTasks, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from core.settings import Settings
from core.cache import MovieCache
from core.constants import MOCK_PLEX, MOCK_LB  # noqa: F401 — used by tests
from core import connections, stats
from core.decisions import ACTIONS, Decisions, film_key
from core.matching import Finder
from core.plex_client import PlexClient
from core.letterboxd_client import LetterboxdClient
from core.friends import (
    FriendsCache, blank_friend, compute_overlaps, hydrate, is_stale,
    overlap_counts, rate_limited, sync_friend,
    DEFAULT_MAX_WATCHLIST_PAGES, DEFAULT_TTL_HOURS,
)
from core.synology_client import SynologyClient, nas_ip_from_plex_url
from core.radarr_activity import (
    build_activity, describe, explain_radarr_error, filter_activity, sort_activity,
    summarise,
)
from core.radarr_client import RadarrClient
from core.qbit_client import QBitClient
from core.download_queue import DownloadQueue, get_queue
from core.suggest import Suggester
from core.tmdb import (
    PosterCache, enrich_movies, find_intersection, is_bad_movie, needs_match,
)
from core.tmdb_api import TMDBError

# ── In-memory state ──────────────────────────────────────────────────────────
_plex_movies = []
_lb_movies = []
_lb_stats = {}
_friends = {}
_suggester = Suggester()

# ── Server-side log ring buffer ─────────────────────────────────────────────
_log_buffer = deque(maxlen=200)

def slog(level, source, message, detail=None):
    """Append a structured log entry."""
    entry = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "level": level,
        "source": source,
        "message": message,
    }
    if detail:
        entry["detail"] = detail
    _log_buffer.appendleft(entry)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
# Settings, films and swipes live outside the code, so a new copy of it, or
# another branch, starts where the last one stopped. deploy.sh sets this.
DATA_DIR = os.environ.get("CINEQUEUE_DATA_DIR") or APP_DIR


def _init_state():
    """Load settings, caches, and download queue from disk."""
    global _plex_movies, _lb_movies, _lb_stats, _friends
    os.makedirs(DATA_DIR, exist_ok=True)
    Settings.init(DATA_DIR)
    Settings.load()
    MovieCache.init(DATA_DIR)
    FriendsCache.init(DATA_DIR)
    PosterCache.init(DATA_DIR)
    DownloadQueue.init(DATA_DIR)
    DownloadQueue.load()
    Decisions.init(DATA_DIR)
    _suggester.init(DATA_DIR)

    cached_plex, cached_lb, cached_stats = MovieCache.load()
    if cached_plex or cached_lb:
        _plex_movies = cached_plex
        _lb_movies = cached_lb
        _lb_stats = cached_stats
        find_intersection(_plex_movies, _lb_movies)

    _friends = FriendsCache.load()


@asynccontextmanager
async def lifespan(app: FastAPI):
    _init_state()
    if (_plex_set_up() and not _plex_movies) or (Settings.get("lb_username") and not _lb_movies):
        threading.Thread(target=_do_sync, daemon=True).start()  # set up, but nothing to show
    yield


_PREFIX = "/cinequeue"

_app = FastAPI(title="CineQueue", version="1.0.0", lifespan=lifespan)

# Static files will be served from /static/
static_dir = os.path.join(APP_DIR, "static")
os.makedirs(static_dir, exist_ok=True)
_app.mount("/static", StaticFiles(directory=static_dir), name="static")


class StripPrefixMiddleware:
    """ASGI middleware that strips a path prefix before dispatching.

    root_path is left alone: Starlette expects it to still be part of the path,
    and with it set every file under /static answered 404 at /cinequeue/static.
    """
    def __init__(self, app, prefix: str):
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            if path.startswith(self.prefix):
                scope = dict(scope)
                scope["path"] = path[len(self.prefix):] or "/"
        await self.app(scope, receive, send)


# Wrap the FastAPI app: strip /cinequeue prefix from incoming requests
app = StripPrefixMiddleware(_app, _PREFIX)


# ── Pydantic models ─────────────────────────────────────────────────────────
class SettingsUpdate(BaseModel):
    plex_url: str | None = None
    plex_token: str | None = None
    lb_username: str | None = None
    tmdb_key: str | None = None
    dsm_port: str | None = None
    dsm_username: str | None = None
    dsm_password: str | None = None
    qbit_project: str | None = None
    arr_project: str | None = None
    radarr_url: str | None = None
    radarr_api_key: str | None = None
    prowlarr_url: str | None = None
    prowlarr_api_key: str | None = None
    qbit_url: str | None = None
    qbit_username: str | None = None
    qbit_password: str | None = None
    netflix_token: str | None = None
    disney_token: str | None = None
    prime_token: str | None = None


class ServiceAction(BaseModel):
    service: str  # plex | qbit_proj | arr_proj
    action: str   # start | stop


class DownloadRequest(BaseModel):
    title: str
    year: int | str = ""
    genre: str = ""
    director: str = ""
    poster_url: str = ""
    poster_color: list | None = None
    source: str = ""
    tmdb_id: int | None = None


# ── Health ───────────────────────────────────────────────────────────────────
@_app.get("/healthz")
def healthz():
    return {"status": "ok", "app": "cinequeue", "timestamp": datetime.now().isoformat()}


@_app.get("/api/build")
def build():
    """Identify the running frontend build.

    Derived from the mtime of app.js rather than a hand-maintained constant,
    because a version someone has to remember to bump is a version that will be
    wrong exactly when it matters. This makes "did my deploy actually land?"
    answerable by looking, instead of inferring it from app behaviour.
    """
    stamp, detail = "unknown", None
    try:
        path = os.path.join(APP_DIR, "static", "app.js")
        mtime = os.path.getmtime(path)
        stamp = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
        detail = int(mtime)
    except OSError:
        pass
    return {"build": stamp, "mtime": detail}


@_app.middleware("http")
async def revalidate_frontend(request, call_next):
    """Force the browser to check whether the app code changed.

    `no-cache` means revalidate, not "never store": an unchanged file comes back
    304, so this costs one conditional request per asset. Without it a cached
    app.js can outlive a deploy and talk to an API it no longer matches.
    """
    response = await call_next(request)
    path = request.url.path
    if path.endswith((".js", ".css", ".html")) or path.rstrip("/").endswith("/cinequeue") \
            or path in ("/", "/cinequeue/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


# ── Logs ─────────────────────────────────────────────────────────────────────
@_app.get("/api/logs")
def get_logs(limit: int = 100):
    """Return recent server-side log entries."""
    return list(_log_buffer)[:limit]


# ── Settings ─────────────────────────────────────────────────────────────────
@_app.get("/api/settings")
def get_settings():
    """Return current settings (passwords masked)."""
    data = dict(Settings._data)
    for key in data:
        if 'password' in key or 'token' in key or key.endswith('key'):
            if data[key]:
                data[key] = "***"
    return data


def _typed(body):
    """What was filled in, with addresses made whole: 192.168.1.10:32400 needs http://."""
    out = {}
    for k, v in body.model_dump().items():
        # "***" is the mask from GET; storing it would destroy the real value.
        if v is None or v == "***":
            continue
        if k.endswith("_url") and v.strip() and "://" not in v:
            v = f"http://{v.strip()}"
        out[k] = v
    return out


@_app.put("/api/settings")
def update_settings(body: SettingsUpdate, background_tasks: BackgroundTasks):
    """Update settings. Only non-None fields are written."""
    updates = _typed(body)
    # New details for either source are no use until its films are fetched.
    changed = any(Settings.get(k) != updates[k] for k in ("plex_url", "plex_token", "lb_username") if k in updates)
    ok = Settings.save(updates)
    syncing = ok and changed and bool(_plex_set_up() or Settings.get("lb_username"))
    if syncing:
        background_tasks.add_task(_do_sync)
    return {"ok": ok, "syncing": syncing}


@_app.get("/api/connections")
def get_connections():
    """Is each service set up, and does it answer?"""
    return connections.check_all(Settings._data)


@_app.post("/api/connections/{name}/test")
def test_connection(name: str, body: SettingsUpdate):
    """Try details before saving them. Blank secrets fall back to the saved ones."""
    if name not in connections.CHECKS:
        raise HTTPException(status_code=404, detail="Unknown connection")
    typed = {k: v for k, v in _typed(body).items() if v}
    return connections.check(name, {**Settings._data, **typed})


# ── Movies ───────────────────────────────────────────────────────────────────
@_app.get("/api/movies")
def get_movies():
    """Return all loaded movies (Plex + Letterboxd) with intersection flags."""
    return {
        "plex": _plex_movies,
        "letterboxd": _lb_movies,
        "lb_stats": _lb_stats,
        "total_plex": len(_plex_movies),
        "total_lb": len(_lb_movies),
        "overlap": sum(1 for m in _plex_movies if m.get('on_lb')),
    }


def _plex_set_up():
    return bool(Settings.get("plex_url") and Settings.get("plex_token"))


def _why_no_plex(hide_watched):
    """Why the On Plex shelf is empty, and what would fix it. It used to just
    not be there, which looked the same whether Plex was off or never set up."""
    if any(not is_bad_movie(m) for m in _plex_movies):
        return {"text": "You’ve seen every film on Plex.", "fix": "filter"} if hide_watched else None
    if not _plex_set_up():
        return {"text": "Plex isn’t connected.", "fix": "connect"}
    if _sync_state["running"]:
        return {"text": "Getting your films from Plex.", "fix": "wait"}
    if _sync_state["plex_error"]:
        return {"text": f"Couldn’t get your films from Plex. {_sync_state['plex_error']}", "fix": "connect"}
    if not _sync_state["finished_at"]:
        return {"text": "Your films haven’t been fetched from Plex yet.", "fix": "sync"}
    return {"text": "Plex answered, but it has no film library this account can see.", "fix": "sync"}


def _is_watched(m):
    """True when Plex reports the film as watched.

    Cached libraries synced before watched-tracking existed have no flag at
    all — those are treated as unwatched rather than hidden, so an old cache
    can never silently empty the Watch screen. Films marked as seen on
    Suggest count too.
    """
    return bool(m.get("watched")) or Decisions.action_for(m) == "seen"


@_app.get("/api/movies/search")
def search_movies(
    q: str = "",
    source: str = "all",
    limit: int = 60,
    hide_watched: bool = False,
):
    """Search the loaded library by title, director, genre or year.

    source: plex | lb | all
    Matching is case-insensitive substring across several fields, because
    people search for half-remembered things ("cuaron", "1999", "noir") as
    often as exact titles. Results are ranked so a title match outranks an
    incidental genre match.
    """
    term = (q or "").strip().lower()
    if not term:
        return {"query": q, "count": 0, "movies": []}

    if source == "plex":
        pool = list(_plex_movies)
    elif source == "lb":
        pool = list(_lb_movies)
    else:
        seen = set()
        pool = []
        for m in _plex_movies + _lb_movies:
            key = (m.get("title", "").lower(), m.get("year", ""))
            if key not in seen:
                seen.add(key)
                pool.append(m)

    def score(m):
        title = str(m.get("title", "")).lower()
        if not title:
            return 0
        if title == term:
            return 100
        if title.startswith(term):
            return 80
        if term in title:
            return 60
        for field, pts in (("director", 40), ("genre", 25), ("country", 15)):
            if term in str(m.get(field, "")).lower():
                return pts
        if term == str(m.get("year", "")):
            return 30
        return 0

    if hide_watched:
        pool = [m for m in pool if not _is_watched(m)]
    scored = [(score(m), m) for m in pool if not is_bad_movie(m)]
    hits = [m for sc, m in sorted(
        (t for t in scored if t[0] > 0),
        # Highest score first, then newest — stable and predictable.
        key=lambda t: (-t[0], str(t[1].get("plex_added", "")) ), reverse=False)]
    return {"query": q, "count": len(hits), "movies": hits[:limit]}


# Which direction each sort means when the user hasn't said. Dates and runtime
# read naturally as "newest/longest first"; foreign is a flag where 0 sorts
# first, so it wants ascending.
DEFAULT_SORT_DESC = {
    "plex_date": True,
    "lb_date": True,
    # Shortest-first is the original behaviour and the more useful default
    # ("what can I fit in tonight?"); the toggle flips it.
    "runtime": False,
    "foreign": False,
}


def _is_owned(m):
    """Is this film already sitting in the Plex library?"""
    return m.get('source') == 'plex' or m.get('on_plex') is True


def _balance_sources(ranked, count, shuffle=False):
    """Interleave watchlist picks with Plex picks, watchlist first.

    The library outnumbers the un-owned watchlist heavily (222 vs 15 at the time
    of writing), so drawing from the combined pool by rank or at random makes
    the Recommended row ~94% Plex — which is why it kept showing the same films
    as the "On Plex" row directly above it. Alternating by source gives the
    watchlist real estate proportional to its usefulness rather than its size:
    a film you already own is one tap away in the row above, so the thing you
    DON'T have is the more valuable suggestion.

    Falls back to whichever side has stock when the other runs out, so the row
    is never short.
    """
    wishlist = [m for m in ranked if not _is_owned(m)]
    owned = [m for m in ranked if _is_owned(m)]
    if shuffle:
        random.shuffle(wishlist)
        random.shuffle(owned)

    out = []
    while len(out) < count and (wishlist or owned):
        if wishlist:
            out.append(wishlist.pop(0))
        if len(out) < count and owned:
            out.append(owned.pop(0))
    return out[:count]


@_app.get("/api/movies/watch")
def get_watch_movies(
    count: int = 3,
    sort: str = "random",
    source: str = "plex",
    order: str = "",
    hide_watched: bool = False,
):
    """Return a selection of movies for the Watch screen.

    source: plex, all (plex + letterboxd combined)
    sort:   random, plex_date, lb_date, foreign, runtime
    order:  asc | desc — omit to use the sensible default for that sort.
            Ignored for `random`, which has no meaningful direction.
    hide_watched: drop films Plex has marked as watched — the main point of
            tracking watched state is not to be recommended them again.
    """
    SORT_MAP = {
        "random": lambda m: random.random(),
        "plex_date": lambda m: m.get('plex_added', '') or '',
        "lb_date": lambda m: m.get('lb_added', '') or '',
        "foreign": lambda m: 0 if m.get('country', 'US') not in ('US', 'UK') else 1,
        "runtime": lambda m: m.get('runtime', 0),
    }
    if source in ("all", "recommend"):
        # Deduplicate by title+year
        seen = set()
        pool = []
        for m in _plex_movies + _lb_movies:
            key = (m.get('title', '').lower(), m.get('year', ''))
            if key not in seen and not is_bad_movie(m):
                seen.add(key)
                pool.append(m)
    else:
        pool = [m for m in _plex_movies if not is_bad_movie(m)]
    if hide_watched or source == "recommend":
        # A recommendation is ALWAYS unseen. Suggesting a film the user has
        # already watched is the one thing this row must never do, so it does
        # not wait for the "Hide seen" toggle: 35% of the combined pool is
        # watched, which is how three already-seen films filled the strip.
        pool = [m for m in pool if not _is_watched(m)]

    sort_fn = SORT_MAP.get(sort, SORT_MAP["random"])
    if sort == "random":
        selected = random.sample(pool, min(count, len(pool)))
        resolved_order = ""
    else:
        if order in ("asc", "desc"):
            descending = order == "desc"
        else:
            descending = DEFAULT_SORT_DESC.get(sort, False)
        resolved_order = "desc" if descending else "asc"
        ranked = sorted(pool, key=sort_fn, reverse=descending)
        selected = ranked[:count]

    if source == "recommend":
        selected = _balance_sources(
            pool if sort == "random" else sorted(pool, key=sort_fn,
                                                 reverse=resolved_order == "desc"),
            count, shuffle=sort == "random",
        )
    return {
        "movies": selected,
        "sort": sort,
        "order": resolved_order,
        "count": len(selected),
        "watched_in_library": sum(1 for m in pool if _is_watched(m)),
        "pool": len(pool),
        "note": _why_no_plex(hide_watched) if source == "plex" and not selected else None,
    }


@_app.get("/api/movies/recommend")
def get_recommendation(index: int = 0):
    """Return a single movie for the swipe-to-decide Recommend screen."""
    all_movies = _plex_movies + _lb_movies
    all_movies = [m for m in all_movies if not is_bad_movie(m)]
    if not all_movies:
        return {"movie": None, "index": index, "total": 0}
    idx = index % len(all_movies)
    return {"movie": all_movies[idx], "index": idx, "total": len(all_movies)}


# ── Suggest ──────────────────────────────────────────────────────────────────
class Decision(BaseModel):
    key: str
    action: str = ""


def _library_changed():
    """Films gained their TMDB ids in the background: re-tag and keep them."""
    find_intersection(_plex_movies, _lb_movies)
    MovieCache.save(_plex_movies, _lb_movies, _lb_stats)


def _refresh_suggestions():
    _suggester.refresh(_plex_movies, _lb_movies, Settings.get("tmdb_key"),
                       log=slog, on_ids=_library_changed)


def _film_by_key(key):
    """Find a film we already know about. Details are never taken from the client."""
    for m in _plex_movies + _lb_movies:
        if film_key(m) == key:
            return m
    row = Decisions._data.get(key)
    return row["movie"] if row else _suggester.film(key)


@_app.get("/api/suggest")
def get_suggestions(background_tasks: BackgroundTasks, n: int = 8, holding: str = ""):
    """The next cards. `holding` lists keys already on screen, comma separated."""
    held = [k for k in holding.split(",") if k]
    has_key = bool(Settings.get("tmdb_key"))
    n = max(1, min(n, 20))
    if has_key and _suggester.first_run:
        n = max(0, 3 - len(held))       # just a few films you own until the new ones arrive
    cards = _suggester.deck(_plex_movies, _lb_movies, n, held)
    starting = has_key and _suggester.needs_refresh()
    if starting:
        background_tasks.add_task(_refresh_suggestions)
    return {"cards": cards, "building": starting or _suggester.building,
            "needs_key": not has_key, "error": _suggester.error}


@_app.post("/api/suggest/decide")
def decide(body: Decision):
    """Record a swipe: yes (watchlist), no (never again) or seen."""
    if body.action not in ACTIONS:
        raise HTTPException(status_code=400, detail="Unknown action")
    film = _film_by_key(body.key)
    if not film:
        raise HTTPException(status_code=404, detail="That film is no longer in the stack.")
    try:
        Decisions.record(film, body.action)
    except OSError as e:
        slog("error", "suggest", f"Couldn't save a decision: {e}")
        raise HTTPException(status_code=500, detail="Couldn’t save that.")
    return {"ok": True, "key": body.key}


@_app.post("/api/suggest/undo")
def undo_decision(body: Decision):
    """Take a decision back. Returns the film so its card can be shown again."""
    row = Decisions.forget(body.key)
    if not row:
        raise HTTPException(status_code=404, detail="Nothing to undo.")
    return {"ok": True, "action": row["action"]}


def _picks():
    """Films saved on Suggest, newest first, marked if Plex has them by now."""
    out, library = [], Finder(_plex_movies)
    for m in Decisions.watchlist():
        owned = library.find(m)
        if owned and owned.get("watched"):
            continue                                # seen since: it's done its job
        out.append({**(owned or {}), **{k: v for k, v in m.items() if v}, "on_plex": bool(owned),
                    "picked": True})
    return out


@_app.get("/api/watchlist")
def get_watchlist():
    return {"movies": _picks()}


# ── Sync / Refresh ───────────────────────────────────────────────────────────
_sync_lock = threading.Lock()
_sync_state = {"running": False, "problems": [], "finished_at": None, "plex_error": ""}
_sync_again = threading.Event()


def _do_sync():
    """Background: fetch fresh data from Plex + Letterboxd, enrich, cache."""
    if not _sync_lock.acquire(blocking=False):
        _sync_again.set()                           # one at a time, but don't lose new details
        return
    _sync_again.clear()
    problems = []
    try:
        _sync_state.update(running=True, problems=[])
        _run_sync(problems)
    except Exception as e:  # noqa: BLE001 — nobody is waiting to catch it
        slog("error", "sync", f"Sync failed: {e}", detail=traceback.format_exc())
        problems.append("The sync stopped early.")
    finally:
        _sync_state.update(running=False, problems=problems,
                           finished_at=datetime.now().isoformat(timespec="seconds"))
        _sync_lock.release()
    if _sync_again.is_set():
        return _do_sync()
    if Settings.get("tmdb_key"):
        _refresh_suggestions()


def _run_sync(problems):
    global _plex_movies, _lb_movies

    plex_url = Settings.get('plex_url')
    plex_token = Settings.get('plex_token')
    lb_user = Settings.get('lb_username')
    tmdb_key = Settings.get('tmdb_key')

    slog("info", "sync", f"Starting sync (plex={'yes' if plex_url else 'no'}, lb={'yes' if lb_user else 'no'})")
    new_plex = []
    if not (plex_url and plex_token) and not lb_user:
        problems.append("Set up Plex or Letterboxd first.")

    if plex_url and plex_token:
        try:
            fresh = PlexClient(plex_url, plex_token).fetch_movies()
            _plex_movies, new_plex = MovieCache.merge(_plex_movies, fresh)
            _sync_state["plex_error"] = ""
            slog("info", "sync", f"Plex: {len(fresh)} fetched, {len(new_plex)} new")
        except Exception as e:
            _sync_state["plex_error"] = connections.explain("plex", e)
            problems.append(f"Couldn’t get your films from Plex. {_sync_state['plex_error']}")
            slog("error", "sync", f"Plex fetch failed: {e}", detail=traceback.format_exc())

    if lb_user:
        try:
            fresh = LetterboxdClient(lb_user).fetch_watchlist()
            _lb_movies, new = MovieCache.merge(_lb_movies, fresh)
            slog("info", "sync", f"Letterboxd: {len(fresh)} fetched, {len(new)} new")
        except Exception as e:
            problems.append("Couldn’t reach Letterboxd.")
            slog("error", "sync", f"Letterboxd watchlist failed: {e}", detail=traceback.format_exc())
        try:
            _lb_stats.update(LetterboxdClient(lb_user).fetch_stats())
        except Exception as e:
            slog("error", "sync", f"Letterboxd stats failed: {e}", detail=traceback.format_exc())

    todo = new_plex + [m for m in _lb_movies if needs_match(m)]
    if tmdb_key and todo:
        try:
            enrich_movies(todo, tmdb_key)
        except TMDBError as e:
            problems.append(str(e))
            slog("error", "sync", f"Film details: {e}")

    # After enrichment, so films are compared by real title, year and id.
    # Films without details stay in the lists; screens skip them on their own.
    find_intersection(_plex_movies, _lb_movies)
    MovieCache.save(_plex_movies, _lb_movies, _lb_stats)
    slog("info", "sync", f"Sync complete: {len(_plex_movies)} plex, {len(_lb_movies)} lb movies")


@_app.get("/api/sync")
def sync_status():
    return _sync_state


@_app.post("/api/sync")
def sync_movies(background_tasks: BackgroundTasks):
    """Trigger a background sync of Plex + Letterboxd data."""
    background_tasks.add_task(_do_sync)
    return {"status": "sync_started"}


# ── Friends (Letterboxd) ─────────────────────────────────────────────────────
# Friends are added by hand: Letterboxd's /following/ page is behind Cloudflare
# and answers 403, so there is no way to discover them. Watchlists are the one
# path that reliably serves, so every overlap here is watchlist-based.

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,30}$")


def _valid_username(username):
    """Letterboxd usernames only.

    Guards the scraper URL against path traversal and keeps arbitrary text out
    of the frontend's inline onclick handlers.
    """
    if not _USERNAME_RE.match(username or ""):
        raise HTTPException(status_code=400, detail="Invalid Letterboxd username")
    return username


def _friend_or_404(username):
    friend = _friends.get("friends", {}).get(username)
    if not friend:
        raise HTTPException(status_code=404, detail=f"'{username}' is not in your friends list")
    return friend


def _int_setting(key, default):
    try:
        return int(Settings.get(key) or default)
    except (TypeError, ValueError):
        return default


class FriendAdd(BaseModel):
    username: str
    display_name: str = ""


def _do_friend_sync(username):
    """Background: fetch one friend's watchlist, then cache their overlaps."""
    global _friends
    sync_friend(username, _friends,
                max_pages=_int_setting("friends_max_watchlist_pages",
                                       DEFAULT_MAX_WATCHLIST_PAGES),
                log=slog)
    friend = _friends["friends"].get(username)
    if friend:
        friend["overlap_cached"] = overlap_counts(
            compute_overlaps(friend, _plex_movies, _lb_movies))
    FriendsCache.save(_friends)


@_app.get("/api/friends")
def list_friends():
    """Roster straight from disk — never touches the network."""
    ttl = _int_setting("friends_ttl_hours", DEFAULT_TTL_HOURS)
    out = []
    for username, f in sorted(_friends.get("friends", {}).items()):
        counts = f.get("overlap_cached") or {}
        out.append({
            "username": username,
            "display_name": f.get("display_name") or username,
            "avatar_url": f.get("avatar_url"),
            "watchlist_count": len(f.get("watchlist") or []),
            "watchlist_truncated": f.get("watchlist_truncated", False),
            "synced_at": f.get("watchlist_synced_at"),
            "stale": is_stale(f.get("watchlist_synced_at"), ttl),
            "error": f.get("error"),
            "overlap_counts": counts,
            "headline": counts.get("both_watchlist", 0),
        })
    return {
        "me": Settings.get("lb_username", ""),
        "friends": out,
        "rate_limited": rate_limited(_friends),
    }


@_app.post("/api/friends")
def add_friend(req: FriendAdd, background_tasks: BackgroundTasks):
    username = _valid_username((req.username or "").lstrip("@").strip())
    friends = _friends.setdefault("friends", {})
    if username not in friends:
        friends[username] = blank_friend(username, req.display_name or None)
        FriendsCache.save(_friends)
        slog("info", "friends", f"Added {username}")
    background_tasks.add_task(_do_friend_sync, username)
    return {"status": "added", "username": username}


@_app.delete("/api/friends/{username}")
def remove_friend(username: str):
    _valid_username(username)
    if _friends.get("friends", {}).pop(username, None) is None:
        raise HTTPException(status_code=404, detail=f"'{username}' is not in your friends list")
    FriendsCache.save(_friends)
    return {"status": "removed", "username": username}


@_app.post("/api/friends/{username}/sync")
def sync_one_friend(username: str, background_tasks: BackgroundTasks, force: bool = False):
    _valid_username(username)
    friend = _friend_or_404(username)
    if rate_limited(_friends):
        raise HTTPException(status_code=429,
                            detail="Letterboxd is rate-limiting us — try again shortly")
    ttl = _int_setting("friends_ttl_hours", DEFAULT_TTL_HOURS)
    if not force and not is_stale(friend.get("watchlist_synced_at"), ttl):
        return {"status": "fresh", "username": username,
                "synced_at": friend.get("watchlist_synced_at")}
    background_tasks.add_task(_do_friend_sync, username)
    return {"status": "sync_started", "username": username}


@_app.get("/api/friends/{username}")
def get_friend(username: str):
    """Friend detail plus computed overlaps, as renderable movie dicts."""
    _valid_username(username)
    friend = _friend_or_404(username)
    overlaps = compute_overlaps(friend, _plex_movies, _lb_movies)
    ttl = _int_setting("friends_ttl_hours", DEFAULT_TTL_HOURS)
    return {
        "friend": {
            "username": username,
            "display_name": friend.get("display_name") or username,
            "avatar_url": friend.get("avatar_url"),
            "watchlist_count": len(friend.get("watchlist") or []),
            "watchlist_truncated": friend.get("watchlist_truncated", False),
            "synced_at": friend.get("watchlist_synced_at"),
            "stale": is_stale(friend.get("watchlist_synced_at"), ttl),
            "error": friend.get("error"),
        },
        "overlaps": {
            kind: {
                "label": data["label"],
                "exact": data["exact"],
                "count": len(data["movies"]),
                # Borrow metadata from already-enriched lists so posters render
                # without enriching whole watchlists.
                "movies": hydrate(data["movies"][:120], _plex_movies, _lb_movies),
            }
            for kind, data in overlaps.items()
        },
    }


# ── Analytics ────────────────────────────────────────────────────────────────
@_app.get("/api/analytics")
def get_analytics():
    """Viewing stats from real Plex history. See core/stats.py."""
    library, watchlist = Finder(_plex_movies), Finder(_lb_movies)
    return stats.compute(
        [{**m, "watched": _is_watched(m)} for m in _plex_movies], _lb_movies,
        # Leave out films already in those lists, so nothing is counted twice.
        seen=[d["movie"] for d in Decisions.all().values()
              if d["action"] == "seen" and not library.find(d["movie"])],
        saved=[m for m in _picks() if not watchlist.find(m)])


# ── Downloads ────────────────────────────────────────────────────────────────
@_app.get("/api/downloads")
def get_downloads():
    """Return the current download queue."""
    return {"queue": get_queue()}


@_app.post("/api/downloads")
def add_download(req: DownloadRequest, background_tasks: BackgroundTasks):
    """Add a movie to the download queue and start Radarr search."""
    movie = req.model_dump()
    entry = DownloadQueue.add(movie)
    if entry is None:
        raise HTTPException(status_code=409, detail="Already in download queue")
    background_tasks.add_task(DownloadQueue.search_and_grab, entry['id'])
    return {"entry": entry}


@_app.delete("/api/downloads/{entry_id}")
def remove_download(entry_id: str):
    """Remove an entry from the download queue."""
    DownloadQueue.remove(entry_id)
    return {"ok": True}


@_app.post("/api/downloads/{entry_id}/retry")
def retry_download(entry_id: str, background_tasks: BackgroundTasks):
    """Look again for a film that failed or had no copies."""
    if not DownloadQueue.update(entry_id, status="queued", error="", progress=0.0,
                                grabbing_since=None):
        raise HTTPException(status_code=404, detail="That download is no longer listed.")
    background_tasks.add_task(DownloadQueue.search_and_grab, entry_id)
    return {"ok": True}


_poll_lock = threading.Lock()
_polled_at = 0.0


def _poll_own_downloads():
    """Keep this app's own downloads moving. At most every ten seconds."""
    global _polled_at
    if time.time() - _polled_at < 10 or not _poll_lock.acquire(blocking=False):
        return
    try:
        _polled_at = time.time()
        DownloadQueue.poll_progress()
    except Exception as e:  # noqa: BLE001
        slog("error", "downloads", f"Progress check failed: {e}")
    finally:
        _poll_lock.release()


@_app.post("/api/downloads/poll")
def poll_downloads(background_tasks: BackgroundTasks):
    """Poll Radarr + qBittorrent for progress on active downloads."""
    background_tasks.add_task(DownloadQueue.poll_progress)
    return {"status": "polling"}


@_app.get("/api/radarr/activity")
def radarr_activity(
    background_tasks: BackgroundTasks,
    status: str = "all",
    since_days: float | None = None,
    protocol: str = "all",
    quality: str = "all",
    q: str = "",
    sort: str = "added",
    order: str = "desc",
    history_size: int = 150,
):
    """Everything Radarr is downloading or has recently finished.

    Covers downloads started anywhere — Radarr directly, a list import, or
    CineQueue — not just the ones this app queued. Queue and history are merged
    because neither alone answers "what's running and what landed": the queue
    drops an item minutes after it imports, and history has no progress.

    Counts are computed BEFORE filtering so the filter chips can show what
    selecting them would find, rather than always agreeing with the current
    filter.
    """
    url = Settings.get("radarr_url", "")
    key = Settings.get("radarr_api_key", "")
    if not url or not key:
        return {"configured": False, "items": [], "counts": {}, "qualities": [],
                "protocols": [], "error": "Radarr URL and API key are not set in Settings."}

    # Nothing used to call the progress check, so bars froze where they started.
    background_tasks.add_task(_poll_own_downloads)
    client = RadarrClient(url, key)
    queue_known = False
    errors, queue_records, history_records = [], [], []
    try:
        queue_records = client.full_queue()
        queue_known = True
    except Exception as e:  # noqa: BLE001 — reported, not raised: history may still work
        errors.append(explain_radarr_error(e, url))
    try:
        history_records = client.history(page_size=history_size)
    except Exception as e:  # noqa: BLE001
        msg = explain_radarr_error(e, url)
        if msg not in errors:            # both calls fail the same way; say it once
            errors.append(msg)

    # CineQueue's own queue is always included. Anything this app started must
    # stay visible even when Radarr is unreachable — otherwise a queued film
    # simply disappears, which looks like the download was lost.
    items = build_activity(queue_records, history_records, get_queue(), queue_known)
    known = Finder([m for m in _plex_movies + _lb_movies if m.get("poster_url")])
    for item in items:
        item["note"] = describe(item)
        if not item["poster_url"]:
            item["poster_url"] = (known.find(item) or {}).get("poster_url", "")
    facets = summarise(items)

    filtered = filter_activity(items, status=status, since_days=since_days,
                               protocol=protocol, quality=quality, search=q)
    filtered = sort_activity(filtered, sort=sort, order=order)

    return {
        "configured": True,
        "items": filtered,
        "total": len(items),
        "shown": len(filtered),
        "radarr_ok": not errors,
        "local_only": bool(errors) and any(i["source"] == "cinequeue" for i in items),
        "counts": facets["counts"],
        "qualities": facets["qualities"],
        "protocols": facets["protocols"],
        "error": "; ".join(errors) if errors else None,
    }


@_app.delete("/api/radarr/activity/{queue_id}")
def radarr_remove(queue_id: int, blocklist: bool = False):
    """Drop a stuck or unwanted item from Radarr's queue.

    blocklist=true also tells Radarr not to grab that release again, which is
    the useful action when a download is stuck on a bad release rather than a
    configuration problem.
    """
    url = Settings.get("radarr_url", "")
    key = Settings.get("radarr_api_key", "")
    if not url or not key:
        raise HTTPException(status_code=400, detail="Radarr is not configured")
    try:
        RadarrClient(url, key).queue_delete(queue_id, blocklist=blocklist)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Radarr refused: {e}")
    return {"ok": True}


@_app.post("/api/radarr/search/{movie_id}")
def radarr_search(movie_id: int):
    """Ask Radarr to look for another copy of a film it already knows."""
    url, key = Settings.get("radarr_url", ""), Settings.get("radarr_api_key", "")
    if not url or not key:
        raise HTTPException(status_code=400, detail="Radarr is not configured")
    try:
        RadarrClient(url, key).command("MoviesSearch", movieIds=[movie_id])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=explain_radarr_error(e, url))
    return {"ok": True}


# ── Services (Synology NAS) ─────────────────────────────────────────────────
def _make_syno_client():
    plex_url = Settings.get('plex_url', '')
    nas_ip = nas_ip_from_plex_url(plex_url)
    port = Settings.get('dsm_port', '5000') or '5000'
    username = Settings.get('dsm_username', '')
    password = Settings.get('dsm_password', '')
    slog("debug", "syno", f"Building client: nas_ip={nas_ip}, port={port}, user={username}")
    if not nas_ip or not username or not password:
        msg = "Set Plex URL + NAS username & password first"
        slog("warn", "syno", msg)
        return None, msg
    return SynologyClient(nas_ip, port, username, password), None


@_app.get("/api/services/status")
def get_service_statuses():
    """Check status of all managed services (Plex, qBit, arr stack)."""
    client, err = _make_syno_client()
    if not client:
        slog("error", "services/status", err)
        raise HTTPException(status_code=400, detail=err)

    results = {}

    try:
        results['plex'] = client.plex_status()
        slog("info", "services/status", f"plex: {results['plex']}")
    except Exception as e:
        tb = traceback.format_exc()
        results['plex'] = f"error: {type(e).__name__}: {e}"
        slog("error", "services/status", f"plex: {e}", detail=tb)

    try:
        projects = client._list_projects()
        project_names = [p.get('name', '?') for p in projects] if isinstance(projects, list) else str(projects)
        slog("debug", "services/status", f"DSM projects found: {project_names}")
        nas_ip = client._nas_ip
        qbit_proj = Settings.get('qbit_project') or 'qbittorrent-gluetun'
        arr_proj = Settings.get('arr_project') or 'arr-apps'
        results['qbit_proj'] = client.project_status_from_list(qbit_proj, projects, nas_ip=nas_ip)
        results['arr_proj'] = client.project_status_from_list(arr_proj, projects, nas_ip=nas_ip)
        slog("info", "services/status", f"qbit_proj: {results['qbit_proj']}, arr_proj: {results['arr_proj']}")
    except Exception as e:
        tb = traceback.format_exc()
        results['qbit_proj'] = f"error: {type(e).__name__}: {e}"
        results['arr_proj'] = f"error: {type(e).__name__}: {e}"
        slog("error", "services/status", f"Docker projects: {e}", detail=tb)

    return results


@_app.post("/api/services/action")
def service_action(body: ServiceAction):
    """Start or stop a managed service."""
    client, err = _make_syno_client()
    if not client:
        raise HTTPException(status_code=400, detail=err)

    svc = body.service
    action = body.action

    if action not in ('start', 'stop'):
        raise HTTPException(status_code=400, detail="action must be 'start' or 'stop'")

    slog("info", "services/action", f"{action} {svc}")
    try:
        if svc == 'plex':
            result = client.plex_start() if action == 'start' else client.plex_stop()
        elif svc == 'qbit_proj':
            proj = Settings.get('qbit_project') or 'qbittorrent-gluetun'
            result = client.project_start(proj) if action == 'start' else client.project_stop(proj)
        elif svc == 'arr_proj':
            proj = Settings.get('arr_project') or 'arr-apps'
            result = client.project_start(proj) if action == 'start' else client.project_stop(proj)
        else:
            raise HTTPException(status_code=400, detail=f"Unknown service: {svc}")
    except Exception as e:
        tb = traceback.format_exc()
        slog("error", "services/action", f"{action} {svc} failed: {e}", detail=tb)
        raise HTTPException(status_code=500, detail=str(e))

    success = result.get('success', False)
    error_code = result.get('error', {}).get('code')
    slog("info", "services/action", f"{action} {svc}: success={success}, error_code={error_code}")
    return {"success": success, "error_code": error_code}


# ── Poster proxy ─────────────────────────────────────────────────────────────
@_app.get("/api/poster")
def get_poster(url: str):
    """Download and serve a poster image from cache."""
    local = PosterCache.download(url)
    if local and os.path.exists(local):
        return FileResponse(local)
    raise HTTPException(status_code=404, detail="Poster not available")


# ── PWA files ────────────────────────────────────────────────────────────────
@_app.get("/manifest.json")
def manifest():
    path = os.path.join(APP_DIR, "manifest.json")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="manifest.json not found")
    return FileResponse(path, media_type="application/manifest+json")


@_app.get("/sw.js")
def service_worker():
    path = os.path.join(APP_DIR, "sw.js")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="sw.js not found")
    return FileResponse(path, media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/"})


@_app.get("/")
def index():
    path = os.path.join(static_dir, "index.html")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="index.html not found")
    return FileResponse(path)
