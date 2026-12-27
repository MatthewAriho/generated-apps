"""
Letters — a PWA that presents a series of letters with a "you've got mail"
intro, a sliding deck, forced in-order reading, a letter that dodges your
touch, and a celebration at the end.

Backend (this file) owns ALL business logic:
  * how many letters there are (default 5)
  * the theme (love / sorry / thanks / ...)
  * the text of each letter — either split EVENLY from one message, or
    DICTATED per-letter by the operator.

The frontend is a thin renderer: it fetches /api/letters and plays the
animations. It holds no content and no distribution logic.

Routing note (Tailscale Funnel strips the /letters prefix): every route
here is UNPREFIXED. Browser-side URLs carry the /letters prefix.
"""

import os
import re
import json
import time
import hmac
import base64
import hashlib
import threading
import secrets as pysecrets
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, Depends
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

DATA_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(DATA_DIR, "static")
CONFIG_PATH = os.path.join(DATA_DIR, "letters_config.json")
SECRET_PATH = os.path.join(DATA_DIR, ".letters_secret")
EVENTS_PATH = os.path.join(DATA_DIR, "letters_events.jsonl")
STATE_PATH = os.path.join(DATA_DIR, "letters_state.json")

# Letter that plays hard to get (1-based). It dodges a random number of times
# in [DODGE_MIN, DODGE_MAX] so the bit never feels scripted.
DODGER_INDEX = 3
DODGE_MIN = 3
DODGE_MAX = 5
MAX_LETTERS = 12
# Generous for real use (2,000 words is ~12k chars) but bounded, so a public
# Funnel URL can't be used to write an unbounded file to disk.
MAX_MESSAGE_CHARS = 120_000

# Analytics bounds. Same reasoning as MAX_MESSAGE_CHARS above: /api/track is a
# write endpoint reachable from a public Funnel URL, so every dimension it can
# grow in is capped.
MAX_TRACK_BYTES = 16_384            # one beacon body
MAX_TRACK_EVENTS = 25               # events per batch
MAX_EVENTS_PER_RUN = 400            # a complete 5-letter run is ~40
MAX_PROP_CHARS = 512                # serialized props blob
MAX_PROP_KEYS = 12
MAX_PROP_STR = 120
MAX_READ_MS = 6 * 60 * 60 * 1000    # a 6h "read" is a phone left on the page
MAX_EVENTS_BYTES = 8 * 1024 * 1024  # file cap; oldest lines dropped past this
TAIL_LINES = 50_000                 # most the dashboard will ever read
TRACK_RATE_MAX = 60                 # batches per IP...
TRACK_RATE_WINDOW = 60              # ...per minute
# Reading times above this are excluded from the medians rather than rejected:
# a phone that locks mid-letter would otherwise dominate the statistic.
SANE_READ_MS = 30 * 60 * 1000

# Per-visitor drip/reaction state. This file is read on the reader hot path,
# so unlike the event log it is kept small and bounded: past MAX_VISITORS the
# least-recently-seen entries are evicted.
MAX_VISITORS = 500

# ---------------------------------------------------------------------------
# Themes.  Colors are hex so the frontend can use them directly.
# ---------------------------------------------------------------------------
THEMES = {
    "love": {
        "title": "With Love",
        "bg": "#17060f",
        "card": "#dc2d6b",
        "accent": "#ffb8d1",
        "ink": "#2a0a16",
        "message": (
            "My dearest, I have carried these words for far too long. "
            "Every morning I wake with your name already on my lips. "
            "You are the quiet in my noise and the warmth in my winter. "
            "There is no version of my days that is better without you. "
            "So take these letters, one by one, and know that each is a "
            "piece of a heart that is, and always will be, entirely yours."
        ),
    },
    "sorry": {
        "title": "I'm Sorry",
        "bg": "#070d17",
        "card": "#4d73b8",
        "accent": "#bfd8ff",
        "ink": "#0b1626",
        "message": (
            "I owe you more than a word, but a word is where I must start. "
            "I was wrong, and I let my pride speak before my heart could. "
            "I have replayed that moment until it wore a groove in me. "
            "You deserved patience and I handed you my worst instead. "
            "Please read on, and let me earn back the trust I broke."
        ),
    },
    "thanks": {
        "title": "Thank You",
        "bg": "#07120a",
        "card": "#338c52",
        "accent": "#cbffd8",
        "ink": "#0a1f12",
        "message": (
            "Some debts cannot be paid, only acknowledged, so here it is. "
            "You showed up when showing up was inconvenient and hard. "
            "You believed the version of me I could not yet see myself. "
            "Thank you is too small, but I will say it in these letters. "
            "Every good thing in me has your fingerprints somewhere on it."
        ),
    },
    "congrats": {
        "title": "Congratulations",
        "bg": "#140e04",
        "card": "#d59b23",
        "accent": "#ffe9b0",
        "ink": "#241a06",
        "message": (
            "You did it, and nobody is the least bit surprised but you. "
            "I watched you grind on the days the finish line was a rumor. "
            "This win has your name on it and the sweat to back it up. "
            "Take the moment, let it land, you earned every ounce of it. "
            "Here is to the next summit, already waiting for your boots."
        ),
    },
}


# ---------------------------------------------------------------------------
# Distribution: split one message into N balanced chunks.
# ---------------------------------------------------------------------------
def _sentences(text):
    out, buf = [], ""
    for ch in text:
        buf += ch
        if ch in ".!?":
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return [s for s in out if s]


def _pack(units, n):
    """Greedily pack units into n buckets of near-equal word count.

    Balancing by unit *count* instead of weight is what made a single run-on
    sentence swallow an entire letter while its neighbours got one word each.
    """
    weights = [max(1, len(u.split())) for u in units]
    total = sum(weights)
    buckets = [[] for _ in range(n)]
    b, acc = 0, 0.0

    for i, unit in enumerate(units):
        buckets[b].append(unit)
        acc += weights[i]
        left_buckets = n - b - 1
        if left_buckets == 0:
            continue
        left_units = len(units) - i - 1
        # Advance once this bucket has earned its share — but never strand a
        # later bucket with nothing left to put in it.
        if acc >= total * (b + 1) / n or left_units <= left_buckets:
            b += 1
    return buckets


def split_even(text, n):
    """Chop text into n chunks of near-equal length, respecting sentences."""
    text = (text or "").strip()
    if n <= 0:
        return []
    if not text:
        return [""] * n

    words_total = len(text.split())
    target = max(1, words_total / n)

    # A sentence far longer than one letter's share gets broken on words;
    # otherwise it is atomic and unbalances whichever letter receives it.
    units = []
    for s in _sentences(text):
        w = s.split()
        if len(w) > target * 1.5:
            step = max(1, int(round(target)))
            units += [" ".join(w[i:i + step]) for i in range(0, len(w), step)]
        else:
            units.append(s)

    # Too few units to fill every letter: fall back to distributing words.
    if len(units) < n:
        units = text.split()

    return [" ".join(b).strip() for b in _pack(units, n)]


