"""Movie cache — persists movie data across launches to avoid re-fetching."""

import json
import os
from datetime import datetime

from .store import write_json


class MovieCache:
    _path = None
    _TMDB_FIELDS = ('poster_url', 'poster_color', 'director', 'runtime',
                    'genre', 'country', 'year', 'overview', 'rating',
                    'tmdb_id', 'tmdb_miss')
    _EMPTY_VALS = (None, '', 'Unknown', '?', 0)

    @classmethod
    def init(cls, config_dir=None):
        if config_dir is None:
            config_dir = os.path.expanduser('~')
        cls._path = os.path.join(config_dir, 'cinequeue_movies.json')

    @classmethod
    def _file(cls):
        if cls._path is None:
            cls.init()
        return cls._path

    @classmethod
    def load(cls):
        """Returns (plex_movies, lb_movies, lb_stats). Empty lists if no cache."""
        try:
            f = cls._file()
            if os.path.exists(f):
                with open(f) as fp:
                    d = json.load(fp)
                plex = d.get('plex', [])
                lb = d.get('lb', [])
                stats = d.get('lb_stats', {})
                if plex or lb:
                    return plex, lb, stats
        except Exception:
            pass
        return [], [], {}

    @classmethod
    def save(cls, plex_movies, lb_movies, lb_stats):
        try:
            write_json(cls._file(), {
                'plex': plex_movies,
                'lb': lb_movies,
                'lb_stats': lb_stats,
                'saved_at': datetime.now().isoformat(),
            })
        except Exception:
            pass

    @classmethod
    def merge(cls, cached, fresh):
        """Merge fresh API results into cached list.
        Returns (merged, new_only).
        TMDB enrichment from cache is preserved for existing movies."""
        def _key(m):
            # The slug is exact. Without one, title AND year: on title alone,
            # Dune (2021) picked up the director and poster of Dune (1984).
            if m.get('lb_slug'):
                return m['lb_slug']
            return m['title'].lower().strip(), m.get('year') or 0
        cached_map = {_key(m): m for m in cached}

        merged, new = [], []
        for m in fresh:
            k = _key(m)
            if k in cached_map:
                old = cached_map[k]
                updated = dict(m)
                for field in cls._TMDB_FIELDS:
                    if updated.get(field) in cls._EMPTY_VALS and \
                            old.get(field) not in cls._EMPTY_VALS:
                        updated[field] = old[field]
                # Once matched, the real title replaces the one rebuilt from a
                # slug ("Wall E"), so keep it rather than the fresh guess.
                if m.get('lb_slug') and old.get('tmdb_id'):
                    updated['title'], updated['year'] = old['title'], old['year']
                merged.append(updated)
            else:
                merged.append(m)
                new.append(m)
        return merged, new
