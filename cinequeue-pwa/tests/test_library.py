"""Where the library and settings are kept, and what Watch says when Plex has nothing to show.

The On Plex shelf used to vanish when it was empty, whether Plex was never
connected, unreachable, or simply not synced since its details were typed in."""
import json
import time

import pytest
from fastapi.testclient import TestClient

import main
from core.settings import Settings

FILM = {"title": "Playtime", "year": 1967, "genre": "Comedy", "director": "Jacques Tati", "runtime": 124,
        "source": "plex", "watched": False, "poster_url": None}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "_plex_movies", [])
    monkeypatch.setattr(main, "_lb_movies", [])
    monkeypatch.setattr(main, "_sync_state", {"running": False, "problems": [], "finished_at": None, "plex_error": ""})
    monkeypatch.setattr(Settings, "_data", {})
    monkeypatch.setattr(Settings, "_path", None)
    monkeypatch.setattr(main.PlexClient, "fetch_movies", lambda self: [dict(FILM)])

    def start():
        return TestClient(main.app)
    return start


def shelf(client, **q):
    return client.get("/api/movies/watch", params={"source": "plex", **q}).json()


def until(check):
    for _ in range(50):
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("never happened")


def test_saving_plex_fetches_its_films_and_a_restart_keeps_everything(app, tmp_path):
    with app() as c:
        assert shelf(c)["note"]["fix"] == "connect"
        r = c.put("/api/settings", json={"plex_url": "192.168.1.10:32400", "plex_token": "t"}).json()
        assert r == {"ok": True, "syncing": True}
        until(lambda: shelf(c)["movies"])
        assert shelf(c)["note"] is None
        assert c.put("/api/settings", json={"plex_url": "http://192.168.1.10:32400"}).json()["syncing"] is False
    saved = json.loads((tmp_path / "cinequeue.json").read_text())
    assert saved["plex_url"] == "http://192.168.1.10:32400"
    main._plex_movies = []
    Settings._data = {}
    with app() as c:
        assert shelf(c)["movies"][0]["title"] == "Playtime"


def test_set_up_but_empty_fetches_at_the_start(app, tmp_path):
    (tmp_path / "cinequeue.json").write_text('{"plex_url": "http://plex", "plex_token": "t"}')
    with app() as c:
        until(lambda: shelf(c)["movies"])


def test_says_why_plex_has_nothing(app, tmp_path, monkeypatch):
    (tmp_path / "cinequeue.json").write_text('{"plex_url": "http://plex", "plex_token": "t"}')

    def refuse(self):
        raise ConnectionRefusedError()
    monkeypatch.setattr(main.PlexClient, "fetch_movies", refuse)
    with app() as c:
        until(lambda: main._sync_state["plex_error"])
        assert "Nothing answered at this address" in shelf(c)["note"]["text"]
        monkeypatch.setattr(main.PlexClient, "fetch_movies", lambda self: [])
        c.post("/api/sync")
        assert "no film library" in shelf(c)["note"]["text"]
        monkeypatch.setattr(main.PlexClient, "fetch_movies", lambda self: [{**FILM, "watched": True}])
        c.post("/api/sync")
        assert shelf(c)["movies"] and shelf(c, hide_watched=True)["note"]["fix"] == "filter"


def test_damaged_settings_are_set_aside(app, tmp_path):
    (tmp_path / "cinequeue.json").write_text('{"plex_url": "http://pl')
    with app() as c:
        c.put("/api/settings", json={"lb_username": ""})
    assert (tmp_path / "cinequeue.json.corrupt").exists()
