"""Attic: how full each Google account is, and old files moved to the NAS when you say so."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from core import drive, google, move, notify, push, tools, words
from core.store import Store

_STATIC = Path(__file__).resolve().parent / "static"


@contextlib.asynccontextmanager
async def _start(_):
    tools.wake_up(store())
    for job in (_worker, _maker, _minder):
        threading.Thread(target=job, daemon=True).start()
    yield


_app = FastAPI(lifespan=_start, docs_url=None, redoc_url=None, openapi_url=None)
SCAN_EVERY = 12 * 3600
_store, _wake, _reading, _wrong, _tried = None, threading.Event(), set(), {}, {}


class OnlyYou:
    """Lets in you, on your own devices, and nobody else.

    Tailscale Serve says who is asking in a header, and takes out any that a visitor made
    up. But the other programs on this NAS can reach this port without going through it, so
    Serve is also given a secret first folder (deploy.sh) that only it knows: anything
    without it is turned away. Requests that another website makes your browser send are too."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await (self.inner(scope, receive, send) if scope["type"] == "lifespan" else send({"type": "websocket.close"}))
        path, headers = scope.get("path", ""), {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        if path == "/api/health":  # deploy.sh asks; it says nothing about you
            return await self.inner(scope, receive, send)
        key, owner = os.environ.get("ATTIC_KEY", ""), os.environ.get("ATTIC_OWNER", "")
        first, _, rest = path.lstrip("/").partition("/")
        mine = bool(key and owner) and secrets.compare_digest(first.encode(), key.encode()) and "tailscale-funnel-request" not in headers \
            and secrets.compare_digest(headers.get("tailscale-user-login", "").lower().encode(), owner.lower().encode())
        if not mine:
            return await Response("Attic only opens on its owner’s own devices, with Tailscale on.", 403)(scope, receive, send)
        path = "/" + rest
        site, origin = headers.get("sec-fetch-site"), headers.get("origin")
        # Another page here, such as one of your public apps, is "same-site": still not this one.
        ours = site in (None, "same-origin", "none") and origin in (None, f"https://{headers.get('host')}")
        coming_in = scope["method"] == "GET" and headers.get("sec-fetch-mode") == "navigate" and not path.startswith("/api/") or path == "/api/google/back"
        if not ours and not coming_in or scope["method"] not in ("GET", "HEAD") and not (site or origin):
            return await Response("That request came from another site.", 403)(scope, receive, send)
        await self.inner({**scope, "path": path, "raw_path": path.encode()}, receive, send)


app = OnlyYou(_app)


def store() -> Store:
    global _store
    _store = _store or Store()
    return _store


# ── the page ──
@_app.middleware("http")
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers.setdefault("Cache-Control", "no-store" if request.scope["path"].startswith("/api/") else "no-cache")
    r.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    r.headers["X-Content-Type-Options"], r.headers["Referrer-Policy"] = "nosniff", "no-referrer"
    return r


@_app.exception_handler(move.Refused)
async def refused(request, e):
    return JSONResponse({"detail": str(e)}, 409)


@_app.exception_handler(google.GoogleError)
async def google_failed(request, e):
    return JSONResponse({"detail": str(e)}, 502)


_app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


@_app.get("/")
def index():
    """Each script and stylesheet is named by its contents, so a phone never runs
    an old one inside a new page."""
    def stamp(m):
        return f"{m[0]}?v={hashlib.sha256((_STATIC / m[1]).read_bytes()).hexdigest()[:12]}"
    page = (_STATIC / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(re.sub(r"/attic/static/([\w-]+\.(?:js|css))", stamp, page))


@_app.get("/manifest.json")
def manifest():
    return FileResponse(str(_STATIC / "manifest.json"), media_type="application/manifest+json")


@_app.get("/sw.js")
def service_worker():
    code = (_STATIC / "sw.js").read_text(encoding="utf-8")
    return Response(code.replace('BUILD_ID = "dev"', f'BUILD_ID = "{os.environ.get("ATTIC_BUILD", "dev")}"'),
                    media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})


@_app.get("/api/health")
def health():
    # The build tells deploy.sh that the copy it just started is the one answering.
    return {"status": "ok", "app": "attic", "build": os.environ.get("ATTIC_BUILD", "")}


# ── what the screens show ──
def _names():
    return {a["id"]: a["name"] for a in store().accounts()}


def _file(f, names, more="") -> dict:
    people = json.loads(f["people"])
    seen = f"opened {words.month(f['viewed'])}" if f["viewed"] else "never opened"
    if f["viewed"] is None or f["touched"] > f["viewed"]:
        seen = f"changed {words.month(f['touched'])}"
    who = (", shared with " + (people[0] if len(people) == 1 else words.plural(len(people), "person", "people")) if people else ", shared") if f["shared"] else ""
    return {"account": f["account"], "id": f["id"], "name": f["name"], "kind": f["kind"], "size": words.size(f["quota"] or f["size"]), "bytes": f["quota"] or f["size"],
            "sub": more + f"{names.get(f['account'], '')}, {seen}{who}", "place": " / ".join(["My Drive"] + json.loads(f["path"])), "shared": bool(f["shared"])}


def _account(a, go) -> dict:
    return {"id": a["id"], "name": a["name"], "email": a["email"], "read": a["scanned"] is not None, "lost": bool(a["lost"]), "problem": a["problem"],
            "reading": a["id"] in _reading, "wrong": _wrong.get(a["id"]),
            "said": "" if a["scanned"] is None else f"{words.size(a['used'])} of {words.size(a['limit'])}" if a["limit"] else f"{words.size(a['used'])}, no limit",
            "boxes": drive.boxes(a, go), "drive": words.size(max((a["drive"] or 0) - (a["trash"] or 0), 0)), "other": words.size(max((a["used"] or 0) - (a["drive"] or 0), 0)),
            "trash": words.size(a["trash"]), "has_trash": bool(a["trash"]) or bool(store().row("SELECT 1 FROM files WHERE account = ? AND trashed = 1", a["id"])),
            "go": words.size(go) if go else "", "when": words.day(a["scanned"]) if a["scanned"] else ""}


def _archived():
    return store().row("SELECT COUNT(*) n, COALESCE(SUM(size), 0) b FROM archive")


@_app.get("/api/home")
def home():
    found = drive.pointed_out(store())
    go = {}
    for f in found:
        go[f["account"]] = go.get(f["account"], 0) + f["quota"]
    kept = _archived()
    going = store().row("SELECT id FROM jobs WHERE state IN ('queued', 'running', 'ending') ORDER BY id LIMIT 1")
    return {"accounts": [_account(a, go.get(a["id"], 0)) for a in store().accounts()], "could": words.size(sum(go.values())), "any": bool(found), "set_up": bool(google.client(store())),
            "archived": {"any": bool(kept["n"]), "files": words.plural(kept["n"], "file"), "size": words.size(kept["b"]), "boxes": min(7, 1 + kept["b"] // (25 * 1024 ** 3)) if kept["n"] else 0},
            "needs": notify.needs(store()), "job": _job(going["id"]) if going else None}


@_app.get("/api/review")
def review():
    hidden, out = store().hidden(), []
    for r in drive.rules(store()):
        found = drive.pointed_out(store(), r["id"])
        out.append({**r, "about": drive.about(r, store()), "files": words.plural(len(found), "file"), "any": bool(found), "size": words.size(sum(f["quota"] for f in found)), "hidden": f"rule:{r['id']}" in hidden})
    return {"rules": sorted(out, key=lambda r: (r["hidden"], not r["any"])), **_choices()}


def _choices():
    return {"kinds": [[k, v] for k, v in drive.KINDS.items()], "ages": [[d, f"Over {words.span(d)}" if d else "Any age"] for d in drive.AGES],
            "sizes": [[m, f"Over {words.size(m * 1024 ** 2)}" if m else "Any size"] for m in drive.SIZES], "accounts": [[a["id"], a["name"]] for a in store().accounts()]}


@_app.get("/api/rules/{rid}")
def rule_files(rid: int):
    rule = next((r for r in drive.rules(store()) if r["id"] == rid), None)
    if not rule:
        raise HTTPException(404, "That rule isn’t there any more.")
    names, found = _names(), drive.pointed_out(store(), rid)
    return {"rule": {**rule, "about": drive.about(rule, store())}, "files": [_file(f, names) for f in found[:2000]], "total": f"{words.plural(len(found), 'file')}, {words.size(sum(f['quota'] for f in found))}"}


def _int(value, allowed):
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = 0
    return value if value in allowed else 0


@_app.post("/api/rules")
def save_rule(body: dict):
    kinds = [k for k in drive.KINDS if k in (body.get("kinds") or [])]
    mine = _names()
    rule = {"kinds": kinds, "mb": _int(body.get("mb"), drive.SIZES), "days": _int(body.get("days"), drive.AGES), "accounts": [a for a in body.get("accounts") or [] if a in mine]}
    if not (kinds or rule["mb"] or rule["days"]):
        raise HTTPException(400, "Choose a type, a size or an age, or it would point to everything.")
    rules = drive.rules(store())
    rule["name"] = str(body.get("name") or "").strip()[:60] or drive.about(rule, store()).partition(",")[0]
    rule["id"] = body.get("id") if any(r["id"] == body.get("id") for r in rules) else max([r["id"] for r in rules] + [store().get("last_rule", 3)]) + 1
    store().put("last_rule", max(rule["id"], store().get("last_rule", 3)))
    store().put("rules", [rule if r["id"] == rule["id"] else r for r in rules] + ([] if any(r["id"] == rule["id"] for r in rules) else [rule]))
    return {"id": rule["id"]}


@_app.delete("/api/rules/{rid}")
def delete_rule(rid: int):
    store().put("rules", [r for r in drive.rules(store()) if r["id"] != rid])
    return {}


@_app.post("/api/later")
def not_now(body: dict):
    """Hides something for a while: a file, a rule, or a line on the front page."""
    days = body.get("days", 30)
    if days not in (0, 7, 30, 90, 365, 3650):
        raise HTTPException(400, "Choose how long.")
    for key in [str(k)[:300] for k in body.get("keys") or []][:5000]:
        notify.later(store(), key, days)
    return {}


@_app.get("/api/files")
def files(view: str = "all", kind: str = "", mb: int = 0, days: int = 0, account: str = "", q: str = "", at: int = 0):
    n, size, rows = drive.find(store(), view, [k for k in [kind] if k in drive.KINDS], _int(mb, drive.SIZES), _int(days, drive.AGES), [account] if account else [], q[:100], max(at, 0))
    names = _names()
    return {"files": [_file(f, names) for f in rows], "total": f"{words.plural(n, 'file')}, {words.size(size)}", "any": n > 0, "more": at + len(rows) < n, "docs": drive.google_docs(store()), **_choices()}


@_app.get("/api/duplicates")
def duplicates():
    names, groups = _names(), drive.duplicates(store())
    return {"groups": [{"name": g[0]["name"], "size": words.size(g[0]["size"]), "files": [_file(f, names) for f in g]} for g in groups[:200]],
            "total": f"{words.plural(len(groups), 'file')} kept more than once, {words.size(sum(f['quota'] for g in groups for f in g[1:]))} to free"}


# ── moving: ask, then approve ──
SAYS = {"waiting": "Waiting", "copying": "Copying", "copied": "Copied, checking", "done": "Moved and checked", "left": "Left where it was"}


def _job(jid):
    j = store().row("SELECT * FROM jobs WHERE id = ?", jid)
    if not j:
        raise HTTPException(404, "That isn’t there any more.")
    items = [{**i, "was": json.loads(i["was"])} for i in store().rows("SELECT * FROM items WHERE job = ? ORDER BY seq", jid)]
    size = lambda xs: sum(i["was"].get("quota") or i["was"].get("size") or 0 for i in xs)  # noqa: E731
    small = lambda i: (i["was"].get("small") or {}).get("size", 0)  # noqa: E731
    names, whole = _names(), sum(i["was"].get("size") or 0 for i in items)
    done, left, open_ = ([i for i in items if i["state"] in s] for s in (("done",), ("left",), ("waiting", "copying", "copied")))
    sent = sum((i["was"].get("size") or 0) if i["state"] in ("done", "copied", "left") else i["done"] for i in items)
    togo = sum((i["was"].get("size") or 0) - i["done"] for i in open_ if i["state"] != "copied")
    says = {**SAYS, "done": {"move": SAYS["done"], "duplicates": "In Drive’s trash", "swap": "Swapped, the original is on the NAS", "empty": "Deleted", "back": "Back in Drive"}[j["kind"]]}
    running = j["state"] in ("queued", "running", "ending")
    show = sorted(items, key=lambda i: ("copying", "copied", "left", "waiting", "done").index(i["state"])) if running or left else items
    account = names.get(items[0]["account"], "") if items else ""
    old = [i["was"]["name"] for i in items if i["was"].get("shared")]
    return {"id": jid, "kind": j["kind"], "state": j["state"], "running": running, "problem": j["problem"], "count": len(items), "files": words.plural(len(items), "file"), "size": words.size(size(items)),
            "from": ", ".join(dict.fromkeys(names.get(i["account"], "An account you disconnected") for i in items)), "to": f"{move.root().name}, {account}" if j["kind"] in ("move", "swap") else account,
            "small": words.size(sum(small(i) for i in items)) if j["kind"] == "swap" else "", "frees": words.size(max(sum((i["was"].get("quota") or 0) - small(i) for i in items), 0)) if j["kind"] == "swap" else "",
            "shared": len(old), "ours": sum(1 for i in items if store().row("SELECT 1 FROM archive WHERE account = ? AND file = ? AND md5 = ?", i["account"], i["file"], i["was"].get("md5"))) if j["kind"] == "empty" else 0,
            "keep": items[0]["was"].get("keep") if items else None, "done": len(done), "left": len(left), "share": round(sent / whole * 100) if whole else 0,
            "so_far": f"{len(done)} of {len(items)} done" + (f", {words.size(sent)} of {words.size(whole)}" if j["kind"] in ("move", "back", "swap") else ""),
            "time": words.minutes(togo / j["rate"] + 5) if running and j["rate"] and togo else "", "when": words.day(j["finished"] or j["asked"]),
            "freed": words.size(size(done) - sum(small(i) for i in done)), "rest": max(len(items) - 100, 0),
            "items": [{"name": i["was"]["name"], "size": words.size(i["was"].get("quota") or i["was"].get("size")), "state": i["state"], "share": round(i["done"] / i["was"]["size"] * 100) if i["state"] == "copying" and i["was"].get("size") else None,
                       "sub": i["problem"] or says[i["state"]] + (f", {round(i['done'] / i['was']['size'] * 100)}%" if i["state"] == "copying" and i["was"].get("size") else "")} for i in show[:100]]}


def _picks(body, key="files"):
    try:
        return [{"account": str(p["account"]), "id": str(p["id"])} for p in body[key]]
    except (KeyError, TypeError):
        raise HTTPException(400, "Choose some files first.")


@_app.post("/api/ask/{kind}")
def ask(kind: str, body: dict):
    """Writes down what would happen and shows it. Nothing happens until it's approved."""
    s = store()
    if kind == "move":
        return _job(move.ask_move(s, _picks(body)))
    if kind == "duplicates":
        return _job(move.ask_duplicates(s, _picks({"files": [body.get("keep")]})[0], _picks(body)))
    if kind == "empty":
        return _job(move.ask_empty(s, str(body.get("account"))))
    if kind == "swap":
        return _job(move.ask_swap(s, [str(p) for p in body.get("made") or []][:tools.MOST]))
    if kind == "back":
        return _job(move.ask_back(s, body.get("archive"), str(body.get("account"))))
    raise HTTPException(404)


@_app.post("/api/jobs/{jid}/{what}")
def answer(jid: int, what: str):
    do = {"approve": move.approve, "cancel": move.cancel, "stop": move.stop, "continue": move.go_on}.get(what)
    if not do:
        raise HTTPException(404)
    do(store(), jid)
    _wake.set()
    return {} if what == "cancel" else _job(jid)


@_app.get("/api/jobs/{jid}")
def one_job(jid: int):
    return _job(jid)


@_app.get("/api/jobs")
def jobs():
    return {"jobs": [_job(j["id"]) for j in store().rows("SELECT id FROM jobs WHERE state != 'asked' ORDER BY id DESC LIMIT 30")]}


# ── the archive ──
@_app.get("/api/archive")
def archive(q: str = "", at: int = 0):
    sql, args = drive._where(q=q[:100])
    rows = store().rows(f"SELECT f.* FROM archive f WHERE {' AND '.join(sql) or '1'} ORDER BY f.saved DESC, f.id DESC LIMIT 101 OFFSET ?", *args, max(at, 0))
    names, kept = _names(), _archived()
    return {"total": f"{words.plural(kept['n'], 'file')}, {words.size(kept['b'])}", "any": bool(kept["n"]), "more": len(rows) > 100, "accounts": [[a, n] for a, n in names.items()],
            "files": [{"id": a["id"], "name": a["name"], "size": words.size(a["size"]), "account": a["account"], "kind": a["kind"], "here": move.whole(a), "place": f"{move.root().name} / " + a["place"].replace("/", " / "),
                       "original": "Swapped for a smaller one" if a["swapped"] else "It’s in Drive" + (f", in {a['back']}" if a["back"] and a["back"] != "Drive" else "") if a["back"] else "Deleted from Drive" if a["gone"] else f"In Drive’s trash until {words.day(a['trashed'] + move.TRASH_DAYS * 86400)}" if a["trashed"] else "Still in Drive",
                       "sub": f"{names.get(a['account'], 'An account you disconnected')}, moved {words.day(a['saved'])}"} for a in rows[:100]]}


# Opened in the app's own address, a web page or drawing could act as Attic. These can't.
SHOW = ("application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp", "video/mp4", "video/webm", "audio/mpeg", "audio/mp4")


@_app.get("/api/archive/{aid}/file")
def archived_file(aid: int, save: bool = False):
    a = store().row("SELECT * FROM archive WHERE id = ?", aid)
    if not a or not move.whole(a):
        raise HTTPException(404, "That file isn’t on the NAS where Attic left it.")
    show = a["mime"] in SHOW and not save
    return FileResponse(str(move.root() / a["place"]), media_type=a["mime"] if show else "application/octet-stream", filename=a["name"], content_disposition_type="inline" if show else "attachment",
                        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"} if a["mime"] != "application/pdf" else None)


# ── accounts ──
def _here(request):
    return f"https://{request.headers.get('host')}/attic/api/google/back"


@_app.get("/api/settings")
def settings(request: Request):
    c = google.client(store()) or {}
    return {"accounts": [_account(a, 0) for a in store().accounts()], "client": c.get("id", ""), "back": _here(request), "nas": {"folder": str(move.root()), "problem": move.ready()},
            "copy": store().get("second_copy"), "phones": store().row("SELECT COUNT(*) n FROM phones")["n"], "notify": {**notify.settings(store()), "kinds": [[k, *v] for k, v in notify.KINDS.items()]}}


@_app.post("/api/google/client")
def google_client(body: dict):
    cid, secret = str(body.get("id") or "").strip(), str(body.get("secret") or "").strip()
    if not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", cid):
        raise HTTPException(400, "The client ID ends in .apps.googleusercontent.com. Copy it again.")
    if not 10 <= len(secret) <= 200:
        raise HTTPException(400, "Paste the client secret too.")
    store().put("google_client", {"id": cid, "secret": secret})
    return {}


LOCAL = "http://localhost:8330/attic/api/google/back"


@_app.post("/api/google/begin")
def google_begin(request: Request, body: dict):
    return {"url": google.begin(store(), LOCAL if body.get("paste") else _here(request))}


def _connected(code, state, error=""):
    aid = google.finish(store(), code, state, error)
    _read_soon(aid)
    return aid


@_app.get("/api/google/back")
def google_back(code: str = "", state: str = "", error: str = ""):
    """Google sends the browser here."""
    try:
        _connected(code, state, error)
        return RedirectResponse("/attic/#connected", 303)
    except google.GoogleError as e:
        store().put("connect_problem", str(e))
        return RedirectResponse("/attic/#not-connected", 303)


@_app.get("/api/google/problem")
def google_problem():
    said = store().get("connect_problem")
    store().put("connect_problem", None)
    return {"said": said or "That didn’t finish. Try again."}


@_app.post("/api/google/paste")
def google_paste(body: dict):
    """When Google can only come back to an address on this phone that doesn't open."""
    q = parse_qs(urlsplit(str(body.get("address") or "").strip()).query)
    if not q.get("state"):
        raise HTTPException(400, "Copy the whole address from the top of the page that didn’t open. It starts with http://localhost.")
    _connected(q.get("code", [""])[0], q["state"][0], q.get("error", [""])[0])
    return {}


@_app.post("/api/accounts/{aid}")
def rename(aid: str, body: dict):
    name = str(body.get("name") or "").strip()[:40]
    if not name:
        raise HTTPException(400, "Give it a name.")
    store().run("UPDATE accounts SET name = ? WHERE id = ?", name, aid)
    return {}


@_app.delete("/api/accounts/{aid}")
def disconnect(aid: str):
    if store().row("SELECT 1 FROM jobs j JOIN items i ON i.job = j.id WHERE i.account = ? AND j.state IN ('queued', 'running', 'ending', 'stopped')", aid):
        raise HTTPException(409, "Attic is in the middle of something with this account. Stop that first.")
    google.forget(store(), aid)
    return {}


def _read_soon(aid):
    """Reads an account's list in the background: tens of thousands of files take a minute."""
    if aid in _reading:
        return
    _reading.add(aid)

    def go():
        try:
            drive.scan(store(), aid)
            _wrong.pop(aid, None)
        except google.GoogleError as e:
            _wrong[aid] = str(e)
        except Exception:
            traceback.print_exc()
            _wrong[aid] = "Something went wrong in Attic. The details are in its log."
        finally:
            _reading.discard(aid)
    threading.Thread(target=go, daemon=True).start()


@_app.post("/api/look")
def look_again():
    for a in store().accounts():
        _read_soon(a["id"])
    return {}


@_app.post("/api/copy")
def second_copy(body: dict):
    store().put("second_copy", time.time() if body.get("on") else None)
    return {}


# ── notifications ──
@_app.get("/api/push")
def push_key():
    return {"key": push.public(store())}


@_app.post("/api/push")
def push_on(body: dict):
    try:
        end, keys = str(body["endpoint"]), body["keys"]
        if not push.allowed(end) or len(end) > 1000:
            raise HTTPException(400, "Attic doesn’t know this browser’s notifications. Chrome works.")
        push.encrypt(b"", push.unb64(keys["p256dh"]), push.unb64(keys["auth"]))
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "The browser’s answer didn’t make sense. Try again.")
    store().run("INSERT OR REPLACE INTO phones VALUES (?, ?, ?, ?)", end, keys["p256dh"], keys["auth"], time.time())
    # What came up before this phone was listening is on the front page already.
    store().run("UPDATE notices SET sent = ? WHERE sent IS NULL", time.time())
    return {}


@_app.post("/api/push/off")
def push_off(body: dict):
    store().run("DELETE FROM phones WHERE endpoint = ?", str(body.get("endpoint")))
    return {}


@_app.post("/api/push/test")
def push_test():
    if not push.send(store(), {"title": "Notifications work", "body": "Attic will tell you when something needs you.", "link": "home", "tag": "test"}):
        raise HTTPException(502, "The notification couldn’t be sent. Turn notifications off and on again.")
    return {}


@_app.post("/api/notify")
def save_notify(body: dict):
    now = notify.settings(store())
    for k, v in (body.get("on") or {}).items():
        if k in notify.KINDS:
            now["on"][k] = bool(v)
    for k, v in (body.get("quiet") or {}).items():
        if k in ("from", "until") and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v)):
            now["quiet"][k] = v
    store().put("notify", now)
    return notify.settings(store())


# ── tools ──
def _chore(cid):
    c = store().row("SELECT * FROM chores WHERE id = ?", cid)
    if not c:
        raise HTTPException(404, "That isn’t here any more. Files are kept for a day.")
    return tools.tell(store(), c)


@_app.get("/api/tools")
def tool_page():
    s = store()
    going = [tools.tell(s, c) for c in s.rows("SELECT * FROM chores WHERE state IN ('running', 'queued') ORDER BY state = 'queued', id")]
    done = [tools.tell(s, c) for c in s.rows("SELECT * FROM chores WHERE state IN ('done', 'failed') ORDER BY finished DESC LIMIT 60")]
    return {"up": tools.box(s)["up"], "asleep": tools.ASLEEP, "going": going, "done": [d for d in done if d["outs"] or d["state"] == "failed"], "ends": tools.KINDS, "takes": tools.TAKES, "most": tools.MOST}


@_app.get("/api/pieces")
def pieces(ids: str = ""):
    ps = [tools.piece(store(), p) for p in ids.split(",")[:tools.MOST] if p]
    return {"files": [tools.show(store(), p) for p in ps], "to": tools.into(ps), "fits": [t for t, k in tools.TAKES.items() if all(p["kind"] in k for p in ps)], "size": words.size(sum(p["size"] for p in ps))}


@_app.post("/api/pieces")
def new_piece(body: dict):
    s, src = store(), body.get("from")
    if src == "phone":
        return {"ids": [tools.begin_phone(s, body.get("name"), body.get("size"), bool(body.get("keep")))], "piece": tools.PIECE}
    if src == "drive":
        return {"ids": tools.from_drive(s, _picks(body))}
    if src == "nas":
        return {"ids": tools.from_nas(s, [str(p) for p in body.get("places") or []])}
    raise HTTPException(400, "Choose a file first.")


@_app.put("/api/pieces/{pid}")
async def send_piece(pid: str, at: int, request: Request):
    """The next part of a file from the phone."""
    data = b""
    async for more in request.stream():
        data += more
        if len(data) > tools.PIECE:
            raise HTTPException(413, "That part is too big.")
    return {"got": await run_in_threadpool(tools.add_phone, store(), pid, at, data)}


@_app.post("/api/pieces/drop")
def drop_pieces(body: dict):
    """Files you brought and then changed your mind about."""
    tools.drop(store(), [p["id"] for p in store().rows("SELECT id FROM pieces WHERE source != 'made'") if p["id"] in (body.get("ids") or [])])
    return {}


@_app.get("/api/pieces/{pid}/view/{name}")
def piece_view(pid: str, name: str):
    p = tools.piece(store(), pid)
    at = tools.views(store(), p["id"]) / name
    if not re.fullmatch(r"(view|p\d+|try-m\d+)\.jpg", name) or not at.is_file():
        raise HTTPException(404)
    return FileResponse(str(at), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@_app.get("/api/pieces/{pid}/try")
def piece_try(pid: str, much: int = 50, level: str = "medium"):
    got = tools.try_out(store(), pid, {"much": max(0, min(100, much)), "level": level if level in tools.LEVELS else "medium"})
    p = tools.piece(store(), pid)
    n = got["size"]
    return {"view": got["view"], "bytes": n, "size": words.size(n) if n else "", "gain": bool(n) and n < p["size"] * .97, "ratio": n / p["size"] if n else None}


@_app.get("/api/pieces/{pid}/file")
def piece_file(pid: str, save: bool = False):
    p = tools.piece(store(), pid)
    at = tools.path(store(), p["id"])
    if p["state"] != "ready" or not at.is_file():
        raise HTTPException(404, "That file isn’t here any more.")
    mime = tools.mime(p["name"])
    show = mime in tools.SHOWN and not save
    return FileResponse(str(at), media_type=mime if show else "application/octet-stream", filename=p["name"], content_disposition_type="inline" if show else "attachment",
                        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"} if mime != "application/pdf" else None)


@_app.post("/api/pieces/{pid}/save")
def save_piece(pid: str, body: dict):
    tools.save(store(), pid, body.get("to"), str(body.get("where") or ""))
    return {}


@_app.get("/api/places")
def places():
    s = store()
    last, ok = s.get("last_folder"), False
    try:
        ok = bool(last) and tools.nas_path(last).is_dir()
    except move.Refused:
        pass
    return {"accounts": [[a["id"], a["name"]] for a in s.accounts() if not a["lost"]], "last": last if ok else ""}


@_app.get("/api/nas")
def nas_folder(at: str = "", tool: str = "convert"):
    return tools.nas_list(at, tools.TAKES.get(tool, ()))


@_app.get("/api/drive")
def drive_files(tool: str = "convert", account: str = "", q: str = "", at: int = 0):
    """Files in Drive a tool could work on: shared ones too, since nothing happens to them."""
    ends = [e for k in tools.TAKES.get(tool, ()) for e in tools.KINDS[k].split()]
    sql, args = drive._where((), 0, 0, [account] if account else [], q[:100])
    where = " AND ".join(["f.trashed = 0 AND f.md5 IS NOT NULL AND f.size > 0", "(" + " OR ".join(["f.name LIKE ?"] * len(ends)) + ")"] + sql)
    args = [f"%.{e}" for e in ends] + args
    rows = store().rows(f"SELECT f.* FROM files f WHERE {where} ORDER BY {'f.size DESC' if tool == 'smaller' else 'f.modified DESC'}, f.name LIMIT 101 OFFSET ?", *args, max(at, 0))
    names = _names()
    return {"files": [{"account": f["account"], "id": f["id"], "name": f["name"], "size": words.size(f["size"]), "sub": f"{names.get(f['account'], '')}, changed {words.month(f['modified'])}"} for f in rows[:100]], "more": len(rows) > 100, "accounts": [[a, n] for a, n in names.items()]}


@_app.post("/api/chores")
def new_chore(body: dict):
    opt = body.get("opt")
    return _chore(tools.begin(store(), str(body.get("what")), [str(p) for p in body.get("files") or []], opt if isinstance(opt, dict) else {}))


@_app.get("/api/chores/{cid}")
def one_chore(cid: int):
    s = store()
    return {**_chore(cid), "up": tools.box(s)["up"], "asleep": tools.ASLEEP, "line": [tools.tell(s, c) for c in s.rows("SELECT * FROM chores WHERE state IN ('running', 'queued') AND id != ? ORDER BY state = 'queued', id", cid)]}


@_app.post("/api/chores/{cid}/stop")
def stop_chore(cid: int):
    tools.stop(store(), cid)
    return {}


@_app.delete("/api/chores/{cid}")
def forget_chore(cid: int):
    tools.forget(store(), cid)
    return {}


@_app.post("/share")
def share_missed():
    """Files shared before the app's own worker was there to catch them (static/sw.js)."""
    return RedirectResponse("/attic/#share-again", 303)


# ── in the background ──
def _maker():
    while True:
        try:
            while tools.work(store(), lambda c: notify.made(store(), c)):
                notify.deliver(store())
        except Exception:
            traceback.print_exc()
            time.sleep(10)
        tools._wake.wait(3)
        tools._wake.clear()


def _worker():
    while True:
        try:
            while move.work(store(), lambda job: notify.finished(store(), job)):
                notify.deliver(store())
        except Exception:
            traceback.print_exc()
            time.sleep(30)
        _wake.wait(60)
        _wake.clear()


def _minder():
    while True:
        try:
            for a in store().accounts():
                # Twice a day; one that failed gets another go an hour later.
                if not a["lost"] and time.time() - (a["scanned"] or 0) > SCAN_EVERY and time.time() - _tried.get(a["id"], 0) > 3600:
                    _tried[a["id"]] = time.time()
                    _read_soon(a["id"])
            notify.look(store())
            notify.deliver(store())
            store().backup()
            tools.tidy(store())
        except Exception:
            traceback.print_exc()
        time.sleep(60)
