"""Stride: intervals that tell you when to switch, and your runs."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from core import backup, body as body_page, csv_import, gym, gymread, gymsheet, gymstats, lifts, muscles, nights, parts, plan, recovery, runs, sessions, strava, track, withings
from core import today as today_page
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
    private = request.scope["path"].startswith("/api/body")
    response.headers.setdefault("Cache-Control", "no-store" if private else "no-cache")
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
def _record():
    s, plans = store(), dict(store().get("gym_plans") or {})
    p = s.get("gym")
    if p and p.get("id"):
        plans[str(p["id"])] = _as_block(p)
    return gymstats.Record(s.workouts(), _unit(), s.get("gym_books"), {k: v for k, v in plans.items() if v["weeks"] > 1}, s.get("block_names"))


def _as_block(p):
    return {"name": p["name"], "start": p["start"], "weeks": p["weeks"]}


def _settings() -> dict:
    return {**SETTINGS, **(store().get("sound") or {})}


def _unit() -> str:
    return store().get("unit", "lb")


def _formula() -> dict:
    return {"key": lifts.FORMULA[0], "name": lifts.FORMULAE[lifts.FORMULA[0]][0]}


@_app.get("/api/formulas")
def formulas():
    """Each way to estimate a max, and what it says about the main lift that was done most."""
    r = _record()
    one = max(r.main(), key=lambda x: r.count[x[1]], default=None)
    found = r.now(one[1]) and [s for s in r.by_key[one[1]] if s["date"] > (date.fromisoformat(r.now(one[1])["date"]) - timedelta(days=gymstats.LATELY)).isoformat()] if one else []
    was, out = lifts.FORMULA[0], []
    for k, (name, about, how) in lifts.FORMULAE.items():
        said = [(how(s["w"], s["r"]) if s["r"] > 1 else s["w"]) if how else lifts.one_rep_max(s["w"], s["r"], s["rpe"]) for s in found if s["r"] <= 12]
        out.append({"key": k, "name": name, "about": about, "on": k == was, "max": gymstats.lb(max((x for x in said if x), default=0)) if any(said) else ""})
    return {"lift": r.names[one[1]] if one else "", "unit": r.unit, "formulas": out}


@_app.get("/api/settings")
def get_settings():
    synced = store().get("strava_synced")
    return {**_settings(), "unit": _unit(), "formula": _formula(), "strava": strava.connected(store()), "synced": synced, "problem": store().get("strava_problem", ""), "withings": withings.connected(store()), "weighed": store().get("withings_synced"), "heard": store().get("health_heard"), "withings_problem": store().get("withings_problem", ""), "backup": _copied(), "runs": len(store().runs())}


@_app.post("/api/settings")
async def save_settings(request: Request):
    body = await _body(request)
    if "unit" in body:
        if body["unit"] not in lifts.UNITS:
            raise HTTPException(400, "Weights are in lb or kg.")
        store().put("unit", body.pop("unit"))
        if not body:
            return {**_settings(), "unit": _unit()}
    if "formula" in body:
        if body["formula"] not in list(lifts.FORMULAE):
            raise HTTPException(400, "Choose one from the list.")
        store().put("formula", body.pop("formula"))
        if not body:
            return {**_settings(), "formula": _formula()}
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
def list_runs(sort: str = "new"):
    return {"months": runs.by_month(store().runs(), sort=sort), "strava": strava.connected(store()), "problem": store().get("strava_problem", "")}


@_app.get("/api/runs/{rid}")
def one_run(rid: str, by: str = "", show: str = "pace"):
    r = store().run(rid)
    if not r:
        raise HTTPException(404, "That run isn’t here any more.")
    note = ""
    # Older ones were saved without the shape of the route.
    if r["source"] == "strava" and "route" not in (r["streams"] or {}):
        try:
            r["streams"] = strava.streams(store(), rid)
            store().save_streams(rid, r["streams"])
        except strava.StravaError as e:
            note = "" if r["streams"] else str(e)
    return {**runs.detail(r, by, show, said=store().get("run_kinds", {}).get(rid)), "note": note}


@_app.post("/api/runs/{rid}/intervals")
async def say_intervals(rid: str, request: Request):
    """{"on": true} looks harder for fast and easy parts, false hides them."""
    r, on = store().run(rid), (await _body(request)).get("on")
    if not r or not r["streams"] or not isinstance(on, bool):
        raise HTTPException(400, "That run can’t be split into intervals.")
    if on and not parts.intervals(r["streams"], True):
        raise HTTPException(400, "The pace hardly changes in this run, so there are no intervals to show.")
    store().put("run_kinds", {**store().get("run_kinds", {}), rid: on})
    return {"ok": True}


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


def _eased(raw) -> Optional[dict]:
    """The running plan, with the days made easier on Today in place."""
    eased = store().get("eased", {})
    return recovery.ease_plan(raw, eased, plan.pace_of(store().runs())) if raw and eased else raw


def _plan() -> dict:
    p = _eased(store().get("plan"))
    if not p:
        raise HTTPException(404, "There’s no plan yet.")
    return p


@_app.get("/api/plan")
def get_plan(week: Optional[int] = None):
    p = _eased(store().get("plan"))
    if not p:
        return {"none": True}
    v, g = plan.view(p, store().get("ticks", {}), store().runs(), week), store().get("gym")
    for d in v["days"]:  # a gym day opens its workout
        found = today_page.workout_for(g, date.fromisoformat(d["date"]))
        for item in d["items"]:
            if item["kind"] == "gym" and found:
                item["workout"] = {"i": found[0], "week": found[1]}
    return v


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


# ── today ──
def _day(text, today) -> date:
    try:
        day = date.fromisoformat(text) if text else today
    except (TypeError, ValueError):
        raise HTTPException(400, "That date doesn’t look right.")
    if abs((day - today).days) > 800:
        raise HTTPException(400, "That’s too far away.")
    return day


@_app.get("/api/today")
def get_today(day: str = ""):
    s, today = store(), date.today()
    return today_page.view(_eased(s.get("plan")), s.get("ticks", {}), s.runs(), s.get("gym"), s.workouts(), next(iter(s.workouts(finished=False)), None),
                           s.get("feelings", {}), _day(day, today), today, s.nights(), s.get("eased", {}))


@_app.post("/api/today/ease")
async def ease_today(request: Request):
    """Makes what's left of today easier, or puts it back. {"on": true}"""
    on, s, today = (await _body(request)).get("on"), store(), date.today().isoformat()
    if not isinstance(on, bool):
        raise HTTPException(400, "That can’t be changed.")
    swap, eased = get_today()["swap"], s.get("eased", {})
    if on and today not in eased:
        if not swap:
            raise HTTPException(400, "There’s nothing left to ease today.")
        s.put("eased", {**eased, today: {k: swap[k] for k in ("run", "gym") if swap[k]}})
    elif not on:
        s.put("eased", {d: e for d, e in eased.items() if d != today})
    return {"ok": True}


