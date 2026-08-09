"""Regression: the Torznab bridge that makes public indexers usable by Bookshelf.

THE PROBLEM IT SOLVES
Bookshelf validates a new indexer with a *blank browse*:
    t=book&cat=7000&extended=1&offset=0&limit=100      (no q=)
Public trackers only do keyword search, so they return nothing and the indexer
POST fails with severity=error — which `forceSave=true` cannot override.
Measured against the live Prowlarr:
    The Pirate Bay  t=book blank  -> 0 items
    The Pirate Bay  t=book q=dune -> 57 items
    LimeTorrents    both          -> 0 items

So exactly one query shape was missing, not a source. This bridge answers the
blank browse from seed queries (real, grabbable releases) and proxies keyword
searches straight to Prowlarr. It runs inside bookworm-api — no extra
containers, no DHT crawler, no private tracker account.

Verified live: blank browse -> 100 items, q=dune -> 57 items, bad key -> 401.
"""
import re
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

pytest.importorskip("fastapi", reason="fastapi needed for the torznab bridge")

from routers import torznab as T  # noqa: E402


def test_caps_advertises_book_search():
    """Without book-search + book categories the client won't even try."""
    caps = T._caps_xml()
    assert 'book-search available="yes"' in caps, (
        "caps must advertise book-search, or Bookshelf treats the indexer as "
        "unusable for books."
    )
    ids = re.findall(r'category id="(\d+)"', caps)
    assert "7000" in ids and "7020" in ids, f"book categories missing from caps: {ids}"


def test_blank_browse_has_seed_queries():
    """The blank browse must be answerable — that's the whole point."""
    assert T.SEED_QUERIES, (
        "SEED_QUERIES is empty, so a blank browse returns nothing and the "
        "indexer fails validation exactly as the raw tracker did."
    )


def test_item_xml_carries_a_book_category():
    """A release with only a non-book category would be filtered out by the client."""
    rec = {
        "title": "Dune by Frank Herbert EPUB",
        "guid": "abc",
        "downloadUrl": "http://prowlarr/dl/abc",
        "size": 1234,
        "seeders": 5,
        "leechers": 1,
        "categories": [{"id": 8000, "name": "Other"}],
        "publishDate": "2024-01-01T00:00:00Z",
    }
    xml = T._item_xml(rec)
    assert "<category>7020</category>" in xml, (
        "releases whose indexer category isn't a book category must still be "
        "presented as one, else the client discards them"
    )
    assert 'name="seeders"' in xml and "<enclosure" in xml


def test_item_xml_escapes_hostile_titles():
    rec = {"title": 'Bad & <script>"x"</script>', "guid": "g", "downloadUrl": "http://x/y",
           "size": 0, "categories": [{"id": 7020}]}
    xml = T._item_xml(rec)
    assert "<script>" not in xml, "title not escaped — XML injection"
    assert "&amp;" in xml


def test_feed_declares_torznab_namespace():
    """Without the namespace the torznab:attr elements are meaningless."""
    feed = T._feed_xml([])
    assert 'xmlns:torznab="http://torznab.com/schemas/2015/feed"' in feed


def test_api_key_falls_back_to_prowlarr_key(monkeypatch):
    """Avoid inventing another secret to manage; TORZNAB_KEY still wins."""
    monkeypatch.delenv("TORZNAB_KEY", raising=False)
    monkeypatch.setenv("PROWLARR_API_KEY", "pk123")
    assert T._expected_key() == "pk123"
    monkeypatch.setenv("TORZNAB_KEY", "own-key")
    assert T._expected_key() == "own-key"


def test_bridge_is_mounted_without_jwt_prefix():
    """Bookshelf calls this server-to-server with ?apikey= and carries no JWT."""
    main = (BACKEND / "main.py").read_text()
    assert "torznab" in main, "torznab router not mounted"
    assert re.search(r"include_router\(torznab\.router\)", main), (
        "torznab must be mounted WITHOUT the /api prefix and without the auth "
        "dependency — it is not a browser-facing endpoint."
    )
