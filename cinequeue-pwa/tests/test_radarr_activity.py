"""Merging Radarr's queue and history into one Downloads view.

Radarr splits "my downloads" across two endpoints with different shapes and
neither answers the question alone: the queue drops an item minutes after it
imports, and history has no progress or ETA. These tests pin the merge, the
status mapping, and the filters.

The status vocabulary is ours, not Radarr's — Radarr spreads state across
`status`, `trackedDownloadStatus` and `trackedDownloadState`, and the case that
matters most (downloaded but stuck before import) is not a value in any single
one of them. That case is why a film could sit at 100% in qBittorrent and never
appear in Plex, so it gets its own status.
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from core.radarr_activity import (  # noqa: E402
    build_activity, filter_activity, from_history, from_queue, parse_time,
    queue_status, sort_activity, summarise,
)


def q(**over):
    """A queue record shaped like Radarr v3 returns."""
    base = {
        "id": 1, "downloadId": "ABC123", "title": "Dune.2021.2160p.WEB",
        "size": 1000.0, "sizeleft": 500.0,
        "status": "downloading", "trackedDownloadStatus": "ok",
        "trackedDownloadState": "downloading",
        "movie": {"id": 7, "title": "Dune", "year": 2021},
        "quality": {"quality": {"name": "WEBDL-2160p"}},
        "protocol": "torrent", "indexer": "Indexer A",
        "downloadClient": "qBittorrent", "timeleft": "00:20:00",
        "added": "2026-09-10T12:00:00Z", "statusMessages": [],
    }
    base.update(over)
    return base


def h(**over):
    base = {
        "id": 90, "downloadId": "ABC123", "eventType": "grabbed",
        "sourceTitle": "Dune.2021.2160p.WEB",
        "date": "2026-09-10T11:00:00Z",
        "movie": {"id": 7, "title": "Dune", "year": 2021},
        "quality": {"quality": {"name": "WEBDL-2160p"}},
        "data": {"indexer": "Indexer A", "protocol": "torrent", "size": "1000"},
    }
    base.update(over)
    return base


# ── status mapping ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("record,expected", [
    (q(), "downloading"),
    (q(status="paused"), "queued"),
    (q(status="queued", trackedDownloadState="downloading"), "queued"),
    (q(trackedDownloadState="importing"), "importing"),
    (q(trackedDownloadState="imported"), "completed"),
    (q(status="completed", trackedDownloadState="imported"), "completed"),
    (q(status="failed"), "failed"),
    (q(trackedDownloadStatus="error"), "failed"),
    (q(trackedDownloadState="failedPending"), "failed"),
])
def test_queue_status_mapping(record, expected):
    assert queue_status(record) == expected


def test_downloaded_but_not_imported_is_its_own_status():
    """The failure that looks like success.

    Radarr reports the download as finished while refusing to import it — wrong
    path mapping, no matching movie, sample detected. Folded into "downloading"
    it hides behind a full progress bar; folded into "completed" it claims a
    film is in the library when it isn't.
    """
    stuck = q(sizeleft=0.0, status="completed", trackedDownloadStatus="warning",
              trackedDownloadState="importPending",
              statusMessages=[{"title": "Dune", "messages": ["No files found are eligible for import"]}])
    item = from_queue(stuck)
    assert item["status"] == "stuck"
    assert item["progress"] == 100.0
    assert "No files found are eligible for import" in item["messages"]


def test_progress_is_computed_from_size_remaining():
    assert from_queue(q(size=1000.0, sizeleft=250.0))["progress"] == 75.0
    assert from_queue(q(size=0.0, sizeleft=0.0))["progress"] == 0.0


# ── history mapping ─────────────────────────────────────────────────────────

def test_imported_history_is_complete():
    item = from_history(h(eventType="downloadFolderImported"))
    assert item["status"] == "completed" and item["progress"] == 100.0


def test_failed_history_is_failed():
    item = from_history(h(eventType="downloadFailed", data={"reason": "Bad archive"}))
    assert item["status"] == "failed"
    assert item["messages"] == ["Bad archive"]


def test_irrelevant_history_events_are_dropped():
    """Deletions and renames aren't downloads and would pad the list."""
    assert from_history(h(eventType="movieFileDeleted")) is None
    assert from_history(h(eventType="movieFileRenamed")) is None


