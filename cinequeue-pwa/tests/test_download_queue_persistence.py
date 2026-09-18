"""The download queue must not destroy itself.

Root cause: `load()` caught every exception and reset the in-memory queue to
`[]`. `save()` used a truncating write. Put together that is a data-loss loop —
a reader catching a half-written file parses nothing, resets to empty, and the
next save (add, update, or a progress poll) persists the empty list over real
entries. Two app instances, or a restart landing mid-write, is enough.

This actually happened: two queued films were erased while several server
instances were running against the same directory.
"""
import json
import os
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import core.download_queue as dq  # noqa: E402


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "queue.json"
    monkeypatch.setattr(dq.DownloadQueue, "_path", staticmethod(lambda: str(path)))
    monkeypatch.setattr(dq, "_download_queue", [])
    return path


def _entries(n=2):
    return [{"id": f"m{i}", "title": f"Movie {i}", "year": 2000 + i,
             "status": "downloading", "progress": 0.5} for i in range(n)]


def test_round_trip(store):
    monkey = _entries()
    dq._download_queue = list(monkey)
    dq.DownloadQueue.save()
    dq._download_queue = []
    dq.DownloadQueue.load()
    assert [e["id"] for e in dq.get_queue()] == ["m0", "m1"]


def test_a_missing_file_is_an_empty_queue(store):
    """Fresh install: nothing to load, empty is correct."""
    dq._download_queue = [{"id": "x"}]
    dq.DownloadQueue.load()
    assert dq.get_queue() == []


def test_a_corrupt_file_does_not_wipe_the_in_memory_queue(store):
    """The bug. A half-written file must not become an empty queue."""
    store.write_text('[{"id": "m0", "title": "Movie 0"')      # truncated mid-write
    dq._download_queue = _entries()
    dq.DownloadQueue.load()
    assert len(dq.get_queue()) == 2, "a bad read erased live entries"


def test_a_corrupt_file_is_moved_aside_so_a_later_save_cannot_be_blamed(store):
    store.write_text("not json at all")
    dq._download_queue = _entries(1)
    dq.DownloadQueue.load()
    assert (store.parent / (store.name + ".corrupt")).exists()
    assert not store.exists()


def test_a_json_object_is_rejected_like_corruption(store):
    """The file must be a list; a dict would break every consumer downstream."""
    store.write_text('{"not": "a list"}')
    dq._download_queue = _entries(1)
    dq.DownloadQueue.load()
    assert len(dq.get_queue()) == 1


def test_a_failed_load_followed_by_a_save_keeps_the_data(store):
    """The exact loss sequence, end to end."""
    dq._download_queue = _entries()
    dq.DownloadQueue.save()
    assert len(json.loads(store.read_text())) == 2

    store.write_text("}{ broken")            # another writer catches it mid-write
    dq.DownloadQueue.load()                  # previously: reset to []
    dq.DownloadQueue.save()                  # previously: wrote [] over the file

    dq.DownloadQueue.load()
    assert len(dq.get_queue()) == 2


def test_save_is_atomic_so_a_reader_never_sees_a_partial_file(store):
    """No truncate-in-place: the file is either the old one or the new one."""
    dq._download_queue = _entries(1)
    dq.DownloadQueue.save()
    original = store.read_text()

    big = [{"id": f"m{i}", "title": "x" * 500} for i in range(200)]
    dq._download_queue = big

    seen = []
    real_replace = os.replace

    def watching_replace(src, dst):
        # Mid-save, before the swap, a reader must still get valid JSON.
        seen.append(store.read_text())
        return real_replace(src, dst)

    dq.os.replace = watching_replace
    try:
        dq.DownloadQueue.save()
    finally:
        dq.os.replace = real_replace

    assert seen and seen[0] == original
    json.loads(seen[0])                      # parses: never a partial write
    assert len(json.loads(store.read_text())) == 200


def test_no_temp_file_is_left_behind(store):
    dq._download_queue = _entries(1)
    dq.DownloadQueue.save()
    assert not (store.parent / (store.name + ".tmp")).exists()
