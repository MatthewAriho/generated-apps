"""TMDB v3 client — the one place that talks to api.themoviedb.org.

Everything goes through `get`, so tests replace a single method and the rest of
the app never builds a TMDB URL by hand.
"""

import difflib
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

BASE = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/"

# A trailing "-2009" on a Letterboxd slug is usually a disambiguating year.
_SLUG_YEAR = re.compile(r"^(?P<base>.+?)[\s-]+(?P<year>(?:18|19|20)\d{2})$")


class TMDBError(Exception):
    """Something a person can act on; `str(e)` is shown in the app."""


class TMDB:
    def __init__(self, key, timeout=12):
        self.key = (key or "").strip()
        self.timeout = timeout

    def get(self, path, **params):
        headers = {"Accept": "application/json"}
        # TMDB hands out two credentials side by side. Accept whichever was
        # pasted: the short v3 key goes in the query, the long v4 token in a header.
        if len(self.key) > 60:
            headers["Authorization"] = f"Bearer {self.key}"
        else:
            params["api_key"] = self.key
        url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(url, headers=headers), timeout=self.timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise TMDBError("TMDB didn’t accept the key. Check it in Settings.") from None
            if e.code == 429:
                raise TMDBError("TMDB is busy. Try again in a minute.") from None
            raise TMDBError(f"TMDB returned an error ({e.code}).") from None
        except (OSError, ValueError):
            # `from None`: the original message can contain the URL, and with it the key.
            raise TMDBError("Couldn’t reach TMDB.") from None

    def search(self, title, year=None):
        params = {"query": title, "include_adult": "false"}
        if year:
            params["primary_release_year"] = year
        return self.get("/search/movie", **params).get("results") or []

    def details(self, tmdb_id):
        return self.get(f"/movie/{int(tmdb_id)}",
                        append_to_response="credits,keywords,recommendations")

    def discover(self, **params):
        params.setdefault("include_adult", "false")
        params.setdefault("primary_release_date.lte", date.today().isoformat())
        return self.get("/discover/movie", **params).get("results") or []


# ── matching a title to the right film ──────────────────────────────────────

def squash(title):
    """Letters and digits only. A slug drops apostrophes ("schindlers-list")
    where a title keeps them, so comparing with spaces intact misses."""
    text = unicodedata.normalize("NFKD", str(title or "")).casefold().replace("&", "and")
    return "".join(c for c in text if c.isalnum())


def result_year(r):
    try:
        return int((r.get("release_date") or "")[:4])
    except ValueError:
        return 0


def pick_match(results, title, year=None, near=True):
    """The search result that really is this film, or None.

    Never "the first hit": TMDB ranks by current popularity, which is how "Ida"
    became Romance of Ida and "Good Morning" became Good Morning, Vietnam. No
    match is better than a wrong poster.
    """
    want = squash(title)
    if not want:
        return None
    pool = [r for r in results
            if want in (squash(r.get("title")), squash(r.get("original_title")))]
    if not pool and near:
        pool = [r for r in results
                if difflib.SequenceMatcher(None, want, squash(r.get("title"))).ratio() >= 0.88]
    if year:
        pool = [r for r in pool if abs(result_year(r) - int(year)) <= 1]
    # Same title, several films: the well-known one is what a bare title means.
    return max(pool, key=lambda r: (r.get("vote_count") or 0), default=None)


def find_film(client, title, year=None):
    """Resolve a title to a TMDB search result."""
    if year:
        return (pick_match(client.search(title, year), title, year)
                or pick_match(client.search(title), title, year))
    results = client.search(title)
    hit = pick_match(results, title, near=False)
    if hit:
        return hit
    # Only now read a trailing number as a year, so "Wonder Woman 1984" and
    # "Blade Runner 2049" keep theirs while "Thirst 2009" finds Thirst (2009).
    m = _SLUG_YEAR.match(str(title or "").strip())
    if m and int(m["year"]) <= date.today().year + 2:
        return find_film(client, m["base"], int(m["year"]))
    return pick_match(results, title)
