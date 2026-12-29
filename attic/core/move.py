"""Everything that changes your files. It only ever does what you said yes to.

Asking writes down exactly which files, as they are at that moment. The yes belongs to
that list: nothing can be added to it, and a file that has changed since is left alone.
Rules can't get here: they only make lists to look at (drive.pointed_out)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import traceback
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from . import drive, google, tools, words

ASK_LASTS = 3600
SPARE = 1024 ** 3          # always left free on the NAS
TRASH_DAYS = 30
SAME = ("head", "md5", "size", "name", "shared")
_at_work = threading.Lock()


class Refused(Exception):
    """Something the person can put right."""


class Changed(Exception):
    """This one file is left alone."""


class Halt(Exception):
    """Nothing after this would work either, so the whole job waits."""


# ── where files go ──
def root() -> Path:
    return Path(os.environ.get("ATTIC_ARCHIVE_DIR") or "/volume1/Attic")


def ready() -> str:
    """Why nothing can be saved there, or "". Attic never makes the folder: if the disk
    isn't there, a new one would quietly fill the wrong disk."""
    r = root()
    if not r.is_dir():
        return f"There’s no folder {r} on the NAS yet."
    try:
        parts().mkdir(exist_ok=True)
        probe = parts() / "probe"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        return f"Attic isn’t allowed to save in {r}."
    return ""


def parts() -> Path:
    return root() / ".attic-unfinished"


def safe(name) -> str:
    """A name every computer can open, that can't climb out of its folder. Synology's
    encrypted folders stop at 143 bytes."""
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]', "_", name).strip().rstrip(".").strip()
    if not name.strip("."):
        return "_"
    if name.startswith("."):
        name = "_" + name[1:]
    if name.lower() in ("@eadir", "#recycle", "#snapshot"):
        name = "_" + name
    stem, dot, end = name.rpartition(".")
    if not dot or len(end) > 10:
        stem, dot, end = name, "", ""
    while len((stem + " (999)" + dot + end).encode()) > 140:
        stem = stem[:-1]
    return stem.rstrip() + dot + end


def _claim(folder, name) -> Path:
    """An empty file with a name nothing else has, so two never land on each other."""
    stem, dot, end = safe(name).rpartition(".")
    if not dot:
        stem, end = end, ""
    n = 1
    while True:
        to = folder / (f"{stem}{f' ({n})' if n > 1 else ''}{dot}{end}")
        # Drive tells "A" from "a"; a phone or Windows looking at the NAS doesn't.
        if not any(p.name.lower() == to.name.lower() for p in folder.iterdir()):
            try:
                os.close(os.open(str(to), os.O_CREAT | os.O_EXCL, 0o660))
                return to
            except FileExistsError:
                pass
        n += 1


def md5_of(path) -> str:
    h = hashlib.md5()
    with open(str(path), "rb") as fh:
        for piece in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(piece)
    return h.hexdigest()


def whole(a, thorough=False) -> bool:
    """Whether an archived file is still on the NAS, as it was."""
    p = root() / a["place"]
    return p.is_file() and p.stat().st_size == a["size"] and (not thorough or md5_of(p) == a["md5"])


# ── asking ──
def _known(store, picks):
    seen, rows = set(), []
    for p in picks:
        key = (p["account"], p["id"])
        r = key not in seen and store.row("SELECT * FROM files WHERE account = ? AND id = ?", *key)
        seen.add(key)
        if r:
            rows.append(r)
    return rows


def _write(store, kind, rows, more=lambda r: {}) -> int:
    with store.db() as db:
        db.execute("DELETE FROM items WHERE job IN (SELECT id FROM jobs WHERE state = 'asked' AND asked < ?)", (time.time() - ASK_LASTS,))
        db.execute("DELETE FROM jobs WHERE state = 'asked' AND asked < ?", (time.time() - ASK_LASTS,))
        jid = db.execute("INSERT INTO jobs (kind, state, asked) VALUES (?, 'asked', ?)", (kind, time.time())).lastrowid
        db.executemany("INSERT INTO items (job, seq, account, file, was) VALUES (?, ?, ?, ?, ?)",
                       [(jid, n, r["account"], r["id"], json.dumps({**{k: r.get(k) for k in drive.COLUMNS}, **more(r)}, ensure_ascii=False)) for n, r in enumerate(rows)])
    return jid


