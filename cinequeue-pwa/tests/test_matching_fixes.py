"""The right film, the right numbers: one test per bug found in the 2026 review."""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import main  # noqa: E402
from core import connections, download_queue as dq, stats  # noqa: E402
from core.cache import MovieCache  # noqa: E402
from core.matching import Finder  # noqa: E402
from core.radarr_activity import build_activity, describe  # noqa: E402
from core.settings import Settings  # noqa: E402
from core.tmdb import PosterCache, enrich_movies, find_intersection, poster_allowed  # noqa: E402
from core.tmdb_api import TMDB, TMDBError, find_film, pick_match  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

client = TestClient(main._app)


def hit(i, title, year, votes=100):
    return {"id": i, "title": title, "release_date": f"{year}-01-01", "vote_count": votes}


class Search:
    def __init__(self, *films):
        self.films = films

    def search(self, title, year=None):
        words = [w for w in title.lower().split() if not w.isdigit()]
        return [f for f in self.films if all(w in f["title"].lower() for w in words)
                and (not year or f["release_date"].startswith(str(year)))]


# ── picking the right film ──────────────────────────────────────────────────

def test_the_first_search_result_is_not_assumed_right():
    rows = [hit(1, "Romance of Ida", 1934, 9000), hit(2, "Ida", 2013)]
    assert pick_match(rows, "Ida")["id"] == 2
    assert pick_match(rows[:1], "Ida") is None


def test_year_in_a_letterboxd_slug_is_used():
    c = Search(hit(1, "Thirst", 1979, 500), hit(2, "Thirst", 2009, 90))
    assert find_film(c, "thirst 2009")["id"] == 2


def test_year_in_the_slug_beats_a_near_miss():
    title = "The Man Who Knew Too Much"
    c = Search(hit(1, title, 1934, 900), hit(2, title, 1956, 100))
    assert find_film(c, "the man who knew too much 1956")["id"] == 2


def test_a_title_that_ends_in_a_number_keeps_it():
    c = Search(hit(1, "Wonder Woman 1984", 2020), hit(2, "Wonder Woman", 2017, 9999))
    assert find_film(c, "wonder woman 1984")["id"] == 1


def test_punctuation_lost_in_a_slug_still_matches():
    assert pick_match([hit(1, "Schindler's List", 1993)], "schindlers list")["id"] == 1


def test_a_remake_does_not_inherit_the_original(monkeypatch):
    old = {"title": "Dune", "year": 1984, "director": "David Lynch", "poster_url": "1984.jpg"}
    merged, new = MovieCache.merge([old], [{"title": "Dune", "year": 2021}])
    assert "director" not in merged[0] and new == merged


def test_owning_a_remake_does_not_mark_the_original_as_owned():
    plex = [{"title": "Dune", "year": 2021, "tmdb_id": 2}]
    wish = [{"title": "Dune", "year": 1984}, {"title": "Dune", "year": 0, "tmdb_id": 1},
            {"title": "Dune", "year": 0}]
    find_intersection(plex, wish)
    assert [m["on_plex"] for m in wish] == [False, False, True]


def test_old_wrong_matches_are_corrected_and_kept_on_the_next_sync(monkeypatch):
    details = {"id": 2, "title": "Thirst", "release_date": "2009-04-30", "runtime": 134,
               "genres": [{"id": 27, "name": "Horror"}], "poster_path": "/right.jpg"}
    monkeypatch.setattr(TMDB, "search", lambda self, t, y=None: Search(hit(2, "Thirst", 2009)).search(t, y))
    monkeypatch.setattr(TMDB, "details", lambda self, i: details)
    monkeypatch.setattr(PosterCache, "ensure", lambda m: None)
    wrong = {"title": "Thirst 2009", "lb_slug": "thirst-2009", "source": "letterboxd", "year": 1979,
             "runtime": 90, "genre": "Drama", "director": "X", "poster_url": "wrong.jpg", "overview": "x"}
    enrich_movies([wrong], "k")
    assert (wrong["title"], wrong["year"], wrong["tmdb_id"]) == ("Thirst", 2009, 2)
    assert wrong["poster_url"].endswith("/right.jpg")
    fresh = {"title": "Thirst 2009", "lb_slug": "thirst-2009", "source": "letterboxd", "year": 0}
    (kept,), new = MovieCache.merge([wrong], [fresh])
    assert (kept["title"], kept["year"], new) == ("Thirst", 2009, [])


