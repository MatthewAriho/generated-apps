"""CineQueue C1 (search) + C2 (sort direction).

C2: the Watch endpoint hardcoded `reverse=(sort in ("plex_date","lb_date"))`,
so runtime could only ever be ascending and dates could never be reversed.
An explicit `order` param now overrides, and each sort keeps a sensible
default (dates descending, runtime ascending, `foreign` ascending because it's a 0/1
flag). `random` has no direction and reports none.

C1: search matches title, director, genre, country and year, ranked so a title
match outranks an incidental genre match — people search half-remembered
things ("cuaron", "1999") as often as exact titles.
"""
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

pytest.importorskip("fastapi", reason="fastapi needed for the API tests")
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    movies = [
        {"title": "Old Short", "year": 1990, "plex_added": "2020-01-01",
         "runtime": 80, "country": "US", "director": "Ann Lee", "genre": "Drama"},
        {"title": "New Long", "year": 2024, "plex_added": "2026-01-01",
         "runtime": 200, "country": "US", "director": "Bo Park", "genre": "Sci-Fi"},
        {"title": "Mid Foreign", "year": 2010, "plex_added": "2023-01-01",
         "runtime": 120, "country": "FR", "director": "Cy Roux", "genre": "Thriller"},
    ]
    monkeypatch.setattr(main, "_plex_movies", movies)
    monkeypatch.setattr(main, "_lb_movies", [])
    monkeypatch.setattr(main, "is_bad_movie", lambda m: False)
    return TestClient(main._app)


# ── C2 ──────────────────────────────────────────────────────────────────────

def test_date_sort_defaults_to_newest_first(client):
    d = client.get("/api/movies/watch?count=3&sort=plex_date&source=plex").json()
    assert d["order"] == "desc"
    assert [m["title"] for m in d["movies"]][0] == "New Long"


def test_explicit_order_overrides_the_default(client):
    d = client.get("/api/movies/watch?count=3&sort=plex_date&order=asc&source=plex").json()
    assert d["order"] == "asc"
    assert [m["title"] for m in d["movies"]][0] == "Old Short"


def test_runtime_keeps_shortest_first_by_default(client):
    """Pre-existing behaviour — don't silently flip it (test_api.py relies on it)."""
    d = client.get("/api/movies/watch?count=3&sort=runtime&source=plex").json()
    assert d["order"] == "asc"
    assert d["movies"][0]["title"] == "Old Short"


def test_runtime_can_now_be_reversed(client):
    """Previously impossible — runtime could only ever sort ascending."""
    d = client.get("/api/movies/watch?count=3&sort=runtime&order=desc&source=plex").json()
    assert d["order"] == "desc"
    assert d["movies"][0]["title"] == "New Long"


def test_foreign_defaults_ascending(client):
    """It's a 0/1 flag: 0 means foreign, so ascending puts foreign first."""
    d = client.get("/api/movies/watch?count=3&sort=foreign&source=plex").json()
    assert d["order"] == "asc"
    assert d["movies"][0]["title"] == "Mid Foreign"


def test_random_reports_no_direction(client):
    d = client.get("/api/movies/watch?count=3&sort=random&source=plex").json()
    assert d["order"] == ""


# ── C1 ──────────────────────────────────────────────────────────────────────

def test_search_matches_title_director_and_year(client):
    assert client.get("/api/movies/search?q=foreign").json()["count"] == 1
    assert client.get("/api/movies/search?q=bo park").json()["movies"][0]["title"] == "New Long"
    assert client.get("/api/movies/search?q=1990").json()["movies"][0]["title"] == "Old Short"


def test_search_is_case_insensitive(client):
    assert client.get("/api/movies/search?q=NEW LONG").json()["count"] == 1


def test_title_match_outranks_a_genre_match(client, monkeypatch):
    """A film literally called "Drama" should beat one merely tagged Drama."""
    movies = [
        {"title": "Something Else", "year": 2000, "genre": "Drama", "plex_added": "2020-01-01"},
        {"title": "Drama", "year": 2001, "genre": "Comedy", "plex_added": "2019-01-01"},
    ]
    monkeypatch.setattr(main, "_plex_movies", movies)
    d = client.get("/api/movies/search?q=drama").json()
    assert d["movies"][0]["title"] == "Drama"


def test_empty_query_returns_nothing_rather_than_everything(client):
    d = client.get("/api/movies/search?q=").json()
    assert d["count"] == 0 and d["movies"] == []


def test_no_match_is_an_empty_result_not_an_error(client):
    r = client.get("/api/movies/search?q=zzzznope")
    assert r.status_code == 200 and r.json()["count"] == 0