@_app.post("/api/feel")
async def save_feeling(request: Request):
    """{"day": "2026-12-28", "feel": "tired"}, or null to take it back."""
    body, today = await _body(request), date.today()
    day, feel = _day(body.get("day"), today), body.get("feel")
    if feel is not None and (not isinstance(feel, str) or feel not in today_page.FEELINGS) or day > today:
        raise HTTPException(400, "That can’t be saved.")
    was = store().get("feelings", {})
    was.pop(day.isoformat(), None)
    store().put("feelings", {**was, day.isoformat(): feel} if feel else was)
    return {"ok": True}


# ── gym ──
def _gym() -> dict:
    p = store().get("gym")
    if not p:
        raise HTTPException(404, "There’s no gym plan yet.")
    return p


def _day_of(body) -> tuple:
    p, i, week = _gym(), body.get("day"), body.get("week", 1)
    if type(i) is not int or type(week) is not int or not 0 <= i < len(p["days"]) or not 1 <= week <= p["weeks"]:
        raise HTTPException(400, "That day isn’t in your gym plan any more.")
    return p, i, week


@_app.get("/api/gym")
def get_gym(week: Optional[int] = None):
    s = store()
    return gym.home(s.get("gym"), s.workouts(), next(iter(s.workouts(finished=False)), None), _unit(), week)