# ---------------------------------------------------------------------------
# Auth.
#
# Two independent secrets, both from the environment so nothing lands in git:
#   LETTERS_VIEW_KEY   passphrase the recipient types to read the letters
#   LETTERS_ADMIN_KEY  passphrase for /admin and every write endpoint
#
# The gate sits on the API, not just the HTML. Protecting only the pages would
# be theatre: /api/letters returns the full text of every letter.
#
# Fail-closed on the write side. If LETTERS_ADMIN_KEY is unset, the admin
# surface is disabled outright rather than left open — an unauthenticated
# public Funnel URL that can rewrite the letters is worse than no admin at all.
# ---------------------------------------------------------------------------
VIEW_KEY = os.environ.get("LETTERS_VIEW_KEY", "").strip()
ADMIN_KEY = os.environ.get("LETTERS_ADMIN_KEY", "").strip()
VIEW_HINT = os.environ.get("LETTERS_VIEW_HINT", "").strip()

# Kill switch for the whole analytics feature. Off means no file is ever
# created and every capture call is a no-op.
ANALYTICS_ENABLED = os.environ.get("LETTERS_ANALYTICS", "1").strip().lower() \
    not in ("0", "false", "off", "no")

SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 days; this is a keepsake, not a bank
COOKIE = {"view": "letters_view", "admin": "letters_admin"}

# The visitor id is deliberately NOT in COOKIE above. /api/lock iterates
# COOKIE.values() and deletes every name in it; if the visitor cookie were in
# there, locking would reset identity and "she came back a third time" would
# become unknowable. It is also unsigned on purpose — unlike the view/admin
# cookies it grants no capability, so there is nothing to forge your way into.
# It is charset-validated instead, so a crafted 4KB value never reaches the log.
VISITOR_COOKIE = "letters_visitor"
VISITOR_MAX_AGE = 60 * 60 * 24 * 730  # 2 years
_VISITOR_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

# Brute-force damping. The viewer passphrase is likely to be something short
# and memorable, and the URL is public, so unlimited guessing is not an option.
MAX_ATTEMPTS = 8
ATTEMPT_WINDOW = 15 * 60
_attempts: dict[str, list[float]] = {}


def _signing_secret() -> bytes:
    """Server-side key for signing session cookies.

    Persisted so sessions survive a restart. Generated on first run; never
    committed (see .gitignore).
    """
    env = os.environ.get("LETTERS_SECRET", "").strip()
    if env:
        return env.encode()
    if os.path.exists(SECRET_PATH):
        with open(SECRET_PATH, "rb") as fh:
            data = fh.read().strip()
            if data:
                return data
    key = pysecrets.token_hex(32).encode()
    with open(SECRET_PATH, "wb") as fh:
        fh.write(key)
    os.chmod(SECRET_PATH, 0o600)
    return key


SIGNING_SECRET = _signing_secret()


def _sign(role: str, expires: int) -> str:
    payload = ("%s:%d" % (role, expires)).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    mac = hmac.new(SIGNING_SECRET, body.encode(), hashlib.sha256).hexdigest()
    return body + "." + mac


def _verify(token: str, role: str) -> bool:
    if not token or "." not in token:
        return False
    body, _, mac = token.rpartition(".")
    expected = hmac.new(SIGNING_SECRET, body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, expected):
        return False
    try:
        pad = "=" * (-len(body) % 4)
        got_role, _, exp = base64.urlsafe_b64decode(body + pad).decode().partition(":")
        return got_role == role and int(exp) > time.time()
    except Exception:
        return False


def _client(request: Request) -> str:
    # Funnel puts the real client in X-Forwarded-For; fall back to the socket.
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "?"


def _rate_limited(ip: str) -> bool:
    now = time.time()
    hits = [t for t in _attempts.get(ip, []) if now - t < ATTEMPT_WINDOW]
    _attempts[ip] = hits
    return len(hits) >= MAX_ATTEMPTS


def _record_failure(ip: str) -> None:
    _attempts.setdefault(ip, []).append(time.time())


def _key_for(role: str) -> str:
    return VIEW_KEY if role == "view" else ADMIN_KEY


def unlocked(request: Request, role: str) -> bool:
    key = _key_for(role)
    if role == "view" and not key:
        return True          # no viewer passphrase configured => open
    if role == "admin" and not key:
        return False         # no admin passphrase => admin disabled, fail closed
    return _verify(request.cookies.get(COOKIE[role], ""), role)


def require_view(request: Request):
    if not unlocked(request, "view"):
        raise HTTPException(status_code=401, detail="locked")


def require_admin(request: Request):
    if not ADMIN_KEY:
        raise HTTPException(
            status_code=503,
            detail="Admin disabled: set LETTERS_ADMIN_KEY and restart.",
        )
    if not unlocked(request, "admin"):
        raise HTTPException(status_code=401, detail="locked")


def _ensure_visitor(request: Request, response: Response) -> str:
    """Read-or-mint the visitor id, setting it on the outgoing response.

    A reused cookie is only trusted after a charset check — the value lands in
    the event log and in the admin page, so an arbitrary-length arbitrary-bytes
    cookie is not something to pass through.
    """
    existing = request.cookies.get(VISITOR_COOKIE, "")
    if _VISITOR_RE.match(existing):
        return existing

    fresh = pysecrets.token_urlsafe(16)
    response.set_cookie(
        VISITOR_COOKIE,
        fresh,
        max_age=VISITOR_MAX_AGE,
        httponly=True,
        samesite="lax",
        # Same reasoning as the session cookies: a direct http://nas:8400 visit
        # would silently drop a Secure cookie.
        secure=request.url.scheme == "https",
        path="/",
    )
    return fresh


# ---------------------------------------------------------------------------
# Analytics store.
#
# An append-only JSONL file, aggregated in Python at read time. One recipient
# means a full scan per dashboard load is free, and it buys a lot: no schema,
# no migration, no sidecar files, and "delete the data" is one unlink.
#
# Every function here is best-effort and swallows its exceptions. Same
# philosophy as load_config() below: analytics is observation, and must never
# be the reason the letters fail to arrive.
# ---------------------------------------------------------------------------
_events_lock = threading.Lock()
_append_count = 0


def _append(records: list[dict]) -> int:
    """Append records as JSONL. Returns how many landed; never raises."""
    global _append_count
    if not ANALYTICS_ENABLED or not records:
        return 0
    try:
        # ensure_ascii escapes any newline a hostile User-Agent might carry,
        # so one record can never become two lines.
        blob = "".join(
            json.dumps(r, separators=(",", ":"), ensure_ascii=True) + "\n"
            for r in records
        )
        with _events_lock:
            with open(EVENTS_PATH, "a", encoding="utf-8") as fh:
                fh.write(blob)
            _append_count += 1
            if _append_count % 200 == 0:
                _rotate_locked()
        return len(records)
    except Exception:
        return 0


