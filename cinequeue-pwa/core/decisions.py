"""What you decided on Suggest: watchlist, passed, or already seen.

One record per film. The watchlist is simply every "yes". Each record keeps
the TMDB id, title and year, which is all a download needs, so "swipe to
download" can be added later without touching stored data.
"""

import os
import threading
from datetime import datetime

from .matching import norm_title, year_of
from .store import read_json, write_json

ACTIONS = ("yes", "no", "seen")
KEEP = ("tmdb_id", "title", "year", "genre", "director", "country", "runtime",
        "rating", "overview", "poster_url", "poster_large", "source")


def film_key(movie):
    """Stable identity: the TMDB id when known, else title and year."""
    if movie.get("tmdb_id"):
        return f"t{movie['tmdb_id']}"
    return f"n{norm_title(movie.get('title'))}|{year_of(movie) or ''}"


def film_keys(movie):
    """Every key this film may have been stored under. A library film gains its
    TMDB id later, and an earlier decision about it must still be found."""
    return {film_key(movie), film_key({**movie, "tmdb_id": None})}


class Decisions:
    _path = None
    _data = {}
    _index = None                   # any key -> action, rebuilt after a change
    _lock = threading.RLock()

    @classmethod
    def init(cls, data_dir):
        cls._path = os.path.join(data_dir, "cinequeue_decisions.json")
        cls._data = read_json(cls._path, {})
        cls._index = None

    @classmethod
    def index(cls):
        with cls._lock:
            if cls._index is None:
                cls._index = {k: d["action"] for d in cls._data.values()
                              for k in film_keys(d["movie"])}
            return cls._index

    @classmethod
    def action_for(cls, movie):
        index = cls.index()
        return next((index[k] for k in film_keys(movie) if k in index), None)

    @classmethod
    def all(cls):
        with cls._lock:
            return dict(cls._data)

    @classmethod
    def record(cls, movie, action):
        if action not in ACTIONS:
            raise ValueError(f"unknown action: {action}")
        key = film_key(movie)
        with cls._lock:
            previous, cls._index = cls._data.get(key), None
            cls._data[key] = {
                "action": action,
                "at": datetime.now().isoformat(timespec="seconds"),
                "movie": {k: movie[k] for k in KEEP if movie.get(k) not in (None, "")},
            }
            try:
                cls._save()
            except OSError:
                # Memory must not claim something the disk doesn't have.
                if previous is None:
                    cls._data.pop(key, None)
                else:
                    cls._data[key] = previous
                raise
        return key

    @classmethod
    def forget(cls, key):
        with cls._lock:
            gone, cls._index = cls._data.pop(key, None), None
            if gone:
                cls._save()
        return gone

    @classmethod
    def watchlist(cls):
        """Newest first."""
        rows = [(k, d) for k, d in cls.all().items() if d.get("action") == "yes"]
        rows.sort(key=lambda kd: kd[1].get("at", ""), reverse=True)
        return [{**d["movie"], "key": k, "saved_at": d.get("at", "")} for k, d in rows]

    @classmethod
    def _save(cls):
        if cls._path:
            write_json(cls._path, cls._data)
