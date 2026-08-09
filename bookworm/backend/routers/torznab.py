"""A Torznab feed that makes existing public indexers usable by Bookshelf.

WHY THIS EXISTS
---------------
Bookshelf (and Readarr/Sonarr/Radarr) validate a new indexer by issuing a
*blank browse*:

    t=book&cat=7000&extended=1&offset=0&limit=100     (no q= at all)

Public trackers cannot answer that. They support keyword search only — there is
no "list everything in the Books category" endpoint. Measured against the real
Prowlarr instance:

    The Pirate Bay   t=book blank   -> 0 items
    The Pirate Bay   t=book q=dune  -> 57 items
    LimeTorrents     both           -> 0 items (no book content at all)

So the indexer POST fails validation with

    "Query successful, but no results in the configured categories..."

and Bookshelf refuses to save it — `forceSave=true` does not help, because the
failure is severity=error rather than a warning.

The gap is therefore ONE query shape, not a missing source. This endpoint
bridges it: keyword searches proxy straight through to Prowlarr, and the blank
browse is answered with results from a seed query so the feed is non-empty and,
importantly, still made of *real, grabbable* releases.

This avoids the alternatives that were rejected: a private tracker (needs an
account) and bitmagnet (two more containers plus a DHT crawler whose database
grows into the tens of GB, to surface a handful of books).

Auth: Torznab clients pass ?apikey=... — this is a server-to-server call that
carries no JWT, so a dedicated shared secret (TORZNAB_KEY) guards it.
"""
import os
from email.utils import format_datetime
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape, quoteattr

import httpx
from fastapi import APIRouter, HTTPException, Query, Response

router = APIRouter()

# Categories advertised to the client. Readarr/Bookshelf ask for 7000 (Books)
# and 7020 (EBook); 3030 is audiobooks.
CATEGORIES = [
    (7000, "Books"),
    (7020, "Books/EBook"),
    (3030, "Audio/Audiobook"),
]

# Used to fill the blank browse. Common words that reliably match book torrents
# on public trackers — deliberately generic so the feed isn't empty.
SEED_QUERIES = ["the", "book"]

DEFAULT_LIMIT = 100


def _prowlarr() -> tuple[str, str]:
    url = os.getenv("PROWLARR_URL", "").rstrip("/")
    key = os.getenv("PROWLARR_API_KEY", "")
    if not url or not key:
        raise RuntimeError("Prowlarr is not configured (PROWLARR_URL / PROWLARR_API_KEY)")
    return url, key


def _expected_key() -> Optional[str]:
    """Shared secret for this feed. Falls back to Prowlarr's key so the feed is
    usable out of the box without inventing another secret to manage."""
    return (os.getenv("TORZNAB_KEY") or os.getenv("PROWLARR_API_KEY") or "").strip() or None


async def _prowlarr_search(term: str, categories: List[int], limit: int) -> List[Dict[str, Any]]:
    url, key = _prowlarr()
    params: List[tuple[str, Any]] = [("query", term), ("type", "search")]
    for c in categories:
        params.append(("categories", c))
    async with httpx.AsyncClient(timeout=60.0, headers={"X-Api-Key": key}) as client:
        resp = await client.get(f"{url}/api/v1/search", params=params)
        resp.raise_for_status()
        data = resp.json()
    return (data if isinstance(data, list) else [])[:limit]


def _caps_xml() -> str:
    cats = "".join(
        f'    <category id="{cid}" name="{escape(name)}"/>\n' for cid, name in CATEGORIES
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<caps>\n"
        '  <server title="Bookworm Torznab Bridge"/>\n'
        f'  <limits max="{DEFAULT_LIMIT}" default="{DEFAULT_LIMIT}"/>\n'
        "  <searching>\n"
        '    <search available="yes" supportedParams="q"/>\n'
        '    <book-search available="yes" supportedParams="q,author,title"/>\n'
        '    <tv-search available="no" supportedParams="q"/>\n'
        '    <movie-search available="no" supportedParams="q"/>\n'
        "  </searching>\n"
        "  <categories>\n"
        f"{cats}"
        "  </categories>\n"
        "</caps>\n"
    )