# ── merging ─────────────────────────────────────────────────────────────────

def test_one_release_in_both_sources_appears_once():
    """In flight, a release is a grabbed history event AND a queue entry.
    Listing both makes the screen look like the download was duplicated."""
    items = build_activity([q()], [h()])
    assert len(items) == 1
    assert items[0]["status"] == "downloading"   # live detail wins


def test_merge_prefers_the_earlier_grab_time():
    """The queue's `added` is when Radarr last picked the item up, which resets
    on restart; the grab is when it actually started."""
    items = build_activity([q(added="2026-09-10T12:00:00Z")],
                           [h(date="2026-09-10T11:00:00Z")])
    assert items[0]["added"].startswith("2026-09-10T11:00")


def test_history_import_beats_a_stale_queue_row():
    stuck = q(trackedDownloadState="importPending", trackedDownloadStatus="warning")
    items = build_activity([stuck], [h(id=91, eventType="downloadFolderImported")])
    assert items[0]["status"] == "completed"


def test_items_from_history_only_are_kept():
    items = build_activity([], [h(downloadId="ZZZ", eventType="downloadFolderImported")])
    assert len(items) == 1 and items[0]["status"] == "completed"


def test_newest_first():
    items = build_activity([], [
        h(id=1, downloadId="A", date="2026-09-01T00:00:00Z", eventType="downloadFolderImported"),
        h(id=2, downloadId="B", date="2026-09-09T00:00:00Z", eventType="downloadFolderImported"),
    ])
    assert [i["download_id"] for i in items] == ["B", "A"]


# ── filters ─────────────────────────────────────────────────────────────────

def _mixed():
    return build_activity(
        [q(id=1, downloadId="A"),                                    # downloading
         q(id=2, downloadId="B", status="paused"),                   # queued
         q(id=3, downloadId="C", trackedDownloadStatus="warning",
           trackedDownloadState="importPending")],                   # stuck
        [h(id=10, downloadId="D", eventType="downloadFolderImported",
           movie={"id": 9, "title": "Arrival", "year": 2016}),
         h(id=11, downloadId="E", eventType="downloadFailed")])


def test_filter_by_single_status():
    assert {i["download_id"] for i in filter_activity(_mixed(), status="stuck")} == {"C"}


def test_active_groups_the_in_flight_statuses():
    """"In progress" is what a user means, not a Radarr status."""
    got = {i["download_id"] for i in filter_activity(_mixed(), status="active")}
    assert got == {"A", "B"}


def test_problem_groups_stuck_and_failed():
    got = {i["download_id"] for i in filter_activity(_mixed(), status="problem")}
    assert got == {"C", "E"}


def test_filter_by_date_added():
    now = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
    items = build_activity([], [
        h(id=1, downloadId="new", date="2026-09-10T06:00:00Z", eventType="downloadFolderImported"),
        h(id=2, downloadId="old", date="2026-08-01T06:00:00Z", eventType="downloadFolderImported"),
    ])
    got = filter_activity(items, since_days=7, now=now)
    assert {i["download_id"] for i in got} == {"new"}


def test_undated_items_survive_a_date_filter():
    """Dropping something because it has no timestamp loses real downloads."""
    items = build_activity([q(added=None)], [])
    now = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
    assert len(filter_activity(items, since_days=1, now=now)) == 1


def test_filter_by_protocol_and_quality():
    items = build_activity([q(id=1, downloadId="A", protocol="torrent"),
                            q(id=2, downloadId="B", protocol="usenet",
                              quality={"quality": {"name": "Bluray-1080p"}})], [])
    assert {i["download_id"] for i in filter_activity(items, protocol="usenet")} == {"B"}
    assert {i["download_id"] for i in filter_activity(items, quality="Bluray-1080p")} == {"B"}


def test_search_matches_movie_or_release_title():
    items = _mixed()
    assert {i["download_id"] for i in filter_activity(items, search="arrival")} == {"D"}
    assert len(filter_activity(items, search="2160p")) >= 1


