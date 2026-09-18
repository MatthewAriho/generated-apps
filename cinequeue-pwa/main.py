"""
CineQueue PWA — FastAPI backend
All business logic lives in core/; this file wires endpoints.
"""

import os
import random
import re
import threading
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
from core.constants import MOCK_PLEX, MOCK_LB, MOCK_WATCHED, FLAG
from core.plex_client import PlexClient
from core.letterboxd_client import LetterboxdClient
from core.friends import (
    FriendsCache, blank_friend, compute_overlaps, hydrate, is_stale,
    overlap_counts, rate_limited, sync_friend,
    DEFAULT_MAX_WATCHLIST_PAGES, DEFAULT_TTL_HOURS,
)
from core.synology_client import SynologyClient, nas_ip_from_plex_url
from core.radarr_activity import (
    build_activity, explain_radarr_error, filter_activity, sort_activity,
    summarise,
)
from core.radarr_client import RadarrClient
from core.qbit_client import QBitClient
from core.download_queue import DownloadQueue, get_queue
from core.tmdb import PosterCache, enrich_movies, is_bad_movie, find_intersection

# ── In-memory state ──────────────────────────────────────────────────────────
_plex_movies = []
_lb_movies = []
_lb_stats = {}
_friends = {}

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

DATA_DIR = os.path.dirname(os.path.abspath(__file__))


def _init_state():
    """Load settings, caches, and download queue from disk."""
    global _plex_movies, _lb_movies, _lb_stats, _friends
    Settings.init(DATA_DIR)
    Settings.load()
    MovieCache.init(DATA_DIR)
    FriendsCache.init(DATA_DIR)
    PosterCache.init(DATA_DIR)
    DownloadQueue.load()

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
    yield


_PREFIX = "/cinequeue"

_app = FastAPI(title="CineQueue", version="1.0.0", lifespan=lifespan)

# Static files will be served from /static/
static_dir = os.path.join(DATA_DIR, "static")
os.makedirs(static_dir, exist_ok=True)
_app.mount("/static", StaticFiles(directory=static_dir), name="static")


class StripPrefixMiddleware:
    """ASGI middleware that strips a path prefix before dispatching."""
    def __init__(self, app, prefix: str):
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            if path.startswith(self.prefix):
                scope = dict(scope)
                scope["path"] = path[len(self.prefix):] or "/"
                scope["root_path"] = scope.get("root_path", "") + self.prefix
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


# ── Health ───────────────────────────────────────────────────────────────────
@_app.get("/healthz")
def healthz():
    return {"status": "ok", "timestamp": datetime.now().isoformat()}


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
        path = os.path.join(DATA_DIR, "static", "app.js")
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
        if 'password' in key or 'token' in key or 'api_key' in key:
            if data[key]:
                data[key] = "***"
    return data


@_app.put("/api/settings")
def update_settings(body: SettingsUpdate):
    """Update settings. Only non-None fields are written."""
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    ok = Settings.save(updates)
    return {"ok": ok}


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


def _is_watched(m):
    """True when Plex reports the film as watched.

    Cached libraries synced before watched-tracking existed have no flag at
    all — those are treated as unwatched rather than hidden, so an old cache
    can never silently empty the Watch screen.
    """
    return bool(m.get("watched"))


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