def test_one_bad_film_does_not_stop_enrichment_but_an_outage_does(monkeypatch):
    calls = []

    def search(self, title, year=None):
        calls.append(title)
        raise TMDBError("down")
    monkeypatch.setattr(TMDB, "search", search)
    films = [{"title": f"F{i}", "source": "letterboxd"} for i in range(9)]
    with pytest.raises(TMDBError):
        enrich_movies(films, "k")
    assert len(calls) == 3
    assert not any(m.get("tmdb_miss") for m in films), "an outage is not 'no such film'"


# ── posters ─────────────────────────────────────────────────────────────────

def test_poster_proxy_cannot_read_files_or_other_hosts(monkeypatch, tmp_path):
    secret = tmp_path / "cinequeue.json"
    secret.write_text("password")
    monkeypatch.setattr(PosterCache, "_base_dir", str(tmp_path))
    monkeypatch.setattr(Settings, "_data", {"plex_url": "http://10.0.0.2:32400"})
    assert client.get("/api/poster", params={"url": f"file://{secret}"}).status_code == 404
    assert not poster_allowed("http://169.254.169.254/latest")
    assert not poster_allowed("http://10.0.0.2:5000/webapi")
    assert not poster_allowed("https://eviltmdb.org/x.jpg")
    assert poster_allowed("http://10.0.0.2:32400/library/metadata/1/thumb/2")
    assert poster_allowed("https://image.tmdb.org/t/p/w342/x.jpg")


# ── downloads ───────────────────────────────────────────────────────────────

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def grab(i, movie, ago, event="grabbed", **extra):
    return {"id": i, "eventType": event, "downloadId": f"D{i}", "movieId": movie,
            "movie": {"id": movie, "title": f"M{movie}", "year": 2020},
            "date": (NOW - ago).isoformat(), "data": {"protocol": "2"}, **extra}


def test_history_protocol_number_becomes_a_word():
    assert build_activity([], [grab(1, 1, timedelta(minutes=5))])[0]["protocol"] == "torrent"


def test_an_old_grab_is_not_called_queued_forever():
    rows = [grab(1, 1, timedelta(days=6)), grab(2, 2, timedelta(minutes=5))]
    by = {i["movie_id"]: i for i in build_activity([], rows, queue_known=True, now=NOW)}
    assert by[1]["status"] == "stuck" and by[1]["messages"]
    assert by[2]["status"] == "queued"
    # If Radarr's queue couldn't be read we can't claim anything is lost.
    assert {i["status"] for i in build_activity([], rows, now=NOW)} == {"queued"}


def test_repeat_grabs_of_one_film_are_one_row():
    rows = [grab(1, 1, timedelta(hours=1), "downloadFolderImported"),
            grab(2, 1, timedelta(days=1)), grab(3, 1, timedelta(days=2)),
            grab(4, 2, timedelta(days=1)), grab(5, 2, timedelta(days=2))]
    out = build_activity([], rows, queue_known=True, now=NOW)
    assert [(i["movie_id"], i["status"]) for i in out] == [(1, "completed"), (2, "stuck")]


def test_own_entry_is_not_repeated_beside_radarrs_release_name():
    q = {"id": 1, "downloadId": "A", "title": "The.Batman.2022.2160p.WEB-DL", "status": "downloading"}
    local = {"id": "x", "title": "The Batman", "year": 2022, "status": "downloading"}
    assert len(build_activity([q], [], [local])) == 1