def test_filters_combine():
    now = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
    got = filter_activity(_mixed(), status="active", protocol="torrent",
                          since_days=30, now=now)
    assert {i["download_id"] for i in got} == {"A", "B"}


# ── sorting ─────────────────────────────────────────────────────────────────

def test_sort_by_title_and_progress():
    items = build_activity([q(id=1, downloadId="A", sizeleft=900.0,
                              movie={"id": 1, "title": "Zulu", "year": 1964}),
                            q(id=2, downloadId="B", sizeleft=100.0,
                              movie={"id": 2, "title": "Alien", "year": 1979})], [])
    assert [i["title"] for i in sort_activity(items, "title", "asc")] == ["Alien", "Zulu"]
    assert sort_activity(items, "progress", "desc")[0]["title"] == "Alien"


# ── summary ─────────────────────────────────────────────────────────────────

def test_counts_and_facets_come_from_the_data():
    """Offering a filter that matches nothing reads as a broken control."""
    facets = summarise(_mixed())
    assert facets["counts"]["all"] == 5
    assert facets["counts"]["stuck"] == 1
    assert facets["counts"]["active"] == 2
    assert facets["counts"]["problem"] == 2
    assert facets["protocols"] == ["torrent"]
    assert "WEBDL-2160p" in facets["qualities"]


def test_parse_time_handles_z_suffix_and_offsets():
    assert parse_time("2026-09-10T12:00:00Z").tzinfo is not None
    assert parse_time("2026-09-10T12:00:00+01:00").tzinfo is not None
    assert parse_time(None) is None
    assert parse_time("not a date") is None


# ── endpoint ────────────────────────────────────────────────────────────────

def test_endpoint_says_so_when_radarr_is_not_configured(monkeypatch):
    """An empty screen and a broken screen must not look the same."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.Settings, "get", staticmethod(lambda k, d="": ""))
    body = TestClient(main._app).get("/api/radarr/activity").json()
    assert body["configured"] is False
    assert "Settings" in body["error"]


def test_endpoint_merges_filters_and_counts(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.Settings, "get",
                        staticmethod(lambda k, d="": "x" if k in
                                     ("radarr_url", "radarr_api_key") else d))

    class FakeRadarr:
        def __init__(self, *a, **k): pass
        def full_queue(self, page_size=200):
            return [q(id=1, downloadId="A"),
                    q(id=2, downloadId="B", trackedDownloadStatus="warning",
                      trackedDownloadState="importPending")]
        def history(self, page_size=150, page=1, event_type=None):
            return [h(id=9, downloadId="C", eventType="downloadFolderImported")]

    monkeypatch.setattr(main, "RadarrClient", FakeRadarr)
    monkeypatch.setattr(main, "get_queue", lambda: [])
    client = TestClient(main._app)

    body = client.get("/api/radarr/activity?status=all").json()
    assert body["configured"] is True
    assert body["total"] == 3
    # Counts describe the WHOLE set, so a filter chip can advertise what
    # picking it would show rather than echoing the current filter.
    assert body["counts"]["stuck"] == 1
    assert body["counts"]["completed"] == 1

    stuck = client.get("/api/radarr/activity?status=stuck").json()
    assert stuck["shown"] == 1
    assert stuck["counts"]["all"] == 3


def test_endpoint_survives_one_radarr_call_failing(monkeypatch):
    """History can work when the queue errors; showing nothing would be worse."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.Settings, "get",
                        staticmethod(lambda k, d="": "x" if k in
                                     ("radarr_url", "radarr_api_key") else d))

    class HalfBroken:
        def __init__(self, *a, **k): pass
        def full_queue(self, page_size=200): raise RuntimeError("connection refused")
        def history(self, page_size=150, page=1, event_type=None):
            return [h(id=9, downloadId="C", eventType="downloadFolderImported")]

    monkeypatch.setattr(main, "RadarrClient", HalfBroken)
    body = TestClient(main._app).get("/api/radarr/activity?status=all").json()
    assert body["shown"] == 1
    # Translated, not passed through raw: "connection refused" tells a phone
    # user nothing about which of the likely causes they're looking at.
    assert "Can't reach Radarr" in body["error"]
    assert body["radarr_ok"] is False


