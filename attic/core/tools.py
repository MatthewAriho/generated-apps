"""The Tools tab: files in hand, the jobs done to them, and where the results go.

The work itself happens in a box with no network (tools/worker.py). It shares two folders
with this: "files", which it can only read, and "jobs". What it leaves is treated as
something a stranger sent: ordinary files with plain names are taken, nothing is followed."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import stat
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import drive, google, move, words

KEEP = 24 * 3600           # how long a file stays when nobody saves it
PIECE = 8 * 1024 * 1024    # what a phone sends at a time
KINDS = {"pictures": "jpg jpeg png webp heic heif bmp tif tiff gif", "video": "mp4 mov mkv avi webm m4v wmv flv mpg mpeg 3gp mts m2ts", "pdf": "pdf",
         "office": "doc docx odt rtf txt md csv xls xlsx ods ppt pptx odp"}
BY_END = {e: k for k, es in KINDS.items() for e in es.split()}
MIME = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "heic": "image/heic", "heif": "image/heif", "gif": "image/gif", "mp4": "video/mp4", "m4v": "video/mp4",
        "mov": "video/quicktime", "webm": "video/webm", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "zip": "application/zip"}
# What each tool takes.
TAKES = {"smaller": ("pictures", "video", "pdf"), "convert": tuple(KINDS), "join": ("pdf", "pictures"), "pages": ("pdf", "pictures"), "lock": ("pdf",), "unlock": ("pdf",), "scan": ("pdf", "pictures")}
LEVELS = ("little", "medium", "lot")
TO = {"jpg": "JPG", "png": "PNG", "webp": "WebP", "heic": "HEIC", "pdf": "PDF", "docx": "Word", "mp4": "MP4"}
MOST = 200                 # files at once
_wake, _words, _quick = threading.Event(), {}, threading.Lock()
_bringing = threading.Semaphore(2)


def ending(name) -> str:
    return name.rpartition(".")[2].lower() if "." in name else ""


def mime(name) -> str:
    return MIME.get(ending(name), "application/octet-stream")


# ── the folders ──
def folder(store, *more) -> Path:
    return store.path.parent.joinpath("work", *more)


def set_up(store):
    for d in ("files", "jobs", "views"):
        folder(store, d).mkdir(parents=True, exist_ok=True)


def path(store, pid) -> Path:
    return folder(store, "files", pid)


def views(store, pid) -> Path:
    return folder(store, "views", pid)


def _into(store, *names) -> int:
    """Opens a folder under jobs one step at a time, refusing links on the way."""
    fd = os.open(str(folder(store, "jobs")), os.O_RDONLY | os.O_DIRECTORY)
    for n in names:
        try:
            on = os.open(n, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        finally:
            os.close(fd)
        fd = on
    return fd


def _told(store, *names) -> dict:
    """What the box wrote in one of its files, or {}."""
    try:
        at = _into(store, *names[:-1])
        try:
            fd = os.open(names[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=at)
        finally:
            os.close(at)
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return {}
            got = json.loads(fh.read(2_000_000).decode("utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _take(store, lane, name, file, to):
    """Moves one result out. Its name is a number, or one of the pictures to look at."""
    if not isinstance(file, str) or not re.fullmatch(r"\d+(\.[a-z0-9]{1,5})?|(p\d+|view)\.jpg", file):
        raise ValueError(f"a result called {file!r}")
    at = _into(store, lane, name, "out")
    try:
        if not stat.S_ISREG(os.stat(file, dir_fd=at, follow_symlinks=False).st_mode):
            raise ValueError("a result that isn't a file")
        part = str(to) + ".part"
        os.rename(file, part, src_dir_fd=at)
    finally:
        os.close(at)
    if not stat.S_ISREG(os.lstat(part).st_mode):  # it was changed at the last moment
        os.unlink(part)
        raise ValueError("a result that isn't a file")
    os.chmod(part, 0o600)
    os.replace(part, str(to))


def _clear(store, lane, name):
    if not folder(store, "jobs", lane).is_symlink():
        shutil.rmtree(str(folder(store, "jobs", lane, name)), ignore_errors=True)


def _hand_over(store, lane, name, what, pieces, opt):
    set_up(store)
    new = folder(store, "jobs", f".new-{name}")
    shutil.rmtree(str(new), ignore_errors=True)
    new.mkdir(mode=0o700)
    (new / "job.json").write_text(json.dumps({"do": what, "opt": opt, "files": [{"id": p["id"], "name": p["name"], "end": ending(p["name"]), "kind": p["kind"]} for p in pieces]}), encoding="utf-8")
    folder(store, "jobs", lane).mkdir(exist_ok=True)
    os.rename(str(new), str(folder(store, "jobs", lane, name)))


def box(store) -> dict:
    """Whether the tools are running, and if the video chip helps."""
    a = _told(store, "alive.json")
    try:
        up = abs(time.time() - float(a.get("at", 0))) < 30
    except (TypeError, ValueError):
        up = False
    return {"up": up, "chip": bool(a.get("chip"))}


def quick(store, what, piece, opt=None, wait=70) -> tuple:
    """Something small, while the person waits. Returns (answer, the job's name)."""
    name = secrets.token_hex(8)
    if not box(store)["up"]:
        raise move.Refused(ASLEEP)
    _hand_over(store, "quick", name, what, [piece], opt or {})
    until = time.time() + wait
    while time.time() < until:
        got = _told(store, "quick", name, "end.json")
        if got:
            if not got.get("ok"):
                _clear(store, "quick", name)
                raise move.Refused(str(got.get("problem") or "That file couldn’t be read.")[:300])
            return got, name
        time.sleep(.1)
    _clear(store, "quick", name)
    raise move.Refused("That’s taking too long to show.")


ASLEEP = "The file tools aren’t running. Run ./deploy.sh in the attic folder on the NAS."


# ── files in hand ──
def _new(store, name, size, source, origin, state="coming", keep=False) -> str:
    name = move.safe(name)
    end = ending(name)
    if end not in BY_END and source != "made" and not keep:
        raise move.Refused(f"Attic’s tools can’t open {name}.")
    pid = secrets.token_hex(12)
    set_up(store)
    store.run("INSERT INTO pieces (id, name, kind, size, source, origin, state, made) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", pid, name, "other" if keep else BY_END.get(end, "other"), size, source, json.dumps(origin), state, time.time())
    return pid


def piece(store, pid) -> dict:
    p = store.row("SELECT * FROM pieces WHERE id = ?", str(pid))
    if not p:
        raise move.Refused("That file isn’t here any more. Files are kept for a day.")
    return {**p, "origin": json.loads(p["origin"]), "info": json.loads(p["info"] or "{}"), "saves": json.loads(p["saves"])}


def room(store, size):
    set_up(store)
    if shutil.disk_usage(str(folder(store))).free < size + move.SPARE:
        raise move.Refused(f"The NAS is nearly full: this needs {words.size(size)}, and Attic leaves 1 GB free.")


def begin_phone(store, name, size, keep=False) -> str:
    """`keep` is for one that only goes to the NAS as it is, whatever it is."""
    if not isinstance(size, int) or size <= 0:
        raise move.Refused("That file is empty.")
    room(store, size)
    return _new(store, str(name)[:300], size, "phone", {}, keep=keep)


def add_phone(store, pid, at, data) -> int:
    """One piece of an upload. Returns how much is here, which is where the phone goes on."""
    p = piece(store, pid)
    if p["source"] != "phone" or p["state"] != "coming":
        return p["size"]
    to = path(store, pid)
    have = to.stat().st_size if to.exists() else 0
    if at != have:
        return have
    if have + len(data) > p["size"]:
        raise move.Refused("That file changed while it was being sent. Try again.")
    with open(str(to), "ab") as fh:
        fh.write(data)
    have += len(data)
    store.run("UPDATE pieces SET got = ? WHERE id = ?", have, pid)
    if have == p["size"]:
        _arrived(store, pid)
    return have


def from_drive(store, picks) -> list:
    rows = move._known(store, picks[:MOST])
    if not rows:
        raise move.Refused("That file isn’t in the list any more. Look again.")
    room(store, sum(r["size"] for r in rows))
    pids = [_new(store, r["name"], r["size"], "drive", {k: r[k] for k in drive.COLUMNS}) for r in rows]
    for pid in pids:
        _bring(store, pid)
    return pids


def from_nas(store, places) -> list:
    found = [nas_path(p) for p in places[:MOST]]
    if not found or any(not f.is_file() for f in found):
        raise move.Refused("That file isn’t there any more.")
    room(store, sum(f.stat().st_size for f in found))
    pids = [_new(store, f.name, f.stat().st_size, "nas", {"place": str(f)}) for f in found]
    for pid in pids:
        _bring(store, pid)
    return pids


def _bring(store, pid):
    threading.Thread(target=_fetch, args=(store, pid), daemon=True).start()


def _fetch(store, pid):
    with _bringing:
        p, part = piece(store, pid), folder(store, "views", pid + ".coming")
        try:
            if p["source"] == "nas":
                with open(p["origin"]["place"], "rb") as src, open(str(part), "wb") as out:
                    _pour(store, pid, src, out)
            else:
                _from_google(store, p, part)
            os.replace(str(part), str(path(store, pid)))
            _arrived(store, pid)
        except (google.GoogleError, OSError, move.Refused) as e:
            _failed(store, pid, f"The NAS couldn’t read it: {e.strerror or e}." if isinstance(e, OSError) else str(e))
        except Exception:
            traceback.print_exc()
            _failed(store, pid, "Something went wrong in Attic. The details are in its log.")
        finally:
            if part.exists():
                part.unlink()


def _pour(store, pid, src, out, have=0):
    told = time.time()
    while True:
        try:
            data = src.read(google.CHUNK)
        except (OSError, ValueError, google.http.client.HTTPException):
            return have
        if not data:
            return have
        out.write(data)
        have += len(data)
        if time.time() - told > .7:
            told = time.time()
            if not store.run("UPDATE pieces SET got = ? WHERE id = ?", have, pid):
                raise move.Refused("You took it off the list.")


def _from_google(store, p, part):
    was, have, misses = p["origin"], 0, 0
    while have < p["size"]:
        began = have
        try:
            with google.download(store, was["account"], was["id"], have) as r, open(str(part), "ab" if have and r.status == 206 else "wb") as out:
                have = _pour(store, p["id"], r, out, have if r.status == 206 else 0)
        except google.Offline:
            pass
        misses = 0 if have > began else misses + 1
        if misses >= google.TRIES:
            raise move.Refused("Google couldn’t be reached.")
        if have < p["size"]:
            google.nap(min(2 ** misses, 30))
    if move.md5_of(part) != was["md5"]:
        raise move.Refused("It has changed in Drive since Attic last looked. Look again on the front page.")


def _failed(store, pid, why):
    store.run("UPDATE pieces SET state = 'failed', problem = ? WHERE id = ?", why, pid)


def _arrived(store, pid):
    """It's here: now what's in it."""
    store.run("UPDATE pieces SET state = 'looking', got = size WHERE id = ?", pid)
    threading.Thread(target=_look, args=(store, pid), daemon=True).start()


def _look(store, pid):
    p, info, problem = piece(store, pid), {}, None
    if p["kind"] in ("pictures", "video", "pdf"):
        name = None
        try:
            got, name = quick(store, "look", p, wait=150)
            info = got.get("info") if isinstance(got.get("info"), dict) else {}
            at = views(store, pid)
            at.mkdir(exist_ok=True)
            shown = ["view.jpg"] if p["kind"] == "pictures" else [f"p{n}.jpg" for n in range(1, min(int(info.get("pages", 0)), 200) + 1)]
            for f in shown:
                _take(store, "quick", name, f, at / f)
        except move.Refused as e:
            problem = None if str(e) == ASLEEP else str(e)
            info = {"asleep": True} if str(e) == ASLEEP else {}
        except (OSError, ValueError, TypeError):
            traceback.print_exc()
            problem = "That file couldn’t be read. It may be damaged, or not what its name says."
        finally:
            if name:
                _clear(store, "quick", name)
    store.run("UPDATE pieces SET state = ?, problem = ?, info = ? WHERE id = ? AND state = 'looking'", "failed" if problem else "ready", problem, json.dumps(info), pid)


def try_out(store, pid, opt) -> dict:
    """How big one picture or PDF comes out, really made. Kept, so going back is instant."""
    p = piece(store, pid)
    if p["state"] != "ready" or p["kind"] not in ("pictures", "pdf"):
        raise move.Refused("There’s nothing to try on that.")
    key = f"m{opt['much']}" if p["kind"] == "pictures" else opt["level"]
    at = views(store, pid)
    at.mkdir(exist_ok=True)
    note, picture = at / f"try-{key}.json", at / f"try-{key}.jpg"
    if not note.exists():
        with _quick:
            if not note.exists():
                got, name = quick(store, "try", p, opt)
                try:
                    if p["kind"] == "pictures":
                        _take(store, "quick", name, "view.jpg", picture)
                    n = (got.get("info") or {}).get("size")
                    note.write_text(json.dumps({"size": n if isinstance(n, int) else None}))
                finally:
                    _clear(store, "quick", name)
    return {**json.loads(note.read_text()), "view": picture.name if picture.exists() else None}


# ── looking round the NAS ──
def nas_root() -> Path:
    return Path(os.path.realpath(os.environ.get("ATTIC_NAS_ROOT") or "/volume1"))


def _shown(name) -> bool:
    return not name.startswith((".", "@", "#"))


def nas_path(place) -> Path:
    """A place under the shared folders. Not above them, nor in anything hidden: Attic's
    own keys are in a hidden folder too."""
    root = nas_root()
    p = Path(os.path.realpath(str(root / str(place).lstrip("/"))))
    try:
        parts = p.relative_to(root).parts
    except ValueError:
        parts = ("..",)
    if not all(_shown(x) and x != ".." for x in parts):
        raise move.Refused("Attic doesn’t open that folder.")
    return p


def nas_list(place, kinds) -> dict:
    at = nas_path(place)
    try:
        inside = sorted((e for e in os.scandir(str(at)) if _shown(e.name)), key=lambda e: e.name.lower())
        folders = [e.name for e in inside if e.is_dir()]
        files = [(e.name, e.stat()) for e in inside if e.is_file() and BY_END.get(ending(e.name)) in kinds]
    except PermissionError:
        raise move.Refused("Attic isn’t allowed to look in there.")
    except OSError:
        raise move.Refused("That folder isn’t there any more.")
    here = str(at.relative_to(nas_root()))
    here = "" if here == "." else here
    under = lambda n: f"{here}/{n}" if here else n  # noqa: E731
    return {"at": here, "name": at.name if here else "NAS", "up": here.rpartition("/")[0] if here else None, "write": bool(here) and os.access(str(at), os.W_OK),
            "folders": [{"name": n, "at": under(n)} for n in folders[:1000]], "files": [{"name": n, "at": under(n), "size": words.size(s.st_size), "sub": words.day(s.st_mtime).capitalize()} for n, s in files[:1000]]}


# ── the jobs ──
def _part_name(name, more) -> str:
    return f"{name.rpartition('.')[0] or name} {more}.pdf"


def begin(store, what, pids, opt) -> int:
    """Puts a job in line, after making sure it can be done."""
    if what not in TAKES:
        raise move.Refused("Attic doesn’t have that tool.")
    if not pids or len(pids) > MOST:
        raise move.Refused(f"Choose up to {MOST} files." if pids else "Choose a file first.")
    ps = [piece(store, p) for p in dict.fromkeys(pids)]
    for p in ps:
        if p["state"] != "ready":
            raise move.Refused(p["problem"] or f"{p['name']} isn’t all here yet.")
        if p["kind"] not in TAKES[what]:
            raise move.Refused(f"That doesn’t work on {p['name']}.")
        if p["info"].get("locked") and what != "unlock":
            raise move.Refused(f"{p['name']} has a password. Take it off first, with Lock or unlock.")
    room(store, 2 * sum(p["size"] for p in ps))
    keep, secret = {}, None
    if what == "smaller":
        if "much" in opt and all(p["kind"] == "pictures" for p in ps):
            keep["much"] = max(0, min(100, int(opt["much"])))
        elif opt.get("level") in LEVELS:
            keep["level"] = opt["level"]
        else:
            raise move.Refused("Choose how much smaller.")
    elif what == "convert":
        if opt.get("to") not in [k for k, _ in into(ps)]:
            raise move.Refused("Choose what to turn it into.")
        keep["to"] = opt["to"]
    elif what in ("join", "pages"):
        keep["new"] = _plan(ps, what, opt)
    elif what in ("lock", "unlock"):
        if len(ps) != 1:
            raise move.Refused("One file at a time.")
        secret = str(opt.get("password") or "")
        if not secret or len(secret) > 120 or re.search(r"[\x00-\x1f]", secret):
            raise move.Refused("Type a password.")
        if what == "unlock" and not ps[0]["info"].get("locked"):
            raise move.Refused("That file has no password.")
    with store.db() as db:
        cid = db.execute("INSERT INTO chores (what, state, files, opt, asked) VALUES (?, 'queued', ?, ?, ?)", ("pages" if what == "join" else what, json.dumps([p["id"] for p in ps]), json.dumps(keep), time.time())).lastrowid
    if secret:
        _words[cid] = secret  # never written in the database
    _wake.set()
    return cid


def _plan(ps, what, opt) -> list:
    """Each new PDF as a list of [which file, which page or None for all, how far to turn it]."""
    if what == "join" and not opt.get("new"):
        if len(ps) < 2:
            raise move.Refused("Choose at least two files to join.")
        return [{"name": _part_name(ps[0]["name"], "joined"), "pages": [[n, None, 0] for n in range(len(ps))]}]
    new = []
    try:
        for one in opt["new"]:
            pages = [[int(f), None if p is None else int(p), int(t) % 360] for f, p, t in one]
            if any(f not in range(len(ps)) or t % 90 or p is not None and not 1 <= p <= (ps[f]["info"].get("pages") or 1) for f, p, t in pages):
                raise ValueError
            if pages:
                new.append(pages)
    except (KeyError, TypeError, ValueError):
        raise move.Refused("Those pages don’t match the file. Open it again.")
    if not new or sum(len(p) for p in new) > 5000:
        raise move.Refused("Keep at least one page.")
    first = "joined" if what == "join" else "edited"
    return [{"name": _part_name(ps[p[0][0]]["name"], first if n == 0 else f"part {n + 1}"), "pages": p} for n, p in enumerate(new)]


def into(ps) -> list:
    """What all of these can be turned into."""
    def one(p):
        end = {"jpeg": "jpg", "heif": "heic"}.get(ending(p["name"]), ending(p["name"]))
        return {"pictures": [x for x in ("jpg", "pdf", "png", "webp", "heic") if x != end], "video": ["mp4"] if end not in ("mp4", "m4v") else [], "pdf": ["docx", "jpg", "png"], "office": ["pdf"]}.get(p["kind"], [])
    if not ps:
        return []
    each = [one(p) for p in ps if not p["info"].get("locked")]
    return [(k, TO[k]) for k in each[0] if all(k in e for e in each)] if len(each) == len(ps) else []


def stop(store, cid):
    c = store.row("SELECT * FROM chores WHERE id = ?", cid)
    if not c:
        return
    if store.run("UPDATE chores SET state = 'stopped', finished = ? WHERE id = ? AND state = 'queued'", time.time(), cid):
        _words.pop(cid, None)
    elif c["state"] == "running":
        try:
            at = _into(store, "slow", str(cid))
            try:
                os.close(os.open("stop", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=at))
            finally:
                os.close(at)
        except OSError:
            pass


def work(store, heard=lambda chore: None, nap=time.sleep) -> bool:
    """Does the next job in line, start to finish. Returns whether there was one."""
    c = store.row("SELECT * FROM chores WHERE state IN ('running', 'queued') ORDER BY state = 'queued', id LIMIT 1")
    if not c or not box(store)["up"]:
        return False
    cid, name, opt = c["id"], str(c["id"]), json.loads(c["opt"])
    end = {}
    try:
        ps = [piece(store, p) for p in json.loads(c["files"])]
        # "running" means Attic restarted in the middle. The box didn't, so it may well be done.
        if c["state"] == "queued" or not folder(store, "jobs", "slow", name).is_dir():
            if c["what"] in ("lock", "unlock"):
                if cid not in _words:
                    raise move.Refused("Attic restarted, so it needs the password again.")
                opt["password"] = _words[cid]
            _clear(store, "slow", name)
            _hand_over(store, "slow", name, c["what"], ps, opt)
            if not store.run("UPDATE chores SET state = 'running', started = ? WHERE id = ? AND state IN ('queued', 'running')", time.time(), cid):
                return True  # taken off the list just now
        while not end:
            nap(.4)
            end = _told(store, "slow", name, "end.json")
            share = _told(store, "slow", name, "now.json").get("share")
            store.run("UPDATE chores SET share = ? WHERE id = ?", share if isinstance(share, (int, float)) and 0 <= share <= 1 else None, cid)
        if end.get("ok"):
            _collect(store, c, ps, end)
    except move.Refused as e:
        end = {"problem": str(e)}
    except Exception:
        traceback.print_exc()
        end = {"problem": "Something went wrong in Attic. The details are in its log."}
    finally:
        _words.pop(cid, None)
        _clear(store, "slow", name)
    state = "done" if end.get("ok") else "stopped" if end.get("stopped") else "failed"
    store.run("UPDATE chores SET state = ?, problem = ?, finished = ?, share = NULL WHERE id = ?", state, None if state != "failed" else str(end.get("problem") or "That didn’t work.")[:300], time.time(), cid)
    heard(store.row("SELECT * FROM chores WHERE id = ?", cid))
    return True


def _collect(store, c, ps, end):
    outs = []
    for o in end["out"]:
        of = o.get("of") if isinstance(o.get("of"), int) and 0 <= o.get("of") < len(ps) else None
        origin = {"of": ps[of]["id"], "was": ps[of]["size"], "source": ps[of]["source"], "from": ps[of]["origin"], "what": c["what"]} if of is not None else {"what": c["what"]}
        pid = _new(store, str(o["name"]), 0, "made", origin)
        _take(store, "slow", str(c["id"]), o["file"], path(store, pid))
        store.run("UPDATE pieces SET size = ?, got = ?, state = 'ready' WHERE id = ?", path(store, pid).stat().st_size, path(store, pid).stat().st_size, pid)
        outs.append(pid)
    if not outs:
        raise ValueError("nothing came out")
    store.run("UPDATE chores SET outs = ?, lefts = ? WHERE id = ?", json.dumps(outs), json.dumps([str(x)[:200] for x in end.get("left") or []]), c["id"])


# ── saving what came out ──
_saving = threading.Lock()


def save(store, pid, to, where):
    """Copies a finished file to Drive or the NAS, in the background. Never over anything."""
    p = piece(store, pid)
    if p["state"] != "ready":
        raise move.Refused("That file isn’t ready.")
    if to == "drive":
        a = store.account(where)
        if not a:
            raise move.Refused("That account isn’t connected any more.")
        label = f"Drive, {a['name']}"
    elif to == "nas":
        at = nas_path(where)
        if at == nas_root() or not at.is_dir() or not os.access(str(at), os.W_OK):
            raise move.Refused("Attic can’t save in that folder.")
        if shutil.disk_usage(str(at)).free < p["size"] + move.SPARE:
            raise move.Refused("The NAS is nearly full. Attic leaves 1 GB free.")
        label = " / ".join(at.relative_to(nas_root()).parts)
        store.put("last_folder", str(at.relative_to(nas_root())))
    else:
        raise move.Refused("Choose where to save it.")
    with _saving:
        saves = piece(store, pid)["saves"]
        if any(s["to"] == label and s["state"] == "going" for s in saves):
            return
        n = secrets.token_hex(4)
        _saves(store, pid, [s for s in saves if s["to"] != label or s["state"] == "done"] + [{"n": n, "to": label, "state": "going", "share": 0}])
    threading.Thread(target=_save, args=(store, p, to, where, n), daemon=True).start()


def _saves(store, pid, saves):
    store.run("UPDATE pieces SET saves = ? WHERE id = ?", json.dumps(saves), pid)


def _said(store, pid, n, **more):
    with _saving:
        _saves(store, pid, [{**s, **more} if s["n"] == n else s for s in piece(store, pid)["saves"]])


def _save(store, p, to, where, n):
    src = path(store, p["id"])
    try:
        if to == "drive":
            told = [time.time()]

            def progress(done):
                if time.time() - told[0] > .7:
                    told[0] = time.time()
                    _said(store, p["id"], n, share=done / max(p["size"], 1))
            sent = google.upload(store, where, src, {"name": p["name"]}, mime(p["name"]), p["size"], progress)
            if sent.get("md5Checksum") != move.md5_of(src):
                google.set_trashed(store, where, sent["id"], True)
                raise move.Refused("What arrived in Drive didn’t match, so it was removed. Try again.")
            name = p["name"]
        else:
            name = put_on_nas(src, nas_path(where), p["name"]).name
        _said(store, p["id"], n, state="done", name=name)
    except (google.GoogleError, OSError, move.Refused) as e:
        _said(store, p["id"], n, state="failed", problem=move._google_said(e) if isinstance(e, google.GoogleError) and not isinstance(e, (google.Offline, google.SignedOut)) else f"The NAS couldn’t save it: {e.strerror or e}." if isinstance(e, OSError) else str(e))
    except Exception:
        traceback.print_exc()
        _said(store, p["id"], n, state="failed", problem="Something went wrong in Attic. The details are in its log.")


def put_on_nas(src, folder_, name) -> Path:
    """A copy under a name nothing else has."""
    to = move._claim(folder_, name)
    part = to.with_name(f".{to.name}.part")
    try:
        shutil.copyfile(str(src), str(part))
        if part.stat().st_size != Path(src).stat().st_size:
            raise OSError("the copy came out short")
        os.chmod(str(part), 0o660)
        os.replace(str(part), str(to))
    except BaseException:
        for x in (part, to):
            if x.exists():
                x.unlink()
        raise
    return to


# ── tidying up ──
def in_use(store) -> set:
    used = set()
    for c in store.rows("SELECT files FROM chores WHERE state IN ('queued', 'running')"):
        used.update(json.loads(c["files"]))
    for i in store.rows("SELECT i.was FROM items i JOIN jobs j ON j.id = i.job WHERE j.kind = 'swap' AND i.state IN ('waiting', 'copying', 'copied') AND (j.state IN ('queued', 'running', 'ending', 'stopped') OR j.state = 'asked' AND j.asked > ?)", time.time() - move.ASK_LASTS):
        used.add(json.loads(i["was"]).get("piece"))
    for p in store.rows("SELECT id, saves FROM pieces WHERE saves LIKE '%going%'"):
        used.add(p["id"])
    return used


def drop(store, pids):
    """Takes files off the NAS that were only here to be worked on."""
    used = in_use(store)
    for pid in pids:
        if pid in used:
            continue
        store.run("DELETE FROM pieces WHERE id = ?", pid)
        if path(store, pid).exists():
            path(store, pid).unlink()
        shutil.rmtree(str(views(store, pid)), ignore_errors=True)


def forget(store, cid):
    c = store.row("SELECT * FROM chores WHERE id = ? AND state NOT IN ('queued', 'running')", cid)
    if not c:
        raise move.Refused("That isn’t finished yet.")
    outs = json.loads(c["outs"])
    if set(outs) & in_use(store):
        raise move.Refused("One of its files is still being saved.")
    drop(store, outs)
    store.run("DELETE FROM chores WHERE id = ?", cid)


def tidy(store, now=None):
    now = now or time.time()
    set_up(store)
    drop(store, [p["id"] for p in store.rows("SELECT id FROM pieces WHERE made < ?", now - KEEP)])
    left = {p["id"] for p in store.rows("SELECT id FROM pieces")}
    for c in store.rows("SELECT id, outs FROM chores WHERE state NOT IN ('queued', 'running') AND finished < ?", now - KEEP):
        if not left & set(json.loads(c["outs"])):
            store.run("DELETE FROM chores WHERE id = ?", c["id"])
    for d in ("files", "views"):  # anything nothing knows about
        for f in folder(store, d).iterdir():
            if f.name.partition(".")[0] not in left and f.lstat().st_mtime < now - 3600:
                shutil.rmtree(str(f), ignore_errors=True) if f.is_dir() and not f.is_symlink() else f.unlink()


def wake_up(store):
    """After a restart: what was half way in, or half way out."""
    set_up(store)
    for p in store.rows("SELECT id, source, state FROM pieces WHERE state IN ('coming', 'looking')"):
        if p["state"] == "looking":
            _arrived(store, p["id"])
        elif p["source"] != "phone":
            _bring(store, p["id"])
    for p in store.rows("SELECT id FROM pieces WHERE saves LIKE '%going%'"):
        _saves(store, p["id"], [{**s, "state": "failed", "problem": "Attic restarted before it finished. Save it again."} if s["state"] == "going" else s for s in piece(store, p["id"])["saves"]])


# ── how the screens say it ──
DOING = {"smaller": "Making {} smaller", "convert": "Turning {} into {}", "pages": "Making a PDF from {}", "lock": "Putting a password on {}", "unlock": "Taking the password off {}", "scan": "Reading the words in {}"}


def _these(ps, n) -> str:
    return ps[0]["name"] if len(ps) == 1 else words.plural(n, "picture") if ps and all(p["kind"] == "pictures" for p in ps) else words.plural(n, "file")


def until(when) -> str:
    d = datetime.fromtimestamp(when)
    return f"{'today' if d.date() == datetime.now().date() else 'tomorrow'}, {d:%H:%M}"


def tell(store, c) -> dict:
    """One job, for the screens."""
    files, outs = json.loads(c["files"]), json.loads(c["outs"])
    ps = [p for p in (store.row("SELECT * FROM pieces WHERE id = ?", f) for f in files) if p]
    made = [piece(store, o) for o in outs if store.row("SELECT 1 FROM pieces WHERE id = ?", o)]
    opt = json.loads(c["opt"])
    title = DOING[c["what"]].format(_these(ps, len(files)), TO.get(opt.get("to"), ""))
    before, after = sum(p["origin"].get("was", 0) for p in made), sum(p["size"] for p in made)
    share, spent = c["share"], time.time() - (c["started"] or time.time())
    can = [p["id"] for p in made if c["what"] == "smaller" and p["origin"].get("source") == "drive" and p["size"] < p["origin"]["was"]]
    asked = {json.loads(i["was"]).get("piece"): i["job"] for i in store.rows("SELECT i.was, i.job FROM items i JOIN jobs j ON j.id = i.job WHERE j.kind = 'swap' AND j.state != 'asked' AND i.state != 'left' ORDER BY i.job")} if can else {}
    going = {p: asked[p] for p in can if p in asked}
    return {"id": c["id"], "what": c["what"], "state": c["state"], "title": title, "problem": c["problem"], "share": None if share is None else round(share * 100),
            "time": words.minutes(spent / share * (1 - share)) + " left" if share and share > .04 and spent > 10 else "", "smaller": c["what"] == "smaller" and bool(made), "was": words.size(before), "now": words.size(after),
            "saved": words.size(max(before - after, 0)), "ratio": after / before if before else None, "left": json.loads(c["lefts"]), "until": until(min(p["made"] for p in made) + KEEP) if made else "",
            "swap": [p for p in can if p not in going], "swapping": sorted(set(going.values()))[-1] if going else None,
            "name": made[0]["name"] if len(made) == 1 else _these(made, len(made)) if made else title,
            "outs": [show(store, p) for p in made]}


def show(store, p) -> dict:
    """One file in hand, for the screens."""
    i = p["info"]
    long = i.get("seconds")
    what = [words.size(p["size"]), words.plural(i["pages"], "page") if i.get("pages") else "", f"{i['w']} by {i['h']}" if i.get("w") and p["kind"] == "pictures" else "",
            ("under a minute" if long < 60 else words.plural(round(long / 60), "minute")) if long else "", "has a password" if i.get("locked") else ""]
    was = p["origin"].get("was") if p["source"] == "made" else None
    lv = i.get("levels") or {}
    return {"id": p["id"], "name": p["name"], "kind": p["kind"], "size": words.size(p["size"]), "bytes": p["size"], "state": p["state"], "problem": p["problem"], "share": round(p["got"] / max(p["size"], 1) * 100), "asleep": bool(i.get("asleep")),
            "sub": ", ".join(x for x in what if x) + (f", was {words.size(was)}" if was and p["size"] < was and p["origin"].get("what") == "smaller" else ""), "pages": i.get("pages"), "locked": bool(i.get("locked")), "text": i.get("text"),
            "from": p["source"], "place": str(Path(p["origin"]["place"]).parent.relative_to(nas_root())) if p["source"] == "nas" and nas_root() in Path(p["origin"]["place"]).parents else None,
            "levels": {k: lv.get(k) for k in LEVELS} if lv else None, "saves": p["saves"], "opens": mime(p["name"]) in SHOWN, "end": ending(p["name"])}


SHOWN = ("application/pdf", "image/jpeg", "image/png", "image/webp", "video/mp4", "video/webm")
