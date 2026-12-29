"""Acorn: what the markets are doing each day, ideas with the case against them, and whether they work."""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import secrets
import threading
import time
import traceback
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from core import daily, feed, lessons, notify, proof, push
from core.store import Store

_STATIC = Path(__file__).resolve().parent / "static"
LOOK_EVERY = 3600  # the feed comes out once a day, some hours after the close
_store, _busy, _trouble = None, threading.Lock(), ""


@contextlib.asynccontextmanager
async def _start(_):
    threading.Thread(target=_minder, daemon=True).start()
    yield


_app = FastAPI(lifespan=_start, docs_url=None, redoc_url=None, openapi_url=None)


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
        key, owner = os.environ.get("ACORN_KEY", ""), os.environ.get("ACORN_OWNER", "")
        first, _, rest = path.lstrip("/").partition("/")
        mine = bool(key and owner) and secrets.compare_digest(first.encode(), key.encode()) and "tailscale-funnel-request" not in headers \
            and secrets.compare_digest(headers.get("tailscale-user-login", "").lower().encode(), owner.lower().encode())
        if not mine:
            return await Response("Acorn only opens on its owner’s own devices, with Tailscale on.", 403)(scope, receive, send)
        path = "/" + rest
        site, origin = headers.get("sec-fetch-site"), headers.get("origin")
        # Another page here, such as one of your public apps, is "same-site": still not this one.
        ours = site in (None, "same-origin", "none") and origin in (None, f"https://{headers.get('host')}")
        coming_in = scope["method"] == "GET" and headers.get("sec-fetch-mode") == "navigate" and not path.startswith("/api/")
        if not ours and not coming_in or scope["method"] not in ("GET", "HEAD") and not (site or origin):
            return await Response("That request came from another site.", 403)(scope, receive, send)
        await self.inner({**scope, "path": path, "raw_path": path.encode()}, receive, send)


app = OnlyYou(_app)


def store() -> Store:
    global _store
    _store = _store or Store()
    return _store


def look():
    """Asks the feed for anything new. One at a time: it's a lot to read."""
    global _trouble
    if not _busy.acquire(blocking=False):
        return
    try:
        daily.update(store())
        _trouble = ""
    except feed.FeedError as e:
        _trouble = str(e)
    except Exception:
        _trouble = "Something went wrong while reading the day’s figures."
        traceback.print_exc()
    finally:
        _busy.release()


def _minder():
    asked = 0
    while True:
        try:
            if time.time() - asked > LOOK_EVERY:
                asked = time.time()
                look()
            notify.look(store())
            notify.deliver(store())
            store().backup()
        except Exception:
            traceback.print_exc()
        time.sleep(60)


# ── the page ──
@_app.middleware("http")
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers.setdefault("Cache-Control", "no-store" if request.scope["path"].startswith("/api/") else "no-cache")
    r.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    r.headers["X-Content-Type-Options"], r.headers["Referrer-Policy"] = "nosniff", "no-referrer"
    return r


_app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


@_app.get("/")
def index():
    """Each script and stylesheet is named by its contents, so a phone never runs
    an old one inside a new page."""
    def stamp(m):
        return f"{m[0]}?v={hashlib.sha256((_STATIC / m[1]).read_bytes()).hexdigest()[:12]}"
    page = (_STATIC / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(re.sub(r"/acorn/static/([\w-]+\.(?:js|css))", stamp, page))


@_app.get("/manifest.json")
def manifest():
    return FileResponse(str(_STATIC / "manifest.json"), media_type="application/manifest+json")


@_app.get("/sw.js")
def service_worker():
    code = (_STATIC / "sw.js").read_text(encoding="utf-8")
    return Response(code.replace('BUILD_ID = "dev"', f'BUILD_ID = "{os.environ.get("ACORN_BUILD", "dev")}"'),
                    media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})


@_app.get("/api/health")
def health():
    # The build tells deploy.sh that the copy it just started is the one answering.
    return {"status": "ok", "app": "acorn", "build": os.environ.get("ACORN_BUILD", "")}


# ── what the screens show ──
def _now(d) -> dict:
    return {**d, "reading": _busy.locked(), "trouble": _trouble}


@_app.get("/api/today")
def today():
    return _now(daily.today(store()))


@_app.get("/api/ideas")
def ideas():
    return _now(daily.shown(store()))


@_app.post("/api/look")
def look_now():
    threading.Thread(target=look, daemon=True).start()
    return {}


@_app.get("/api/find")
def find(q: str = ""):
    return {"found": daily.find(store(), q)}


@_app.get("/api/stocks/{symbol}")
def stock(symbol: str):
    card = daily.card(store(), symbol)
    if not card:
        raise HTTPException(404, "The feed doesn’t cover that one.")
    return card


@_app.post("/api/stocks/{symbol}/watch")
def watch(symbol: str, body: dict):
    if not daily.watch(store(), symbol, bool(body.get("on"))) and body.get("on"):
        raise HTTPException(404, "The feed doesn’t cover that one.")
    return {}


@_app.get("/api/lessons")
def all_lessons():
    had = store().rows("SELECT * FROM lessons ORDER BY shown DESC")
    seen = [lessons.view(store(), r["id"]) for r in had if r["id"] in lessons.LESSONS]
    return {"seen": seen, "left": len(lessons.LESSONS) - len(seen), "right": sum(v["given"] is not None and v["given"] == v["right"] for v in seen)}


@_app.post("/api/lessons/{key}")
def answer(key: str, body: dict):
    n = body.get("answer")
    if key not in lessons.LESSONS or isinstance(n, bool) or n not in range(len(lessons.LESSONS[key][3])):
        raise HTTPException(400, "That isn’t one of the answers.")
    store().run("UPDATE lessons SET answer = ? WHERE id = ? AND answer IS NULL", n, key)
    return lessons.view(store(), key)


@_app.get("/api/proof")
def scores():
    return {"short": proof.score(store(), "short"), "long": proof.score(store(), "long")}


# ── settings ──
@_app.get("/api/settings")
def settings():
    return {"kinds": [[k, *v, notify.settings(store())[k]] for k, v in notify.KINDS.items()], "looked": store().get("looked"), "trouble": _trouble}


@_app.post("/api/notify")
def save_notify(body: dict):
    store().put("notify", {**notify.settings(store()), **{k: bool(v) for k, v in body.items() if k in notify.KINDS}})
    return {}


@_app.get("/api/push")
def push_key():
    return {"key": push.public(store())}


@_app.post("/api/push")
def push_on(body: dict):
    end, keys = str(body.get("endpoint") or ""), body.get("keys") or {}
    try:
        if not push.allowed(end) or len(end) > 1000:
            raise ValueError
        push.encrypt(b"", push.unb64(keys["p256dh"]), push.unb64(keys["auth"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(400, "This browser’s notifications don’t work with Acorn.")
    store().run("INSERT OR REPLACE INTO phones VALUES (?, ?, ?, ?)", end, keys["p256dh"], keys["auth"], time.time())
    store().run("UPDATE notices SET sent = ? WHERE sent IS NULL", time.time())
    return {}


@_app.post("/api/push/off")
def push_off(body: dict):
    store().run("DELETE FROM phones WHERE endpoint = ?", str(body.get("endpoint")))
    return {}


@_app.post("/api/push/test")
def push_test():
    if not push.send(store(), {"title": "Notifications work", "body": "Acorn will tell you about the week, and little else.", "link": "today", "tag": "test"}):
        raise HTTPException(502, "The notification couldn’t be sent. Turn notifications off and on again.")
    return {}
