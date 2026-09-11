"""Turning Radarr's queue and history into one list the Downloads screen can show.

Radarr splits what a user thinks of as "my downloads" across two endpoints with
different shapes:

  * `/api/v3/queue`   — only ACTIVE work. A finished download leaves it within
                        minutes of importing, so a queue-only view shows nothing
                        the moment everything succeeds.
  * `/api/v3/history` — what already happened: grabbed, imported, failed. No
                        progress, no ETA.

Neither alone answers "what's downloading and what landed". This merges them,
keyed by download id so the same release appears once, with the queue's live
detail winning where both have an opinion.

The status vocabulary is deliberately ours, not Radarr's. Radarr splits state
across `status`, `trackedDownloadStatus` and `trackedDownloadState`, and the
combination that matters most — finished downloading but stuck before import —
isn't a value in any single one of them. That case is why "Children of Dune"
looked complete in qBittorrent while never appearing in Plex, so it gets its own
status rather than being folded into "downloading".
"""
from datetime import datetime, timedelta, timezone

# Our statuses, in the order a download moves through them.
STATUSES = ["queued", "downloading", "importing", "stuck", "completed", "failed"]

# Radarr history eventType values (v3).
EVENT_GRABBED = "grabbed"
EVENT_IMPORTED = "downloadFolderImported"
EVENT_FAILED = "downloadFailed"
EVENT_IGNORED = "downloadIgnored"