# ── CineQueue's own queue ───────────────────────────────────────────────────

def _local(**over):
    base = {"id": "basic_instinct_1992", "title": "Basic Instinct", "year": 1992,
            "status": "downloading", "progress": 0.35, "added_at": "2026-09-10 23:38",
            "size_bytes": 5e9, "radarr_id": 45, "error": ""}
    base.update(over)
    return base


def test_local_downloads_survive_radarr_being_down():
    """The regression this guards.

    Making the screen read Radarr exclusively meant that when the arr stack was
    unreachable, films this app had queued vanished from the only place they
    were shown — indistinguishable from the download being lost.
    """
    items = build_activity([], [], [_local()])
    assert len(items) == 1
    assert items[0]["title"] == "Basic Instinct"
    assert items[0]["status"] == "downloading"
    assert items[0]["progress"] == 35.0      # stored 0-1, displayed as a percent


@pytest.mark.parametrize("local_status,expected", [
    ("queued", "queued"), ("searching", "queued"), ("results_found", "queued"),
    ("grabbing", "queued"), ("downloading", "downloading"),
    ("complete", "completed"), ("failed", "failed"), ("no_results", "failed"),
])
def test_local_status_mapping(local_status, expected):
    assert build_activity([], [], [_local(status=local_status)])[0]["status"] == expected


def test_no_results_explains_itself():
    item = build_activity([], [], [_local(status="no_results")])[0]
    assert item["messages"] == ["No releases found by Radarr."]


def test_local_entry_is_not_duplicated_when_radarr_knows_about_it():
    """Otherwise a film this app queued shows twice — once with Radarr's live
    detail and once with our thinner copy."""
    radarr = q(movie={"id": 1, "title": "Basic Instinct", "year": 1992})
    items = build_activity([radarr], [], [_local()])
    assert len(items) == 1
    assert items[0]["source"] == "queue"     # the richer record wins


def test_local_entry_for_a_different_film_is_kept():
    radarr = q(movie={"id": 1, "title": "Dune", "year": 2021})
    items = build_activity([radarr], [], [_local()])
    assert {i["title"] for i in items} == {"Dune", "Basic Instinct"}


# ── error messages ──────────────────────────────────────────────────────────

def test_connection_errors_name_the_likely_cause():
    from core.radarr_activity import explain_radarr_error
    import urllib.error

    msg = explain_radarr_error(OSError("[Errno 99] Cannot assign requested address"),
                               "http://localhost:7878")
    assert "Can't reach Radarr" in msg and "arr stack" in msg

    msg = explain_radarr_error(
        urllib.error.HTTPError("u", 401, "Unauthorized", {}, None), "http://x")
    assert "API key" in msg

    msg = explain_radarr_error(
        urllib.error.HTTPError("u", 404, "Not Found", {}, None), "http://x:7878")
    assert "404" in msg and "URL" in msg


def test_endpoint_still_shows_local_downloads_when_radarr_is_unreachable(monkeypatch):
    """The screen must never go empty while this app has downloads in flight."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.Settings, "get",
                        staticmethod(lambda k, d="": "http://localhost:7878" if k in
                                     ("radarr_url", "radarr_api_key") else d))

    class Dead:
        def __init__(self, *a, **k): pass
        def full_queue(self, page_size=200):
            raise OSError("[Errno 111] Connection refused")
        def history(self, page_size=150, page=1, event_type=None):
            raise OSError("[Errno 111] Connection refused")

    monkeypatch.setattr(main, "RadarrClient", Dead)
    monkeypatch.setattr(main, "get_queue",
                        lambda: [{"id": "x", "title": "Prime", "year": 2026,
                                  "status": "downloading", "progress": 0.1,
                                  "added_at": "2026-09-10 23:38"}])

    body = TestClient(main._app).get("/api/radarr/activity?status=all").json()
    assert body["shown"] == 1
    assert body["items"][0]["title"] == "Prime"
    assert body["local_only"] is True
    assert "Can't reach Radarr" in body["error"]
    # One message, not the same failure repeated for queue and history.
    assert body["error"].count("Can't reach Radarr") == 1
