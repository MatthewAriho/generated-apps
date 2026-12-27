"""Suggest: films come from TMDB, are chosen from your own history, and stay decided.

The screen used to page through the library and watchlist you already had, and
swiping changed nothing: no pick was saved, and passed films came back.
"""
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

import fake_tmdb  # noqa: E402
import main  # noqa: E402
from core import taste  # noqa: E402
from core.decisions import Decisions, film_key  # noqa: E402
from core.settings import Settings  # noqa: E402
from core.suggest import Suggester  # noqa: E402
from core.tmdb_api import TMDB, TMDBError  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

KOREAN_CRIME, HORROR = 1000, 3000


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Someone who watches Korean crime films, with one unwatched comedy."""
    monkeypatch.setattr(TMDB, "get", fake_tmdb.get)
    monkeypatch.setattr(Settings, "_data", {"tmdb_key": "k"})
    monkeypatch.setattr(Settings, "_path", str(tmp_path / "s.json"))
    monkeypatch.setattr(main.MovieCache, "_path", str(tmp_path / "m.json"))
    plex = [fake_tmdb.library_film(KOREAN_CRIME + i, watched=True, watched_at="2026-01-02",
                                   view_count=1) for i in range(6)]
    plex.append(fake_tmdb.library_film(2001))
    monkeypatch.setattr(main, "_plex_movies", plex)
    monkeypatch.setattr(main, "_lb_movies", [])
    Decisions.init(str(tmp_path))
    s = Suggester()
    s.init(str(tmp_path))
    monkeypatch.setattr(main, "_suggester", s)
    yield plex
    Decisions._path, Decisions._data, Decisions._index = None, {}, None


client = TestClient(main._app)


def ready():
    main._refresh_suggestions()
    assert not main._suggester.error
    return client.get("/api/suggest?n=10").json()


def family(card):
    return card["tmdb_id"] // 1000


def test_suggestions_follow_what_was_watched(world):
    cards = [c for c in ready()["cards"] if c["source"] == "tmdb"]
    assert Counter(map(family, cards))[1] >= 6, [c["title"] for c in cards]
    # Everything a card needs to be drawn, and to be downloaded one day.
    for c in cards:
        assert c["title"] and c["year"] and c["poster_large"].startswith("https://") and c["key"]


def test_films_you_have_are_not_offered_as_new(world):
    cards = ready()["cards"]
    owned = {m["tmdb_id"] for m in world}
    assert not owned & {c["tmdb_id"] for c in cards if c["source"] == "tmdb"}
    watched = {m["tmdb_id"] for m in world if m["watched"]}
    assert not watched & {c["tmdb_id"] for c in cards}


def test_an_unwatched_film_you_own_is_mixed_in(world):
    mine = [c for c in ready()["cards"] if c.get("on_plex")]
    assert [c["tmdb_id"] for c in mine] == [2001]


def test_library_without_ids_is_still_recognised(world):
    """Before the first sync with ids, only title and year are known."""
    for m in main._plex_movies:
        m["tmdb_id"] = None
    s = main._suggester
    ready()
    assert all(m["tmdb_id"] for m in main._plex_movies), "ids are filled in from TMDB"
    for m in main._plex_movies:
        m["tmdb_id"] = None
    s._pool.append(KOREAN_CRIME)
    assert KOREAN_CRIME not in [c["tmdb_id"] for c in s.deck(main._plex_movies, [], 20)]


def test_a_decision_never_comes_back_even_after_a_restart(world, tmp_path):
    first = ready()["cards"]
    for card, action in zip(first, ("yes", "no", "seen")):
        assert client.post("/api/suggest/decide", json={"key": card["key"], "action": action}).json()["ok"]
    Decisions.init(str(tmp_path))
    main._suggester.init(str(tmp_path))
    again = {c["key"] for c in client.get("/api/suggest?n=20").json()["cards"]}
    assert not again & {c["key"] for c in first[:3]}


def test_a_decision_survives_the_film_gaining_an_id(world):
    film = main._plex_movies[-1]
    film["tmdb_id"] = None
    Decisions.record(film, "seen")
    film["tmdb_id"] = 2001
    assert main._is_watched(film)
    assert not [c for c in main._suggester.deck(main._plex_movies, [], 10) if c["title"] == film["title"]]


def test_right_swipe_saves_to_the_watchlist_and_undo_removes_it(world):
    card = next(c for c in ready()["cards"] if c["source"] == "tmdb")
    client.post("/api/suggest/decide", json={"key": card["key"], "action": "yes"})
    (saved,) = client.get("/api/watchlist").json()["movies"]
    assert (saved["tmdb_id"], saved["title"], saved["on_plex"]) == (card["tmdb_id"], card["title"], False)
    client.post("/api/suggest/undo", json={"key": card["key"]})
    assert client.get("/api/watchlist").json()["movies"] == []
    assert card["key"] in {c["key"] for c in client.get("/api/suggest?n=20").json()["cards"]}


def test_details_come_from_the_server_not_the_request(world):
    r = client.post("/api/suggest/decide", json={"key": "t424242", "action": "yes"})
    assert r.status_code == 404 and not Decisions.all()
    card = ready()["cards"][0]
    assert client.post("/api/suggest/decide", json={"key": card["key"], "action": "x"}).status_code == 400


def test_swipes_shift_what_comes_next_without_calling_tmdb(world):
    ready()
    s, before = main._suggester, len(fake_tmdb.get.calls)
    s._pool = [i for i in fake_tmdb.FILMS if i not in {m["tmdb_id"] for m in world}]
    for i in s._pool:
        s._films[str(i)] = taste.features_from_tmdb(fake_tmdb.FILMS[i])

    def horror():
        cards = s.deck(main._plex_movies, [], 12)
        return sum(family(c) == 3 for c in cards)
    start = horror()
    for i in range(10, 18):
        Decisions.record(s.film(f"t{HORROR + i}"), "yes")
    assert horror() > start
    assert len(fake_tmdb.get.calls) == before


def test_passing_lowers_similar_films():
    f = [taste.features_from_tmdb(fake_tmdb.FILMS[HORROR + i]) for i in range(5)]
    assert taste.Profile([(f[0], -1)]).score(f[4]) < taste.Profile([]).score(f[4])


def test_recent_rewatched_and_highly_rated_films_count_for_more():
    today = date(2026, 12, 1)
    def w(**m):
        return taste.watched_weight({"view_count": 1, "watched_at": "2026-11-01", **m}, today)
    assert w(view_count=3) > w()
    assert w() > w(watched_at="2019-11-01") > 0
    assert w(user_rating=10) > w(user_rating=6) > 0 > w(user_rating=2)


def test_the_deck_is_not_one_director_in_a_row():
    films = [taste.features_from_tmdb(d) for d in fake_tmdb.FILMS.values()]
    dull = sorted(films, key=lambda f: f["directors"][0][0])
    ranked = [(1 - i / 10000, f) for i, f in enumerate(dull)]
    picks = taste.arrange(ranked, 8)
    names = [p["directors"][0][0] for p in picks]
    assert all(a != b for a, b in zip(names, names[1:]))


def test_first_visit_is_not_filled_with_films_you_own(world):
    main._plex_movies.extend(fake_tmdb.library_film(4000 + i) for i in range(10))
    d = client.get("/api/suggest?n=8").json()
    assert d["building"] and len(d["cards"]) == 3
    assert client.get("/api/suggest?n=8&holding=a,b,c").json()["cards"]


def test_no_key_and_no_network_are_explained_and_library_still_works(world, monkeypatch):
    monkeypatch.setattr(Settings, "_data", {})
    d = client.get("/api/suggest").json()
    assert d["needs_key"] and not d["building"] and [c["tmdb_id"] for c in d["cards"]] == [2001]

    def down(self, path, **p):
        raise TMDBError("Couldn’t reach TMDB.")
    monkeypatch.setattr(Settings, "_data", {"tmdb_key": "k"})
    monkeypatch.setattr(TMDB, "get", down)
    client.get("/api/suggest")                  # starts, and fails, a refresh
    d = client.get("/api/suggest").json()
    assert d["error"] == "Couldn’t reach TMDB." and not d["building"], "must not retry in a loop"


def test_tmdb_errors_never_contain_the_key(monkeypatch):
    import urllib.request

    def boom(req, timeout):
        raise OSError(f"failed: {req.full_url}")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(TMDBError) as e:
        TMDB("sekrit").get("/configuration")
    assert "sekrit" not in str(e.value)


def test_a_save_that_fails_is_not_reported_as_saved(world, monkeypatch):
    card = ready()["cards"][0]

    def full(path, data):
        raise OSError("disk full")
    monkeypatch.setattr("core.decisions.write_json", full)
    assert client.post("/api/suggest/decide",
                       json={"key": card["key"], "action": "yes"}).status_code == 500
    assert not Decisions.all()


def test_state_files_are_git_ignored():
    ignored = (APP.parent / ".gitignore").read_text()
    for name in ("cinequeue_decisions.json", "cinequeue_taste.json"):
        assert f"cinequeue-pwa/{name}" in ignored


def test_damaged_file_is_set_aside_not_overwritten(tmp_path):
    p = tmp_path / "cinequeue_decisions.json"
    p.write_text('{"t1": {"act')
    Decisions.init(str(tmp_path))
    try:
        assert Decisions.all() == {}
        Decisions.record({"title": "A", "year": 2000}, "yes")
        assert (tmp_path / "cinequeue_decisions.json.corrupt").read_text().startswith('{"t1"')
        assert film_key({"title": "A", "year": 2000}) in json.loads(p.read_text())
    finally:
        Decisions._path, Decisions._data, Decisions._index = None, {}, None
