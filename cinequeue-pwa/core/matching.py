"""Title normalisation for matching the same film across sources.

Films arrive from three places that agree on nothing:

  * Plex        — real titles, real years
  * Letterboxd  — titles reconstructed from a URL slug, year always 0
  * TMDB        — canonical titles

Letterboxd is the awkward one: `fetch_watchlist` builds its title with
`slug.replace('-', ' ').title()`, so "wall-e" arrives as "Wall E" and
"the-thing-1982" as "The Thing 1982". Comparing those to Plex titles with a
plain `.lower().strip()` (what find_intersection used to do) misses a lot.

Where both sides are Letterboxd, prefer the film SLUG instead — it's exact and
already distinguishes remakes. These helpers are for the lossy case only:
anything involving Plex, which has no slug.
"""

import re
import unicodedata

# Leading articles are dropped so "The Batman" and "Batman" collide. That's a
# deliberate over-match: for this app a false positive ("you also have this")
# is cheaper than silently missing an overlap.
_LEADING_ARTICLES = ("the ", "a ", "an ")

_TRAILING_YEAR = re.compile(r"\s*\((\d{4})\)\s*$")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def norm_title(title):
    """Normalise a film title for comparison.

    Casefolds, strips accents, turns '&' into 'and', drops punctuation, removes
    a leading article and any trailing "(YYYY)".
    """
    if not title:
        return ""
    text = str(title)
    text = _TRAILING_YEAR.sub("", text)
    # Decompose accents then drop the combining marks: "Caché" -> "cache".
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.casefold()
    text = text.replace("&", " and ")
    text = _NON_ALNUM.sub(" ", text).strip()
    for article in _LEADING_ARTICLES:
        if text.startswith(article):
            text = text[len(article):]
            break
    return " ".join(text.split())


def title_key(movie):
    """Normalised key for a movie dict."""
    return norm_title(movie.get("title"))


def year_of(movie):
    try:
        return int(movie.get("year") or 0)
    except (TypeError, ValueError):
        return 0


def same_film(a, b):
    """True when two movie dicts look like the same film.

    Titles must normalise equal. Years are only used when BOTH sides know one —
    Letterboxd entries always report 0, so requiring a year match would reject
    every Plex-to-Letterboxd pair. A one-year tolerance absorbs the usual
    festival-vs-release disagreement.
    """
    if norm_title(a.get("title")) != norm_title(b.get("title")):
        return False
    ya, yb = year_of(a), year_of(b)
    if ya and yb:
        return abs(ya - yb) <= 1
    return True


def slug_of(movie):
    """Letterboxd slug, when the record came from Letterboxd."""
    return (movie.get("lb_slug") or "").strip().lower()


def index_by_slug(movies):
    return {s: m for m in movies if (s := slug_of(m))}


def index_by_title(movies):
    """Normalised-title index. Later entries win, which is fine — duplicates are
    the same film by definition."""
    return {k: m for m in movies if (k := title_key(m))}


class Finder:
    """Look films up in a list by TMDB id, else by title and year.

    Indexed once, because comparing every film with every other one by hand is
    far too slow on the NAS for a library of a couple of thousand.
    """

    def __init__(self, movies):
        self._ids, self._titles = {}, {}
        for m in movies:
            if m.get("tmdb_id"):
                self._ids.setdefault(m["tmdb_id"], m)
            self._titles.setdefault(title_key(m), []).append(m)

    def find(self, film):
        if film.get("tmdb_id") in self._ids:
            return self._ids[film["tmdb_id"]]
        for m in self._titles.get(title_key(film), []):
            if m.get("tmdb_id") and film.get("tmdb_id"):
                continue                    # both known, and they differ
            if same_film(m, film):
                return m
        return None