@_app.get("/api/gym/day")
def gym_day(day: int, week: int = 1):
    p, i, week = _day_of({"day": day, "week": week})
    today, history = date.today(), store().workouts()
    slot = gym.slot(p, week, i, today)
    lighter = (store().get("eased", {}).get(today.isoformat()) or {}).get("gym") == [i, week]
    return {**gym.day_view(p, i, week, history, _unit(), eased=recovery.fewer if lighter else None), "eased": lighter, "workout": next((w["id"] for w in history if w["slot"] == slot), None)}


@_app.post("/api/gym/start")
async def start_workout(request: Request):
    """Starts a planned day, or an empty workout. One that's already going is carried on with."""
    body, s, today = await _body(request), store(), date.today()
    if body.get("day") is None:
        w = {"date": today.isoformat(), "title": "Workout", "exercises": []}
    else:
        p, i, week = _day_of(body)
        w = {"date": today.isoformat(), "title": gymread.label(p["days"][i]), "slot": gym.slot(p, week, i, today), "exercises": recovery.for_day(gym.planned(p, i, week), s.get("eased", {}), today, i, week)}
        going = next((x for x in s.workouts(finished=False) if x["slot"] == w["slot"]), None)
        if going:
            return _workout(going["id"])
        for e in w["exercises"]:  # no sets written: three to fill in
            e["sets"] = e["sets"] or [dict(gym.EMPTY) for _ in range(3)]
    return _workout(s.add_workout(w))


def _workout(wid) -> dict:
    w = store().workout(wid)
    if not w:
        raise HTTPException(404, "That workout isn’t here any more.")
    return gym.view(w, store().workouts(), _unit())


@_app.get("/api/gym/workouts/{wid}")
def get_workout(wid: int):
    return _workout(wid)


@_app.post("/api/gym/workouts/{wid}")
async def change_workout(wid: int, request: Request):
    """A list of changes, in order. A phone that lost its signal sends them all later."""
    changes, unit = (await _body(request)).get("changes"), _unit()
    if not isinstance(changes, list) or not all(isinstance(c, dict) for c in changes):
        raise HTTPException(400, "Something was missing from that.")

    def work(w):
        for c in changes:
            gym.change(w, c, unit)
    try:
        done = store().change_workout(wid, work)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not done:
        raise HTTPException(404, "That workout isn’t here any more.")
    return _workout(wid)


def _tick_gym(w, done):
    """The running plan's gym day goes with the workout: the day it was planned for, or the day it was."""
    p, ticks, when = store().get("plan"), store().get("ticks", {}), date.fromisoformat(w["date"])
    if not p:
        return
    planned = {i["key"] for i in plan.dated(p) if i["kind"] == "gym"}
    days = [when]
    g = store().get("gym")
    if w["slot"] and g and w["slot"].startswith(f"{g['id']}:"):
        _, first, i = w["slot"].split(":")
        if g["days"][int(i)]["day"] is not None:
            days.insert(0, date.fromisoformat(first) + timedelta(days=g["days"][int(i)]["day"]))
    key = next((k for k in (f"{d}:gym:1" for d in days) if k in planned), None)
    if key:
        ticks.pop(key, None)
        store().put("ticks", {**ticks, key: True} if done else ticks)


@_app.post("/api/gym/workouts/{wid}/finish")
def finish_workout(wid: int):
    def work(w):
        if not any(s.get("done") for e in w["exercises"] for s in e["sets"]):
            raise ValueError("Tick a set first.")
        w["done"] = w["done"] or datetime.now(timezone.utc).isoformat()
    try:
        w = store().change_workout(wid, work)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not w:
        raise HTTPException(404, "That workout isn’t here any more.")
    _tick_gym(w, True)
    return gym.recent(w, _unit(), date.today())


@_app.delete("/api/gym/workouts/{wid}")
def delete_workout(wid: int):
    w = store().workout(wid)
    if not w:
        raise HTTPException(404, "That workout isn’t here any more.")
    store().delete_workout(wid)
    if w["done"]:
        _tick_gym(w, False)
    store().put("gym_deleted", w)
    return {"ok": True}


@_app.post("/api/gym/undelete")
def undelete_workout():
    w = store().get("gym_deleted")
    if not w:
        raise HTTPException(400, "There’s nothing to bring back.")
    store().add_workout(w)
    store().put("gym_deleted", None)
    if w["done"]:
        _tick_gym(w, True)
    return {"ok": True}