def _busy(store, rows):
    going = {(r["account"], r["file"]) for r in store.rows("SELECT i.account, i.file FROM items i JOIN jobs j ON j.id = i.job WHERE j.state IN ('queued', 'running', 'stopped') AND i.state IN ('waiting', 'copying', 'copied')")}
    return [r for r in rows if (r["account"], r["id"]) not in going]


def ask_move(store, picks) -> int:
    rows = [r for r in _busy(store, _known(store, picks)) if not r["trashed"] and r["can"] and r["md5"] and r["kind"] not in ("google", "folder")]
    if not rows:
        raise Refused("None of those files can be moved now. Look at the list again.")
    if len(rows) > 5000:
        raise Refused("That’s more than 5,000 files. Move fewer at a time.")
    why = ready()
    if why:
        raise Refused(why)
    # The largest first, so the space comes back soonest.
    return _write(store, "move", sorted(rows, key=lambda r: -r["quota"]))


def ask_duplicates(store, keep, picks) -> int:
    kept = _known(store, [keep])
    rows = [r for r in _busy(store, _known(store, picks)) if not r["trashed"] and r["can"]]
    if not kept or kept[0]["trashed"] or not rows or any((r["account"], r["id"]) == (keep["account"], keep["id"]) or not r["md5"] or (r["md5"], r["size"]) != (kept[0]["md5"], kept[0]["size"]) for r in rows):
        raise Refused("Those files aren’t the same any more. Look at the list again.")
    return _write(store, "duplicates", rows, lambda r: {"keep": {"account": keep["account"], "id": keep["id"], "name": kept[0]["name"]}})


def ask_empty(store, aid) -> int:
    """Reads the trash again first, so the count you see is the count you get."""
    drive.scan(store, aid)
    rows = store.rows("SELECT * FROM files WHERE account = ? AND trashed = 1 ORDER BY kind = 'folder', quota DESC", aid)
    if not rows:
        raise Refused("That trash is already empty.")
    ours = {a["file"]: a for a in store.rows("SELECT * FROM archive WHERE account = ?", aid)}
    lost = [r["name"] for r in rows if r["id"] in ours and not whole(ours[r["id"]])]
    if lost:
        raise Refused(f"{words.plural(len(lost), 'file')} in this trash should be on the NAS, but {'isn’t' if len(lost) == 1 else 'aren’t'}: {', '.join(lost[:3])}. Take {'it' if len(lost) == 1 else 'them'} out of the trash in Google Drive before emptying it.")
    return _write(store, "empty", rows)


def ask_back(store, archived, aid) -> int:
    a = store.row("SELECT * FROM archive WHERE id = ?", archived)
    if not a or not store.account(aid):
        raise Refused("That file isn’t in the archive any more.")
    if not whole(a):
        raise Refused("That file isn’t on the NAS where Attic left it.")
    return _write(store, "back", [{"account": aid, "id": f"archive-{a['id']}", "name": a["name"], "size": a["size"], "quota": a["size"], "kind": a["kind"], "md5": a["md5"]}], lambda r: {"archive": a["id"]})


def ask_swap(store, pids) -> int:
    """Smaller ones Attic made, to take the place of the files in Drive they came from."""
    rows, small = [], {}
    for pid in dict.fromkeys(pids):
        p = tools.piece(store, pid)
        o = p["origin"]
        now = (_known(store, [o["from"]]) or [None])[0] if o.get("source") == "drive" and o.get("what") == "smaller" and p["state"] == "ready" else None
        if now and now["can"] and not now["trashed"] and now["md5"] == o["from"]["md5"] and p["size"] < now["size"]:
            rows.append(now)
            small[(now["account"], now["id"])] = p
    rows = _busy(store, rows)
    if not rows:
        raise Refused("The original has changed or gone since this was made, so it can’t be swapped. You can still save the smaller one.")
    if ready():
        raise Refused(ready())

    def more(r):
        p = small[(r["account"], r["id"])]
        return {"piece": p["id"], "small": {"name": p["name"], "size": p["size"], "md5": md5_of(tools.path(store, p["id"]))}}
    return _write(store, "swap", sorted(rows, key=lambda r: -r["quota"]), more)


def approve(store, jid):
    """The person's yes. It works once, and not on a question from an hour ago."""
    if not store.run("UPDATE jobs SET state = 'queued', approved = ? WHERE id = ? AND state = 'asked' AND asked > ?", time.time(), jid, time.time() - ASK_LASTS):
        raise Refused("That was too long ago. Look at the files again.")