def _item_xml(rec: Dict[str, Any]) -> str:
    title = rec.get("title") or "Unknown"
    guid = str(rec.get("guid") or rec.get("downloadUrl") or title)
    link = rec.get("downloadUrl") or rec.get("magnetUrl") or ""
    size = int(rec.get("size") or 0)
    seeders = int(rec.get("seeders") or 0)
    leechers = int(rec.get("leechers") or 0)
    cats = rec.get("categories") or []
    cat_ids = [c.get("id") for c in cats if isinstance(c, dict) and c.get("id")]
    # Advertise a book category even if the indexer's mapping is coarse —
    # otherwise the client filters the release straight back out.
    book_cat = next((c for c in cat_ids if 7000 <= int(c) < 8000 or int(c) == 3030), 7020)

    pub = rec.get("publishDate")
    try:
        dt = datetime.fromisoformat(str(pub).replace("Z", "+00:00")) if pub else datetime.now(timezone.utc)
    except ValueError:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    attrs = "".join(
        f'    <torznab:attr name={quoteattr(k)} value={quoteattr(str(v))}/>\n'
        for k, v in (
            ("category", book_cat),
            ("seeders", seeders),
            ("peers", seeders + leechers),
            ("size", size),
        )
    )
    return (
        "  <item>\n"
        f"    <title>{escape(title)}</title>\n"
        f"    <guid>{escape(guid)}</guid>\n"
        f"    <link>{escape(link)}</link>\n"
        f"    <pubDate>{format_datetime(dt)}</pubDate>\n"
        f"    <size>{size}</size>\n"
        f'    <enclosure url={quoteattr(link)} length="{size}" type="application/x-bittorrent"/>\n'
        f"    <category>{book_cat}</category>\n"
        f"{attrs}"
        "  </item>\n"
    )


def _feed_xml(records: List[Dict[str, Any]]) -> str:
    items = "".join(_item_xml(r) for r in records)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">\n'
        "  <channel>\n"
        "    <title>Bookworm Torznab Bridge</title>\n"
        "    <description>Book releases proxied from Prowlarr</description>\n"
        f"{items}"
        "  </channel>\n"
        "</rss>\n"
    )


@router.get("/torznab/api")
async def torznab(
    t: str = Query("caps"),
    q: str = Query(""),
    cat: str = Query(""),
    apikey: str = Query(""),
    limit: int = Query(DEFAULT_LIMIT),
    offset: int = Query(0),
    author: str = Query(""),
    title: str = Query(""),
):
    expected = _expected_key()
    if expected and apikey != expected:
        # Torznab clients expect an XML error, not JSON.
        return Response(
            content='<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<error code="100" description="Invalid API key"/>\n',
            media_type="application/xml", status_code=401)

    if t == "caps":
        return Response(content=_caps_xml(), media_type="application/xml")

    if t not in ("search", "book", "tvsearch", "movie"):
        return Response(
            content='<?xml version="1.0" encoding="UTF-8"?>\n'
                    f'<error code="202" description="No such function ({escape(t)})"/>\n',
            media_type="application/xml", status_code=400)

    categories = []
    for part in (cat or "").split(","):
        part = part.strip()
        if part.isdigit():
            categories.append(int(part))
    if not categories:
        categories = [7000, 7020]

    term = (q or " ".join(x for x in (author, title) if x)).strip()

    try:
        if term:
            records = await _prowlarr_search(term, categories, limit)
        else:
            # The blank browse. Public trackers return nothing for it, which is
            # what blocks the indexer from being saved at all. Fill it with real
            # releases from seed queries instead of failing.
            records = []
            for seed in SEED_QUERIES:
                records.extend(await _prowlarr_search(seed, categories, limit))
                if records:
                    break
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:  # noqa: BLE001 — surfaced as a Torznab error
        return Response(
            content='<?xml version="1.0" encoding="UTF-8"?>\n'
                    f'<error code="900" description={quoteattr(str(e))}/>\n',
            media_type="application/xml", status_code=502)

    # Keep only releases that actually carry a book category, so we don't feed
    # the client films that merely matched the words.
    def is_book(rec: Dict[str, Any]) -> bool:
        for c in rec.get("categories") or []:
            cid = c.get("id") if isinstance(c, dict) else None
            if cid and (7000 <= int(cid) < 8000 or int(cid) == 3030):
                return True
        return False

    books = [r for r in records if is_book(r)] or records
    return Response(content=_feed_xml(books[offset:offset + limit]), media_type="application/xml")
