"""Import endpoint behaviour.

Root cause these guard against: `/api/import` used to be an `async def` that ran
openpyxl inline, so a 60-second parse blocked the whole event loop. Every other
request queued behind it — the upload looked hung AND `/api/summary` couldn't
answer, so the header said "no data yet" while an import was actually running.
Two symptoms, one cause, and nothing in the UI said which.

The fix is a job: the POST returns 202 immediately and the parse happens on a
worker thread. If these fail, the server has gone back to blocking on upload.
"""
import io
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

pytest.importorskip("fastapi")
openpyxl = pytest.importorskip("openpyxl")

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "STORE", str(tmp_path / "sets.json"))
    monkeypatch.setattr(main, "_sets", [])
    monkeypatch.setattr(main, "_meta", {"sources": [], "imported_at": None})
    with TestClient(main.app) as c:
        yield c


def _workbook(tab_name="2025.01.26 Meso I"):
    """A minimal sheet in the Macrocycle shape the parser expects."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = tab_name
    ws.append([])
    ws.append([None, "Week 1"])
    ws.append([])
    ws.append([None, "Day 1 - Monday"])
    ws.append([None, "Main Movements", "Sets", "Reps", "Load", "% of 1 RM",
               "Actual Load", "RPE", "Notes"])
    ws.append([None, "Competition Bench", 1, 5, "RPE 8", 0.8, 100.0, 8.0, None])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _wait(client, job_id, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/import/{job_id}").json()
        if job["state"] in ("done", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} never finished")


def test_import_returns_a_job_immediately(client):
    r = client.post("/api/import",
                    files={"file": ("book.xlsx", _workbook(), "application/octet-stream")})
    assert r.status_code == 202
    assert r.json()["job_id"]


def test_import_actually_parses_and_persists(client):
    r = client.post("/api/import",
                    files={"file": ("book.xlsx", _workbook(), "application/octet-stream")})
    job = _wait(client, r.json()["job_id"])
    assert job["state"] == "done", job.get("error")
    assert job["result"]["imported"] == 1
    assert client.get("/api/summary").json()["sets"] == 1


def test_server_stays_responsive_while_a_workbook_is_parsing(client, monkeypatch):
    """The whole point of the job queue.

    A slow parse must not block unrelated requests. Before the fix this test
    would hang for the duration of the parse, because the event loop was busy.
    """
    real_parse = main.parse_sheet
    started = threading.Event()

    def slow_parse(*args, **kwargs):
        started.set()
        time.sleep(2)
        return real_parse(*args, **kwargs)

    monkeypatch.setattr(main, "parse_sheet", slow_parse)
    r = client.post("/api/import",
                    files={"file": ("book.xlsx", _workbook(), "application/octet-stream")})
    job_id = r.json()["job_id"]
    assert started.wait(timeout=10), "parse never started"

    # Mid-parse: health must answer promptly rather than queue behind the work.
    at = time.time()
    assert client.get("/api/health").status_code == 200
    assert time.time() - at < 1.5, "request blocked behind the import"

    assert _wait(client, job_id)["state"] == "done"


def test_progress_reports_tab_counts(client):
    r = client.post("/api/import",
                    files={"file": ("book.xlsx", _workbook(), "application/octet-stream")})
    job = _wait(client, r.json()["job_id"])
    assert job["tabs_total"] == 1
    assert job["tabs_done"] == 1
    assert job["sets_so_far"] == 1


def test_a_broken_file_fails_the_job_rather_than_the_server(client):
    r = client.post("/api/import",
                    files={"file": ("book.xlsx", b"not a workbook", "application/octet-stream")})
    assert r.status_code == 202
    job = _wait(client, r.json()["job_id"])
    assert job["state"] == "error"
    assert "Could not read" in job["error"]
    # The server is still alive and the library untouched.
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/summary").json()["sets"] == 0


def test_rejects_non_xlsx_before_starting_a_job(client):
    r = client.post("/api/import",
                    files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400


def test_unknown_job_id_is_404(client):
    assert client.get("/api/import/nope").status_code == 404


def test_data_from_before_the_unit_fix_is_flagged_not_served_silently(client, tmp_path, monkeypatch):
    """A store written before loads were read as pounds must announce itself.

    Root cause: the old parser recorded pounds as kilograms. The app now
    converts for display, so serving that data unchanged shows a 242 lb bench as
    533 lb — plausible-looking and completely wrong. Wrong-but-believable is
    worse than visibly absent, so the summary carries a flag the UI shows as a
    "re-import needed" banner.
    """
    import json
    from datetime import date as _date

    store = tmp_path / "old.json"
    store.write_text(json.dumps({
        "meta": {"sources": ["old.xlsx"], "imported_at": "2026-01-01"},   # no schema
        "sets": [{"exercise": "Competition Bench", "date": "2026-01-01",
                  "weight": 242.0, "reps": 3, "unit": "kg", "rpe": None,
                  "provided_1rm": None, "mesocycle": "M", "week": 1,
                  "date_is_estimated": False, "is_warmup": False, "notes": None,
                  "source_sheet": "old.xlsx", "source_tab": "t", "source_row": 1,
                  "set_id": "x", "attachments": []}],
    }))
    monkeypatch.setattr(main, "STORE", str(store))
    main.load()
    assert main.summary()["stale_import"] is True

    # Re-importing (which calls save) clears it.
    main.save()
    main.load()
    assert main.summary()["stale_import"] is False


def test_a_current_store_is_not_flagged(client):
    r = client.post("/api/import",
                    files={"file": ("book.xlsx", _workbook(), "application/octet-stream")})
    _wait(client, r.json()["job_id"])
    assert client.get("/api/summary").json()["stale_import"] is False
