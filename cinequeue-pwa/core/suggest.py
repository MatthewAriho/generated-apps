"""The Suggest deck: new films from TMDB, ordered by your taste.

Two stages, because the slow part is the network and the fast part is maths:

  * `refresh` (background) — learn from the library, ask TMDB for candidates
    around it, and fetch their details into a cache on disk.
  * `deck` (every request) — re-score that pool against everything you've done
    so far, so each swipe shapes the very next cards without a TMDB call.
"""

import os
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import taste
from .decisions import Decisions, film_key, film_keys
from .matching import norm_title, year_of
from .store import read_json, write_json
from .tmdb_api import TMDB, TMDBError, find_film

MAX_CACHE = 1500        # films with details kept on disk (a few MB)
POOL_SIZE = 140         # candidates given full details per refresh
LOW_WATER = 25          # refresh again when fewer unseen candidates remain
SWIPES_PER_REFRESH = 25
RETRY_AFTER = 300       # seconds to wait after a failed refresh
OWNED_EVERY = 6         # one card in six is an unwatched film you already have
SURPRISE_EVERY = 7      # one in seven comes from further down the list


class Suggester:
    def __init__(self):
        self._path = None
        self._films = {}          # str(tmdb_id) -> features
        self._pool = []           # tmdb ids that are candidates
        self._built_at_swipes = 0
        self._failed_at = 0.0
        self._busy = threading.Lock()
        self.error = ""
        self._remaining = 0
        self._built_at = 0.0

    # ── storage ─────────────────────────────────────────────────────────────
    def init(self, data_dir):
        self._path = os.path.join(data_dir, "cinequeue_taste.json")
        data = read_json(self._path, {})
        self._films = data.get("films") or {}
        self._pool = data.get("pool") or []
        self._built_at_swipes = data.get("swipes") or 0
        self.error, self._failed_at = "", 0.0

    def _save(self, keep):
        """Drop the oldest details first, but never ones still in use."""
        extra = [k for k in self._films if k not in keep]
        for k in extra[:max(0, len(self._films) - MAX_CACHE)]:
            self._films.pop(k, None)
        if self._path:
            write_json(self._path, {"films": self._films, "pool": self._pool,
                                    "swipes": self._built_at_swipes})

    # ── evidence ────────────────────────────────────────────────────────────
    def _feat(self, movie):
        return (self._films.get(str(movie.get("tmdb_id") or ""))
                or taste.features_from_movie(movie))

    def _profile(self, library, watchlist, decided):
        seeds, swiped = [], Decisions.index()
        for m in library:
            if m.get("watched") and not film_keys(m) & swiped.keys():
                seeds.append((self._feat(m), taste.watched_weight(m)))
        for m in watchlist:
            if not film_keys(m) & swiped.keys():
                seeds.append((self._feat(m), taste.WATCHLIST_WEIGHT))
        for d in decided.values():
            seeds.append((self._feat(d["movie"]), taste.DECISION_WEIGHT[d["action"]]))
        return taste.Profile(seeds)

    @staticmethod
    def _known(library, watchlist, decided):
        """Everything that must never be suggested as new."""
        films = [*library, *watchlist, *(d["movie"] for d in decided.values())]
        ids = {m["tmdb_id"] for m in films if m.get("tmdb_id")}
        # Films without an id yet still have to be recognised by name.
        names = {(norm_title(m.get("title")), year_of(m)) for m in films if not m.get("tmdb_id")}
        return ids, names

    @staticmethod
    def _is_known(fid, title, year, known):
        ids, names = known
        name = norm_title(title)
        return fid in ids or any((name, y) in names for y in (0, year - 1, year, year + 1))

    # ── deck ────────────────────────────────────────────────────────────────
    def deck(self, library, watchlist, n=10, holding=()):
        """The next cards. `holding` are keys the app already has on screen."""
        decided = Decisions.all()
        skip = set(holding) | Decisions.index().keys()
        profile = self._profile(library, watchlist, decided)
        known = self._known(library, watchlist, decided)

        fresh = []
        for fid in self._pool:
            f = self._films.get(str(fid))
            if (f and f"t{fid}" not in skip
                    and not self._is_known(fid, f["title"], f["year"], known)):
                fresh.append((profile.score(f), f))
        fresh.sort(key=lambda sf: -sf[0])

        owned = [(profile.score(f), f, m) for m in library
                 if not m.get("watched") and not m.get("in_progress")
                 and not film_keys(m) & skip and (m.get("runtime") or 0) > 0
                 for f in [self._feat(m)]]
        owned.sort(key=lambda sfm: -sfm[0])

        recent = [self._feat(d["movie"]) for d in
                  sorted(decided.values(), key=lambda d: d.get("at", ""))[-4:]]
        picks = taste.arrange(fresh, n, recent)
        late = [f for _, f in fresh[40:120] if f not in picks]

        start, cards = len(decided) + len(holding), []
        for i in range(start, start + n):
            if owned and (not picks or i % OWNED_EVERY == OWNED_EVERY - 1):
                cards.append(self._owned_card(*owned.pop(0)[1:]))
            elif late and i % SURPRISE_EVERY == SURPRISE_EVERY - 1:
                cards.append(taste.movie_from_features(late.pop(random.randrange(len(late)))))
            elif picks:
                cards.append(taste.movie_from_features(picks.pop(0)))
        for c in cards:
            c["key"] = film_key(c)
        self._remaining = len(fresh)
        return cards

    @staticmethod
    def _owned_card(f, m):
        card = taste.movie_from_features(f, "plex") if f.get("poster") else {
            **{k: m.get(k) for k in ("tmdb_id", "title", "year", "genre", "director", "country",
                                     "runtime", "rating", "overview", "poster_url")},
            "genres": [m["genre"]] if m.get("genre") not in ("Unknown", None) else [],
            "cast": [], "poster_large": "", "source": "plex"}
        # Keep the library's own identity, so a swipe is recognised next time.
        return {**card, "title": m["title"], "year": m.get("year"), "tmdb_id": m.get("tmdb_id"),
                "on_plex": True}

    def film(self, key):
        """A pool film by key, so the server never trusts details sent to it."""
        f = self._films.get(key[1:]) if key.startswith("t") else None
        return taste.movie_from_features(f) if f else None

    # ── refresh ─────────────────────────────────────────────────────────────
    @property
    def building(self):
        return self._busy.locked()

    @property
    def first_run(self):
        """Nothing gathered yet, and no reason to think it won't be."""
        return not self._pool and not self.error

    def needs_refresh(self):
        # A small pool can stay small, so don't rebuild on every request either.
        if self.building or time.time() - max(self._failed_at, self._built_at) < RETRY_AFTER:
            return False
        return (self._remaining < LOW_WATER
                or len(Decisions.all()) - self._built_at_swipes >= SWIPES_PER_REFRESH)

    def refresh(self, library, watchlist, key, log=None, on_ids=None):
        """Rebuild the candidate pool. Returns False if one is already running."""
        if not self._busy.acquire(blocking=False):
            return False
        try:
            self._refresh(library, watchlist, TMDB(key), on_ids)
            self.error, self._failed_at = "", 0.0
            if log:
                log("info", "suggest", f"{len(self._pool)} films ready")
        except TMDBError as e:
            self.error, self._failed_at = str(e), time.time()
            if log:
                log("error", "suggest", str(e))
        except Exception as e:  # noqa: BLE001 — a background task has nobody to raise to
            self.error, self._failed_at = "Couldn’t put suggestions together.", time.time()
            if log:
                log("error", "suggest", f"{type(e).__name__}: {e}")
        finally:
            self._busy.release()
        return True

    def _refresh(self, library, watchlist, client, on_ids):
        client.get("/configuration")            # fail fast on a bad key
        with ThreadPoolExecutor(5) as pool:
            films = [*library, *watchlist]
            unresolved = [m for m in films if not m.get("tmdb_id") and not m.get("tmdb_miss")]
            # list(), because any() alone would stop early and cancel the rest.
            if any(list(pool.map(lambda m: self._resolve(client, m), unresolved))) and on_ids:
                on_ids()

            decided = Decisions.all()
            seeds = [m for m in films if m.get("watched")] + list(watchlist) + [
                d["movie"] for d in decided.values()]
            self._fetch(pool, client, [m.get("tmdb_id") for m in seeds])

            profile = self._profile(library, watchlist, decided)
            known = self._known(library, watchlist, decided)
            stubs, hits = self._candidates(pool, client, profile)
            shortlist = sorted(
                (s for s in stubs.values()
                 if not self._is_known(s["id"], s.get("title"), taste._year(s.get("release_date")),
                                       known)),
                key=lambda s: -self._first_look(s, hits, profile))[:POOL_SIZE]
            self._fetch(pool, client, [s["id"] for s in shortlist])
            # Unwatched library films need details too, for their one-in-six card.
            self._fetch(pool, client, [m.get("tmdb_id") for m in library
                                       if not m.get("watched")][:150])

        self._pool = [s["id"] for s in shortlist
                      if (f := self._films.get(str(s["id"]))) and self._presentable(f)]
        self._built_at_swipes = len(decided)
        self._remaining = len(self._pool)
        self._built_at = time.time()
        self._save({str(i) for i in self._pool} | {str(m.get("tmdb_id")) for m in seeds})

    @staticmethod
    def _presentable(f):
        return bool(f["poster"] and f["overview"] and f["runtime"] >= 40 and not f["adult"])

    @staticmethod
    def _resolve(client, m):
        try:
            hit = find_film(client, m.get("title"), year_of(m) or None)
        except TMDBError:
            return False
        if hit:
            m["tmdb_id"] = hit["id"]
        else:
            m["tmdb_miss"] = True               # don't search for it every time
        return True

    def _fetch(self, pool, client, ids):
        def one(i):
            try:
                return taste.features_from_tmdb(client.details(i))
            except (TMDBError, KeyError, TypeError):
                return None                     # one missing film isn't a failure
        wanted = {i for i in ids if i and str(i) not in self._films}
        for f in pool.map(one, wanted):
            if f:
                self._films[str(f["id"])] = f

    def _candidates(self, pool, client, profile):
        """Films near your taste, from several directions at once."""
        votes, by_score = {"vote_count.gte": 80}, {"sort_by": "vote_average.desc"}
        asks = [{"with_crew": p} for p in profile.top("directors", 6)]
        asks += [{"with_cast": p} for p in profile.top("cast", 6)]
        asks += [{"with_keywords": k} for k in profile.top("keywords", 8)]
        asks += [{"with_genres": n[0], "with_keywords": n[2]}
                 for n in profile.top("niches", 12) if len(n) == 3 and n[1] == "k"]
        asks += [{"with_origin_country": n[0], "primary_release_date.gte": f"{n[1]}-01-01",
                  "primary_release_date.lte": min(f"{n[1] + 9}-12-31", date.today().isoformat())}
                 for n in profile.top("niches", 12) if len(n) == 2]
        asks += [{"with_genres": g, "vote_count.gte": 400} for g in profile.top("genres", 3)]
        if not asks:
            asks = [{"vote_count.gte": 1500}]   # nothing learned yet: well-liked films

        def ask(q):
            try:
                return client.discover(**{**votes, **by_score, **q})
            except TMDBError:
                return []

        stubs, hits = {}, Counter()
        for rows in pool.map(ask, asks):
            for s in rows:
                if s.get("id"):
                    stubs[s["id"]] = s
                    hits[s["id"]] += 1
        # Recommendations attached to films you liked. Ids only, so look them up.
        near = sorted(profile.recs, key=profile.recs.get, reverse=True)[:90]
        self._fetch(pool, client, near)
        for i in near:
            if f := self._films.get(str(i)):
                stubs[i] = {"id": i, "title": f["title"], "release_date": f["date"],
                            "genre_ids": [g[0] for g in f["genres"]],
                            "vote_average": f["score"], "vote_count": f["votes"]}
        return stubs, hits

    def _first_look(self, s, hits, profile):
        """Cheap ordering that decides which candidates are worth a request."""
        if f := self._films.get(str(s["id"])):
            return profile.score(f) + .08 * hits[s["id"]]
        genres = profile.affinity.get("genres", {})
        g = [genres.get(i, 0) for i in s.get("genre_ids") or []]
        return (.08 * hits[s["id"]] + taste.WEIGHTS["genres"] * (sum(g) / len(g) if g else 0)
                + .5 * taste.QUALITY_WEIGHT * taste.quality(
                    {"score": s.get("vote_average"), "votes": s.get("vote_count")}))