def _num(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_time(raw):
    """Radarr timestamps are ISO 8601, usually with a Z suffix."""
    if not raw:
        return None
    text = str(raw).strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    # Compare everything in UTC; a naive timestamp from Radarr is UTC.
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _quality(record):
    q = (record or {}).get("quality") or {}
    inner = q.get("quality") or {}
    return inner.get("name") or q.get("name") or ""


def _movie_bits(record):
    movie = record.get("movie") or {}
    title = movie.get("title") or record.get("title") or record.get("sourceTitle") or "Unknown"
    return title, movie.get("year"), movie.get("id") or record.get("movieId")


def queue_status(record):
    """Map a queue record onto our vocabulary.

    Order matters. An errored item is failed regardless of how far it got, and
    "finished downloading but not imported" must be caught before the generic
    downloading case or it hides inside a 100% progress bar forever.
    """
    status = str(record.get("status") or "").lower()
    tracked_status = str(record.get("trackedDownloadStatus") or "").lower()
    tracked_state = str(record.get("trackedDownloadState") or "").lower()

    if status == "failed" or tracked_status == "error" or tracked_state == "failedpending":
        return "failed"
    # Downloaded, but Radarr can't move it into the library: wrong path mapping,
    # no matching movie, sample detected, permissions. Invisible otherwise.
    if tracked_status == "warning" or tracked_state in ("importpending", "importblocked"):
        return "stuck"
    if tracked_state == "importing":
        return "importing"
    if tracked_state == "imported" or status == "completed":
        return "completed"
    if status in ("paused", "queued", "delay", "downloadclientunavailable"):
        return "queued"
    return "downloading"


def from_queue(record):
    """Normalise one live queue record."""
    title, year, movie_id = _movie_bits(record)
    size = _num(record.get("size"))
    left = _num(record.get("sizeleft"))
    progress = round(((size - left) / size) * 100, 1) if size > 0 else 0.0
    messages = []
    for m in record.get("statusMessages") or []:
        messages.extend(m.get("messages") or ([m.get("title")] if m.get("title") else []))
    if record.get("errorMessage"):
        messages.append(record["errorMessage"])

    added = parse_time(record.get("added"))
    return {
        "id": f"q{record.get('id')}",
        "queue_id": record.get("id"),
        "download_id": record.get("downloadId") or "",
        "title": title,
        "year": year,
        "movie_id": movie_id,
        "status": queue_status(record),
        "progress": progress,
        "size": size,
        "size_left": left,
        "quality": _quality(record),
        "protocol": (record.get("protocol") or "").lower(),
        "indexer": record.get("indexer") or "",
        "download_client": record.get("downloadClient") or "",
        "time_left": record.get("timeleft") or "",
        "eta": record.get("estimatedCompletionTime") or "",
        "added": added.isoformat() if added else None,
        "messages": [m for m in messages if m],
        "source": "queue",
        "release_title": record.get("title") or "",
    }


def from_history(record):
    """Normalise one history record."""
    event = str(record.get("eventType") or "")
    title, year, movie_id = _movie_bits(record)
    data = record.get("data") or {}
    at = parse_time(record.get("date"))

    if event == EVENT_IMPORTED:
        status, progress = "completed", 100.0
    elif event in (EVENT_FAILED, EVENT_IGNORED):
        status, progress = "failed", 0.0
    elif event == EVENT_GRABBED:
        # A grab with no queue entry and no import means it started and then
        # vanished — shown as "queued" rather than invented progress.
        status, progress = "queued", 0.0
    else:
        return None

    return {
        "id": f"h{record.get('id')}",
        "queue_id": None,
        "download_id": record.get("downloadId") or "",
        "title": title,
        "year": year,
        "movie_id": movie_id,
        "status": status,
        "progress": progress,
        "size": _num(data.get("size") or record.get("size")),
        "size_left": 0.0,
        "quality": _quality(record),
        "protocol": (data.get("protocol") or data.get("downloadProtocol") or "").lower(),
        "indexer": data.get("indexer") or "",
        "download_client": data.get("downloadClient") or "",
        "time_left": "",
        "eta": "",
        "added": at.isoformat() if at else None,
        "messages": [data["reason"]] if data.get("reason") else [],
        "source": "history",
        "release_title": record.get("sourceTitle") or "",
    }


def build_activity(queue_records, history_records):
    """One list, newest first, with live queue detail winning over history.

    Merged on downloadId: the same release shows as a `grabbed` history event
    AND a queue entry while in flight, and listing it twice would make the
    screen look like it had duplicated the download.
    """
    items, by_download = [], {}

    for record in queue_records or []:
        item = from_queue(record)
        items.append(item)
        if item["download_id"]:
            by_download[item["download_id"]] = item

    for record in history_records or []:
        item = from_history(record)
        if item is None:
            continue
        existing = by_download.get(item["download_id"]) if item["download_id"] else None
        if existing:
            # History knows when it was grabbed; the queue's `added` is when
            # Radarr last picked it up, which can be much later after a restart.
            if item["added"] and (not existing["added"] or item["added"] < existing["added"]):
                existing["added"] = item["added"]
            # An import recorded in history is authoritative over a stale queue
            # row that hasn't been cleaned up yet.
            if item["status"] == "completed" and existing["status"] in ("importing", "stuck"):
                existing["status"] = "completed"
                existing["progress"] = 100.0
            continue
        if item["download_id"]:
            by_download[item["download_id"]] = item
        items.append(item)

    items.sort(key=lambda i: i["added"] or "", reverse=True)
    return items


# ── filtering and sorting ───────────────────────────────────────────────────

SORTS = {
    "added": lambda i: i["added"] or "",
    "title": lambda i: (i["title"] or "").lower(),
    "progress": lambda i: i["progress"],
    "size": lambda i: i["size"],
    "status": lambda i: STATUSES.index(i["status"]) if i["status"] in STATUSES else 99,
}

# "In progress" is a view, not a status — it's the set a user means when they
# ask what's running right now.
STATUS_GROUPS = {
    "active": {"queued", "downloading", "importing"},
    "problem": {"stuck", "failed"},
}


def filter_activity(items, status=None, since_days=None, protocol=None,
                    quality=None, search=None, now=None):
    """Narrow the list. Every argument is optional and independent."""
    out = list(items)

    if status and status != "all":
        wanted = STATUS_GROUPS.get(status, {status})
        out = [i for i in out if i["status"] in wanted]

    if since_days:
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=float(since_days))
        kept = []
        for i in out:
            at = parse_time(i["added"])
            # An item with no timestamp is kept rather than silently dropped by
            # a date filter it can't be judged against.
            if at is None or at >= cutoff:
                kept.append(i)
        out = kept

    if protocol and protocol != "all":
        out = [i for i in out if i["protocol"] == protocol.lower()]

    if quality and quality != "all":
        out = [i for i in out if i["quality"] == quality]

    if search:
        needle = search.strip().lower()
        out = [i for i in out
               if needle in (i["title"] or "").lower()
               or needle in (i["release_title"] or "").lower()]

    return out


def sort_activity(items, sort="added", order="desc"):
    key = SORTS.get(sort, SORTS["added"])
    return sorted(items, key=key, reverse=(order != "asc"))


def summarise(items):
    """Counts per status plus the filter values actually present.

    Facets come from the data so the UI can't offer a filter that matches
    nothing — an empty result from a control you just used reads as a bug.
    """
    counts = {s: 0 for s in STATUSES}
    for i in items:
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    counts["all"] = len(items)
    counts["active"] = sum(counts.get(s, 0) for s in STATUS_GROUPS["active"])
    counts["problem"] = sum(counts.get(s, 0) for s in STATUS_GROUPS["problem"])
    return {
        "counts": counts,
        "qualities": sorted({i["quality"] for i in items if i["quality"]}),
        "protocols": sorted({i["protocol"] for i in items if i["protocol"]}),
    }
