"""C3: real Plex watched state.

`fetch_movies` never captured Plex's watched fields, so the app had no idea
what you'd seen — the analytics screen was reading a hardcoded MOCK_WATCHED
list instead. Plex sets `viewCount` (absent when unwatched) and `lastViewedAt`
(epoch); a part-watched film has a `viewOffset` but no `viewCount`.

Watched films are marked and can be hidden rather than deleted, because the
point is to stop being recommended things you've already seen while still
seeing your library whole.
"""
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from core.plex_client import PlexClient  # noqa: E402


def _client_with(movies, monkeypatch):
    monkeypatch.setattr(main, "_plex_movies", movies)
    monkeypatch.setattr(main, "_lb_movies", [])
    monkeypatch.setattr(main, "is_bad_movie", lambda m: False)
    return TestClient(main._app)


LIB = [
    {"title": "Seen One", "year": 2020, "plex_added": "2021-01-01", "runtime": 100,
     "country": "US", "watched": True, "watched_at": "2024-05-01", "view_count": 2},
    {"title": "Unseen Two", "year": 2021, "plex_added": "2022-01-01", "runtime": 110,
     "country": "US", "watched": False},
    {"title": "Half Watched", "year": 2022, "plex_added": "2023-01-01", "runtime": 120,
     "country": "US", "watched": False, "in_progress": True},
    # Synced before watched-tracking existed — no flag at all.
    {"title": "Legacy Cache", "year": 2019, "plex_added": "2020-01-01", "runtime": 90,
     "country": "US"},
]


# ── parsing ─────────────────────────────────────────────────────────────────

def test_plex_client_captures_watched_fields():
    c = PlexClient("http://plex:32400", "tok")
    sections = {"MediaContainer": {"Directory": [{"type": "movie", "key": "1"}]}}
    items = {"MediaContainer": {"Metadata": [
        {"title": "Watched Film", "year": 2020, "duration": 6000000, "addedAt": 1600000000,
         "viewCount": 3, "lastViewedAt": 1712000000},
        {"title": "Never Watched", "year": 2021, "duration": 6000000, "addedAt": 1600000000},
        {"title": "Half Way", "year": 2022, "duration": 6000000, "addedAt": 1600000000,
         "viewOffset": 1200000},
    ]}}
    c._get = lambda path, timeout=30: (
        sections if ("sections" in path and "all" not in path) else items
    )
    by = {m["title"]: m for m in c.fetch_movies()}
    assert by["Watched Film"]["watched"] is True
    assert by["Watched Film"]["view_count"] == 3
    assert by["Watched Film"]["watched_at"]           # a date was derived
    assert by["Never Watched"]["watched"] is False
    # A partial watch is NOT "seen" — that would hide films mid-viewing.
    assert by["Half Way"]["watched"] is False
    assert by["Half Way"]["in_progress"] is True


# ── filtering ───────────────────────────────────────────────────────────────

def test_watch_can_hide_watched(monkeypatch):
    c = _client_with(LIB, monkeypatch)
    shown = [m["title"] for m in
             c.get("/api/movies/watch?count=10&sort=plex_date&hide_watched=true").json()["movies"]]
    assert "Seen One" not in shown
    assert "Unseen Two" in shown


def test_partially_watched_is_still_offered(monkeypatch):
    c = _client_with(LIB, monkeypatch)
    shown = [m["title"] for m in
             c.get("/api/movies/watch?count=10&sort=plex_date&hide_watched=true").json()["movies"]]
    assert "Half Watched" in shown, "an unfinished film should still be suggested"


def test_library_synced_before_this_feature_is_not_hidden(monkeypatch):
    """No watched flag must mean 'unknown', not 'seen'.

    Treating a missing flag as watched would empty the Watch screen for anyone
    whose cache predates this change, which looks exactly like data loss.
    """
    c = _client_with(LIB, monkeypatch)
    shown = [m["title"] for m in
             c.get("/api/movies/watch?count=10&sort=plex_date&hide_watched=true").json()["movies"]]
    assert "Legacy Cache" in shown


def test_default_still_shows_everything(monkeypatch):
    c = _client_with(LIB, monkeypatch)
    d = c.get("/api/movies/watch?count=10&sort=plex_date").json()
    assert len(d["movies"]) == 4
    assert d["watched_in_library"] == 1


def test_search_honours_hide_watched(monkeypatch):
    c = _client_with(LIB, monkeypatch)
    assert "Seen One" not in [
        m["title"] for m in c.get("/api/movies/search?q=e&hide_watched=true").json()["movies"]]
    assert "Seen One" in [
        m["title"] for m in c.get("/api/movies/search?q=e").json()["movies"]]