@_app.get("/api/gym/lift")
def get_lift(name: str):
    return gymstats.lift_page(_record(), name[:80])


@_app.get("/api/gym/progress")
def gym_progress():
    return gymstats.lifts_page(_record())


@_app.get("/api/gym/blocks")
def gym_blocks():
    return gymstats.blocks_page(_record())


def _block(r, bid):
    if bid not in r.at:
        raise HTTPException(404, "That block isn’t here any more.")
    return gymstats.block_page(r, bid)


@_app.get("/api/gym/block")
def gym_block(id: str):
    return _block(_record(), id)


@_app.post("/api/gym/block")
async def rename_block(request: Request):
    """{"id", "name"}. An empty name goes back to the first one."""
    body = await _body(request)
    bid, name = body.get("id"), body.get("name")
    if not isinstance(bid, str) or not isinstance(name, str):
        raise HTTPException(400, "Give the block a name.")
    _block(_record(), bid)
    names = {**(store().get("block_names") or {}), bid: " ".join(name.split())[:40]}
    store().put("block_names", {k: v for k, v in names.items() if v})
    return _block(_record(), bid)


@_app.get("/api/gym/muscles")
def gym_muscles():
    return gymstats.muscles_page(_record())


@_app.get("/api/gym/muscle")
def gym_muscle(name: str, lift: str = ""):
    r = _record()
    if not any(name in b["muscles"] for b in r.blocks):
        raise HTTPException(404, "Nothing here has worked that yet.")
    return gymstats.muscle_page(r, name, lift[:80])


def _read_gym(text, unit, fixes=None, first=None) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(400, "Paste your plan first.")
    try:
        got = gymread.read(text[:200000], unit if unit in lifts.UNITS else _unit(), fixes=fixes, force=unit in lifts.UNITS, first=first)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {**got, "tabs": [{"name": got["programme"]["name"], "programme": got["programme"]}]}


@_app.post("/api/gym/check")
async def check_gym(request: Request):
    body = await _body(request)
    first = _first(body)
    got = _read_gym(body.get("text"), body.get("unit"), first=first)
    store().put("gym_waiting", {"text": body["text"], "unit": got["programme"]["unit"], "first": first and first.isoformat()})
    return _found(got, body.get("old") is True)


def _first(body):
    try:
        first = date.fromisoformat(body["first"]) if body.get("first") else None
    except (TypeError, ValueError):
        raise HTTPException(400, "That date doesn’t look right.")
    if first and first > date.today():
        raise HTTPException(400, "That day hasn’t been yet.")
    return first


def _found(got, old) -> dict:
    if old and not got["logged"] and not got.get("undated"):
        raise HTTPException(400, "There are no finished sets in that. They look like “Back squat 255x5(8)/x5(9)” under a day.")
    return gym.summary(got, _unit())


def _book(tabs):
    """(id, what's known) of the workbook these came from: the one with mostly the same tabs, whatever the file is called."""
    names = {t["name"] for t in tabs}
    best = max(((len(names & set(b["tabs"])), i, b) for i, b in (store().get("gym_books") or {}).items()), key=lambda x: x[0], default=(0, None, None))
    return best[1:] if best[0] and best[0] * 2 >= min(len(names), len(best[2]["tabs"])) else (None, {"tabs": [], "first": None, "starts": {}})


def _placed(w) -> dict:
    """A workbook that was read, with its days dated as chosen."""
    got = gymsheet.place(w["book"], date.fromisoformat(w["first"]) if w["first"] else None, {k: date.fromisoformat(v) for k, v in w["starts"].items()}, w["out"])
    had = _book(w["book"]["tabs"])[1]
    for b in got["blocks"]:
        b["had"] = b["name"] in had.get("in", [])
    return got


def _look(w) -> dict:
    got = _placed(w)
    if w["old"]:  # only what was done matters here
        got["tabs"] = [{**t, "programme": {**t["programme"], "days": []}} for t in got["tabs"]]
    return {**gym.summary(got, _unit()), "first": w["first"], "ready": bool(got["logged"]) and not got["undated"]}


