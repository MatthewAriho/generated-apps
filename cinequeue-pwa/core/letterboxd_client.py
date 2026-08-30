"""Letterboxd scraper — watchlist, watched films, following, profile stats.

Letterboxd has no public API, so this parses public HTML. Two consequences shape
the design:

1. **Every request goes through `_get`.** It is the only place that touches the
   network, which makes it the one place to enforce a politeness delay and the
   one thing tests need to monkeypatch. Nothing else in this module may call
   urllib directly.
2. **Scraping can get you rate-limited or blocked.** `_get` raises
   `LetterboxdRateLimited` on 429/403 so callers can stop immediately instead of
   hammering a site that has already said no.
"""

import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

from .constants import CARD

_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
       '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')

REQUEST_TIMEOUT = 20

# Minimum gap between requests, enforced across the whole process — not per
# client — because several friends syncing in sequence is still one IP.
PAGE_DELAY_SECS = 1.0

# Letterboxd poster grids hold 72 films per page.
POSTERS_PER_PAGE = 72

_last_request_at = 0.0
_request_lock = threading.Lock()


def _has_next_page(html, path, next_page):
    """Is there a link to `next_page` for this path?

    Case-insensitive on purpose. Letterboxd emits the username lowercased in
    hrefs ("/mcmatt7/watchlist/page/2/") regardless of how it's typed in
    settings ("Mcmatt7"), so a case-sensitive check silently stops after page 1
    — which truncated a 227-film watchlist to 28.
    """
    if not html:
        return False
    return f"/{path}/page/{next_page}/".lower() in html.lower()


class LetterboxdRateLimited(Exception):
    """Letterboxd answered 429/403 — back off rather than retrying."""


