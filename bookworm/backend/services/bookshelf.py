"""Bookshelf integration (the maintained Readarr fork).

Replaces Readarr, which was retired: its metadata host api.bookinfo.club
expired and its DNS records were purged, so /book/lookup could never return
results again. Bookshelf keeps Readarr's /api/v1 surface, so this client is
essentially unchanged apart from names and defaults.

Two things that make it actually work — both were missing before:

1. **API key auto-discovery.** Bookshelf writes its key to config.xml inside its
   config volume, bind-mounted under the same DATA_PATH the backend already
   uses. The key is read from disk when BOOKSHELF_API_KEY isn't set, removing
   the manual copy step that was previously skipped.

2. **Sensible base URL.** Both containers share the `bookworm` compose network,
   so the in-network address is http://bookshelf:8787. BOOKSHELF_PORT (8788) is
   the *host* mapping and is NOT what the API container should talk to.
   Override with BOOKSHELF_URL if it runs elsewhere.

Legacy READARR_* env vars and the old readarr config dir are still honoured so
an existing deployment keeps working during the switch.
"""
import os
import re
from typing import Any, Dict, List, Optional

import httpx

DEFAULT_URL = "http://bookshelf:8787"
API = "/api/v1"

_cached_api_key: Optional[str] = None


def _config_xml_candidates() -> List[str]:
    """Bookshelf's config dir first, then the legacy Readarr one."""
    data_path = os.getenv("DATA_PATH", "/data")
    return [
        os.path.join(data_path, "bookshelf", "config", "config.xml"),
        os.path.join(data_path, "readarr", "config", "config.xml"),
    ]


def _config_xml_path() -> str:
    for path in _config_xml_candidates():
        if os.path.exists(path):
            return path
    return _config_xml_candidates()[0]


def _api_key_from_config() -> Optional[str]:
    """Read <ApiKey> out of the app's config.xml, if the volume is visible."""
    for path in _config_xml_candidates():
        try:
            with open(path, "r", encoding="utf-8") as fh:
                match = re.search(r"<ApiKey>([^<]+)</ApiKey>", fh.read())
                if match:
                    return match.group(1).strip()
        except OSError:
            continue
    return None


def get_api_key() -> Optional[str]:
    """Explicit env var wins; otherwise fall back to the app's own config.xml.

    Only SUCCESSFUL reads are cached. Caching the miss (the previous behaviour,
    `_cached_api_key = ... or ""`) was a real bug: compose starts bookworm-api
    before Bookshelf has generated its config.xml, so the first lookup
    legitimately fails — and because "" is not None, that empty result was then
    cached forever. The result was a permanent "No API key found" until the API
    container happened to be restarted. Re-reading on a miss is cheap and picks
    the key up as soon as Bookshelf writes it.
    """
    global _cached_api_key
    env_key = (os.getenv("BOOKSHELF_API_KEY") or os.getenv("READARR_API_KEY") or "").strip()
    if env_key:
        return env_key
    if _cached_api_key:
        return _cached_api_key
    key = _api_key_from_config()
    if key:
        _cached_api_key = key
    return key or None


def get_base_url() -> str:
    return (os.getenv("BOOKSHELF_URL") or os.getenv("READARR_URL") or DEFAULT_URL).rstrip("/")


def is_configured() -> bool:
    return bool(get_api_key())


def _client() -> httpx.AsyncClient:
    key = get_api_key()
    if not key:
        raise RuntimeError(
            "Bookshelf API key not found. Set BOOKSHELF_API_KEY, or make sure "
            f"{_config_xml_path()} is readable by the API container."
        )
    return httpx.AsyncClient(
        base_url=get_base_url(),
        headers={"X-Api-Key": key},
        timeout=20.0,
    )



def _raise_with_detail(resp: "httpx.Response") -> None:
    """Turn an *arr HTTP error into a message a human can act on.

    resp.raise_for_status() produces "Client error '400 Bad Request' for url
    ..." and throws away the body — but the body is where these apps put the
    actual reason, e.g. "'Author. Foreign Author Id' must not be empty" or
    "Query successful, but no results in the configured categories". Those
    opaque toasts cost real debugging time.
    """
    if resp.status_code < 400:
        return
    detail = ""
    try:
        data = resp.json()
        if isinstance(data, list):
            # Validation failures: [{propertyName, errorMessage}, ...]
            parts = [str(d.get("errorMessage") or d.get("message") or d)
                     for d in data if isinstance(d, dict)]
            detail = "; ".join(p for p in parts if p)
        elif isinstance(data, dict):
            detail = str(data.get("message") or data.get("error") or "")
    except Exception:  # noqa: BLE001 — body may not be JSON
        detail = (resp.text or "")[:300]
    raise RuntimeError(detail.strip() or f"HTTP {resp.status_code} from {resp.request.url}")