@pytest.mark.parametrize("name,title,year,same", [
    ("The.Batman.2022.2160p", "The Batman", 2022, True),
    ("The.Batman.vs.Dracula.2005", "The Batman", 2022, False),
    ("Harry.Potter.and.the.Goblet.of.Fire.2005", "Harry Potter and the Order of the Phoenix", 2007, False),
    ("Thirst 2009 1080p", "Thirst", "", True),
    ("anything", "", "", False)])
def test_release_names_match_the_whole_title(name, title, year, same):
    assert dq.is_release_of(name, {"title": title, "year": year}) is same


class FakeRadarr:
    rows, has_file, looked = [], False, []

    def __init__(self, *a): pass
    def full_queue(self): return self.rows
    def get_movie(self, i): return {"hasFile": self.has_file}


@pytest.fixture
def queue(monkeypatch, tmp_path):
    monkeypatch.setattr(dq, "RadarrClient", FakeRadarr)
    monkeypatch.setattr(dq.DownloadQueue, "save", staticmethod(lambda: None))
    monkeypatch.setattr(Settings, "_data", {"radarr_url": "http://r", "radarr_api_key": "k"})
    entry = {"id": "a", "title": "Ida", "year": 2013, "status": "downloading", "progress": .5,
             "radarr_id": 7}
    monkeypatch.setattr(dq, "_download_queue", [entry])
    FakeRadarr.rows, FakeRadarr.has_file = [], False
    return entry


def test_opening_downloads_moves_progress_along(queue, monkeypatch):
    """The progress check existed, but nothing in the app ever called it."""
    monkeypatch.setattr(main, "_polled_at", 0)
    monkeypatch.setattr(main, "get_queue", lambda: dq._download_queue)
    FakeRadarr.rows = [{"movieId": 7, "size": 100, "sizeleft": 20, "status": "downloading"}]
    client.get("/api/radarr/activity")
    assert queue["progress"] == pytest.approx(.8)


def test_a_download_that_vanished_says_so(queue):
    dq.DownloadQueue.poll_progress()
    assert queue["status"] == "failed" and queue["error"]


def test_a_finished_download_is_done_not_lost(queue):
    FakeRadarr.has_file = True
    dq.DownloadQueue.poll_progress()
    assert queue["status"] == "complete"


def test_nothing_is_called_lost_while_radarr_is_down(queue, monkeypatch):
    def down(self): raise OSError
    monkeypatch.setattr(FakeRadarr, "full_queue", down)
    dq.DownloadQueue.poll_progress()
    assert queue["status"] == "downloading"


def test_retry_starts_over(queue, monkeypatch):
    again = []
    monkeypatch.setattr(dq.DownloadQueue, "search_and_grab", staticmethod(again.append))
    queue["status"], queue["error"] = "failed", "no"
    assert client.post("/api/downloads/a/retry").status_code == 200
    assert again == ["a"] and queue["status"] == "queued" and not queue["error"]
    assert client.post("/api/downloads/zz/retry").status_code == 404


def test_download_uses_the_exact_film_when_its_id_is_known():
    from core.radarr_client import RadarrClient
    r = RadarrClient("http://r", "k")
    r._req = lambda m, p, params=None, **k: [params["term"]]
    assert r.lookup_film({"title": "Ida", "year": 2013, "tmdb_id": 209274}) == ["tmdb:209274"]
    assert r.lookup_film({"title": "Ida", "year": 2013}) == ["Ida 2013"]


# ── stats ───────────────────────────────────────────────────────────────────

def test_stats_come_from_real_viewing_not_sample_data():
    empty = stats.compute([], [])
    assert empty["summary"]["watched"] == 0 and empty["watch_days"] == []
    plex = [{"title": "A", "watched": True, "watched_at": "2026-12-05", "genre": "Drama", "runtime": 120,
             "rating": 8, "on_lb": True},
            {"title": "B", "watched": True, "watched_at": "2025-12-05", "genre": "Crime", "runtime": 60},
            {"title": "C", "genre": "Horror", "runtime": 300}]
    d = stats.compute(plex, [], seen=[{"title": "D", "genre": "Drama"}], today=date(2026, 12, 20))
    assert d["summary"]["watched"] == 3 and d["summary"]["hours"] == 3
    assert d["this_year"]["watched"] == d["this_year"]["from_watchlist"] == 1
    assert d["this_year"]["months"] == [0] * 11 + [1]
    assert d["genres"] == [("Drama", 2), ("Crime", 1)]
    assert d["progress"]["plex_pct"] == 67
    assert dict(d["watch_days"])["Saturday"] == 1