@_app.post("/api/gym/file")
async def check_gym_file(request: Request, old: bool = False):
    data = await request.body()
    if len(data) > MAX_FILE:
        raise HTTPException(400, "That file is too big. The most is 30 MB.")
    try:
        book = await run_in_threadpool(gymsheet.read_book, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if old and not any(t["logged"] for t in book["tabs"]):
        raise HTTPException(400, "There are no finished sets in that workbook.")
    had = _book(book["tabs"])[1]
    w = {"book": book, "old": old, "first": had["first"], "starts": {k: v for k, v in had["starts"].items() if any(t["name"] == k for t in book["tabs"])}, "out": []}
    store().put("gym_waiting", w)
    return _look(w)


@_app.post("/api/gym/dates")
async def change_dates(request: Request):
    """Dates or leaves out blocks of the workbook just read: {"first": day}, {"name", "start": day or null}, {"name", "on": false}."""
    body, w = await _body(request), store().get("gym_waiting")
    if not w or "book" not in w:
        raise HTTPException(400, "Open the file again first.")
    if "first" in body:
        first = _first(body)
        w["first"] = first and first.isoformat()
    if "name" in body:
        name = body["name"]
        if not any(t["name"] == name for t in w["book"]["tabs"]):
            raise HTTPException(400, "That block isn’t in the file.")
        if "start" in body:
            day = _first({"first": body["start"]})
            w["starts"].pop(name, None)
            if day:
                w["starts"][name] = day.isoformat()
        if "on" in body:
            w["out"] = [n for n in w["out"] if n != name] + ([] if body["on"] else [name])
    store().put("gym_waiting", w)
    return _look(w)


@_app.post("/api/gym/save")
async def save_gym(request: Request):
    """Uses what was just checked. {"tab", "start", "fixes": {"0": 9}, "history": true, "plan": true}"""
    body, got = await _body(request), store().get("gym_waiting")
    if not got:
        raise HTTPException(400, "Read your plan again first.")
    try:
        fixes = {int(k): float(v) if v else None for k, v in (body.get("fixes") or {}).items()}
        start = date.fromisoformat(body["start"]) if body.get("start") else None
        if any(v is not None and not 1 <= v <= 10 for v in fixes.values()):
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise HTTPException(400, "That date or RPE doesn’t look right.")
    if "text" in got:
        got = _read_gym(got["text"], got["unit"], fixes, date.fromisoformat(got["first"]) if got.get("first") else None)
    book, bid, known = got.get("book") and got, None, None
    if book:
        got = _placed(book)
        bid, known = _book(book["book"]["tabs"])
        bid = bid or str(store().get("gym_book_count", 0) + 1)
        for x in got["logged"]:
            x["source"] = f"{bid}|{x['tab']}"
    tab, did = body.get("tab", 0), {"added": [], "removed": [], "new": 0}
    if body.get("plan", True) and (type(tab) is not int or not 0 <= tab < len(got["tabs"])):
        raise HTTPException(400, "Choose which part to use.")
    if body.get("plan", True):
        p = gym.with_seeds(got["tabs"][tab]["programme"])
        if start or p["weeks"] > 1:
            if not start and not p["start"]:
                raise HTTPException(400, "Choose the day it starts.")
            p["start"] = gym.monday(start or date.fromisoformat(p["start"])).isoformat()
        p["id"] = store().get("gym_count", 0) + 1
        store().put("gym_count", p["id"])
        store().put("gym", p)
        store().put("gym_plans", {**(store().get("gym_plans") or {}), str(p["id"]): _as_block(p)})
    if body.get("history", True) and got["logged"]:
        ws = gym.as_history(got)
        did = await run_in_threadpool(store().import_workouts, ws, gym.shares, {x["source"] for x in ws if x.get("source")})
        store().put("gym_import", {**did, "books": store().get("gym_books") or {}})
        if book:
            done = {b["name"] for b in got["blocks"] if b["on"] and b["start"]}
            store().put("gym_books", {**(store().get("gym_books") or {}), bid: {
                "tabs": [t["name"] for t in book["book"]["tabs"]], "first": book["first"], "starts": book["starts"], "in": sorted(done | set(known.get("in", []))),
                "blocks": {**known.get("blocks", {}), **{b["name"]: {"start": b["start"], "weeks": b["weeks"]} for b in got["blocks"] if b["name"] in done}}}})
            store().put("gym_book_count", max(int(bid), store().get("gym_book_count", 0)))
    store().put("gym_waiting", None)
    return {"added": did["new"], "updated": len(did["added"]) - did["new"]}


@_app.post("/api/gym/unimport")
def undo_import():
    """Takes out what was just brought in, and puts back what it replaced."""
    did = store().get("gym_import")
    if not did:
        raise HTTPException(400, "There’s nothing to undo.")
    for wid in did["added"]:
        store().delete_workout(wid)
    for w in did["removed"]:
        store().add_workout(w)
    store().put("gym_books", did.get("books") or {})
    store().put("gym_import", None)
    return {"ok": True}


@_app.get("/api/gym/past")
def past_workouts():
    ws = store().workouts()
    return {"months": gym.past(ws, _unit()), "names": len(gym.names_view(ws, store().get("lifts_apart") or [])["ask"])}


# ── what lifts are called ──
@_app.get("/api/gym/names")
def lift_names():
    return gym.names_view(store().workouts(), store().get("lifts_apart") or [])


@_app.post("/api/gym/names")
async def change_names(request: Request):
    """{"join": [key, key]} makes two lifts one, under the first. {"apart": [key, key]} says they aren't. {"split": name} takes a name out."""
    body, now = await _body(request), lift_names()
    names, apart = dict(store().get("lift_names") or {}), store().get("lifts_apart") or []
    pair = body.get("join") or body.get("apart")
    if pair is not None:
        known = {x["key"] for x in now["lifts"]}
        if not isinstance(pair, list) or len(pair) != 2 or pair[0] == pair[1] or not all(isinstance(k, str) and k in known for k in pair):
            raise HTTPException(400, "Choose two different lifts.")
    if body.get("join"):
        for w in store().workouts():
            for e in w["exercises"]:
                if gym.key(e) == pair[1]:
                    names[" ".join(e["name"].lower().split())] = pair[0]
        store().put("lift_names", names)
        store().put("lifts_apart", [p for p in apart if sorted(pair) != p])
    elif pair:
        store().put("lifts_apart", apart + [sorted(pair)] if sorted(pair) not in apart else apart)
    elif any(x["name"] == body.get("split") for g in now["joined"] for x in g["names"]):
        name = " ".join(body["split"].lower().split())
        was, own = muscles.key(name), muscles.plain(name)
        others = {gym.key(e) for w in store().workouts() for e in w["exercises"] if " ".join(e["name"].lower().split()) != name}
        names[name] = name if own in others else own  # its own again, even next to a lift it's usually read as
        store().put("lift_names", names)
        store().put("lifts_apart", apart + [sorted([was, names[name]])])
    else:
        raise HTTPException(400, "Choose a lift.")
    return lift_names()


# ── copies ──
def _copied():
    day = backup.last(store())
    return day and gym.day_words(date.fromisoformat(day), date.today())


def _backups():
    while True:
        try:
            backup.copy(store())
        except (OSError, sqlite3.Error) as e:
            print(f"The daily copy failed: {e}")
        time.sleep(3600)


@_app.on_event("startup")
def start_backups():
    threading.Thread(target=_backups, daemon=True).start()


@_app.get("/api/backup")
def download_everything():
    return Response(backup.pack(store()), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="stride-{date.today()}.zip"', "Cache-Control": "no-store"})


@_app.post("/api/restore")
async def bring_back(request: Request, sure: bool = False):
    """Without `sure`, only says what's in the file and what it would replace."""
    data = await request.body()
    if len(data) > 100 * 1024 * 1024:
        raise HTTPException(400, "That file is too big.")
    try:
        got = await run_in_threadpool(backup.unpack, data)
        if not sure:
            return {**backup.about(got), "here": {"workouts": len(store().workouts()), "runs": len(store().runs())}}
        await run_in_threadpool(backup.restore, store(), got)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except (sqlite3.Error, TypeError, KeyError, OverflowError):
        raise HTTPException(400, "That file couldn’t be brought back. Nothing was changed.")
    return backup.about(got)


@_app.post("/api/gym/restart")
async def restart_gym(request: Request):
    """Runs the plan again from this week."""
    p = _gym()
    p["start"] = gym.monday(date.today()).isoformat()
    store().put("gym", p)
    return {"ok": True}


# ── weight ──
@_app.get("/api/body")
def see_body(of: str = "weight", every: bool = False):
    if of not in body_page.NAMES:
        raise HTTPException(404, "Stride doesn’t keep that.")
    s = store()
    return {**body_page.view(s.weights(), s.nights(), _unit(), of=of, every=every), "withings": withings.connected(s), "heard": s.get("health_heard"), "problem": s.get("withings_problem", "")}


@_app.post("/api/body/nights")
async def save_nights(request: Request):
    """Where the Life Dashboard app sends what Health Connect has (core/nights.py). Anything but sleep and
    heart rate is ignored, and the same thing can be sent again."""
    data = b""
    async for part in request.stream():
        data += part
        if len(data) > MAX_FILE:
            raise HTTPException(413, "That’s too much at once.")

    def keep():
        try:
            got = nights.read(json.loads(data.decode("utf-8")))
        except (ValueError, RecursionError):
            raise HTTPException(400, "That isn’t sleep and heart rate Stride can read.")
        s = store()
        new = s.save_sleep(got["naps"], got["beats"], got["gone"], nights.work_out)
        s.put("health_heard", datetime.now(timezone.utc).isoformat())
        return {"new": new}
    return await run_in_threadpool(keep)


@_app.post("/api/body/weight")
async def type_weight(request: Request):
    said = await _body(request)
    try:
        store().save_weight(body_page.typed(said, said["unit"] if said.get("unit") in ("lb", "kg") else _unit()))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@_app.delete("/api/body/weight/{wid}")
def delete_weight(wid: str):
    if not store().delete_typed_weight(wid):
        raise HTTPException(404, "That one isn’t here any more.")
    return {"ok": True}


@_app.post("/api/body/withings")
async def withings_connect(request: Request):
    said = await _body(request)
    cid, secret, page = (str(said.get(k) or "").strip() for k in ("client_id", "client_secret", "page"))
    if not all(re.match(r"^[0-9a-zA-Z]{20,200}$", x) for x in (cid, secret)):
        raise HTTPException(400, "The client ID and secret are both long mixes of letters and numbers.")
    if cid == secret:
        raise HTTPException(400, "Those two are the same. Copy the secret again.")
    where = urlsplit(page)
    if where.scheme != "https" or not where.netloc:
        raise HTTPException(400, "Withings needs an address that starts with https. Open Stride from its usual address and try again.")
    return {"go": withings.begin(store(), cid, secret, f"https://{where.netloc}/stride/api/withings/callback")}


@_app.head("/api/withings/callback")
def withings_looks():
    """Withings checks that the address answers."""
    return Response()


@_app.get("/api/withings/callback")
def withings_callback(code: str = "", state: str = "", error: str = ""):
    if not state:
        return RedirectResponse("/stride/")
    try:
        withings.finish(store(), "" if error else code, state)
    except withings.WithingsError:
        return RedirectResponse("/stride/?withings=no")
    return RedirectResponse("/stride/?withings=yes")


@_app.post("/api/body/sync")
def withings_sync(auto: bool = False):
    s = store()
    last = s.get("withings_synced")
    if not withings.connected(s):
        if auto:
            return {"new": 0, "asked": False}
        raise HTTPException(400, "Withings isn’t connected.")
    if auto and last and datetime.now(timezone.utc) - datetime.fromisoformat(last) < timedelta(minutes=15):
        return {"new": 0, "asked": False}
    try:
        return {"new": withings.sync(s, every=not auto), "asked": True}
    except withings.WithingsError as e:
        raise HTTPException(502, str(e))


@_app.delete("/api/body/withings")
def withings_disconnect():
    """Forgets the connection. Readings already here stay."""
    for key in ("withings", "withings_waiting", "withings_synced", "withings_problem"):
        store().put(key, None)
    return {"ok": True}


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
    for key in ("strava", "strava_waiting", "strava_synced", "strava_problem"):
        store().put(key, None)
    return {"ok": True}
