"""Plex Media Server API client."""

import json
import ssl
import urllib.request
from datetime import datetime

from .constants import CARD


class PlexClient:
    _COUNTRY = {
        'Japan': 'JP', 'South Korea': 'KR', 'France': 'FR',
        'United Kingdom': 'UK', 'United States of America': 'US',
        'Germany': 'DE', 'Italy': 'IT', 'Spain': 'ES',
        'Australia': 'AU', 'Canada': 'CA', 'China': 'CN',
        'Sweden': 'SE', 'Denmark': 'DK', 'Norway': 'NO',
        'Mexico': 'MX', 'Brazil': 'BR', 'India': 'IN',
    }

    def __init__(self, url, token):
        self.url = url.rstrip('/')
        self.token = token
        self._ctx = ssl._create_unverified_context()

    def _get(self, path, timeout=30):
        sep = '&' if '?' in path else '?'
        req = urllib.request.Request(
            f"{self.url}{path}{sep}X-Plex-Token={self.token}",
            headers={'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=timeout, context=self._ctx) as r:
            return json.loads(r.read())

    def fetch_movies(self):
        sections = self._get('/library/sections')['MediaContainer'].get('Directory', [])
        movies = []
        for sec in sections:
            if sec.get('type') != 'movie':
                continue
            items = self._get(
                f"/library/sections/{sec['key']}/all?type=1&includeGuids=1", timeout=60
            )['MediaContainer'].get('Metadata', [])
            for item in items:
                thumb = item.get('thumb', '')
                added = item.get('addedAt', 0)
                try:
                    plex_added = datetime.fromtimestamp(added).strftime('%Y-%m-%d')
                except Exception:
                    plex_added = ''
                # Plex marks a film watched with viewCount >= 1; unwatched items
                # omit the field entirely. lastViewedAt is epoch seconds.
                view_count = int(item.get('viewCount') or 0)
                last_viewed = item.get('lastViewedAt')
                try:
                    watched_at = (datetime.fromtimestamp(last_viewed).strftime('%Y-%m-%d')
                                  if last_viewed else '')
                except Exception:
                    watched_at = ''
                # A partially-watched film has a viewOffset but no viewCount;
                # treat it as in-progress rather than seen.
                in_progress = bool(item.get('viewOffset')) and view_count == 0

                # Plex already knows the exact TMDB film; no title matching needed.
                tmdb_id = next((int(g['id'][7:]) for g in item.get('Guid') or []
                                if str(g.get('id', '')).startswith('tmdb://')
                                and g['id'][7:].isdigit()), None)

                raw_c = (item.get('Country') or [{}])[0].get('tag', '')
                cc = self._COUNTRY.get(raw_c, raw_c[:2].upper() if raw_c else 'US')
                movies.append({
                    'title':       item.get('title', 'Unknown'),
                    'year':        item.get('year', 0),
                    'genre':       (item.get('Genre') or [{}])[0].get('tag', 'Unknown'),
                    'country':     cc,
                    'rating':      float(item.get('audienceRating') or item.get('rating') or 0),
                    'plex_added':  plex_added,
                    'poster_url':  (f"{self.url}{thumb}?X-Plex-Token={self.token}"
                                    if thumb else None),
                    'poster_color': CARD,
                    'runtime':     (item.get('duration') or 0) // 60000,
                    'director':    (item.get('Director') or [{}])[0].get('tag', 'Unknown'),
                    'source':      'plex',
                    'watched':     view_count > 0,
                    'watched_at':  watched_at,
                    'view_count':  view_count,
                    'in_progress': in_progress,
                    'user_rating': float(item.get('userRating') or 0),
                    'tmdb_id':     tmdb_id,
                    'overview':    item.get('summary') or '',
                })
        return movies