# ── settings ────────────────────────────────────────────────────────────────

def test_saving_the_mask_does_not_destroy_a_password(monkeypatch, tmp_path):
    monkeypatch.setattr(Settings, "_path", str(tmp_path / "s.json"))
    monkeypatch.setattr(Settings, "_data", {"qbit_password": "real", "tmdb_key": "abc"})
    assert client.get("/api/settings").json() == {"qbit_password": "***", "tmdb_key": "***"}
    client.put("/api/settings", json={"qbit_password": "***", "qbit_url": "http://q"})
    assert Settings.get("qbit_password") == "real" and Settings.get("qbit_url") == "http://q"


def test_connection_check_uses_typed_details_and_explains(monkeypatch):
    seen = {}

    def radarr(s):
        seen.update(s)
        raise ConnectionRefusedError
    monkeypatch.setitem(connections.CHECKS, "radarr", radarr)
    monkeypatch.setattr(Settings, "_data", {"radarr_url": "http://old", "radarr_api_key": "saved"})
    r = client.post("/api/connections/radarr/test", json={"radarr_url": "http://new", "radarr_api_key": ""})
    assert r.json() == {"state": "error", "message": "Nothing answered at this address."}
    assert (seen["radarr_url"], seen["radarr_api_key"]) == ("http://new", "saved")
    assert Settings.get("radarr_url") == "http://old", "testing must not save"
    assert connections.check("plex", {})["state"] == "off"


def test_finder_agrees_with_ids_then_titles():
    a, b = {"title": "Dune", "year": 1984, "tmdb_id": 1}, {"title": "Dune", "year": 2021}
    f = Finder([a, b])
    assert f.find({"title": "x", "tmdb_id": 1}) is a
    assert f.find({"title": "Dune", "year": 2021}) is b
    assert f.find({"title": "Dune", "year": 2021, "tmdb_id": 9}) is b
    assert f.find({"title": "Nope"}) is None


@pytest.mark.parametrize("item,want", [
    ({"status": "stuck", "progress": 4, "messages": ["The download is stalled with no connections"]},
     "Stuck, no one is sharing it"),
    ({"status": "stuck", "progress": 100, "messages": ["No files found are eligible"]},
     "Downloaded, but Radarr can’t add it"),
    ({"status": "downloading", "size": 87e9, "time_left": "1.02:03:04"}, "87 GB, 1 day 2 h left"),
    ({"status": "downloading", "size": 2.4e9, "time_left": "00:12:04"}, "2.4 GB, 12 min left"),
    ({"status": "queued", "size": 24e9}, "Queued, 24 GB"),
    ({"status": "downloading"}, "Starting")])
def test_download_notes_are_plain_words(item, want):
    base = {"progress": 0, "messages": [], "size": 0, "time_left": "", "source": "queue"}
    assert describe({**base, **item}) == want


@pytest.mark.parametrize("prefix", ["", "/cinequeue"])
def test_the_page_and_everything_it_loads_are_served(prefix):
    """With and without the prefix, since Tailscale strips it and a browser on
    the home network doesn't. Includes what the service worker saves up front."""
    import re
    web = TestClient(main.app)
    page = web.get(f"{prefix}/").text
    urls = re.findall(r'(?:src|href)="/cinequeue(/[^"]+)"', page)
    urls += re.findall(r'"/cinequeue(/[^"]+\.\w+)"', web.get(f"{prefix}/sw.js").text)
    assert len(urls) > 8
    for u in urls:
        assert web.get(prefix + u).status_code == 200, u
