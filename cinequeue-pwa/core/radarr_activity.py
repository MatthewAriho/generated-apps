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
import re
from datetime import datetime, timedelta, timezone

from .download_queue import is_release_of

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


def _protocol(raw):
    """History sends Radarr's enum number where the queue sends its name."""
    text = str(raw or "").lower()
    return {"0": "", "1": "usenet", "2": "torrent"}.get(text, text)


def _movie_bits(record):
    movie = record.get("movie") or {}
    title = movie.get("title") or record.get("title") or record.get("sourceTitle") or "Unknown"
    return title, movie.get("year"), movie.get("id") or record.get("movieId")


def _poster(record):
    for image in (record.get("movie") or {}).get("images") or []:
        if image.get("coverType") == "poster" and image.get("remoteUrl"):
            return image["remoteUrl"].replace("/t/p/original/", "/t/p/w342/")
    return ""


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
        "poster_url": _poster(record),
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
        "protocol": _protocol(data.get("protocol") or data.get("downloadProtocol")),
        "indexer": data.get("indexer") or "",
        "download_client": data.get("downloadClient") or "",
        "time_left": "",
        "eta": "",
        "added": at.isoformat() if at else None,
        "messages": [data["reason"]] if data.get("reason") else [],
        "source": "history",
        "poster_url": _poster(record),
        "release_title": record.get("sourceTitle") or "",
    }


# CineQueue's own queue statuses -> ours. Everything before the bytes start
# moving is "queued" from the user's point of view; the distinction between
# searching and grabbing is an implementation detail of the pipeline.
LOCAL_STATUS = {
    "queued": "queued", "searching": "queued", "results_found": "queued",
    "grabbing": "queued", "downloading": "downloading",
    "complete": "completed", "failed": "failed", "no_results": "failed",
}


def from_local(entry):
    """Normalise a CineQueue queue entry.

    These are downloads THIS app started. They must appear even when Radarr is
    unreachable — making the screen depend entirely on Radarr meant a queued
    film disappeared the moment the arr stack was down, which looks like the
    download was lost.
    """
    status = LOCAL_STATUS.get(entry.get("status"), "queued")
    # The local queue stores progress as a 0-1 fraction; ours is a percentage.
    progress = round(_num(entry.get("progress")) * 100, 1)
    added = entry.get("added_at") or ""
    at = parse_time(added.replace(" ", "T")) if added else None
    error = entry.get("error") or ""
    if entry.get("status") == "no_results" and not error:
        error = "No releases found by Radarr."

    return {
        "id": f"l{entry.get('id')}",
        "queue_id": None,
        "local_id": entry.get("id"),
        "download_id": "",
        "title": entry.get("title") or "Unknown",
        "year": entry.get("year"),
        "movie_id": entry.get("radarr_id"),
        "status": status,
        "progress": progress,
        "size": _num(entry.get("size_bytes")),
        "size_left": 0.0,
        "quality": "",
        "protocol": "",
        "indexer": "",
        "download_client": "",
        "time_left": "",
        "eta": "",
        "added": at.isoformat() if at else None,
        "messages": [error] if error else [],
        "source": "cinequeue",
        "poster_url": entry.get("poster_url") or "",
        "release_title": "",
    }


# A grab takes a moment to reach the queue; after this it isn't coming.
LOST_AFTER = timedelta(hours=1)


def _is_same_film(item, local):
    if local["movie_id"] and local["movie_id"] == item["movie_id"]:
        return True
    if is_release_of(item["release_title"], local):
        return True
    return (item["title"].lower().strip() == local["title"].lower().strip()
            and str(item["year"] or "") == str(local["year"] or ""))


def _settle_grabs(items, queue_known, now):
    """Decide what a grab that never reached the queue should say.

    Superseded by anything else for the same film: drop it. Otherwise, once the
    queue has had time to pick it up and hasn't, it needs a person. "Queued"
    for six days is not true.
    """
    others = {i["movie_id"] for i in items
              if i["movie_id"] and not (i["source"] == "history" and i["status"] == "queued")}
    kept, waiting = [], set()
    for i in items:
        if i["source"] == "history" and i["status"] == "queued":
            if i["movie_id"] and (i["movie_id"] in others or i["movie_id"] in waiting):
                continue
            waiting.add(i["movie_id"])
            at = parse_time(i["added"])
            if queue_known and at and now - at > LOST_AFTER:
                i["status"] = "stuck"
                i["messages"] = i["messages"] or ["Radarr found a copy, but it never started."]
        kept.append(i)
    return kept


def build_activity(queue_records, history_records, local_entries=None,
                   queue_known=False, now=None):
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

    items = _settle_grabs(items, queue_known, now or datetime.now(timezone.utc))

    # CineQueue's own entries last, and only when Radarr isn't already showing
    # the same film — otherwise a download this app started appears twice, once
    # with Radarr's live detail and once with our thinner copy.
    for entry in local_entries or []:
        item = from_local(entry)
        if not any(_is_same_film(other, item) for other in items):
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


def _time_left(raw):
    """Radarr's "1.02:03:04" as "1 day 2 h"."""
    m = re.match(r"(?:(\d+)\.)?(\d+):(\d+):", str(raw or ""))
    if not m:
        return ""
    days, hours, minutes = (int(x or 0) for x in m.groups())
    if days:
        return f"{days} day{'s' if days > 1 else ''} {hours} h left"
    if hours:
        return f"{hours} h {minutes} min left"
    return f"{minutes} min left" if minutes else "Almost done"


def _size(n):
    return "" if not n else (f"{n / 1e9:.0f} GB" if n >= 1e10 else
                             f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB")


def describe(item):
    """One line saying what is going on, in words rather than Radarr's codes."""
    status, first = item["status"], (item["messages"] or [""])[0]
    if status in ("stuck", "failed"):
        if "stalled" in first.lower():
            return "Stuck, no one is sharing it"
        if status == "stuck" and item["source"] == "queue" and item["progress"] >= 100:
            return "Downloaded, but Radarr can’t add it"
        return first or ("It failed" if status == "failed" else "Needs a look")
    parts = {"queued": ["Queued"], "importing": ["Adding it to Plex"]}.get(status, [])
    parts.append(_size(item["size"]))
    if status == "downloading":
        parts.append(_time_left(item["time_left"]))
    return ", ".join(p for p in parts if p) or ("Starting" if status == "downloading" else "")


def explain_radarr_error(exc, url):
    """Turn a urllib failure into something a person can act on.

    The raw text is useless on a phone — "<urlopen error [Errno 99] Cannot
    assign requested address>" tells the user nothing about which of the three
    likely causes (stack down, wrong URL, bad key) they're looking at.
    """
    import urllib.error

    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return f"Radarr rejected the API key (HTTP {exc.code}). Check it in Settings."
        if exc.code == 404:
            return (f"Reached {url} but not Radarr's API (404). "
                    "Check the URL — it should be the base address, e.g. http://localhost:7878")
        return f"Radarr returned HTTP {exc.code}."
    text = str(exc).lower()
    if "refused" in text or "cannot assign" in text or "unreachable" in text:
        return (f"Can't reach Radarr at {url}. Is the arr stack running? "
                "Settings has a start button for it.")
    if "timed out" in text or "timeout" in text:
        return f"Radarr at {url} didn't respond in time."
    if "name or service not known" in text or "nodename nor servname" in text:
        return f"Can't resolve the host in {url}. Check the URL in Settings."
    return f"Radarr error: {exc}"
