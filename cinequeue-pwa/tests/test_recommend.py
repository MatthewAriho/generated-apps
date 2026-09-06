"""The Recommended row must not just mirror the Plex row.

Root cause: "Recommended" fetched `source=all` with the same sort and count as
the "On Plex" row above it. Two things followed, both visible on the phone:

  * The Plex library outnumbers the un-owned watchlist heavily (222 vs 15), so
    the combined pool is ~94% Plex and the two rows showed the same films — on
    a deterministic sort, identically.
  * `hide_watched` defaults off, and 35% of the pool is already watched, so a
    row headed "Recommended" could be entirely films the user had seen.

`source=recommend` now always drops watched films and interleaves watchlist
picks with owned ones, and the client removes anything already in the Plex row.
"""
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

pytest.importorskip("fastapi")

import main  # noqa: E402


def _movie(title, *, source="plex", watched=False, on_plex=None, runtime=100):
    m = {"title": title, "year": 2020, "genre": "Drama", "country": "US",
         "director": "Someone", "runtime": runtime, "source": source,
         "watched": watched, "rating": 7.0}
    if on_plex is not None:
        m["on_plex"] = on_plex
    return m


@pytest.fixture
def library(monkeypatch):
    """A library shaped like the real one: lots of Plex, a little watchlist."""
    plex = [_movie(f"Plex {i}", watched=(i % 3 == 0)) for i in range(30)]
    lb = [_movie(f"Wish {i}", source="letterboxd", on_plex=False) for i in range(4)]
    monkeypatch.setattr(main, "_plex_movies", plex)
    monkeypatch.setattr(main, "_lb_movies", lb)
    return plex, lb


def test_recommendations_are_never_already_watched(library):
    """The one thing this row must never do."""
    for sort in ("random", "runtime", "plex_date"):
        movies = main.get_watch_movies(count=10, sort=sort, source="recommend")["movies"]
        assert movies, f"no recommendations for sort={sort}"
        assert not [m for m in movies if m["watched"]], sort


def test_recommendations_surface_the_watchlist_not_just_plex(library):
    """Interleaving, not proportional sampling.

    Plex outnumbers the watchlist here ~7:1, so an unweighted draw would return
    almost nothing from the watchlist — the thing the user does NOT already own
    is the more useful suggestion.
    """
    movies = main.get_watch_movies(count=4, sort="runtime", source="recommend")["movies"]
    wishlist = [m for m in movies if not main._is_owned(m)]
    assert len(wishlist) >= 2, [m["title"] for m in movies]


def test_recommend_falls_back_when_the_watchlist_runs_out(library):
    """A short watchlist must not produce a short row."""
    movies = main.get_watch_movies(count=12, sort="runtime", source="recommend")["movies"]
    assert len(movies) == 12


def test_recommend_differs_from_the_plex_row(library):
    """On a deterministic sort the two rows used to be identical."""
    plex = main.get_watch_movies(count=3, sort="runtime", source="plex")["movies"]
    rec = main.get_watch_movies(count=12, sort="runtime", source="recommend")["movies"]
    plex_keys = {(m["title"], m["year"]) for m in plex}
    top_rec = [m for m in rec if (m["title"], m["year"]) not in plex_keys][:3]
    assert len(top_rec) == 3
    assert not plex_keys & {(m["title"], m["year"]) for m in top_rec}


def test_plex_source_still_honours_the_hide_seen_toggle(library):
    """The explicit toggle keeps governing the Plex row; only Recommended is
    unconditional."""
    shown = main.get_watch_movies(count=30, sort="runtime", source="plex",
                                  hide_watched=False)["movies"]
    hidden = main.get_watch_movies(count=30, sort="runtime", source="plex",
                                   hide_watched=True)["movies"]
    assert any(m["watched"] for m in shown)
    assert not any(m["watched"] for m in hidden)


def test_is_owned_recognises_both_shapes(library):
    # Plex records carry source='plex'; Letterboxd records carry on_plex.
    assert main._is_owned(_movie("a", source="plex"))
    assert main._is_owned(_movie("b", source="letterboxd", on_plex=True))
    assert not main._is_owned(_movie("c", source="letterboxd", on_plex=False))
