"""Shared test setup.

The autouse fixture here exists because main.py writes to disk on ordinary
requests. Without it the suite would leave two kinds of litter in the app
directory:

  * letters_events.jsonl — real event records, including the test client's IP
    and User-Agent.
  * letters_state.json — a visitor entry per cookie-less request, which is
    every request the older test fixtures make. A suite run was producing
    ~20 junk visitors in the live file.

Both are redirected to a temp path for every test, so individual test modules
do not each have to remember to do it.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_writes(tmp_path, monkeypatch):
    """Point every on-disk store at a temp path for every test."""
    monkeypatch.setattr(main, "EVENTS_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setattr(main, "STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setattr(main, "ANALYTICS_ENABLED", True)
    main._ingest.clear()
    main._run_counts.clear()
    yield
    main._ingest.clear()
    main._run_counts.clear()


@pytest.fixture(autouse=True)
def no_litter_in_the_app_dir():
    """Fail loudly if a test writes to the real app directory.

    Catches the class of mistake twice already made here: adding a new on-disk
    store to main.py and forgetting to redirect it above, so the suite
    quietly scribbles into the live files next to .env.
    """
    watched = [main.EVENTS_PATH, main.STATE_PATH,
               os.path.join(os.path.dirname(main.__file__),
                            "letters_events.jsonl"),
               os.path.join(os.path.dirname(main.__file__),
                            "letters_state.json")]
    app_dir = os.path.dirname(os.path.abspath(main.__file__))
    live = [p for p in watched if os.path.dirname(os.path.abspath(p)) == app_dir]
    before = {p: os.path.exists(p) for p in live}
    yield
    for p in live:
        if not before[p] and os.path.exists(p):
            os.remove(p)
            raise AssertionError(
                "test wrote %s into the app directory — add it to the "
                "isolate_writes fixture" % os.path.basename(p))