def _rotate_locked() -> None:
    """Drop the oldest half once the file passes its cap. Holds _events_lock."""
    try:
        if os.path.getsize(EVENTS_PATH) <= MAX_EVENTS_BYTES:
            return
        with open(EVENTS_PATH, encoding="utf-8") as fh:
            lines = fh.readlines()
        keep = lines[len(lines) // 2:]
        tmp = EVENTS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.writelines(keep)
        # Atomic, so a crash mid-rotate cannot leave us with no file at all.
        os.replace(tmp, EVENTS_PATH)
    except Exception:
        pass


def _read_events(limit: int = TAIL_LINES) -> list[dict]:
    """Newest `limit` records, oldest first. [] if the file is missing."""
    if not ANALYTICS_ENABLED:
        return []
    try:
        with open(EVENTS_PATH, encoding="utf-8") as fh:
            lines = fh.readlines()
    except Exception:
        return []

    out = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            # A truncated final line from a killed container must not blank
            # the whole dashboard.
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _stats(xs: list[int]) -> dict:
    """Median / p25 / p75 over a small list. Plain Python, no SQL gymnastics."""
    if not xs:
        return {"n": 0}
    s = sorted(xs)

    def at(frac):
        return s[min(len(s) - 1, int(frac * len(s)))]

    mid = len(s) // 2
    median = s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) // 2
    return {"n": len(s), "median": median, "p25": at(0.25), "p75": at(0.75),
            "min": s[0], "max": s[-1]}


def _as_int(v, lo=0, hi=10_000):
    """Coerce a client-supplied prop to a bounded int, or None.

    props values are only validated as *scalars* on the way in, so a client
    can put a string where a count belongs. Everything derived from props and
    shown in the dashboard goes through here, so the numbers stay numbers.
    """
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        n = int(v)
    except Exception:
        return None
    return n if lo <= n <= hi else None


def _blank_run(run_id, rec):
    return {
        "run_id": run_id,
        "visitor": rec.get("vis"),
        "started": rec.get("ts"),
        "last_seen": rec.get("ts"),
        "ip": rec.get("ip"),
        "ua": rec.get("ua"),
        "letters_total": None,
        "max_index": -1,
        "opened": set(),
        "dodge_target": None,
        "dodges_done": 0,
        "replays": 0,
        "finished": False,
        "read_ms": {},
        "intro_ms": None,
        "events": 0,
    }


def _rollup(events: list[dict]) -> dict:
    """Derive everything the dashboard shows from the raw event list.

    A full scan per dashboard load. Free at one recipient; this is the line
    that would need a real database if the app ever grew many.
    """
    runs: dict[str, dict] = {}
    visitors: dict[str, dict] = {}
    taps: dict[str, int] = {}
    dodge_via: dict[str, int] = {}
    letter_ms: dict[int, list[int]] = {}
    excluded_reads = 0
    intro_ms: list[int] = []
    auth: dict[str, dict] = {}
    page_opens = {"app": 0, "admin": 0}
    first_ts = last_ts = None

    for rec in events:
        name = rec.get("name")
        ts = rec.get("ts")
        props = rec.get("props") or {}
        if isinstance(ts, (int, float)):
            first_ts = ts if first_ts is None else min(first_ts, ts)
            last_ts = ts if last_ts is None else max(last_ts, ts)

        vis = rec.get("vis")
        if vis:
            v = visitors.setdefault(vis, {
                "visitor": vis, "first_seen": ts, "last_seen": ts,
                "runs": set(), "ip": rec.get("ip"), "ua": rec.get("ua"),
            })
            if isinstance(ts, (int, float)):
                v["first_seen"] = min(v["first_seen"] or ts, ts)
                v["last_seen"] = max(v["last_seen"] or ts, ts)
            v["ip"] = rec.get("ip") or v["ip"]
            v["ua"] = rec.get("ua") or v["ua"]

        if name == "page_open":
            surface = props.get("surface", "app")
            if surface in page_opens:
                page_opens[surface] += 1
            continue

        if name in ("auth_fail", "auth_wall", "auth_ok"):
            a = auth.setdefault(rec.get("ip") or "?", {
                "ip": rec.get("ip") or "?", "fail": 0, "wall": 0, "ok": 0,
                "first": ts, "last": ts,
            })
            a[{"auth_fail": "fail", "auth_wall": "wall", "auth_ok": "ok"}[name]] += 1
            if isinstance(ts, (int, float)):
                a["first"] = min(a["first"] or ts, ts)
                a["last"] = max(a["last"] or ts, ts)
            continue

        run_id = rec.get("run")
        if not run_id:
            continue   # remaining server events carry no run

        r = runs.get(run_id) or _blank_run(run_id, rec)
        runs[run_id] = r
        r["events"] += 1
        if isinstance(ts, (int, float)):
            r["started"] = min(r["started"] or ts, ts)
            r["last_seen"] = max(r["last_seen"] or ts, ts)
        r["visitor"] = r["visitor"] or vis
        r["ip"] = rec.get("ip") or r["ip"]
        r["ua"] = rec.get("ua") or r["ua"]
        if vis:
            visitors[vis]["runs"].add(run_id)

        if name == "deck_built":
            r["letters_total"] = (_as_int(props.get("n"), 1, MAX_LETTERS)
                                  or r["letters_total"])
            r["dodge_target"] = (_as_int(props.get("dodge_target"), 0, 99)
                                 or r["dodge_target"])
        elif name == "intro_dismiss":
            ims = _as_int(rec.get("ms"), 0, MAX_READ_MS)
            if ims is not None:
                r["intro_ms"] = ims
                intro_ms.append(ims)
        elif name == "letter_open":
            i = _as_int(rec.get("i"), 0, MAX_LETTERS)
            if i is not None:
                r["opened"].add(i)
                r["max_index"] = max(r["max_index"], i)
        elif name == "letter_close":
            i = _as_int(rec.get("i"), 0, MAX_LETTERS)
            ms = _as_int(rec.get("ms"), 0, MAX_READ_MS)
            if i is not None and ms is not None:
                r["read_ms"][i] = r["read_ms"].get(i, 0) + ms
                # Kept out of the medians rather than dropped: a phone that
                # locks mid-letter would otherwise dominate the statistic.
                if 0 < ms <= SANE_READ_MS:
                    letter_ms.setdefault(i, []).append(ms)
                else:
                    excluded_reads += 1
        elif name == "card_tap":
            out = rec.get("outcome") or "?"
            taps[out] = taps.get(out, 0) + 1
            if out == "dodge":
                r["dodges_done"] = max(
                    r["dodges_done"], _as_int(props.get("dodges_done"), 0, 99) or 0)
                r["dodge_target"] = (_as_int(props.get("dodge_target"), 0, 99)
                                     or r["dodge_target"])
                via = props.get("via")
                via = via if via in ("tap", "hover") else "?"
                dodge_via[via] = dodge_via.get(via, 0) + 1
        elif name == "replay":
            r["replays"] += 1
        elif name == "finished":
            r["finished"] = True

    stop_points: dict[str, int] = {}
    for r in runs.values():
        if r["finished"]:
            key = "finished"
        elif r["max_index"] < 0:
            key = "never_opened"
        else:
            # max_index is 0-based; "after_3" reads as "opened letter 3, stopped"
            key = "after_%d" % (r["max_index"] + 1)
        stop_points[key] = stop_points.get(key, 0) + 1

    run_rows = []
    for r in sorted(runs.values(), key=lambda x: x["last_seen"] or 0,
                    reverse=True):
        run_rows.append({
            "run_id": r["run_id"],
            "visitor": r["visitor"],
            "started": r["started"],
            "last_seen": r["last_seen"],
            "ip": r["ip"],
            "ua": r["ua"],
            "letters_total": r["letters_total"],
            "opened_count": len(r["opened"]),
            "max_index": r["max_index"],
            "stopped_on": None if r["max_index"] < 0 else r["max_index"] + 1,
            "dodge_target": r["dodge_target"],
            "dodges_done": r["dodges_done"],
            "replays": r["replays"],
            "finished": r["finished"],
            "intro_ms": r["intro_ms"],
            "read_ms_total": sum(r["read_ms"].values()),
            "read_ms": {str(k): v for k, v in sorted(r["read_ms"].items())},
            "events": r["events"],
        })

    finished = sum(1 for r in runs.values() if r["finished"])
    return {
        "totals": {
            "events": len(events),
            "page_opens": page_opens["app"],
            "admin_opens": page_opens["admin"],
            "runs": len(runs),
            "visitors": len(visitors),
            "finished": finished,
            "finish_rate": round(finished / len(runs), 3) if runs else None,
            "first_seen": first_ts,
            "last_seen": last_ts,
        },
        "per_letter": {str(i): _stats(v) for i, v in sorted(letter_ms.items())},
        "excluded_reads": excluded_reads,
        "intro_ms": _stats(intro_ms),
        "tap_outcomes": taps,
        "dodge_via": dodge_via,
        "stop_points": stop_points,
        "auth": sorted(auth.values(),
                       key=lambda a: a["fail"] + a["wall"], reverse=True)[:20],
        "visitors": sorted(
            ({"visitor": v["visitor"], "first_seen": v["first_seen"],
              "last_seen": v["last_seen"], "run_count": len(v["runs"]),
              "ip": v["ip"], "ua": v["ua"]} for v in visitors.values()),
            key=lambda v: v["last_seen"] or 0, reverse=True),
        "runs": run_rows,
    }


