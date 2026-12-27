"""TMDB enrichment and poster caching — fills metadata gaps in movie records."""

import hashlib
import os
import re
import ssl
import urllib.parse
import urllib.request

from .cache import MovieCache
from .matching import norm_title, same_film
from .settings import Settings
from .taste import features_from_tmdb, movie_from_features
from .tmdb_api import TMDB, TMDBError, find_film


_POSTER_HOSTS = ('tmdb.org', 'ltrbxd.com', 'letterboxd.com', 'gravatar.com')


def poster_allowed(url):
    """Only fetch pictures from places posters come from.

    urlopen also opens file:// paths, so without this the poster address could
    be used to read any file the app can, including its saved passwords.
    """
    u = urllib.parse.urlsplit(str(url or ''))
    if u.scheme not in ('http', 'https') or not u.hostname:
        return False
    if any(u.hostname == h or u.hostname.endswith('.' + h) for h in _POSTER_HOSTS):
        return True
    plex = urllib.parse.urlsplit(Settings.get('plex_url', ''))
    return bool(plex.netloc) and u.netloc == plex.netloc


class PosterCache:
    """Downloads poster images to local storage for caching."""

    _base_dir = None

    @classmethod
    def init(cls, base_dir=None):
        if base_dir is None:
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cls._base_dir = base_dir

    @classmethod
    def _dir(cls):
        if cls._base_dir is None:
            cls.init()
        d = os.path.join(cls._base_dir, 'cinequeue_posters')
        os.makedirs(d, exist_ok=True)
        return d

    @staticmethod
    def local_path_for_url(url):
        """Return a stable local filename for a remote URL."""
        name = re.sub(r'[^a-zA-Z0-9._-]', '_', url.split('/')[-1]) or 'poster.jpg'
        prefix = hashlib.md5(url.encode()).hexdigest()[:8]
        return f"{prefix}_{name}"

    @classmethod
    def local_path(cls, url):
        """Return the full local file path for a remote URL."""
        return os.path.join(cls._dir(), cls.local_path_for_url(url))

    @classmethod
    def download(cls, url, ctx=None):
        """Download url to local cache. Returns local path, or None on failure."""
        if not poster_allowed(url):
            return None
        path = cls.local_path(url)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
        try:
            if ctx is None:
                ctx = ssl._create_unverified_context()
            req = urllib.request.Request(url, headers={'User-Agent': 'CineQueue/1.0'})
            with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
                data = r.read()
            with open(path, 'wb') as f:
                f.write(data)
            return path
        except Exception:
            return None

    @classmethod
    def ensure(cls, movie, ctx=None):
        """Download poster for movie if not already cached. Sets local_poster key."""
        url = movie.get('poster_url')
        if not url:
            return
        if movie.get('local_poster') and os.path.exists(movie['local_poster']):
            return
        local = cls.download(url, ctx)
        if local:
            movie['local_poster'] = local


def is_bad_movie(m):
    """Return True if movie data looks too broken to display."""
    if not m.get('title') or len(m['title'].strip()) < 2:
        return True
    if m.get('runtime', 0) < 1:
        return True
    unknown = sum(1 for v in [m.get('genre'), m.get('director')]
                  if str(v).strip() in ('Unknown', '?', '', 'None'))
    return unknown >= 2


def find_intersection(plex_movies, lb_movies):
    """Tag each movie with on_plex / on_lb flags for intersection highlighting.

    Titles must agree after normalising (see matching.norm_title), and so must
    the TMDB id, or failing that the year, whenever both sides know it.
    Otherwise owning a remake marks the original as owned.
    """
    by_title = {}
    for m in plex_movies:
        m['on_plex'], m['on_lb'] = True, False
        by_title.setdefault(norm_title(m.get('title')), []).append(m)
    for m in lb_movies:
        m['on_lb'], m['on_plex'] = True, False
        for p in by_title.get(norm_title(m.get('title')), []):
            ids = m.get('tmdb_id'), p.get('tmdb_id')
            if ids[0] == ids[1] if all(ids) else same_film(m, p):
                m['on_plex'] = p['on_lb'] = True


def needs_match(m):
    """A Letterboxd film not yet tied to an exact TMDB film.

    Includes films filled in by the old first-result search, which is how some
    ended up with another film's poster and year.
    """
    return m.get('source') == 'letterboxd' and not m.get('tmdb_id') and not m.get('tmdb_miss')


def enrich_movies(movies, api_key):
    """Fill in poster, runtime, genre, director, country and year from TMDB.

    Raises TMDBError when TMDB as a whole is unusable (bad key, offline).
    """
    client = TMDB(api_key)
    failures = 0
    for m in movies:
        try:
            _enrich_one(client, m)
            failures = 0
        except TMDBError:
            # One odd film shouldn't stop the rest; three in a row is TMDB itself.
            failures += 1
            if failures >= 3:
                raise


def _enrich_one(client, m):
    blank = [f for f in ('poster_url', 'runtime', 'genre', 'director', 'year', 'overview')
             if m.get(f) in MovieCache._EMPTY_VALS]
    if not blank and not needs_match(m):
        PosterCache.ensure(m)
        return
    if m.get('tmdb_id'):
        tmdb_id = m['tmdb_id']
    else:
        # A Letterboxd title comes from a slug, so the year may be inside it.
        # A cached year may belong to a wrong match: ignore it and start over.
        slug = (m.get('lb_slug') or '').replace('-', ' ')
        hit = find_film(client, slug or m['title'],
                        None if needs_match(m) else m.get('year') or None)
        if not hit:
            m['tmdb_miss'] = True
            return
        tmdb_id = hit['id']
    f = features_from_tmdb(client.details(tmdb_id))
    info = movie_from_features(f)
    exact = m.get('source') == 'letterboxd'
    for field in ('title', 'year', 'poster_url', 'runtime', 'genre', 'director',
                  'country', 'overview', 'rating'):
        if info[field] and (exact or m.get(field) in MovieCache._EMPTY_VALS):
            m[field] = info[field]
    m['tmdb_id'] = tmdb_id
    m.pop('local_poster', None)
    PosterCache.ensure(m)
