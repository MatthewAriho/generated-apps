"""Latchkey: passwords, authenticator keys and backup codes, locked before they leave your phone."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from core.store import Changed, Refused, Store

_STATIC = Path(__file__).resolve().parent / "static"
_store = None
_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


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
        key, owner = os.environ.get("LATCHKEY_KEY", ""), os.environ.get("LATCHKEY_OWNER", "")
        first, _, rest = path.lstrip("/").partition("/")
        mine = bool(key and owner) and secrets.compare_digest(first.encode(), key.encode()) and "tailscale-funnel-request" not in headers \
            and secrets.compare_digest(headers.get("tailscale-user-login", "").lower().encode(), owner.lower().encode())
        if not mine:
            return await Response("Latchkey only opens on its owner’s own devices, with Tailscale on.", 403)(scope, receive, send)
        path = "/" + rest
        site, origin = headers.get("sec-fetch-site"), headers.get("origin")
        # Another page here, such as one of your other apps, is "same-site": still not this one.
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


# ── the page ──
@_app.middleware("http")
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers.setdefault("Cache-Control", "no-store" if request.scope["path"].startswith("/api/") else "no-cache")
    # Only this app's own files run, and the page can't send anything anywhere else.
    r.headers["Content-Security-Policy"] = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    r.headers["Cross-Origin-Opener-Policy"], r.headers["Cross-Origin-Resource-Policy"], r.headers["X-Frame-Options"] = "same-origin", "same-origin", "DENY"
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
    return HTMLResponse(re.sub(r"/latchkey/static/([\w-]+\.(?:js|css))", stamp, page))


@_app.get("/manifest.json")
def manifest():
    return FileResponse(str(_STATIC / "manifest.json"), media_type="application/manifest+json")


@_app.get("/sw.js")
def service_worker():
    code = (_STATIC / "sw.js").read_text(encoding="utf-8")
    return Response(code.replace('BUILD_ID = "dev"', f'BUILD_ID = "{os.environ.get("LATCHKEY_BUILD", "dev")}"'),
                    media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})


@_app.get("/api/health")
def health():
    # The build tells deploy.sh that the copy it just started is the one answering.
    return {"status": "ok", "app": "latchkey", "build": os.environ.get("LATCHKEY_BUILD", "")}


# ── the vault: this side never sees inside it ──
@_app.get("/api/vault")
def newest():
    return store().newest()


@_app.put("/api/vault")
async def save(request: Request):
    # Read by hand: FastAPI's own complaint about a bad body repeats the body.
    try:
        body = await request.json()
        return store().save(body["was"], body["vault"])
    except Changed:
        raise HTTPException(409, "Another phone saved something first.")
    except (Refused, ValueError, KeyError, TypeError):
        raise HTTPException(400, "That isn’t a locked vault, so it wasn’t kept.")