def log_event(request: Request, name: str, *, run_id=None, visitor_id=None,
              letter_index=None, outcome=None, ms=None, props=None,
              src="server") -> None:
    """Record one event. Best-effort: swallows everything."""
    if not ANALYTICS_ENABLED:
        return
    try:
        rec = {
            "ts": round(time.time(), 3),
            "src": src,
            "name": name,
            "run": run_id,
            "vis": visitor_id or request.cookies.get(VISITOR_COOKIE) or None,
            "ip": _client(request),
            "ua": (request.headers.get("user-agent") or "")[:400],
        }
        if letter_index is not None:
            rec["i"] = letter_index
        if outcome is not None:
            rec["outcome"] = outcome
        if ms is not None:
            rec["ms"] = ms
        if props:
            rec["props"] = props
        _append([rec])
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Config model + persistence.
# ---------------------------------------------------------------------------
class Config(BaseModel):
    num_letters: int = Field(default=5, ge=1, le=MAX_LETTERS)
    theme: str = Field(default="love")
    distribution: str = Field(default="even")        # "even" | "dictated"
    # When distribution == "dictated", this holds the per-letter text.
    letters: list[str] | None = None
    # When distribution == "even", the operator's own message to split.
    # Blank/None falls back to the theme's built-in message.
    message: str | None = Field(default=None, max_length=MAX_MESSAGE_CHARS)

    # --- timed release -----------------------------------------------------
    # Off means every letter is available at once, the original behaviour.
    drip_enabled: bool = Field(default=True)
    # Hours between unlocks, measured from the previous unlock rather than
    # from midnight, so the wait is always a full period and never two
    # minutes because she happened to open it at 23:58.
    # The tiny floor exists so the whole feature can be exercised in seconds
    # instead of days when testing.
    unlock_hours: float = Field(default=24.0, ge=0.0005, le=24 * 30)
    per_period: int = Field(default=1, ge=1, le=MAX_LETTERS)

    @field_validator("letters")
    @classmethod
    def _bounded_letters(cls, v):
        if v is None:
            return v
        if len(v) > MAX_LETTERS:
            raise ValueError("at most %d letters" % MAX_LETTERS)
        if sum(len(t) for t in v) > MAX_MESSAGE_CHARS:
            raise ValueError("letters exceed %d characters total"
                             % MAX_MESSAGE_CHARS)
        return v

    @field_validator("theme")
    @classmethod
    def _known_theme(cls, v):
        if v not in THEMES:
            raise ValueError("unknown theme %r" % v)
        return v

    @field_validator("distribution")
    @classmethod
    def _known_dist(cls, v):
        if v not in ("even", "dictated"):
            raise ValueError("distribution must be 'even' or 'dictated'")
        return v


DEFAULT_CONFIG = Config()


def load_config() -> Config:
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as fh:
                return Config(**json.load(fh))
        except Exception:
            # Corrupt config should not take the app down; fall back.
            return DEFAULT_CONFIG.model_copy()
    return DEFAULT_CONFIG.model_copy()


def save_config(cfg: Config) -> None:
    """Write the config atomically.

    Via a temp file and os.replace rather than open(CONFIG_PATH, "w"), which
    truncates before it writes: a container killed mid-write (OOM against the
    256M limit, power loss, an ill-timed `compose down`) would leave a
    half-written file, and load_config above would quietly fall back to the
    default. The operator's letters would be replaced by the stock ones with
    nothing logged. os.replace is atomic on the same filesystem, so a crash
    now leaves either the old config or the new one.
    """
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(cfg.model_dump(), fh, indent=2)
        fh.flush()
        # The rename is atomic, but it can still be reordered ahead of the
        # data without this on a hard power loss.
        os.fsync(fh.fileno())
    os.replace(tmp, CONFIG_PATH)


def effective_message(cfg: Config) -> str:
    """The text an even split works from: the operator's, else the theme's."""
    own = (cfg.message or "").strip()
    return own or THEMES[cfg.theme]["message"]


def resolve_letters(cfg: Config) -> list[str]:
    """Turn a config into the concrete list of letter bodies to present."""
    n = cfg.num_letters
    source = effective_message(cfg)

    if cfg.distribution == "dictated" and cfg.letters:
        out = [t.strip() for t in cfg.letters[:n]]
        if len(out) < n:
            # pad any shortfall from an even split of the source message
            out += split_even(source, n - len(out))
        # never present an empty letter
        return [t or "(this page was left blank)" for t in out]

    # A message shorter than the letter count can still leave gaps.
    return [t or "…" for t in split_even(source, n)]