# ── Sync / Refresh ───────────────────────────────────────────────────────────
def _do_sync():
    """Background: fetch fresh data from Plex + Letterboxd, enrich, cache."""
    global _plex_movies, _lb_movies, _lb_stats, _friends

    plex_url = Settings.get('plex_url')
    plex_token = Settings.get('plex_token')
    lb_user = Settings.get('lb_username')
    tmdb_key = Settings.get('tmdb_key')

    slog("info", "sync", f"Starting sync (plex={'yes' if plex_url else 'no'}, lb={'yes' if lb_user else 'no'})")
    new_plex, new_lb = [], []

    if plex_url and plex_token:
        try:
            fresh = PlexClient(plex_url, plex_token).fetch_movies()
            merged, new = MovieCache.merge(_plex_movies, fresh)
            _plex_movies = merged
            new_plex = new
            slog("info", "sync", f"Plex: {len(fresh)} fetched, {len(new)} new")
        except Exception as e:
            slog("error", "sync", f"Plex fetch failed: {e}", detail=traceback.format_exc())

    if lb_user:
        try:
            fresh = LetterboxdClient(lb_user).fetch_watchlist()
            merged, new = MovieCache.merge(_lb_movies, fresh)
            _lb_movies = merged
            new_lb = new
            slog("info", "sync", f"Letterboxd: {len(fresh)} fetched, {len(new)} new")
        except Exception as e:
            slog("error", "sync", f"Letterboxd watchlist failed: {e}", detail=traceback.format_exc())
        try:
            _lb_stats.update(LetterboxdClient(lb_user).fetch_stats())
        except Exception as e:
            slog("error", "sync", f"Letterboxd stats failed: {e}", detail=traceback.format_exc())

    find_intersection(_plex_movies, _lb_movies)

    all_new = new_plex + new_lb
    if tmdb_key and all_new:
        enrich_movies(all_new, tmdb_key)
        _plex_movies = [m for m in _plex_movies if not is_bad_movie(m)]
        _lb_movies = [m for m in _lb_movies if not is_bad_movie(m)]

    MovieCache.save(_plex_movies, _lb_movies, _lb_stats)
    slog("info", "sync", f"Sync complete: {len(_plex_movies)} plex, {len(_lb_movies)} lb movies")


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
    """Compute and return all analytics data."""
    current_year = str(datetime.now().year)
    watchlist_titles = {m['title'] for m in _lb_movies + _plex_movies}

    total_w = len(MOCK_WATCHED)
    total_uw = len(_plex_movies) + len(_lb_movies)
    total = total_w + total_uw

    from_watchlist_this_year = sum(
        1 for e in MOCK_WATCHED
        if e.get('date', '').startswith(current_year)
        and e['title'] in watchlist_titles)
    added_watchlist_this_year = sum(
        1 for m in _lb_movies + _plex_movies
        if (m.get('lb_added') or m.get('plex_added', '')).startswith(current_year))
    watched_outside_watchlist = sum(
        1 for e in MOCK_WATCHED if e['title'] not in watchlist_titles)

    on_both = sum(1 for m in _plex_movies if m.get('on_lb'))

    # Genre breakdown
    genres = {}
    for m in _plex_movies + _lb_movies:
        g = m.get('genre', 'Other')
        genres[g] = genres.get(g, 0) + 1

    # Country breakdown
    countries = {}
    for m in _plex_movies + _lb_movies:
        c = m.get('country', '?')
        countries[c] = countries.get(c, 0) + 1

    # Watch days
    day_counts = {}
    for entry in MOCK_WATCHED:
        try:
            day = datetime.strptime(entry['date'], '%Y-%m-%d').strftime('%A')
            day_counts[day] = day_counts.get(day, 0) + 1
        except Exception:
            pass

    # Averages
    ratings = [m['rating'] for m in _plex_movies + _lb_movies if m.get('rating')]
    avg_rating = round(sum(ratings) / len(ratings), 1) if ratings else 0
    runtimes = [m.get('runtime', 0) for m in _plex_movies + _lb_movies if m.get('runtime')]
    avg_runtime = sum(runtimes) // len(runtimes) if runtimes else 0

    # Watch progress
    lb_watchlist_total = len(_lb_movies)
    lb_watched_count = _lb_stats.get('total_films', total_w)
    lb_pct = int(lb_watched_count / (lb_watched_count + lb_watchlist_total) * 100) \
        if (lb_watched_count + lb_watchlist_total) else 0

    plex_total = len(_plex_movies)
    plex_watched = sum(1 for e in MOCK_WATCHED
                       if any(m['title'] == e['title'] for m in _plex_movies))
    plex_pct = int(plex_watched / (plex_watched + plex_total) * 100) \
        if (plex_watched + plex_total) else 0

    agg_pct = int(total_w / total * 100) if total else 0

    return {
        "summary": {
            "lb_total_watched": _lb_stats.get('total_films'),
            "lb_watched_this_year": _lb_stats.get('watched_this_year'),
            "plex_count": len(_plex_movies),
            "on_both": on_both,
        },
        "this_year": {
            "year": current_year,
            "from_watchlist": from_watchlist_this_year,
            "added_to_watchlist": added_watchlist_this_year,
            "watched_outside": watched_outside_watchlist,
        },
        "progress": {
            "letterboxd_pct": lb_pct,
            "plex_pct": plex_pct,
            "aggregated_pct": agg_pct,
            "overlap": on_both,
        },
        "genres": sorted(genres.items(), key=lambda x: -x[1]),
        "countries": sorted(countries.items(), key=lambda x: -x[1]),
        "watch_days": sorted(day_counts.items(), key=lambda x: -x[1])[:5],
        "avg_rating": avg_rating,
        "avg_runtime": avg_runtime,
    }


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


@_app.post("/api/downloads/poll")
def poll_downloads(background_tasks: BackgroundTasks):
    """Poll Radarr + qBittorrent for progress on active downloads."""
    background_tasks.add_task(DownloadQueue.poll_progress)
    return {"status": "polling"}


@_app.get("/api/radarr/activity")
def radarr_activity(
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

    client = RadarrClient(url, key)
    errors, queue_records, history_records = [], [], []
    try:
        queue_records = client.full_queue()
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
    items = build_activity(queue_records, history_records, get_queue())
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
    path = os.path.join(DATA_DIR, "manifest.json")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="manifest.json not found")
    return FileResponse(path, media_type="application/manifest+json")


@_app.get("/sw.js")
def service_worker():
    path = os.path.join(DATA_DIR, "sw.js")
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