def cancel(store, jid):
    with store.db() as db:
        if db.execute("DELETE FROM jobs WHERE id = ? AND state = 'asked'", (jid,)).rowcount:
            db.execute("DELETE FROM items WHERE job = ?", (jid,))


def stop(store, jid):
    """After the file it's on. What hasn't started stays where it is."""
    if store.run("UPDATE jobs SET state = 'ending' WHERE id = ? AND state = 'running'", jid):
        return
    if store.run("UPDATE jobs SET state = 'ended', finished = ? WHERE id = ? AND state IN ('queued', 'stopped')", time.time(), jid):
        _leave_rest(store, jid)


def go_on(store, jid):
    """The same yes, for the same files: each is checked against it again."""
    if not store.run("UPDATE jobs SET state = 'queued', problem = NULL WHERE id = ? AND state = 'stopped'", jid):
        raise Refused("That isn’t waiting any more.")


# ── doing ──
def work(store, heard=lambda job: None) -> bool:
    """Does the next approved job. Returns whether there was one."""
    with _at_work:
        # "running" here means the NAS or the app restarted in the middle.
        job = store.row("SELECT * FROM jobs WHERE state IN ('running', 'ending', 'queued') AND approved IS NOT NULL ORDER BY state = 'queued', id LIMIT 1")
        if not job:
            return False
        store.run("UPDATE jobs SET state = 'running' WHERE id = ? AND state = 'queued'", job["id"])
        do = {"move": _move, "duplicates": _duplicate, "empty": _empty, "back": _back, "swap": _swap}[job["kind"]]
        end, problem = "done", None
        for item in store.rows("SELECT * FROM items WHERE job = ? AND state IN ('waiting', 'copying', 'copied') ORDER BY seq", job["id"]):
            if store.row("SELECT state FROM jobs WHERE id = ?", job["id"])["state"] == "ending":
                end = "ended"
                break
            was = json.loads(item["was"])
            try:
                said = do(store, item, was)
                _mark(store, item, state="done", problem=said, done=was.get("size") or 0)
            except Changed as e:
                _mark(store, item, state="left", problem=str(e))
                if job["kind"] in ("move", "swap") and _part(item, was).exists():
                    _part(item, was).unlink()  # nobody will go on with it
            except google.SignedOut as e:
                end, problem = "stopped", str(e)
                break
            except google.Offline:
                end, problem = "stopped", "Google couldn’t be reached for a while."
                break
            except Halt as e:
                end, problem = "stopped", str(e)
                break
            except google.GoogleError as e:
                _mark(store, item, state="left", problem=_google_said(e))
            except OSError as e:
                end, problem = "stopped", f"The NAS couldn’t save the file: {e.strerror or e}."
                break
            except Exception:  # never let one surprise end the worker, and never carry on past one
                traceback.print_exc()
                end, problem = "stopped", "Something went wrong in Attic. The details are in its log."
                break
        if end == "done" and store.row("SELECT 1 FROM items WHERE job = ? AND state IN ('waiting', 'copying', 'copied')", job["id"]):
            end = "ended"
        store.run("UPDATE jobs SET state = ?, problem = ?, finished = ? WHERE id = ?", end, problem, time.time(), job["id"])
        if end == "ended":
            _leave_rest(store, job["id"])
        if end != "stopped":
            for aid in {i["account"] for i in store.rows("SELECT DISTINCT account FROM items WHERE job = ?", job["id"])}:
                try:
                    drive.scan(store, aid)
                except google.GoogleError:
                    pass  # the next one will catch up
        heard(store.row("SELECT * FROM jobs WHERE id = ?", job["id"]))
        return True


def _leave_rest(store, jid):
    store.run("UPDATE items SET state = 'left', problem = 'You stopped before this one.' WHERE job = ? AND state IN ('waiting', 'copying')", jid)
    # Copied but not yet trashed: the copy is good and so is the original.
    store.run("UPDATE items SET state = 'left', problem = 'Copied to the NAS. The original is still in Drive.' WHERE job = ? AND state = 'copied'", jid)


def _mark(store, item, **to):
    store.run(f"UPDATE items SET {', '.join(k + ' = ?' for k in to)} WHERE job = ? AND seq = ?", *to.values(), item["job"], item["seq"])


