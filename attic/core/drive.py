"""What's in each account, and what the rules point out. Nothing here moves anything."""
from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime, timedelta

from . import google, words

FOLDER, SHORTCUT = "application/vnd.google-apps.folder", "application/vnd.google-apps.shortcut"
KINDS = {"docs": "PDFs and documents", "pictures": "Pictures", "video": "Video", "audio": "Audio", "archives": "Zips and archives", "other": "Other files"}
ENDS = {"docs": "pdf doc docx odt rtf txt md csv tsv xls xlsx ods ppt pptx odp pages numbers key epub mobi tex xps",
        "pictures": "jpg jpeg png gif webp heic heif bmp tif tiff svg psd raw cr2 cr3 nef arw dng orf",
        "video": "mp4 mov mkv avi webm m4v wmv flv mpg mpeg 3gp mts m2ts",
        "audio": "mp3 m4a wav flac ogg opus aac wma aif aiff",
        "archives": "zip rar 7z tar gz tgz bz2 xz zst iso dmg"}
BY_END = {e: k for k, es in ENDS.items() for e in es.split()}
RULES = [{"id": 1, "name": "Big videos", "kinds": ["video"], "mb": 100, "days": 365, "accounts": []},
         {"id": 2, "name": "Old archives", "kinds": ["archives"], "mb": 0, "days": 730, "accounts": []},
         {"id": 3, "name": "Old documents", "kinds": ["docs"], "mb": 0, "days": 365, "accounts": []}]
AGES, SIZES = (0, 182, 365, 730, 1095), (0, 10, 100, 500, 1024)
_scanning = {}
_lock = threading.Lock()


def kind(mime, name) -> str:
    if mime == FOLDER:
        return "folder"
    if mime.startswith("application/vnd.google-apps"):
        return "google"
    end = name.rpartition(".")[2].lower() if "." in name else ""
    if end in BY_END:
        return BY_END[end]
    top = mime.partition("/")[0]
    return {"image": "pictures", "video": "video", "audio": "audio", "text": "docs"}.get(top) or ("docs" if mime == "application/pdf" else "archives" if "zip" in mime else "other")


def _when(iso):
    return (iso or "")[:19]


def row(aid, f, paths) -> dict:
    """What Attic remembers about one file."""
    people = [p.get("displayName") or p.get("emailAddress") or ("Anyone with the link" if p.get("type") == "anyone" else "Others")
              for p in f.get("permissions") or [] if p.get("role") != "owner"]
    parent = (f.get("parents") or [None])[0]
    can = f.get("capabilities") or {}
    return {"account": aid, "id": f["id"], "name": f.get("name") or "Untitled", "mime": f.get("mimeType") or "", "kind": kind(f.get("mimeType") or "", f.get("name") or ""),
            "size": int(f.get("size") or 0), "quota": int(f.get("quotaBytesUsed") or 0), "md5": f.get("md5Checksum"), "sha256": f.get("sha256Checksum"), "head": f.get("headRevisionId"),
            "modified": _when(f.get("modifiedTime")), "viewed": _when(f.get("viewedByMeTime")) or None,
            # A photo from 2015 put in Drive last week was touched last week.
            "touched": max(_when(f.get("modifiedTime")), _when(f.get("viewedByMeTime")), _when(f.get("createdTime"))) or "1970-01-01T00:00:00",
            "parent": parent, "path": paths(parent), "shared": int(bool(f.get("shared"))), "people": json.dumps(people[:20]), "trashed": int(bool(f.get("trashed"))),
            "can": int(can.get("canTrash", False) and can.get("canDownload", False))}


COLUMNS = list(row("", {"id": ""}, lambda p: ""))


def _paths(folders):
    """A folder's id to its place, as a list of names kept as JSON."""
    def of(fid):
        names, seen = [], set()
        while fid in folders and fid not in seen and len(names) < 40:
            seen.add(fid)
            name, fid = folders[fid]
            names.insert(0, name)
        return json.dumps(names, ensure_ascii=False)
    return of