async def _get(path: str, params: Optional[Dict[str, Any]] = None) -> Any:
    async with _client() as client:
        resp = await client.get(f"{API}{path}", params=params)
        _raise_with_detail(resp)
        return resp.json()


async def status() -> Dict[str, Any]:
    """Reachability + version, for the Settings integrations panel."""
    if not is_configured():
        return {"configured": False, "reachable": False,
                "error": "No API key found", "url": get_base_url()}
    try:
        data = await _get("/system/status")
        return {
            "configured": True,
            "reachable": True,
            "url": get_base_url(),
            "version": data.get("version"),
            "app_name": data.get("appName", "Bookshelf"),
        }
    except Exception as exc:  # noqa: BLE001 — surfaced to the UI as-is
        return {"configured": True, "reachable": False,
                "url": get_base_url(), "error": str(exc)}


def _author_from_item(item: Dict[str, Any]) -> Optional[str]:
    """Best-effort author name out of a /book/lookup result.

    The nested `author` object is null on lookup responses — the only carrier is
    `authorTitle`, which is the sort-name with the book title appended, e.g.
    "herbert, frank Dune" for "Dune". So: strip the trailing title, then flip
    "last, first" into "First Last". Falls back to the raw value if it doesn't
    match that shape.
    """
    nested = item.get("author") or {}
    if nested.get("authorName"):
        return nested["authorName"]

    raw = (item.get("authorTitle") or "").strip()
    if not raw:
        return None
    title = (item.get("title") or "").strip()
    if title and raw.lower().endswith(title.lower()):
        raw = raw[: -len(title)].strip()
    if "," in raw:
        last, _, first = raw.partition(",")
        raw = f"{first.strip()} {last.strip()}".strip()
    return " ".join(w.capitalize() if w.islower() else w for w in raw.split()) or None


async def search(term: str) -> List[Dict[str, Any]]:
    """Look up books by title/author against the app's metadata provider."""
    data = await _get("/book/lookup", {"term": term})
    results = []
    for item in data or []:
        author = item.get("author") or {}
        images = item.get("images") or []
        # Prefer `remoteUrl` (an absolute assets.hardcover.app URL the browser
        # can fetch directly). The sibling `url` is a "/MediaCoverProxy/..." path
        # that only Bookshelf can serve, and proxying it through this API can't
        # work for an <img> tag anyway — an image request carries no
        # Authorization header, so every cover 401'd. No remoteUrl => no image,
        # which beats a broken one.
        cover = next((i.get("remoteUrl") for i in images
                      if i.get("coverType") == "cover" and i.get("remoteUrl")), None)
        if not cover:
            cover = next((i.get("remoteUrl") for i in images if i.get("remoteUrl")), None)
        if cover and not str(cover).startswith("http"):
            cover = None

        # Link straight to the catalogue page so a title can be opened for
        # detail/reviews without adding it first.
        hardcover_url = next(
            (l.get("url") for l in (item.get("links") or [])
             if "hardcover.app" in (l.get("url") or "")), None)
        results.append({
            "title": item.get("title"),
            "author": _author_from_item(item),
            "foreign_book_id": item.get("foreignBookId"),
            "author_foreign_id": author.get("foreignAuthorId"),
            "overview": (item.get("overview") or "")[:500],
            "year": (item.get("releaseDate") or "")[:4],
            "rating": (item.get("ratings") or {}).get("value"),
            "cover_url": cover,
            "hardcover_url": hardcover_url,
            # Already in the library? Readarr sets an id once the book is added.
            "added": bool(item.get("id")),
        })
    return results


async def root_folders() -> List[Dict[str, Any]]:
    return await _get("/rootfolder")


async def quality_profiles() -> List[Dict[str, Any]]:
    return await _get("/qualityprofile")


async def metadata_profiles() -> List[Dict[str, Any]]:
    return await _get("/metadataprofile")