def _google_said(e) -> str:
    return {"cannotDownloadAbusiveFile": "Google marked this file as harmful and won’t let it be copied.", "downloadQuotaExceeded": "Google has had this file downloaded too often today. Try again tomorrow.",
            "storageQuotaExceeded": "That account is full.", "notFound": "It isn’t in Drive any more.", 404: "It isn’t in Drive any more."}.get(e.code, f"Google said: {str(e)[:150]}")


def _still(store, item, was) -> dict:
    """The file as it is now, only if it's the one that was approved."""
    try:
        now = drive.row(item["account"], google.file(store, item["account"], item["file"]), lambda p: "[]")
    except google.GoogleError as e:
        if getattr(e, "status", 0) == 404:
            raise Changed("It isn’t in Drive any more.")
        raise
    if now["trashed"] != was["trashed"]:
        raise Changed("It’s already in Drive’s trash." if now["trashed"] else "It’s not in the trash any more.")
    if not was["trashed"]:
        if now["shared"] and not was["shared"]:
            raise Changed("It has been shared since you said yes.")
        if any(now[k] != was[k] for k in SAME if k != "shared"):
            raise Changed("It has changed since you said yes.")
        if not now["can"]:
            raise Changed("Google doesn’t let this account move it.")
    return now


def _move(store, item, was):
    kept = store.row("SELECT * FROM archive WHERE account = ? AND file = ? AND md5 = ? ORDER BY id DESC", item["account"], item["file"], was["md5"])
    if item["state"] == "copied" and kept and whole(kept, thorough=True):
        # The NAS went off between putting the original in the trash and writing that down.
        try:
            now = google.file(store, item["account"], item["file"])
        except google.GoogleError as e:
            if getattr(e, "status", 0) != 404:
                raise
            now = {}
        if now.get("trashed") and (now.get("md5Checksum"), now.get("headRevisionId")) == (was["md5"], was["head"]):
            store.run("UPDATE archive SET trashed = COALESCE(trashed, ?), gone = 0, back = NULL WHERE id = ?", time.time(), kept["id"])
            return
    _still(store, item, was)
    if not (kept and whole(kept, thorough=True)):
        try:
            kept = _copy(store, item, was)
        except google.Offline:
            _still(store, item, was)  # changed half way, it looks like a line that keeps dropping
            raise
    _mark(store, item, state="copied", done=was["size"])
    _still(store, item, was)  # it may have changed while it was being copied
    after = google.set_trashed(store, item["account"], item["file"], True)
    if after.get("md5Checksum") != was["md5"] or after.get("headRevisionId") != was["head"]:
        google.set_trashed(store, item["account"], item["file"], False)
        raise Changed("It changed as it was being moved, so the original was put back.")
    store.run("UPDATE archive SET trashed = ?, gone = 0, back = NULL WHERE id = ?", time.time(), kept["id"])


def _swap(store, item, was):
    """The original goes to the NAS and is checked. Only then does the smaller one take its place."""
    small, src = was["small"], tools.path(store, was["piece"])
    kept = store.row("SELECT * FROM archive WHERE account = ? AND file = ? AND md5 = ? ORDER BY id DESC", item["account"], item["file"], was["md5"])

    def swapped():
        store.run("UPDATE archive SET swapped = ?, trashed = NULL, gone = 0, back = NULL WHERE id = ?", small["md5"], kept["id"])
    if item["state"] == "copied" and kept and whole(kept, thorough=True):
        # The NAS went off between sending the smaller one and writing that down.
        if google.file(store, item["account"], item["file"]).get("md5Checksum") == small["md5"]:
            return swapped()
    if not src.is_file() or md5_of(src) != small["md5"]:
        raise Changed("The smaller one isn’t here any more. Make it again.")
    _still(store, item, was)
    if not (kept and whole(kept, thorough=True)):
        try:
            kept = _copy(store, item, was)
        except google.Offline:
            _still(store, item, was)
            raise
    _mark(store, item, state="copied", done=was["size"])
    # Its date stays, so it isn't suddenly a new file.
    meta = {"name": small["name"], "mimeType": tools.mime(small["name"]), "modifiedTime": f"{was['modified'][:19]}.000Z"}
    sent = google.upload(store, item["account"], src, meta, meta["mimeType"], small["size"], over=item["file"], last=lambda: _still(store, item, was))
    if sent.get("md5Checksum") != small["md5"]:
        old = google.upload(store, item["account"], root() / kept["place"], {"name": was["name"], "mimeType": was["mime"], "modifiedTime": meta["modifiedTime"]}, was["mime"], was["size"], over=item["file"])
        if old.get("md5Checksum") != was["md5"]:
            raise Halt(f"What arrived in Drive was damaged, both ways. {was['name']} is safe on the NAS, in {kept['place']}.")
        raise Changed("What arrived in Drive didn’t match, so the original was put back.")
    swapped()


