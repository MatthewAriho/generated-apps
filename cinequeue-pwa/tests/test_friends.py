"""C4: Letterboxd friends — watchlist overlap.

Scope is set by what Letterboxd actually serves (verified live, and corroborated
by the deployed install whose cached lb_stats is {} beside a 227-film watchlist):

    /{user}/watchlist/page/N/   200  <- the only reliable path
    /{user}/following/          403  <- so friends are added by hand
    /{user}/films/              403  <- so there is no watched history

Every overlap here is therefore watchlist-based. NO test touches the network:
LetterboxdClient._get is the single chokepoint and is always monkeypatched.
"""
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from core import friends as friends_mod  # noqa: E402
from core.friends import (  # noqa: E402
    FriendsCache, blank_friend, compute_overlaps, hydrate, is_stale)
from core.letterboxd_client import LetterboxdClient, LetterboxdRateLimited  # noqa: E402


def lb(title, slug=None, **extra):
    return {"title": title, "year": 0, "source": "letterboxd",
            **({"lb_slug": slug} if slug else {}), **extra}


@pytest.fixture
def client(monkeypatch, tmp_path):
    FriendsCache.init(str(tmp_path))          # never write into the app dir
    monkeypatch.setattr(main, "_friends", FriendsCache.load())
    monkeypatch.setattr(main, "_plex_movies", [
        {"title": "1917", "year": 2019, "runtime": 119, "source": "plex"},
        {"title": "The Batman", "year": 2022, "runtime": 176, "source": "plex"},
    ])
    monkeypatch.setattr(main, "_lb_movies", [
        lb("Dune", "dune"), lb("Past Lives", "past-lives"),
    ])
    # Any accidental network call becomes a loud failure.
    monkeypatch.setattr(LetterboxdClient, "_get",
                        lambda self, url: pytest.fail(f"unexpected network call: {url}"))
    return TestClient(main._app)


# ── roster ──────────────────────────────────────────────────────────────────

def test_roster_touches_no_network(client):
    """_get is rigged to fail the test if called — the roster must be pure disk."""
    r = client.get("/api/friends")
    assert r.status_code == 200
    assert r.json()["friends"] == []


def test_add_then_list(client, monkeypatch):
    monkeypatch.setattr(main, "_do_friend_sync", lambda u: None)
    assert client.post("/api/friends", json={"username": "tomcinema"}).status_code == 200
    assert [f["username"] for f in client.get("/api/friends").json()["friends"]] == ["tomcinema"]


def test_at_prefix_is_stripped(client, monkeypatch):
    monkeypatch.setattr(main, "_do_friend_sync", lambda u: None)
    r = client.post("/api/friends", json={"username": "@tomcinema"})
    assert r.json()["username"] == "tomcinema"


@pytest.mark.parametrize("bad", ["../../etc/passwd", "has space", "toolong" * 10, ""])
def test_bad_usernames_rejected(client, bad):
    """Blocks path traversal into the scraper URL and junk in inline onclick."""
    assert client.post("/api/friends", json={"username": bad}).status_code == 400


def test_unknown_friend_404s(client):
    assert client.get("/api/friends/nobody").status_code == 404
    assert client.delete("/api/friends/nobody").status_code == 404


def test_remove_friend(client, monkeypatch):
    monkeypatch.setattr(main, "_do_friend_sync", lambda u: None)
    client.post("/api/friends", json={"username": "tomcinema"})
    assert client.delete("/api/friends/tomcinema").status_code == 200
    assert client.get("/api/friends").json()["friends"] == []


def test_sync_is_backgrounded_not_inline(client, monkeypatch):
    """TestClient RUNS background tasks after the response.

    Without replacing the task, this test would make a real request to
    Letterboxd — the trap most likely to bite in CI.
    """
    called = []
    monkeypatch.setattr(main, "_do_friend_sync", lambda u: called.append(u))
    client.post("/api/friends", json={"username": "tomcinema"})
    assert called == ["tomcinema"]


def test_sync_skips_when_fresh_but_force_overrides(client, monkeypatch):
    monkeypatch.setattr(main, "_do_friend_sync", lambda u: None)
    client.post("/api/friends", json={"username": "tomcinema"})
    main._friends["friends"]["tomcinema"]["watchlist_synced_at"] = friends_mod.now_iso()
    assert client.post("/api/friends/tomcinema/sync").json()["status"] == "fresh"
    assert client.post("/api/friends/tomcinema/sync?force=true").json()["status"] == "sync_started"


