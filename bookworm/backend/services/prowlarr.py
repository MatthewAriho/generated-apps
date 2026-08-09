import os
from typing import List, Dict, Any

import httpx


def _get_config():
    url = os.getenv("PROWLARR_URL", "").rstrip("/")
    key = os.getenv("PROWLARR_API_KEY", "")
    return url, key


def _client(url: str, key: str) -> httpx.AsyncClient:
    headers = {"X-Api-Key": key} if key else {}
    return httpx.AsyncClient(base_url=url, headers=headers, timeout=15.0)


async def search(query: str) -> List[Dict[str, Any]]:
    url, key = _get_config()
    if not url:
        raise RuntimeError("Prowlarr is not configured. Set PROWLARR_URL and PROWLARR_API_KEY.")
    async with _client(url, key) as client:
        resp = await client.get(
            "/api/v1/search",
            params={"query": query, "categories": [7000, 7020]},
        )
        if resp.status_code >= 400:
            # Same reasoning as download(): the body carries the real reason,
            # raise_for_status() would discard it.
            detail = ""
            try:
                detail = (resp.json() or {}).get("message") or ""
            except Exception:  # noqa: BLE001
                detail = (resp.text or "")[:200]
            raise RuntimeError(detail or f"Prowlarr returned HTTP {resp.status_code}")
        data = resp.json()

    results = []
    for item in data:
        results.append({
            "guid": item.get("guid"),
            "title": item.get("title"),
            "indexer": item.get("indexer"),
            "indexer_id": item.get("indexerId"),
            "size": item.get("size"),
            "seeders": item.get("seeders"),
            "leechers": item.get("leechers"),
            "download_url": item.get("downloadUrl"),
            "info_url": item.get("infoUrl"),
            "publish_date": item.get("publishDate"),
        })
    return results


async def download(guid: str, indexer_id: int) -> Dict[str, Any]:
    """Send a release to Prowlarr's download client.

    Prowlarr answers every grab failure with a bare HTTP 500, so the useful
    detail is only in the response body. Two are common and both were showing
    up as an unreadable "Server error '500'" in the UI:

      * "Torrent Download client isn't configured yet" — Prowlarr needs its OWN
        download client; the one attached to Bookshelf doesn't count.
      * "Download client failed to add torrent by url" — usually the torrent is
        ALREADY in the client (qBittorrent rejects a duplicate hash), which is
        not really an error worth alarming the user about.
    """
    url, key = _get_config()
    if not url:
        raise RuntimeError("Prowlarr is not configured.")
    async with _client(url, key) as client:
        resp = await client.post(
            "/api/v1/search",
            json={"guid": guid, "indexerId": indexer_id},
        )
        if resp.status_code >= 400:
            detail = ""
            try:
                detail = (resp.json() or {}).get("message") or ""
            except Exception:  # noqa: BLE001 — body may not be JSON
                detail = (resp.text or "")[:200]
            low = detail.lower()
            if "isn't configured" in low or "is not configured" in low:
                raise RuntimeError(
                    "Prowlarr has no download client configured. Add one in "
                    "Prowlarr → Settings → Download Clients."
                )
            if "failed to add torrent" in low:
                raise RuntimeError(
                    "The download client rejected it — this release is most "
                    "likely already in qBittorrent."
                )
            raise RuntimeError(detail or f"Prowlarr returned HTTP {resp.status_code}")
        return resp.json()
