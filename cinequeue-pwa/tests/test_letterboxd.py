"""Phase 0: Letterboxd client refactor + title matching.

Letterboxd has no API, so this is HTML scraping. Two things matter most:

1. Every request goes through LetterboxdClient._get — the single chokepoint that
   enforces the politeness delay. These tests monkeypatch it, so NO test here
   touches the network.
2. A 429/403 must stop the walk immediately. Continuing to page a site that has
   already refused is how you turn rate-limiting into an IP block.
"""
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from core import letterboxd_client as lbc              # noqa: E402
from core.letterboxd_client import (                    # noqa: E402
    LetterboxdClient, LetterboxdRateLimited)
from core.matching import norm_title, same_film         # noqa: E402


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    """Keep the suite fast — the real 1s/page delay is for the live site."""
    monkeypatch.setattr(lbc, "PAGE_DELAY_SECS", 0)


def poster_page(slugs, path=None, next_page=None):
    html = "".join(
        f'<div class="react-component" data-target-link="/film/{s}/" data-x="1">' for s in slugs)
    if path and next_page:
        html += f'<a href="/{path}/page/{next_page}/">Next</a>'
    return html


# ── parsing ─────────────────────────────────────────────────────────────────

def test_slugs_parsed_in_document_order():
    html = poster_page(["dune", "wall-e", "the-thing-1982"])
    assert LetterboxdClient._parse_poster_slugs(html) == ["dune", "wall-e", "the-thing-1982"]


def test_slug_is_retained_on_the_movie():
    """The whole feature hinges on this: the old code discarded the slug."""
    m = LetterboxdClient._movie_from_slug("the-thing-1982")
    assert m["lb_slug"] == "the-thing-1982"
    assert m["source"] == "letterboxd"


def test_following_filters_reserved_paths_and_self():
    c = LetterboxdClient("me")
    html = """
      <a href="/tomcinema/" class="name">Tom</a>
      <a href="/films/" class="name">Films</a>
      <a href="/lists/" class="name">Lists</a>
      <a href="/me/" class="name">Me</a>
      <a href="/anna_k/" class="name">Anna</a>
      <a href="/tomcinema/" class="name">Tom again</a>
    """
    users = [p["username"] for p in c._extract_people(html)]
    assert users == ["tomcinema", "anna_k"], users


def test_following_defaults_display_name_to_username():
    c = LetterboxdClient("me")
    html = '<a href="/solo/" class="avatar"><img src="/a.jpg"></a>'
    people = c._extract_people(html)
    assert people and people[0]["display_name"] == "solo"


# ── pagination ──────────────────────────────────────────────────────────────

def test_pagination_follows_next_marker(monkeypatch):
    pages = {
        1: poster_page(["a", "b"], "me/watchlist", 2),
        2: poster_page(["c"]),
    }
    calls = []

    def fake_get(self, url):
        calls.append(url)
        n = int(url.rstrip("/").rsplit("/", 1)[-1])
        return pages.get(n)

    monkeypatch.setattr(LetterboxdClient, "_get", fake_get)
    movies = LetterboxdClient("me").fetch_watchlist()
    assert [m["lb_slug"] for m in movies] == ["a", "b", "c"]
    assert len(calls) == 2


def test_max_pages_caps_and_reports_truncated(monkeypatch):
    """Every page advertises a real next page, so only the cap can stop it."""
    path = "me/films/by/date"
    calls = []

    def endless(self, url):
        calls.append(url)
        n = int(url.rstrip("/").rsplit("/", 1)[-1])
        # Unique slug per page so we can count how far it actually walked.
        return poster_page([f"film-{n}"], path, n + 1)

    monkeypatch.setattr(LetterboxdClient, "_get", endless)
    movies, truncated = LetterboxdClient("me").fetch_films(max_pages=3)
    assert truncated is True, "a capped fetch must admit it's partial"
    assert len(movies) == 3, f"expected 3 pages of results, got {len(movies)}"
    assert len(calls) == 3, f"walked past the cap: {len(calls)} requests"


def test_rate_limit_stops_immediately(monkeypatch):
    """A 429 must abort the walk, not keep paging."""
    calls = []

    def fake_get(self, url):
        calls.append(url)
        raise LetterboxdRateLimited("429")

    monkeypatch.setattr(LetterboxdClient, "_get", fake_get)
    with pytest.raises(LetterboxdRateLimited):
        LetterboxdClient("me").fetch_watchlist()
    assert len(calls) == 1, f"kept requesting after a 429: {len(calls)} calls"


def test_missing_page_ends_the_walk(monkeypatch):
    monkeypatch.setattr(LetterboxdClient, "_get", lambda self, url: None)
    assert LetterboxdClient("me").fetch_watchlist() == []


# ── title matching ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("a,b", [
    ("The Batman", "batman"),
    ("Caché", "cache"),
    ("WALL·E", "wall e"),
    ("Amélie", "amelie"),
    ("Fast & Furious", "fast and furious"),
    ("Dune (2021)", "dune"),
])
def test_titles_that_should_match(a, b):
    assert norm_title(a) == norm_title(b), f"{a!r} != {b!r}"


def test_distinct_titles_still_differ():
    assert norm_title("Dune") != norm_title("Dune Messiah")


def test_year_guard_separates_remakes():
    """Only applies when BOTH years are known — Letterboxd always reports 0."""
    a = {"title": "The Thing", "year": 1982}
    b = {"title": "The Thing", "year": 2011}
    assert same_film(a, b) is False
    # Unknown year must not block the match, or no Plex/LB pair would ever join.
    assert same_film(a, {"title": "The Thing", "year": 0}) is True


def test_blocked_profile_does_not_break_sync(monkeypatch):
    """The profile page sits behind Cloudflare and reliably 403s.

    Confirmed live, and corroborated by the deployed install: its cached
    lb_stats is {} while the watchlist holds 227 films. Stats are decorative,
    so a block must degrade to {} rather than aborting a sync that is otherwise
    fetching everything fine.
    """
    def blocked(self, url):
        raise LetterboxdRateLimited("403 from Cloudflare")

    monkeypatch.setattr(LetterboxdClient, "_get", blocked)
    assert LetterboxdClient("me").fetch_stats() == {}


def test_paginated_walks_still_propagate_a_block(monkeypatch):
    """Opposite policy to fetch_stats — here, stopping IS the point."""
    monkeypatch.setattr(LetterboxdClient, "_get",
                        lambda self, url: (_ for _ in ()).throw(LetterboxdRateLimited("429")))
    with pytest.raises(LetterboxdRateLimited):
        LetterboxdClient("me").fetch_watchlist()


def test_pagination_marker_is_case_insensitive(monkeypatch):
    """Letterboxd lowercases the username in hrefs; settings may not.

    Real regression: username "Mcmatt7" produced the marker
    "/Mcmatt7/watchlist/page/2/", but the page contains
    "/mcmatt7/watchlist/page/2/". The walk stopped after page 1 and a 227-film
    watchlist came back as 28.
    """
    pages = {
        1: ('<div class="react-component" data-target-link="/film/a/">'
            '<a href="/mcmatt7/watchlist/page/2/">Next</a>'),
        2: '<div class="react-component" data-target-link="/film/b/">',
    }
    monkeypatch.setattr(LetterboxdClient, "_get",
                        lambda self, url: pages.get(int(url.rstrip("/").rsplit("/", 1)[-1])))
    # Username deliberately cased differently from the href.
    movies = LetterboxdClient("Mcmatt7").fetch_watchlist()
    assert [m["lb_slug"] for m in movies] == ["a", "b"], (
        "pagination stopped early — the next-page check is case-sensitive again")