async def add_book(
    foreign_book_id: str,
    root_folder: Optional[str] = None,
    quality_profile_id: Optional[int] = None,
    search_for_book: bool = True,
) -> Dict[str, Any]:
    """Add a book and (by default) tell Bookshelf to start searching for it.

    Readarr requires a root folder plus quality/metadata profiles. Rather than
    forcing the UI to collect them, the first configured value of each is used
    when not supplied — that matches how a single-user install is set up.
    """
    # Resolve the specific book. The prefix matters and is provider-specific:
    # against rreading-glasses/Hardcover, "work:<id>" resolves while Readarr's
    # traditional "edition:<id>" returns nothing. Try work: first, then fall
    # back for compatibility with other metadata backends.
    book = None
    for term in (f"work:{foreign_book_id}", f"edition:{foreign_book_id}", str(foreign_book_id)):
        lookup = await _get("/book/lookup", {"term": term})
        if lookup:
            match = next(
                (b for b in lookup if str(b.get("foreignBookId")) == str(foreign_book_id)),
                lookup[0],
            )
            book = match
            break
    if not book:
        raise RuntimeError(f"Book {foreign_book_id} not found in catalogue lookup")

    if root_folder is None:
        folders = await root_folders()
        if not folders:
            raise RuntimeError("No root folder configured — add one in Bookshelf first.")
        root_folder = folders[0]["path"]

    if quality_profile_id is None:
        profiles = await quality_profiles()
        if not profiles:
            raise RuntimeError("No quality profile configured in Bookshelf.")
        quality_profile_id = profiles[0]["id"]

    metadata_profile_id = None
    try:
        meta = await metadata_profiles()
        if meta:
            metadata_profile_id = meta[0]["id"]
    except Exception:  # noqa: BLE001 — optional; Readarr defaults if omitted
        pass

    # Readarr's data model is author-centric: POST /book is rejected with
    # "'Author. Foreign Author Id' must not be empty" unless the nested author
    # carries a foreignAuthorId. Book lookups from this metadata provider return
    # `author: null`, so it has to be resolved separately — that missing step is
    # why Add failed with a bare 400.
    author = dict(book.get("author") or {})
    if not author.get("foreignAuthorId"):
        name = _author_from_item(book)
        candidates: List[Dict[str, Any]] = []
        for term in ([f"author:{book['authorId']}"] if book.get("authorId") else []) + \
                    ([name] if name else []):
            try:
                candidates = await _get("/author/lookup", {"term": term})
            except Exception:  # noqa: BLE001 — try the next term
                candidates = []
            if candidates:
                break
        if not candidates:
            raise RuntimeError(
                f"Couldn't resolve the author for '{book.get('title')}' — "
                "the metadata provider returned no matching author."
            )
        # Prefer an exact name match; the lookup is fuzzy.
        picked = next(
            (a for a in candidates
             if name and (a.get("authorName") or "").lower() == name.lower()),
            candidates[0],
        )
        author = {**picked, **{k: v for k, v in author.items() if v}}

    author.update({
        "qualityProfileId": quality_profile_id,
        "metadataProfileId": metadata_profile_id,
        "rootFolderPath": root_folder,
        "monitored": True,
        # Don't drag the author's whole back catalogue in — only this book.
        "monitorNewItems": "none",
        "addOptions": {"monitor": "none", "searchForMissingBooks": False},
    })

    # This metadata provider returns `editions: null`, and Readarr's add path
    # enumerates that collection — a null blows up server-side with
    # "ArgumentNullException: Value cannot be null. (Parameter 'source')",
    # surfacing as an opaque 500. Synthesise a single monitored edition from the
    # ids the lookup does give us.
    editions = book.get("editions") or []
    if not editions:
        editions = [{
            "foreignEditionId": book.get("foreignEditionId"),
            "title": book.get("title"),
            "monitored": True,
            "manualAdd": False,
        }]
    # Same defensive treatment for the other collections Readarr may iterate.
    for key in ("genres", "images", "links"):
        if book.get(key) is None:
            book[key] = []

    payload = {
        **book,
        "editions": editions,
        "monitored": True,
        "author": author,
        "qualityProfileId": quality_profile_id,
        "metadataProfileId": metadata_profile_id,
        "rootFolderPath": root_folder,
        "addOptions": {
            "searchForNewBook": search_for_book,
        },
    }
    if metadata_profile_id is None:
        payload.pop("metadataProfileId", None)
        author.pop("metadataProfileId", None)

    async with _client() as client:
        resp = await client.post(f"{API}/book", json=payload)
        try:
            _raise_with_detail(resp)
        except RuntimeError as e:
            msg = str(e).lower()
            # Readarr surfaces "already in the library" as a raw SQLite unique
            # constraint violation, which is not something to show a user.
            if "unique constraint" in msg or "already been added" in msg:
                raise RuntimeError(
                    f"'{book.get('title')}' is already in Bookshelf."
                ) from None
            raise
        return resp.json()


async def queue() -> List[Dict[str, Any]]:
    """Current grabs/downloads, so the UI can show progress."""
    data = await _get("/queue", {"pageSize": 50, "includeBook": "true"})
    records = data.get("records", data) if isinstance(data, dict) else data
    out = []
    for rec in records or []:
        book = rec.get("book") or {}
        size = rec.get("size") or 0
        left = rec.get("sizeleft") or 0
        out.append({
            "id": rec.get("id"),
            "title": book.get("title") or rec.get("title"),
            "status": rec.get("status"),
            "tracked_status": rec.get("trackedDownloadStatus"),
            "size": size,
            "size_left": left,
            "progress": round((1 - left / size) * 100, 1) if size else 0.0,
            "error": rec.get("errorMessage"),
        })
    return out