def test_sync_refused_while_rate_limited(client, monkeypatch):
    monkeypatch.setattr(main, "_do_friend_sync", lambda u: None)
    client.post("/api/friends", json={"username": "tomcinema"})
    friends_mod.set_rate_limited(main._friends)
    assert client.post("/api/friends/tomcinema/sync").status_code == 429


# ── overlaps ────────────────────────────────────────────────────────────────

def _friend(watchlist):
    f = blank_friend("tomcinema")
    f["watchlist"] = watchlist
    f["watchlist_synced_at"] = friends_mod.now_iso()
    return f

MINE = [lb("Dune", "dune"), lb("Past Lives", "past-lives")]
PLEX = [{"title": "1917", "year": 2019, "source": "plex"}]


def test_both_watchlist_uses_slugs_not_titles():
    """Slug join survives Letterboxd's title mangling ("wall-e" -> "Wall E")."""
    theirs = [lb("DUNE (2021)", "dune"), lb("Something Else", "something-else")]
    o = compute_overlaps(_friend(theirs), PLEX, MINE)
    assert [m["title"] for m in o["both_watchlist"]["movies"]] == ["Dune"]
    assert o["both_watchlist"]["exact"] is True


def test_overlap_falls_back_to_titles_without_slugs():
    """Load-bearing: watchlists cached before slugs were retained have none."""
    mine_no_slug = [{"title": "Dune", "year": 0, "source": "letterboxd"}]
    theirs = [lb("Dune", "dune")]
    o = compute_overlaps(_friend(theirs), [], mine_no_slug)
    assert len(o["both_watchlist"]["movies"]) == 1


def test_i_have_they_want_matches_library_and_is_marked_inexact():
    theirs = [lb("1917", "1917"), lb("Unknown Film", "unknown-film")]
    o = compute_overlaps(_friend(theirs), PLEX, MINE)
    assert [m["title"] for m in o["i_have_they_want"]["movies"]] == ["1917"]
    # Plex has no Letterboxd slug, so this join is title-based and can misfire.
    assert o["i_have_they_want"]["exact"] is False


def test_only_theirs_excludes_my_watchlist_and_library():
    theirs = [lb("Dune", "dune"), lb("1917", "1917"), lb("Their Pick", "their-pick")]
    o = compute_overlaps(_friend(theirs), PLEX, MINE)
    assert [m["title"] for m in o["only_theirs"]["movies"]] == ["Their Pick"]


def test_hydrate_borrows_metadata_without_enriching():
    """Friend lists are stored bare; posters come from lists we already enriched."""
    bare = [lb("Dune", "dune")]
    rich = [lb("Dune", "dune", poster_url="http://x/p.jpg", year=2021, runtime=155)]
    out = hydrate(bare, rich)
    assert out[0]["poster_url"] == "http://x/p.jpg" and out[0]["year"] == 2021


# ── sync behaviour ──────────────────────────────────────────────────────────

def test_sync_records_rate_limit_on_the_document(tmp_path, monkeypatch):
    """A block is per-IP, so it must pause every friend, not just this one."""
    FriendsCache.init(str(tmp_path))
    doc = FriendsCache.load()
    monkeypatch.setattr(LetterboxdClient, "_get",
                        lambda self, url: (_ for _ in ()).throw(LetterboxdRateLimited("429")))
    friends_mod.sync_friend("tomcinema", doc)
    assert friends_mod.rate_limited(doc) is True
    assert "rate-limiting" in doc["friends"]["tomcinema"]["error"]


def test_cache_roundtrips(tmp_path):
    FriendsCache.init(str(tmp_path))
    doc = FriendsCache.load()
    doc["friends"]["a"] = blank_friend("a")
    FriendsCache.save(doc)
    assert "a" in FriendsCache.load()["friends"]


def test_corrupt_cache_degrades_to_empty(tmp_path):
    FriendsCache.init(str(tmp_path))
    Path(FriendsCache._path).write_text("{not json")
    assert FriendsCache.load()["friends"] == {}


def test_staleness():
    assert is_stale(None, 24) is True
    assert is_stale(friends_mod.now_iso(), 24) is False