# ---------------------------------------------------------------------------
# Per-visitor state: where she is in the drip, and what she liked.
#
# A small JSON map keyed by the letters_visitor cookie. Deliberately NOT folded
# out of letters_events.jsonl: that log is capped at 8MB and is only read by
# the admin dashboard, whereas this is read on every reader request.
#
# Shape, per visitor:
#   anchor  float  epoch of her first visit — starts her personal clock
#   seen    list   indices already SHOWN to her as unlocked (drives the
#                  unlock animation; distinct from which she has opened)
#   read    list   indices she has actually opened. Without this, reopening
#                  the page would reset her to letter 1 and make her walk
#                  back through everything she had already read to reach
#                  today's.
#   likes   list   indices she tapped
#   favs    list   indices she hearted
#   last    float  epoch last seen, used for eviction
# ---------------------------------------------------------------------------
_state_lock = threading.Lock()


def _read_state() -> dict:
    """The whole visitor map. {} on anything unexpected; never raises."""
    try:
        with open(STATE_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        # Same contract as load_config: a damaged file must not break the app.
        return {}


def _has_progress(entry: dict) -> bool:
    """Whether this visitor has done anything worth preserving."""
    if not isinstance(entry, dict):
        return False
    return any(entry.get(k) for k in ("read", "likes", "favs"))


def _write_state(state: dict) -> None:
    """Atomic write, bounded by MAX_VISITORS. Never raises.

    Eviction order matters more than it looks. Every cookie-less request mints
    an entry, so a crawler on the public Funnel URL can manufacture hundreds
    of them. Evicting purely by recency would let that traffic push out the
    one reader who matters — losing her anchor, restarting her drip at day one
    and dropping her favourites. So entries with actual progress are kept, and
    the empty drive-by ones are discarded first.
    """
    try:
        if len(state) > MAX_VISITORS:
            ranked = sorted(
                state.items(),
                key=lambda kv: (_has_progress(kv[1]), kv[1].get("last") or 0),
                reverse=True)
            state = dict(ranked[:MAX_VISITORS])
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        # Atomic, for the same reason save_config is: a crash mid-write must
        # not strand her halfway through the letters with a corrupt anchor.
        os.replace(tmp, STATE_PATH)
    except Exception:
        pass


def _blank_visitor(now: float) -> dict:
    return {"anchor": now, "seen": [], "read": [], "likes": [], "favs": [],
            "last": now}


def visitor_state(vid: str, *, now: float | None = None,
                  create: bool = True) -> dict:
    """Read one visitor's entry, creating (and anchoring) it on first sight."""
    now = time.time() if now is None else now
    if not vid:
        return _blank_visitor(now)
    state = _read_state()
    entry = state.get(vid)
    if not isinstance(entry, dict):
        if not create:
            return _blank_visitor(now)
        entry = _blank_visitor(now)
        with _state_lock:
            state = _read_state()
            if vid not in state:
                state[vid] = entry
                _write_state(state)
            else:
                entry = state[vid]
    return entry


def update_visitor(vid: str, mutate) -> dict:
    """Read-modify-write one visitor's entry under the lock."""
    if not vid:
        return _blank_visitor(time.time())
    now = time.time()
    with _state_lock:
        state = _read_state()
        entry = state.get(vid)
        if not isinstance(entry, dict):
            entry = _blank_visitor(now)
        entry.setdefault("anchor", now)
        for key in ("seen", "read", "likes", "favs"):
            if not isinstance(entry.get(key), list):
                entry[key] = []
        mutate(entry)
        entry["last"] = now
        # Keep the lists sane regardless of what mutate did.
        for key in ("seen", "read", "likes", "favs"):
            entry[key] = sorted({i for i in entry[key]
                                 if isinstance(i, int) and 0 <= i < MAX_LETTERS})
        state[vid] = entry
        _write_state(state)
    return entry


# ---------------------------------------------------------------------------
# Unlock maths.
# ---------------------------------------------------------------------------
def unlock_status(cfg: Config, entry: dict, total: int,
                  now: float | None = None) -> dict:
    """How many letters this visitor may read, and when the next one lands.

    Server-authoritative on purpose: the client only renders the countdown it
    is given. Moving the device clock forward must not unlock anything.
    """
    now = time.time() if now is None else now
    if not cfg.drip_enabled or total <= 0:
        return {"unlocked": total, "next_unlock_at": None,
                "period_hours": cfg.unlock_hours, "drip": False}

    anchor = entry.get("anchor")
    if not isinstance(anchor, (int, float)):
        anchor = now
    period = max(cfg.unlock_hours, 0.0005) * 3600.0

    # Period 0 is live from the anchor itself, so she always has something to
    # read on her first visit rather than a countdown and nothing else.
    elapsed = max(0.0, now - anchor)
    periods_done = int(elapsed // period)
    unlocked = min(total, (periods_done + 1) * cfg.per_period)

    next_at = None
    if unlocked < total:
        next_at = anchor + (periods_done + 1) * period
    return {"unlocked": unlocked, "next_unlock_at": next_at,
            "period_hours": cfg.unlock_hours, "drip": True}


def present(cfg: Config) -> dict:
    """The operator's view: every letter, in full, never gated.

    Unchanged shape (`letters` is a list of strings) because the admin page's
    preview and three existing endpoints depend on it. The reader gets the
    gated shape from present_reader below.
    """
    theme = THEMES[cfg.theme]
    return {
        "title": theme["title"],
        "theme": cfg.theme,
        "distribution": cfg.distribution,
        "colors": {
            "bg": theme["bg"],
            "card": theme["card"],
            "accent": theme["accent"],
            "ink": theme["ink"],
        },
        "dodger_index": DODGER_INDEX,
        "dodge_min": DODGE_MIN,
        "dodge_max": DODGE_MAX,
        "letters": resolve_letters(cfg),
    }


def present_reader(cfg: Config, entry: dict,
                   now: float | None = None) -> dict:
    """Build the recipient's payload, with locked letters withheld."""
    theme = THEMES[cfg.theme]
    bodies = resolve_letters(cfg)
    total = len(bodies)

    status = unlock_status(cfg, entry, total, now)
    n_open = status["unlocked"]

    # The gate is HERE, not in the client. A locked letter's text never leaves
    # the server, so there is nothing to read ahead to in devtools or curl.
    read = set(entry.get("read", []))
    letters = [
        {"i": i,
         "locked": i >= n_open,
         "text": None if i >= n_open else bodies[i],
         "read": i in read,
         "liked": i in entry.get("likes", []),
         "favorite": i in entry.get("favs", [])}
        for i in range(total)
    ]

    seen = set(entry.get("seen", []))
    newly = [i for i in range(n_open) if i not in seen]

    # Where to resume: the first unlocked letter she has not opened. Without
    # this the deck would reset to letter 1 on every reload and make her walk
    # back through everything to reach today's.
    resume = next((i for i in range(n_open) if i not in read), n_open)

    return {
        "title": theme["title"],
        "theme": cfg.theme,
        "distribution": cfg.distribution,
        "colors": {
            "bg": theme["bg"],
            "card": theme["card"],
            "accent": theme["accent"],
            "ink": theme["ink"],
        },
        "dodger_index": DODGER_INDEX,
        "dodge_min": DODGE_MIN,
        "dodge_max": DODGE_MAX,
        "total": total,
        "unlocked": n_open,
        "all_unlocked": n_open >= total,
        "next_unlock_at": status["next_unlock_at"],
        "period_hours": status["period_hours"],
        "drip": status["drip"],
        # Indices to play the unlock animation for. Cleared once acknowledged,
        # so it fires on the visit the letter arrives and not on every reload.
        "newly_unlocked": newly,
        "resume": resume,
        "read_count": len(read & set(range(total))),
        "favorites": sorted(i for i in entry.get("favs", []) if i < total),
        "server_now": round(time.time() if now is None else now, 3),
        "letters": letters,
    }


# ---------------------------------------------------------------------------
# App.
# ---------------------------------------------------------------------------
app = FastAPI(title="Letters", version="1.0.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def cap_track_body(request: Request, call_next):
    """Reject an oversized beacon before anything reads it.

    This has to be middleware rather than a route dependency: FastAPI parses
    and validates the request body *before* it solves dependencies, so a
    multi-megabyte body would already have been read (and answered with a 422
    for bad JSON) before a Depends() guard ever ran.
    """
    if request.method == "POST" and request.url.path == "/api/track":
        if _oversized(request):
            return JSONResponse({"detail": "too large"}, status_code=413)
    return await call_next(request)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/api/health")
def api_health():
    return {"status": "ok"}


class Unlock(BaseModel):
    role: str = Field(default="view")
    passphrase: str = Field(default="", max_length=512)

    @field_validator("role")
    @classmethod
    def _role(cls, v):
        if v not in ("view", "admin"):
            raise ValueError("role must be 'view' or 'admin'")
        return v


# ---------------------------------------------------------------------------
# Event ingest.
#
# CLIENT_EVENTS and SERVER_EVENTS are separate sets and /api/track accepts only
# the former. Merging them would let anyone POST name="auth_ok" and forge the
# auth record — the one part of this log that is worth lying about.
# ---------------------------------------------------------------------------
CLIENT_EVENTS = {
    "boot", "offline", "lock_shown", "intro_shown", "intro_dismiss",
    "deck_built", "card_tap", "letter_open", "letter_close",
    "finished", "replay", "leave",
    # timed release + reactions
    "day_done", "unlock_shown", "favs_shown", "react_tap",
}
SERVER_EVENTS = {
    "page_open", "letters_delivered", "auth_ok", "auth_fail",
    "auth_wall", "auth_unconfigured", "lock", "react",
}
TAP_OUTCOMES = {"wrong_card", "already_read", "too_fast", "dodge", "open",
                "sealed"}

RUN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

# Ingest rate limit. A SIBLING of _attempts, never a reuse: sharing that dict
# would let analytics traffic burn the 8-attempt unlock budget and lock the
# recipient out of her own letters.
_ingest: dict[str, list[float]] = {}
_run_counts: dict[str, int] = {}


def _ingest_limited(ip: str) -> bool:
    now = time.time()
    hits = [t for t in _ingest.get(ip, []) if now - t < TRACK_RATE_WINDOW]
    hits.append(now)
    _ingest[ip] = hits
    if len(_ingest) > 2048:
        # IP rotation would otherwise grow this without bound.
        for k in [k for k, v in _ingest.items()
                  if not v or now - v[-1] >= TRACK_RATE_WINDOW]:
            _ingest.pop(k, None)
    return len(hits) > TRACK_RATE_MAX


class TrackEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    t: float | None = None                       # client clock, advisory only
    i: int | None = Field(default=None, ge=-1, le=MAX_LETTERS)
    outcome: str | None = None
    ms: int | None = Field(default=None, ge=0, le=MAX_READ_MS)
    props: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def _known_name(cls, v):
        if v not in CLIENT_EVENTS:
            raise ValueError("unknown event %r" % v)
        return v

    @field_validator("outcome")
    @classmethod
    def _known_outcome(cls, v):
        if v is not None and v not in TAP_OUTCOMES:
            raise ValueError("unknown outcome %r" % v)
        return v

    @field_validator("props")
    @classmethod
    def _bounded_props(cls, v):
        if v is None:
            return v
        if len(v) > MAX_PROP_KEYS:
            raise ValueError("at most %d props" % MAX_PROP_KEYS)
        for key, val in v.items():
            if not isinstance(key, str) or len(key) > 40:
                raise ValueError("bad prop key")
            if isinstance(val, str):
                if len(val) > MAX_PROP_STR:
                    raise ValueError("prop value too long")
            elif not isinstance(val, (int, float, bool)) and val is not None:
                raise ValueError("props must be scalars")
        if len(json.dumps(v, separators=(",", ":"))) > MAX_PROP_CHARS:
            raise ValueError("props exceed %d characters" % MAX_PROP_CHARS)
        return v


class TrackBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run: str = Field(min_length=8, max_length=64)
    events: list[TrackEvent] = Field(min_length=1, max_length=MAX_TRACK_EVENTS)

    @field_validator("run")
    @classmethod
    def _run_id(cls, v):
        if not RUN_RE.match(v):
            raise ValueError("bad run id")
        return v


def _oversized(request: Request) -> bool:
    """Whether a request declares a body too large to bother parsing.

    Advisory: a chunked request carries no Content-Length, so the per-field
    caps above are the real bound. This just avoids the parse.
    """
    n = request.headers.get("content-length")
    return bool(n and n.isdigit() and int(n) > MAX_TRACK_BYTES)


@app.get("/api/auth")
def api_auth(request: Request, response: Response, s: str = "app"):
    """What the client needs to decide whether to show a lock screen.

    Doubles as the arrival record. This is the one request every visit makes
    before anything else, it is never cached (sw.js bypasses /api/, the client
    sends no-store), and it needs no passphrase — so a visit that never clears
    the lock screen still shows up here.

    `s` separates the reader app from the admin page, both of which poll this.
    Without it your own dashboard visits are most of the dataset.
    """
    surface = s if s in ("app", "admin") else "app"
    view_unlocked = unlocked(request, "view")
    visitor = _ensure_visitor(request, response)
    log_event(request, "page_open", visitor_id=visitor, props={
        "surface": surface,
        "view_required": bool(VIEW_KEY),
        "view_unlocked": view_unlocked,
    })
    return {
        "view_required": bool(VIEW_KEY),
        "view_unlocked": view_unlocked,
        "view_hint": VIEW_HINT,
        "admin_configured": bool(ADMIN_KEY),
        "admin_unlocked": unlocked(request, "admin"),
    }


@app.post("/api/unlock")
def api_unlock(body: Unlock, request: Request, response: Response):
    ip = _client(request)
    if _rate_limited(ip):
        # A distinct event, not an auth_fail variant: this branch returns
        # before the passphrase is even looked at, so it carries no signal
        # about whether the guess was right. _rate_limited has already pruned
        # the window, so the count below is the live one.
        log_event(request, "auth_wall", props={
            "role": body.role,
            "attempts": len(_attempts.get(ip, [])),
        })
        raise HTTPException(status_code=429,
                            detail="Too many attempts. Try again later.")

    key = _key_for(body.role)
    if not key:
        log_event(request, "auth_unconfigured", props={"role": body.role})
        raise HTTPException(status_code=503, detail="No passphrase configured.")

    # Constant-time: a short-circuiting == leaks the passphrase a char at a time.
    if not hmac.compare_digest(body.passphrase.strip(), key):
        _record_failure(ip)
        log_event(request, "auth_fail", props={
            "role": body.role,
            "attempts": len(_attempts.get(ip, [])),
        })
        raise HTTPException(status_code=401, detail="That isn't it.")

    log_event(request, "auth_ok", props={"role": body.role})
    _attempts.pop(ip, None)
    expires = int(time.time()) + SESSION_MAX_AGE
    response.set_cookie(
        COOKIE[body.role],
        _sign(body.role, expires),
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        # Funnel always terminates TLS; direct-on-LAN http would drop a Secure
        # cookie, so follow the scheme we were actually reached on.
        secure=request.url.scheme == "https",
        path="/",
    )
    return {"ok": True, "role": body.role}


@app.post("/api/lock")
def api_lock(request: Request, response: Response):
    log_event(request, "lock")
    # Only the session cookies. VISITOR_COOKIE is deliberately not in COOKIE —
    # see the comment where it is defined.
    for name in COOKIE.values():
        response.delete_cookie(name, path="/")
    return {"ok": True}


@app.get("/api/themes", dependencies=[Depends(require_admin)])
def api_themes():
    """List available themes for the operator UI."""
    return {
        k: {
            "title": v["title"],
            "accent": v["accent"],
            "card": v["card"],
            # shown as the placeholder when the operator leaves the message blank
            "message": v["message"],
        }
        for k, v in THEMES.items()
    }


@app.get("/api/letters", dependencies=[Depends(require_view)])
def api_letters(request: Request, response: Response):
    """The frontend reads this to render the deck.

    Gated twice over. The passphrase gate keeps strangers out; the drip gate
    withholds the text of any letter she has not yet earned. Locked bodies are
    null in the payload rather than hidden by CSS — otherwise the whole letter
    would sit in devtools on day one.
    """
    cfg = load_config()
    vid = _ensure_visitor(request, response)
    entry = visitor_state(vid)
    out = present_reader(cfg, entry)
    log_event(request, "letters_delivered", visitor_id=vid, props={
        "n": out["total"],
        "unlocked": out["unlocked"],
        "theme": cfg.theme,
    })
    return out


class AckUnlock(BaseModel):
    """Indices whose unlock animation has now been played."""
    model_config = ConfigDict(extra="forbid")
    seen: list[int] = Field(default_factory=list, max_length=MAX_LETTERS)


@app.post("/api/seen", dependencies=[Depends(require_view)])
def api_seen(body: AckUnlock, request: Request, response: Response):
    """Mark unlock animations as played.

    Separate from reading a letter on purpose: "I have shown you that this
    arrived" is not "you have opened it". Without this the unlock animation
    would replay on every page load forever.
    """
    cfg = load_config()
    vid = _ensure_visitor(request, response)

    # Only indices actually unlocked may be acknowledged, or a client could
    # mark future letters seen and silently kill their unlock animation.
    entry = visitor_state(vid)
    bodies_n = len(resolve_letters(cfg))
    allowed = unlock_status(cfg, entry, bodies_n)["unlocked"]
    wanted = {i for i in body.seen if 0 <= i < allowed}

    if wanted:
        entry = update_visitor(
            vid, lambda e: e["seen"].extend(sorted(wanted)))
    return {"ok": True, "seen": entry.get("seen", [])}


class MarkRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    i: int = Field(ge=0, lt=MAX_LETTERS)


@app.post("/api/read", dependencies=[Depends(require_view)])
def api_read(body: MarkRead, request: Request, response: Response):
    """Record that a letter was opened, so the deck resumes in the right place."""
    cfg = load_config()
    vid = _ensure_visitor(request, response)
    entry = visitor_state(vid)
    total = len(resolve_letters(cfg))
    allowed = unlock_status(cfg, entry, total)["unlocked"]
    if body.i >= allowed:
        raise HTTPException(status_code=403, detail="not yet")

    entry = update_visitor(vid, lambda e: e["read"].append(body.i))
    return {"ok": True, "read": entry.get("read", [])}


class React(BaseModel):
    model_config = ConfigDict(extra="forbid")
    i: int = Field(ge=0, lt=MAX_LETTERS)
    kind: str
    on: bool = True

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        if v not in ("like", "favorite"):
            raise ValueError("kind must be 'like' or 'favorite'")
        return v


@app.post("/api/react", dependencies=[Depends(require_view)])
def api_react(body: React, request: Request, response: Response):
    """Toggle a like or a favourite.

    Keyed on the visitor cookie, not the IP: a phone moving from wifi to
    cellular changes IP mid-read and would otherwise drop every heart, and
    everyone behind one router would share a single identity.

    Refuses to react to a locked letter — otherwise hearting letter 9 on day 1
    would confirm it exists and is reachable.
    """
    cfg = load_config()
    vid = _ensure_visitor(request, response)
    entry = visitor_state(vid)
    total = len(resolve_letters(cfg))
    allowed = unlock_status(cfg, entry, total)["unlocked"]
    if body.i >= allowed:
        raise HTTPException(status_code=403, detail="not yet")

    key = "likes" if body.kind == "like" else "favs"

    def mutate(e):
        cur = set(e[key])
        cur.add(body.i) if body.on else cur.discard(body.i)
        e[key] = sorted(cur)

    entry = update_visitor(vid, mutate)
    log_event(request, "react", visitor_id=vid, letter_index=body.i,
              props={"kind": body.kind, "on": body.on})
    return {"ok": True, "likes": entry.get("likes", []),
            "favorites": entry.get("favs", [])}


@app.post("/api/track", dependencies=[Depends(require_view)])
def api_track(batch: TrackBatch, request: Request):
    """Ingest a batch of client events.

    Behind require_view, so lock-screen events are rejected while locked —
    deliberately. Those visits are already recorded server-side by page_open
    and auth_fail/auth_wall, and opening a public write endpoint to recover one
    redundant event is not a trade worth making.

    Note that with LETTERS_VIEW_KEY unset, unlocked(.., "view") is True for
    everyone, so this endpoint is effectively public on the Funnel URL. Every
    bound here exists for that configuration.

    Never returns an error the client would retry: a full run, a DB failure and
    a disabled feature all look like 200 with a `stored` count.
    """
    if not ANALYTICS_ENABLED:
        return {"ok": True, "stored": 0}

    ip = _client(request)
    if _ingest_limited(ip):
        raise HTTPException(status_code=429, detail="slow down")

    try:
        used = _run_counts.get(batch.run, 0)
        room = MAX_EVENTS_PER_RUN - used
        if room <= 0:
            return {"ok": True, "stored": 0}

        if len(_run_counts) > 2048:
            _run_counts.clear()

        now = round(time.time(), 3)
        visitor = request.cookies.get(VISITOR_COOKIE) or None
        if visitor is not None and not _VISITOR_RE.match(visitor):
            visitor = None
        ua = (request.headers.get("user-agent") or "")[:400]

        records = []
        for ev in batch.events[:room]:
            rec = {
                "ts": now,
                "ct": ev.t,
                "src": "client",
                "name": ev.name,
                "run": batch.run,
                "vis": visitor,
                "ip": ip,
                "ua": ua,
            }
            if ev.i is not None:
                rec["i"] = ev.i
            if ev.outcome is not None:
                rec["outcome"] = ev.outcome
            if ev.ms is not None:
                rec["ms"] = ev.ms
            if ev.props:
                rec["props"] = ev.props
            records.append(rec)

        stored = _append(records)
        _run_counts[batch.run] = used + stored
        return {"ok": True, "stored": stored}
    except Exception:
        return {"ok": True, "stored": 0}


@app.get("/api/config", dependencies=[Depends(require_admin)])
def api_get_config():
    return load_config().model_dump()


@app.put("/api/config", dependencies=[Depends(require_admin)])
def api_put_config(cfg: Config):
    """Operator control of letter count, theme and text distribution."""
    save_config(cfg)
    return present(cfg)


@app.post("/api/preview", dependencies=[Depends(require_admin)])
def api_preview(cfg: Config):
    """Dry-run a config so the operator UI can show the split without saving.

    The split lives here, not in the admin page's JS — the preview has to be
    the same code path that renders the real deck or it would drift.
    """
    return present(cfg)


@app.post("/api/config/reset", dependencies=[Depends(require_admin)])
def api_reset_config():
    cfg = DEFAULT_CONFIG.model_copy()
    save_config(cfg)
    return present(cfg)


# ---------------------------------------------------------------------------
# Analytics read surface. Admin-gated: this is the full visit history,
# including raw IPs and User-Agents.
# ---------------------------------------------------------------------------
@app.get("/api/analytics/summary", dependencies=[Depends(require_admin)])
def api_analytics_summary():
    if not ANALYTICS_ENABLED:
        return {"enabled": False}
    roll = _rollup(_read_events())
    # The run list is paged separately; keep the summary payload small.
    roll["recent_runs"] = roll.pop("runs")[:25]
    roll["enabled"] = True
    return roll


@app.get("/api/analytics/runs", dependencies=[Depends(require_admin)])
def api_analytics_runs(limit: int = 50, offset: int = 0):
    if not ANALYTICS_ENABLED:
        return {"enabled": False, "runs": [], "total": 0}
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    rows = _rollup(_read_events())["runs"]
    return {
        "enabled": True,
        "total": len(rows),
        "runs": rows[offset:offset + limit],
    }


@app.get("/api/analytics/run/{run_id}", dependencies=[Depends(require_admin)])
def api_analytics_run(run_id: str):
    """The per-run timeline — what she did, in order."""
    if not ANALYTICS_ENABLED:
        return {"enabled": False, "events": []}
    if not RUN_RE.match(run_id):
        raise HTTPException(status_code=404, detail="no such run")
    evs = [r for r in _read_events() if r.get("run") == run_id][:1000]
    if not evs:
        raise HTTPException(status_code=404, detail="no such run")
    summary = _rollup(evs)["runs"]
    return {"enabled": True, "run": summary[0] if summary else None,
            "events": evs}


@app.get("/api/analytics/readers", dependencies=[Depends(require_admin)])
def api_analytics_readers():
    """Per-visitor drip progress and reactions, straight from the state file.

    Separate from the event rollup: this is current standing, not history.
    """
    cfg = load_config()
    total = len(resolve_letters(cfg))
    state = _read_state()
    now = time.time()

    readers = []
    likes = {i: 0 for i in range(total)}
    favs = {i: 0 for i in range(total)}
    for vid, e in state.items():
        if not isinstance(e, dict):
            continue
        status = unlock_status(cfg, e, total, now)
        for i in e.get("likes", []):
            if i in likes:
                likes[i] += 1
        for i in e.get("favs", []):
            if i in favs:
                favs[i] += 1
        readers.append({
            "visitor": vid,
            "anchor": e.get("anchor"),
            "last": e.get("last"),
            "unlocked": status["unlocked"],
            "next_unlock_at": status["next_unlock_at"],
            "read": sorted(i for i in e.get("read", []) if i < total),
            "likes": sorted(i for i in e.get("likes", []) if i < total),
            "favs": sorted(i for i in e.get("favs", []) if i < total),
        })

    readers.sort(key=lambda r: r["last"] or 0, reverse=True)
    return {
        "total": total,
        "drip": cfg.drip_enabled,
        "unlock_hours": cfg.unlock_hours,
        "per_period": cfg.per_period,
        "readers": readers,
        "per_letter": [{"i": i, "likes": likes[i], "favorites": favs[i]}
                       for i in range(total)],
    }


class ReaderReset(BaseModel):
    """Clear one visitor's progress, or everyone's."""
    model_config = ConfigDict(extra="forbid")
    visitor: str | None = None
    confirm: str

    @field_validator("confirm")
    @classmethod
    def _must_confirm(cls, v):
        if v != "delete":
            raise ValueError('confirm must be "delete"')
        return v


@app.post("/api/analytics/readers/reset",
          dependencies=[Depends(require_admin)])
def api_readers_reset(body: ReaderReset):
    """Restart the drip for one visitor (or all of them).

    The practical use is testing: set a short interval, walk the whole drip,
    then reset yourself back to day one.
    """
    with _state_lock:
        state = _read_state()
        if body.visitor:
            state.pop(body.visitor, None)
        else:
            state = {}
        _write_state(state)
    return {"ok": True, "remaining": len(_read_state())}


class AnalyticsReset(BaseModel):
    confirm: str

    @field_validator("confirm")
    @classmethod
    def _must_confirm(cls, v):
        if v != "delete":
            raise ValueError('confirm must be "delete"')
        return v


@app.post("/api/analytics/reset", dependencies=[Depends(require_admin)])
def api_analytics_reset(body: AnalyticsReset):
    """Wipe the event log.

    Unlike api_reset_config above this takes a confirm body: a config reset is
    regenerable, and this data is not.
    """
    try:
        with _events_lock:
            for path in (EVENTS_PATH, EVENTS_PATH + ".tmp"):
                if os.path.exists(path):
                    os.remove(path)
        _run_counts.clear()
    except Exception:
        raise HTTPException(status_code=500, detail="could not clear the log")
    return {"ok": True}


@app.get("/manifest.json")
def manifest():
    path = os.path.join(DATA_DIR, "manifest.json")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="manifest.json not found")
    return FileResponse(path, media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    path = os.path.join(DATA_DIR, "sw.js")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="sw.js not found")
    return FileResponse(
        path,
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.get("/admin")
def admin(request: Request):
    path = os.path.join(STATIC_DIR, "admin.html")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="admin.html not found")
    res = FileResponse(path)
    _ensure_visitor(request, res)
    return res


@app.get("/")
def index(request: Request):
    path = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="index.html not found")
    res = FileResponse(path)
    # Also minted on /api/auth, which is the one that actually matters: a
    # service-worker cache hit on this page never reaches the server.
    _ensure_visitor(request, res)
    return res