def _part(item, was) -> Path:
    """Where the unfinished copy of exactly this version is."""
    return parts() / hashlib.sha256(f"{item['account']}|{item['file']}|{was['head']}|{was['md5']}".encode()).hexdigest()[:40]


def _copy(store, item, was) -> dict:
    account = store.account(item["account"])
    if not account:
        raise google.SignedOut("That account isn’t connected any more.", "signed_out")
    why = ready()
    if why:
        raise Halt(why)
    part = _part(item, was)
    have = part.stat().st_size if part.exists() else 0
    if have > was["size"]:
        part.unlink()
        have = 0
    if shutil.disk_usage(str(root())).free < was["size"] - have + SPARE:
        raise Halt(f"The NAS is nearly full: {was['name']} needs {words.size(was['size'])}, and Attic leaves 1 GB free.")
    _mark(store, item, state="copying", done=have)
    if have < was["size"] or not part.exists():
        _fetch(store, item, was, part)
    # Read back from the disk, not from what was sent.
    if part.stat().st_size != was["size"] or md5_of(part) != was["md5"]:
        part.unlink()
        raise Changed("The copy didn’t match the original, so nothing was moved. Try it again.")
    folder = root() / account["folder"]
    for name in json.loads(was["path"]):
        folder = folder / safe(name)
    folder.mkdir(parents=True, exist_ok=True)
    to = _claim(folder, was["name"])
    try:
        when = datetime.fromisoformat(was["modified"]).replace(tzinfo=timezone.utc).timestamp()
        os.utime(str(part), (when, when))
    except (ValueError, OSError):
        pass  # the date is a nicety
    os.replace(str(part), str(to))
    _settle(folder)
    place = str(to.relative_to(root()))
    with store.db() as db:
        # Attic just made this name, so an older line for it is about a file you deleted.
        db.execute("DELETE FROM archive WHERE place = ?", (place,))
        jid = db.execute("INSERT INTO archive (account, file, name, kind, mime, size, md5, place, folder, parent, touched, saved) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (item["account"], item["file"], was["name"], was["kind"], was["mime"], was["size"], was["md5"], place, " / ".join(json.loads(was["path"])), was["parent"], was["touched"], time.time())).lastrowid
    return store.row("SELECT * FROM archive WHERE id = ?", jid)


def _settle(folder):
    """Makes sure the new name itself is on the disk before the original goes."""
    try:
        fd = os.open(str(folder), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _fetch(store, item, was, part):
    """Goes on from where it stopped, however often the line drops, as long as it gets further."""
    misses = 0
    while True:
        have = part.stat().st_size if part.exists() else 0
        if have >= was["size"] and part.exists():
            return
        began, seen = have, time.time()
        try:
            with google.download(store, item["account"], item["file"], have) as r, open(str(part), "ab" if have and r.status == 206 else "wb") as fh:
                if r.status != 206:
                    have = began = 0
                start = time.time()
                while True:
                    try:
                        piece = r.read(google.CHUNK)
                    except (OSError, ValueError, google.http.client.HTTPException):
                        raise google.Offline("Couldn’t reach Google.")
                    if not piece:
                        break
                    fh.write(piece)
                    have += len(piece)
                    if have > was["size"]:
                        raise Changed("It has changed since you said yes.")
                    if time.time() - seen > 1:
                        seen = time.time()
                        _mark(store, item, done=have)
                        store.run("UPDATE jobs SET rate = ? WHERE id = ?", (have - began) / max(seen - start, 1), item["job"])
                fh.flush()
                os.fsync(fh.fileno())
            if have >= was["size"]:
                return
        except google.Offline:
            pass
        except google.GoogleError as e:
            if getattr(e, "status", 0) != 416:  # 416: the part we have doesn't fit any more
                raise
            part.unlink()
        misses = 0 if have > began else misses + 1
        if misses >= google.TRIES:
            raise google.Offline("Couldn’t reach Google.")
        google.nap(min(2 ** misses, 30))


def _duplicate(store, item, was):
    k = was["keep"]
    if store.row("SELECT 1 FROM items WHERE job = ? AND account = ? AND file = ?", item["job"], k["account"], k["id"]):
        raise Changed("The one to keep was on the list too.")
    try:
        kept = google.file(store, k["account"], k["id"])
    except google.GoogleError as e:
        if getattr(e, "status", 0) == 404:
            raise Changed("The one to keep isn’t there any more.")
        raise
    if kept.get("trashed") or kept.get("md5Checksum") != was["md5"]:
        raise Changed("The one to keep has changed or gone.")
    _still(store, item, was)
    google.set_trashed(store, item["account"], item["file"], True)


def _empty(store, item, was):
    """Deletes each file on the list, not "whatever is in the trash": that could have grown."""
    ours = store.row("SELECT * FROM archive WHERE account = ? AND file = ? ORDER BY id DESC", item["account"], item["file"])
    if ours and not whole(ours):
        raise Changed("Its copy isn’t on the NAS any more, so it was left in the trash.")
    try:
        _still(store, item, was)
        if was["kind"] == "folder" and any(f.get("id") for f in _inside(store, item)):
            raise Changed("There’s still something in this folder.")
        google.delete(store, item["account"], item["file"])
    except Changed as e:
        if "isn’t in Drive" not in str(e):
            raise
    except google.GoogleError as e:
        if getattr(e, "status", 0) != 404:
            raise
    store.run("UPDATE archive SET gone = 1 WHERE account = ? AND file = ?", item["account"], item["file"])


def _inside(store, item):
    q = google.urllib.parse.urlencode({"q": "'%s' in parents" % item["file"].replace("\\", "").replace("'", "\\'"), "pageSize": 1, "fields": "files(id)"})
    return google.ask(store, item["account"], "files?" + q).get("files") or []


def _back(store, item, was):
    a = store.row("SELECT * FROM archive WHERE id = ?", was["archive"])
    if not a or not whole(a, thorough=True):
        raise Changed("The file on the NAS isn’t the one Attic put there.")
    name = (store.account(item["account"]) or {}).get("name", "")
    if a["account"] == item["account"] and not a["gone"]:
        try:
            f = google.file(store, item["account"], a["file"])
            if a["swapped"] and f.get("md5Checksum") == a["swapped"] and not f.get("trashed"):
                over = {"name": a["name"], "mimeType": a["mime"], "modifiedTime": f.get("modifiedTime")}

                def last():
                    if google.file(store, item["account"], a["file"]).get("md5Checksum") != a["swapped"]:
                        raise Changed("The smaller one in Drive has changed, so it was left alone.")
                _mark(store, item, state="copying")
                got = google.upload(store, item["account"], root() / a["place"], over, a["mime"] or "application/octet-stream", a["size"], lambda n: _mark(store, item, done=n), over=a["file"], last=last)
                if got.get("md5Checksum") != a["md5"]:
                    raise Changed("What arrived in Drive didn’t match. The file on the NAS is fine: save it to your phone, or put it back again.")
                store.run("UPDATE archive SET swapped = NULL, back = ? WHERE id = ?", name, a["id"])
                return "Back in place of the smaller one, under the same link."
            if f.get("md5Checksum") == a["md5"]:
                if f.get("trashed"):
                    google.set_trashed(store, item["account"], a["file"], False)
                store.run("UPDATE archive SET trashed = NULL, back = ? WHERE id = ?", name, a["id"])
                return "Taken out of Drive’s trash, with its old links."
        except google.GoogleError as e:
            if getattr(e, "status", 0) != 404:
                raise
    meta = {"name": a["name"], "modifiedTime": datetime.fromtimestamp((root() / a["place"]).stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}
    if a["account"] == item["account"] and a["parent"]:
        try:
            p = google.file(store, item["account"], a["parent"])
            if not p.get("trashed"):
                meta["parents"] = [a["parent"]]
        except google.GoogleError as e:
            if getattr(e, "status", 0) != 404:
                raise
    _mark(store, item, state="copying")
    sent = google.upload(store, item["account"], root() / a["place"], meta, a["mime"] or "application/octet-stream", a["size"], lambda n: _mark(store, item, done=n))
    if sent.get("md5Checksum") != a["md5"]:
        google.set_trashed(store, item["account"], sent["id"], True)
        raise Changed("What arrived in Drive didn’t match, so it was removed. The file on the NAS is fine.")
    store.run("UPDATE archive SET back = ? WHERE id = ?", name, a["id"])
    return None if meta.get("parents") else "Its old folder isn’t there, so it’s at the top of My Drive."