def scan(store, aid):
    """Reads the whole list again, and swaps it in at the end."""
    with _lock:
        one = _scanning.setdefault(aid, threading.Lock())
    with one:
        q = google.quota(store, aid)
        live, trash = list(google.every(store, aid)), list(google.every(store, aid, trashed=True))
        of = _paths({f["id"]: (f.get("name") or "Untitled", (f.get("parents") or [None])[0]) for f in live + trash if f.get("mimeType") == FOLDER})
        rows = [row(aid, f, of) for f in live if f.get("mimeType") not in (FOLDER, SHORTCUT)] + [row(aid, f, of) for f in trash]
        used = int(q.get("usage") or 0)
        with store.db() as db:
            db.execute("DELETE FROM files WHERE account = ?", (aid,))
            db.executemany(f"INSERT OR REPLACE INTO files ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})", [[r[c] for c in COLUMNS] for r in rows])
            db.execute('UPDATE accounts SET used = ?, "limit" = ?, drive = ?, trash = ?, scanned = ?, problem = NULL WHERE id = ?',
                       (used, int(q["limit"]) if q.get("limit") else None, int(q.get("usageInDrive") or 0), int(q.get("usageInDriveTrash") or 0), time.time(), aid))
            db.execute("INSERT OR REPLACE INTO usage VALUES (?, ?, ?)", (aid, date.today().isoformat(), used))
            db.execute("DELETE FROM usage WHERE day < ?", ((date.today() - timedelta(days=400)).isoformat(),))
        _notice_trash(store, aid, {r["id"] for r in rows if r["trashed"]}, {r["id"] for r in rows if not r["trashed"]})


def _notice_trash(store, aid, trashed, live):
    """Whether the originals are still in Drive's trash, or you took them out, or they're gone."""
    for a in store.rows("SELECT id, file FROM archive WHERE account = ? AND gone = 0 AND trashed IS NOT NULL", aid):
        if a["file"] in live:
            store.run("UPDATE archive SET trashed = NULL, back = COALESCE(back, 'Drive') WHERE id = ?", a["id"])
        elif a["file"] not in trashed:
            store.run("UPDATE archive SET gone = 1 WHERE id = ?", a["id"])


# ── finding files ──
FREE = ("f.trashed = 0 AND f.kind NOT IN ('google', 'folder') AND f.can = 1 AND f.md5 IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM items i JOIN jobs j ON j.id = i.job WHERE i.account = f.account AND i.file = f.id AND j.state IN ('queued', 'running', 'stopped') AND i.state IN ('waiting', 'copying', 'copied'))")