class LetterboxdClient:
    def __init__(self, username):
        self.username = str(username or '').lstrip('@').strip()
        self._ctx = ssl._create_unverified_context()

    # ── networking ──────────────────────────────────────────────────────────

    def _get(self, url):
        """Fetch a page as text. Returns None for 404 (end of pagination).

        The only network call in this module.
        """
        global _last_request_at
        with _request_lock:
            wait = PAGE_DELAY_SECS - (time.monotonic() - _last_request_at)
            if wait > 0:
                time.sleep(wait)
            _last_request_at = time.monotonic()

        req = urllib.request.Request(url, headers={'User-Agent': _UA})
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT, context=self._ctx) as r:
                return r.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (403, 429):
                raise LetterboxdRateLimited(
                    f"Letterboxd returned {e.code} for {url} — backing off") from e
            raise

    # ── parsing ─────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_poster_slugs(html):
        """Film slugs from a poster grid, in document order."""
        if not html:
            return []
        slugs = []
        for tag in re.findall(
                r'<div[^>]+class="react-component"[^>]+data-target-link="/film/[^>]+>', html):
            m = re.search(r'data-target-link="/film/([^/"]+)/?"', tag)
            if m:
                slugs.append(m.group(1))
        if not slugs:
            # Older/alternate markup.
            slugs = re.findall(r'data-film-slug="([^"]+)"', html)
        return slugs

    @staticmethod
    def _movie_from_slug(slug):
        """Build a movie dict from a film slug.

        The title is reconstructed from the slug and is therefore approximate
        ("wall-e" -> "Wall E"). `lb_slug` is the exact identity and is what
        Letterboxd-to-Letterboxd comparisons should join on.
        """
        return {
            'title':        slug.replace('-', ' ').title(),
            'year':         0,
            'genre':        'Unknown',
            'country':      '?',
            'rating':       0.0,
            'lb_added':     '',
            'poster_url':   None,
            'poster_color': CARD,
            'runtime':      0,
            'director':     'Unknown',
            'source':       'letterboxd',
            'lb_slug':      slug,
        }

    # Letterboxd paths that look like usernames in an href but aren't.
    _RESERVED = {
        'films', 'film', 'lists', 'list', 'members', 'settings', 'about', 'journal',
        'pro', 'sign-in', 'search', 'activity', 'tag', 'year', 'decade', 'director',
        'actor', 'genre', 'crew', 'writer', 'studio', 'country', 'language',
        'watchlist', 'likes', 'following', 'followers', 'reviews', 'stats', 'api',
        'legal', 'contact', 'help', 'terms', 'pricing', 'apps', 'news', 'showdown',
        'challenges', 'people', 'welcome', 'create-account',
    }

    def _extract_people(self, html):
        """People from a following/followers page.

        Deliberately defensive: person markup is far less stable than the poster
        grid, and plenty of non-user links share its shape.
        """
        if not html:
            return []
        found = {}
        # Primary: the display-name anchor.
        for user, name in re.findall(
                r'<a href="/([A-Za-z0-9_]+)/"[^>]*class="[^"]*\bname\b[^"]*"[^>]*>([^<]*)</a>',
                html):
            found.setdefault(user, (name or user).strip())
        # Fallback: avatar links, name defaults to the username.
        if not found:
            for user in re.findall(r'href="/([A-Za-z0-9_]+)/"[^>]*class="[^"]*avatar', html):
                found.setdefault(user, user)

        people = []
        for user, name in found.items():
            low = user.lower()
            if low in self._RESERVED or low == self.username.lower():
                continue
            people.append({
                'username': user,
                'display_name': name or user,
                'avatar_url': None,
            })
        return people

    @staticmethod
    def _avatar_map(html):
        """username -> avatar URL, when the page carries one."""
        avatars = {}
        for m in re.finditer(
                r'href="/([A-Za-z0-9_]+)/"[^>]*>\s*<img[^>]+src="([^"]+)"', html or ''):
            avatars.setdefault(m.group(1), m.group(2))
        return avatars

    # ── paginated fetches ───────────────────────────────────────────────────

    def _fetch_poster_pages(self, path, max_pages=None):
        """Walk a paginated poster grid.

        Returns (movies, truncated). `truncated` means the cap stopped us before
        the end, so callers can say "showing 504 of 2,311" honestly instead of
        implying it's the whole list.
        """
        movies, seen = [], set()
        page = 1
        while True:
            if max_pages and page > max_pages:
                return movies, True
            html = self._get(f"https://letterboxd.com/{path}/page/{page}/")
            if html is None:
                break
            slugs = self._parse_poster_slugs(html)
            if not slugs:
                break
            for slug in slugs:
                if slug not in seen:
                    seen.add(slug)
                    movies.append(self._movie_from_slug(slug))
            if not _has_next_page(html, path, page + 1):
                break
            page += 1
        return movies, False

    def fetch_watchlist(self, max_pages=None):
        """Films the user wants to see. Returns a bare list (callers rely on it)."""
        movies, _ = self._fetch_poster_pages(f"{self.username}/watchlist", max_pages)
        return movies

    def fetch_films(self, max_pages=None):
        """Films the user has watched. Returns (movies, truncated).

        Sorted newest-first so that a capped fetch samples the films they've
        watched most recently, which is what a partial list should contain.
        Falls back to the default ordering if that sort path yields nothing.
        """
        movies, truncated = self._fetch_poster_pages(
            f"{self.username}/films/by/date", max_pages)
        if not movies:
            movies, truncated = self._fetch_poster_pages(f"{self.username}/films", max_pages)
        return movies, truncated

    def fetch_following(self, max_pages=5):
        """Accounts this user follows. Cheap — a few requests at most."""
        people, seen = [], set()
        page = 1
        while page <= max_pages:
            html = self._get(f"https://letterboxd.com/{self.username}/following/page/{page}/")
            if html is None:
                break
            batch = self._extract_people(html)
            if not batch:
                break
            avatars = self._avatar_map(html)
            for person in batch:
                if person['username'] in seen:
                    continue
                seen.add(person['username'])
                person['avatar_url'] = avatars.get(person['username'])
                people.append(person)
            if not _has_next_page(html, f"{self.username}/following", page + 1):
                break
            page += 1
        return people

    def fetch_stats(self):
        """Total film count and this year's count from the profile page.

        Best-effort, and that matters: the profile page is behind Cloudflare and
        reliably answers 403 (the cached lb_stats on the live install is `{}`
        for exactly this reason). Stats are decorative, so a block must NOT
        propagate — unlike the paginated walks, where stopping is the point.
        """
        stats = {}
        try:
            html = self._get(f"https://letterboxd.com/{self.username}/")
            if html:
                m = re.search(r'data-stat="film-count"[^>]*>\s*<span[^>]*>([\d,]+)', html)
                if m:
                    stats['total_films'] = int(m.group(1).replace(',', ''))

            year = datetime.now().year
            year_html = self._get(
                f"https://letterboxd.com/{self.username}/films/year/{year}/")
            if year_html:
                stats['watched_this_year'] = len(
                    re.findall(r'<li[^>]+class="[^"]*poster-container[^"]*"', year_html))
        except Exception:
            # Includes LetterboxdRateLimited: a blocked profile page must not
            # fail the whole sync, which is what the old bare-except achieved.
            pass
        return stats
