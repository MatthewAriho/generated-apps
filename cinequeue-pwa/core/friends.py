"""Letterboxd friends — storage, sync and overlap maths.

Scope is deliberately narrow, set by what Letterboxd actually serves:

  * `/{user}/watchlist/page/N/`  -> 200. This is the one thing that works.
  * `/{user}/following/`         -> 403 (Cloudflare). So friends are added by
                                    hand rather than discovered.
  * `/{user}/films/`             -> 403. So there's no watched history, and
                                    every overlap here is watchlist-based.

Verified against the live site, and corroborated by the deployed install whose
cached `lb_stats` is `{}` (a blocked profile page) beside a 227-film watchlist.

No database: one JSON file, mirroring MovieCache.
"""

import json
import os
import threading
from datetime import datetime, timedelta

from .letterboxd_client import LetterboxdClient, LetterboxdRateLimited
from .matching import index_by_slug, index_by_title, slug_of, title_key, same_film

# Two concurrent scrapes is the surest way to turn rate-limiting into a block.
_sync_lock = threading.Lock()

DEFAULT_MAX_WATCHLIST_PAGES = 7   # ~500 films at 72/page
DEFAULT_TTL_HOURS = 24


class FriendsCache:
    _path = None

    @classmethod
    def init(cls, data_dir):
        cls._path = os.path.join(data_dir, "cinequeue_friends.json")

    @classmethod
    def _empty(cls):
        return {"version": 1, "friends": {}, "saved_at": None, "rate_limited_until": None}

    @classmethod
    def load(cls):
        try:
            with open(cls._path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            return cls._empty()
        # Tolerate a partially-written or hand-edited file rather than blowing
        # up the whole app on load.
        if not isinstance(doc, dict) or not isinstance(doc.get("friends"), dict):
            return cls._empty()
        doc.setdefault("version", 1)
        doc.setdefault("rate_limited_until", None)
        return doc

    @classmethod
    def save(cls, doc):
        doc["saved_at"] = datetime.now().isoformat(timespec="seconds")
        tmp = f"{cls._path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
        os.replace(tmp, cls._path)   # atomic: never leave a half-written file
        return doc


# ── helpers ─────────────────────────────────────────────────────────────────

def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def is_stale(ts_iso, max_age_hours):
    if not ts_iso:
        return True
    try:
        return datetime.fromisoformat(ts_iso) < datetime.now() - timedelta(hours=max_age_hours)
    except ValueError:
        return True


def rate_limited(doc):
    """True while we're still in a back-off window."""
    until = doc.get("rate_limited_until")
    if not until:
        return False
    try:
        return datetime.fromisoformat(until) > datetime.now()
    except ValueError:
        return False


def set_rate_limited(doc, minutes=30):
    doc["rate_limited_until"] = (
        datetime.now() + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def blank_friend(username, display_name=None):
    return {
        "username": username,
        "display_name": display_name or username,
        "avatar_url": None,
        "watchlist": [],
        "watchlist_synced_at": None,
        "watchlist_truncated": False,
        "overlap_cached": {},
        "error": None,
    }


# ── sync ────────────────────────────────────────────────────────────────────

def sync_friend(username, doc, max_pages=DEFAULT_MAX_WATCHLIST_PAGES, log=None):
    """Fetch one friend's watchlist into `doc`. Returns the friend record.

    Takes the module lock so two syncs can't scrape concurrently. On a block,
    records the back-off on the whole document — not just this friend — because
    the limit is per-IP, not per-target.
    """
    def _log(msg, level="info"):
        if log:
            log(level, "friends", msg)

    friend = doc["friends"].setdefault(username, blank_friend(username))

    if not _sync_lock.acquire(blocking=False):
        friend["error"] = "Another sync is already running"
        return friend

    try:
        client = LetterboxdClient(username)
        movies, truncated = client._fetch_poster_pages(f"{username}/watchlist", max_pages)
        friend["watchlist"] = movies
        friend["watchlist_truncated"] = truncated
        friend["watchlist_synced_at"] = now_iso()
        friend["error"] = None
        _log(f"{username}: {len(movies)} watchlist films"
             + (" (truncated)" if truncated else ""))
    except LetterboxdRateLimited as e:
        set_rate_limited(doc)
        friend["error"] = "Letterboxd is rate-limiting us — try again later"
        _log(f"{username}: rate limited ({e})", "error")
    except Exception as e:  # noqa: BLE001 — surface it on the friend, don't crash the task
        friend["error"] = str(e)[:200]
        _log(f"{username}: {e}", "error")
    finally:
        _sync_lock.release()
    return friend


# ── overlaps ────────────────────────────────────────────────────────────────

def _match_lists(mine, theirs):
    """Intersect two Letterboxd lists.

    Prefers the film slug, which is exact and already distinguishes remakes.
    Falls back to normalised titles when either side has no slug — which is the
    case for any watchlist cached before slugs were retained, so this fallback
    is load-bearing on a real install, not a theoretical nicety.
    """
    mine_slugs = index_by_slug(mine)
    their_slugs = index_by_slug(theirs)
    hits, seen = [], set()

    if mine_slugs and their_slugs:
        for slug, movie in their_slugs.items():
            if slug in mine_slugs:
                hits.append(mine_slugs[slug] or movie)
                seen.add(slug)

    # Title fallback for anything the slug join couldn't cover.
    mine_titles = index_by_title(mine)
    for movie in theirs:
        if slug_of(movie) in seen:
            continue
        key = title_key(movie)
        if key and key in mine_titles:
            hits.append(mine_titles[key])
            seen.add(slug_of(movie) or key)
    return hits


def _match_against_library(library, theirs):
    """Plex library vs a Letterboxd list — title-only, since Plex has no slug.

    Lossy by nature: Letterboxd entries carry year 0, so the year guard in
    `same_film` can only help when both sides know a year.
    """
    lib_by_title = index_by_title(library)
    hits = []
    for movie in theirs:
        candidate = lib_by_title.get(title_key(movie))
        if candidate and same_film(candidate, movie):
            hits.append(candidate)
    return hits


def compute_overlaps(friend, plex_movies, my_watchlist):
    """All watchlist-derived overlaps for one friend.

    Every view here needs only watchlists — no watched history, which
    Letterboxd won't serve anyway.
    """
    theirs = friend.get("watchlist") or []

    both = _match_lists(my_watchlist, theirs)
    i_have = _match_against_library(plex_movies, theirs)

    # "Only on their list" — they want it, and it's neither on my watchlist nor
    # in my library. This is the discovery view.
    mine_slugs = index_by_slug(my_watchlist)
    mine_titles = index_by_title(my_watchlist)
    lib_titles = index_by_title(plex_movies)
    only_theirs = [
        m for m in theirs
        if (slug_of(m) not in mine_slugs)
        and (title_key(m) not in mine_titles)
        and (title_key(m) not in lib_titles)
    ]

    return {
        "both_watchlist":    {"label": "Both want to see", "movies": both,
                              "exact": True},
        "i_have_they_want":  {"label": "You have it, they want it", "movies": i_have,
                              "exact": False},
        "only_theirs":       {"label": "Only on their list", "movies": only_theirs,
                              "exact": True},
    }


def overlap_counts(overlaps):
    return {k: len(v["movies"]) for k, v in overlaps.items()}


def hydrate(movies, *pools):
    """Fill in poster/year/runtime from lists that have already been enriched.

    Friend watchlists are stored bare (title + slug) on purpose — enriching a
    whole watchlist would be hundreds of TMDB calls per friend. But if the same
    film is already in our Plex library or our own watchlist, we can borrow its
    metadata for free so the grid renders posters.
    """
    index = {}
    for pool in pools:
        for m in pool or []:
            if s := slug_of(m):
                index.setdefault(s, m)
            if k := title_key(m):
                index.setdefault(k, m)

    out = []
    for m in movies:
        rich = index.get(slug_of(m)) or index.get(title_key(m))
        if rich and rich is not m:
            merged = dict(m)
            for field in ("poster_url", "poster_color", "year", "runtime",
                          "genre", "director", "rating", "overview", "country"):
                empty = merged.get(field) in (None, "", 0, "Unknown", "?")
                if empty and rich.get(field) not in (None, "", 0):
                    merged[field] = rich[field]
            out.append(merged)
        else:
            out.append(m)
    return out