def _where(kinds=(), mb=0, days=0, accounts=(), q=""):
    sql, args = [], []
    if kinds:
        sql.append(f"f.kind IN ({', '.join('?' * len(kinds))})")
        args += kinds
    if accounts:
        sql.append(f"f.account IN ({', '.join('?' * len(accounts))})")
        args += accounts
    if mb:
        sql.append("f.quota >= ?")
        args.append(mb * 1024 * 1024)
    if days:
        sql.append("f.touched < ?")
        args.append((datetime.utcnow() - timedelta(days=days)).isoformat(timespec="seconds"))
    for w in q.split()[:8]:
        sql.append("f.name LIKE ? ESCAPE '\\'")
        args.append("%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    return sql, args


def rules(store) -> list[dict]:
    return store.get("rules", RULES)


def about(rule, store) -> str:
    kinds = " or ".join(KINDS[k].lower() if k != "docs" else KINDS[k] for k in rule["kinds"]) or "any file"
    names = {a["id"]: a["name"] for a in store.accounts()}
    where = [names[a] for a in rule["accounts"] if a in names]
    parts = [kinds[0].upper() + kinds[1:] + (f" over {words.size(rule['mb'] * 1024 * 1024)}" if rule["mb"] else ""),
             f"not opened for {words.span(rule['days'])}" if rule["days"] else "", f"in {' and '.join(where)}" if where else ""]
    return ", ".join(p for p in parts if p)


def _rule_sql(rule):
    # Shared files are never pointed out, nor ones that take no space, nor ones you said "not now" to.
    sql, args = _where(rule["kinds"], rule["mb"], rule["days"], rule["accounts"])
    return " AND ".join([FREE, "f.shared = 0", "f.quota > 0", "NOT EXISTS (SELECT 1 FROM later l WHERE l.key = 'file:' || f.account || ':' || f.id AND l.until > ?)"] + sql), [date.today().isoformat()] + args


def pointed_out(store, only=None) -> list[dict]:
    """Every file some rule points to, once each, largest first."""
    hidden, use = store.hidden(), [r for r in rules(store) if only in (None, r["id"])]
    use = [r for r in use if only or f"rule:{r['id']}" not in hidden]
    if not use:
        return []
    parts = [_rule_sql(r) for r in use]
    return store.rows(f"SELECT f.* FROM files f WHERE {' OR '.join(f'({s})' for s, _ in parts)} ORDER BY f.quota DESC, f.name", *[a for _, args in parts for a in args])


def find(store, view="all", kinds=(), mb=0, days=0, accounts=(), q="", at=0, count=100):
    """The Files screen's other lists: everything, or what's shared."""
    sql, args = _where(kinds, mb, days, accounts, q)
    base = " AND ".join([FREE, f"f.shared = {int(view == 'shared')}"] + sql)
    total = store.row(f"SELECT COUNT(*) n, COALESCE(SUM(f.quota), 0) b FROM files f WHERE {base}", *args)
    return total["n"], total["b"], store.rows(f"SELECT f.* FROM files f WHERE {base} ORDER BY f.quota DESC, f.name LIMIT ? OFFSET ?", *args, count, at)


def google_docs(store) -> int:
    return store.row("SELECT COUNT(*) n FROM files WHERE trashed = 0 AND kind = 'google'")["n"]


def duplicates(store) -> list[list[dict]]:
    """Files with the same contents, by checksum. The one touched last comes first."""
    rows = store.rows(f"""SELECT f.* FROM files f JOIN (SELECT md5, size FROM files WHERE trashed = 0 AND md5 IS NOT NULL AND size > 0
        GROUP BY md5, size HAVING COUNT(*) > 1) d ON d.md5 = f.md5 AND d.size = f.size WHERE {FREE} ORDER BY f.md5, f.touched DESC, f.id""")
    groups = {}
    for r in rows:
        groups.setdefault((r["md5"], r["size"]), []).append(r)
    return sorted((g for g in groups.values() if len(g) > 1), key=lambda g: -sum(x["quota"] for x in g[1:]))


# ── a shelf for each account ──
BOXES = 20


def boxes(account, go) -> dict:
    """Twenty boxes are a full account. What's used is never drawn as none, nor as more than there is."""
    limit, used = account["limit"], account["used"] or 0
    if not limit:
        return {}
    parts = {"trash": account["trash"] or 0, "go": go}
    parts["drive"] = max((account["drive"] or 0) - parts["trash"] - go, 0)
    parts["other"] = max(used - (account["drive"] or 0), 0)
    whole = sum(parts.values())
    n = min(BOXES, max(round(used / limit * BOXES), 1 if used else 0))
    if not whole:
        return {k: 0 for k in parts}
    share = {k: v / whole * n for k, v in parts.items()}
    got = {k: int(v) for k, v in share.items()}
    for k in sorted(share, key=lambda k: got[k] - share[k])[:n - sum(got.values())]:
        got[k] += 1
    return got


def full_in(store, aid, limit):
    """Days until the account is full at the last month's pace, or None if it isn't heading there."""
    since = (date.today() - timedelta(days=30)).isoformat()
    days = store.rows("SELECT day, used FROM usage WHERE account = ? AND day >= ? ORDER BY day", aid, since)
    if not limit or len(days) < 7:
        return None
    first, last = days[0], days[-1]
    over = (date.fromisoformat(last["day"]) - date.fromisoformat(first["day"])).days
    pace = (last["used"] - first["used"]) / over if over >= 7 else 0
    return max((limit - last["used"]) / pace, 0) if pace > 0 else None
