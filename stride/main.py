"""Stride: intervals that tell you when to switch, and your runs."""
from __future__ import annotations

import gzip
import hashlib
import os
import re
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from core import csv_import, plan, runs, sessions, strava, track
from core.store import Store

_STATIC = Path(__file__).resolve().parent / "static"
_app = FastAPI()
SETTINGS = {"beeps": True, "voice": True, "music": False}
MAX_FILE = 30 * 1024 * 1024


class StripPrefix:
    """Funnel strips /stride before forwarding. This does the same for anyone who
    opens the app directly on its port, so both addresses work."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] == "http" and (path == "/stride" or path.startswith("/stride/")):
            scope = {**scope, "path": path[len("/stride"):] or "/"}
        await self.inner(scope, receive, send)


app = StripPrefix(_app)
_store, _syncing = None, threading.Lock()


def store() -> Store:
    global _store
    _store = _store or Store()
    return _store


# ── the page ──
@_app.middleware("http")
async def always_check_for_updates(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


_app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


@_app.get("/")
def index():
    """Each script and stylesheet is named by its contents, so a phone never runs
    an old one inside a new page."""
    def stamp(m):
        return f"{m[0]}?v={hashlib.sha256((_STATIC / m[1]).read_bytes()).hexdigest()[:12]}"
    page = (_STATIC / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(re.sub(r"/stride/static/([\w-]+\.(?:js|css))", stamp, page))


@_app.get("/manifest.json")
def manifest():
    return FileResponse(str(_STATIC / "manifest.json"), media_type="application/manifest+json")


@_app.get("/sw.js")
def service_worker():
    code = (_STATIC / "sw.js").read_text(encoding="utf-8")
    return Response(code.replace('BUILD_ID = "dev"', f'BUILD_ID = "{os.environ.get("STRIDE_BUILD", "dev")}"'),
                    media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})


@_app.get("/api/health")
def health():
    # The build tells deploy.sh that the copy it just started is the one answering.
    return {"status": "ok", "app": "stride", "build": os.environ.get("STRIDE_BUILD", "")}


# ── settings ──
def _settings() -> dict:
    return {**SETTINGS, **(store().get("sound") or {})}


@_app.get("/api/settings")
def get_settings():
    synced = store().get("strava_synced")
    return {**_settings(), "strava": strava.connected(store()), "synced": synced, "runs": len(store().runs())}


@_app.post("/api/settings")
async def save_settings(request: Request):
    body = await _body(request)
    if not body or any(k not in SETTINGS or not isinstance(v, bool) for k, v in body.items()):
        raise HTTPException(400, "That setting isn’t one Stride has.")
    store().put("sound", {**_settings(), **body})
    return _settings()


async def _body(request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "Something was missing from that.")
    return body


# ── sessions ──
@_app.get("/api/sessions")
def list_sessions():
    return {"sessions": [sessions.view(s) for s in store().sessions()], "sound": _settings()}


@_app.get("/api/choices")
def choices():
    """What the session editor can offer."""
    return {"lengths": [[s, sessions.clock(s)] for s in sessions.LENGTHS], "max_repeats": sessions.MAX_REPEATS,
            "max_steps": sessions.MAX_STEPS, "kinds": [[k, sessions.KINDS[k][0]] for k in sessions.IN_REPEAT],
            "example": sessions.EXAMPLE}


def _checked(body) -> dict:
    try:
        return sessions.check(body.get("plan") if isinstance(body.get("plan"), dict) else {})
    except ValueError as e:
        raise HTTPException(400, str(e))


@_app.post("/api/preview")
async def preview(request: Request):
    return sessions.view({"plan": _checked(await _body(request))})


@_app.post("/api/sessions")
async def save_session(request: Request):
    body = await _body(request)
    plan, sid = _checked(body), body.get("id")
    if sid is not None and (isinstance(sid, bool) or not isinstance(sid, int)):
        raise HTTPException(400, "That session isn’t here any more.")
    sid = store().save_session(plan, str(body.get("name") or "").strip()[:60], sid)
    return sessions.view(store().session(sid))


def _session(sid) -> dict:
    s = store().session(sid)
    if not s:
        raise HTTPException(404, "That session isn’t here any more.")
    return s


@_app.delete("/api/sessions/{sid}")
def delete_session(sid: int):
    _session(sid)
    store().delete_session(sid)
    return {"ok": True}


@_app.get("/api/sessions/{sid}/go")
def go(sid: int):
    """Everything the timer needs, so nothing has to be fetched on the way."""
    s, sound = _session(sid), _settings()
    store().use_session(sid)
    _, places = track.build(s["plan"], sound["beeps"], sound["voice"])
    # The address says what's in it: a changed session never plays an old sound.
    mark = hashlib.sha256(repr((s["plan"], sound["beeps"], sound["voice"])).encode()).hexdigest()[:12]
    return {**sessions.view(s), "timeline": sessions.timeline(s["plan"]), "cues": places, "music": sound["music"],
            "track": f"sessions/{sid}/track.mp3?v={mark}", "bytes_per_second": track.BYTES_PER_SECOND}


@_app.get("/api/sessions/{sid}/track.mp3")
def sound_track(sid: int):
    sound = _settings()
    data, _ = track.build(_session(sid)["plan"], sound["beeps"], sound["voice"])
    # Mostly the same silent frame over and over: 7 MB becomes about 100 kB.
    return Response(gzip.compress(data, 6), media_type="audio/mpeg", headers={"Content-Encoding": "gzip"})


# ── runs ──
@_app.get("/api/runs")
def list_runs():
    return {"months": runs.by_month(store().runs()), "strava": strava.connected(store())}


@_app.get("/api/runs/{rid}")
def one_run(rid: str, by: str = "1000"):
    r = store().run(rid)
    if not r:
        raise HTTPException(404, "That run isn’t here any more.")
    note = ""
    if not r["streams"] and r["source"] == "strava":
        try:
            r["streams"] = strava.streams(store(), rid)
            store().save_streams(rid, r["streams"])
        except strava.StravaError as e:
            note = str(e)
    return {**runs.detail(r, by), "note": note}


@_app.delete("/api/runs/{rid}")
def delete_run(rid: str):
    r = store().run(rid)
    if not r or r["source"] == "strava":
        raise HTTPException(400, "Delete that one on Strava and it goes from here too.")
    store().delete_runs([rid])
    return {"ok": True}


@_app.get("/api/progress")
def get_progress():
    mine, p = store().runs(), store().get("plan")
    return {**runs.progress(mine), "any": bool(mine), "strava": strava.connected(store()),
            "plan": plan.progress(p, store().get("ticks", {}), mine) if p else None}


@_app.post("/api/import")
async def import_file(request: Request):
    data = b""
    async for part in request.stream():
        data += part
        if len(data) > MAX_FILE:
            raise HTTPException(413, "That file is too big.")
    try:
        found = csv_import.read(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    have = [r for r in store().runs() if r["source"] == "strava"]
    return {"added": store().save_runs([r for r in found if not any(strava.same(r, h) for h in have)]), "found": len(found)}


# ── the plan ──
def _read_plan(body) -> dict:
    text, start = body.get("text"), body.get("start")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(400, "Paste your plan first.")
    try:
        return plan.read(text[:200000], date.fromisoformat(start) if start else None)
    except (TypeError, ValueError) as e:
        raise HTTPException(400, "That start date isn’t a date." if "isoformat" in str(e) else str(e))


@_app.post("/api/plan/check")
async def check_plan(request: Request):
    return plan.summary(_read_plan(await _body(request)))


@_app.post("/api/plan")
async def save_plan(request: Request):
    """Replaces the plan. What was ticked is kept by date, so a changed plan keeps it."""
    p = _read_plan(await _body(request))
    if not p["start"]:
        raise HTTPException(400, "Choose the day it starts.")
    store().put("plan", p)
    return {"ok": True}


def _plan() -> dict:
    p = store().get("plan")
    if not p:
        raise HTTPException(404, "There’s no plan yet.")
    return p


@_app.get("/api/plan")
def get_plan(week: Optional[int] = None):
    p = store().get("plan")
    return plan.view(p, store().get("ticks", {}), store().runs(), week) if p else {"none": True}


@_app.post("/api/plan/tick")
async def tick(request: Request):
    body = await _body(request)
    key, done = body.get("key"), body.get("done")
    if not isinstance(done, bool) or key not in {i["key"] for i in plan.dated(_plan())}:
        raise HTTPException(400, "That isn’t in your plan any more.")
    store().put("ticks", {**store().get("ticks", {}), key: done})
    return {"ok": True}


@_app.post("/api/plan/timer")
async def plan_timer(request: Request):
    """The interval session for a planned run: the one you already have, or a new one."""
    key = (await _body(request)).get("key")
    item = next((i for i in plan.dated(_plan()) if i["key"] == key), None)
    made = plan.timer(item["text"]) if item else None
    if not made:
        raise HTTPException(400, "That run doesn’t have a timer.")
    have = next((s["id"] for s in store().sessions() if s["plan"] == made), None)
    return {"id": have or store().save_session(made)}


# ── Strava ──
@_app.post("/api/strava/connect")
async def strava_connect(request: Request):
    body = await _body(request)
    cid, secret, page = (str(body.get(k) or "").strip() for k in ("client_id", "client_secret", "page"))
    where, anywhere, before = urlsplit(page), body.get("anywhere") is True, store().get("strava_waiting") or {}
    if anywhere and not cid and not secret and before:  # the ones typed a moment ago
        cid, secret = before["id"], before["secret"]
    if not cid.isdigit():
        raise HTTPException(400, "The client ID is a number.")
    if not re.match(r"^[0-9a-fA-F]{20,}$", secret):
        raise HTTPException(400, "The client secret is a long mix of letters and numbers.")
    if where.scheme not in ("http", "https") or not where.netloc:
        raise HTTPException(400, "Open Stride from its own address and try again.")
    go = strava.begin(store(), cid, secret, strava.ANYWHERE if anywhere else f"{where.scheme}://{where.netloc}/stride/api/strava/callback")
    why = await run_in_threadpool(strava.refused, go)
    if why:
        raise HTTPException(400, why)
    return {"go": go}


@_app.post("/api/strava/paste")
async def strava_paste(request: Request):
    address = str((await _body(request)).get("address") or "")
    try:
        await run_in_threadpool(strava.pasted, store(), address)
    except (strava.StravaError, ValueError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@_app.get("/api/strava/callback")
def strava_callback(code: str = "", state: str = "", error: str = ""):
    try:
        strava.finish(store(), "" if error else code, state)
    except strava.StravaError:
        return RedirectResponse("/stride/?strava=no")
    return RedirectResponse("/stride/?strava=yes")


@_app.post("/api/strava/sync")
def strava_sync(auto: bool = False):
    """`auto` is the app being opened: it does nothing if Strava was just asked."""
    s = store()
    last = s.get("strava_synced")
    if not strava.connected(s):
        if auto:
            return {"new": 0, "asked": False}
        raise HTTPException(400, "Strava isn’t connected.")
    if auto and last and datetime.now(timezone.utc) - datetime.fromisoformat(last) < timedelta(minutes=15):
        return {"new": 0, "asked": False}
    if not _syncing.acquire(blocking=False):
        return {"new": 0, "asked": False}
    try:
        return {"new": strava.sync(s), "asked": True}
    except strava.StravaError as e:
        raise HTTPException(502, str(e))
    finally:
        _syncing.release()


@_app.delete("/api/strava")
def strava_disconnect():
    """Forgets the connection. Runs already here stay."""
    for key in ("strava", "strava_waiting", "strava_synced"):
        store().put(key, None)
    return {"ok": True}
