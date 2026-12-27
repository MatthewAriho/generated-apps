"""Runs from Strava. Where you ran is never asked for or kept, only distance,
time, heart rate and height."""
from __future__ import annotations

import json
import math
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SITE = "https://www.strava.com"
# Strava takes this whatever callback domain it has. Nothing answers there: the
# address it ends on has the code in it, and is pasted into Stride.
ANYWHERE = "http://localhost/stride"
KINDS = ("Run", "TrailRun", "VirtualRun")
PAGE = 200
WAIT = 1800       # seconds to finish connecting
LOOK_BACK = timedelta(days=21)   # looked at again each time, for runs renamed, fixed or deleted since


class StravaError(Exception):
    pass


class Refused(StravaError):
    pass


def _why(e) -> str:
    """Strava says why in a line of code: {"errors": [{"resource": "Application", "field": "Status", "code": "Inactive"}]}."""
    try:
        said = e.read(5000).decode("utf-8", "replace")
        answer = json.loads(said)
        parts = [str(x.get(k) or "") for x in answer.get("errors") or [] for k in ("resource", "field", "code")]
        words = " ".join(x for x in [str(answer.get("message") or ""), *parts] if x)[:150]
    except (OSError, ValueError, AttributeError, TypeError):
        words = ""
    low = words.lower()
    if "inactive" in low or "subscri" in low:
        return "Strava has switched off this app’s access. It now only gives runs to apps whose owner has a paid Strava subscription. You can bring your runs in from a file instead."
    if "permission" in low or "scope" in low:
        return "Strava wasn’t allowed to share your runs. Connect it again, and leave every box ticked on Strava’s page."
    return "Strava didn’t accept the connection. Connect it again in Settings." + (f" Strava said: {words}." if words else "")


def _call(path, token=None, form=None):
    request = urllib.request.Request(SITE + path, data=urllib.parse.urlencode(form).encode() if form else None,
                                     headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(request, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403) and (form or e.code != 400):
            raise Refused(_why(e))
        if e.code == 429:
            raise StravaError("Strava asked for a break. Try again in 15 minutes.")
        raise StravaError(f"Strava had a problem ({e.code}). Try again later.")
    except (OSError, ValueError):
        raise StravaError("Couldn’t reach Strava.")


def connected(store) -> bool:
    return bool((store.get("strava") or {}).get("refresh"))


def begin(store, client_id, client_secret, back) -> str:
    """The Strava page to send the person to. It returns them to `back`."""
    state, now = secrets.token_urlsafe(24), time.time()
    before = [x for x in (store.get("strava_waiting") or {}).get("states", []) if x[1] > now]
    # A phone can close Stride while Strava is open. Starting again mustn't spoil the first try.
    store.put("strava_waiting", {"id": client_id, "secret": client_secret, "states": (before + [[state, now + WAIT]])[-10:]})
    return f"{SITE}/oauth/authorize?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": back, "response_type": "code", "scope": "activity:read_all",
        "approval_prompt": "auto", "state": state})


def refused(url) -> str:
    """Why Strava won't open that page, or "". It answers a wrong address with raw code
    and no way back, so it's asked first. No answer is no reason to stop."""
    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        with urllib.request.build_opener(Stay).open(url, timeout=10):
            return ""
    except urllib.error.HTTPError as e:
        try:
            said = e.read(5000).decode("utf-8", "replace") if e.code == 400 else ""
        except OSError:
            return ""
    except (OSError, ValueError):
        return ""
    if "redirect_uri" in said:
        return "Strava has a different callback domain for this app. Use “Connect without the domain” below."
    return "Strava doesn’t know that client ID. Copy it again from your Strava API page." if "client_id" in said else ""


def pasted(store, address):
    """Finishes from the address Strava ended on."""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(address.strip()).query)
    if "code" not in q or "state" not in q:
        raise StravaError("That address doesn’t have Strava’s code in it. Copy all of it, after you tap Authorize.")
    finish(store, q["code"][0], q["state"][0])


def finish(store, code, state):
    waiting = store.get("strava_waiting") or {}
    until = next((u for known, u in waiting.get("states", []) if secrets.compare_digest(known.encode(), (state or "").encode())), None)
    if not code or until is None:
        raise StravaError("That address isn’t from the latest try. Open Strava again and copy the new one.")
    if time.time() > until:
        raise StravaError("That took too long. Open Strava again and copy the new address.")
    try:
        answer = _call("/api/v3/oauth/token", form={
            "client_id": waiting["id"], "client_secret": waiting["secret"], "code": code, "grant_type": "authorization_code"})
    except Refused:
        raise StravaError("Strava didn’t accept that. An address works once, so open Strava again. If it keeps happening, copy the client secret again.")
    _keep(store, waiting, answer)
    store.put("strava_waiting", None)  # only once it worked, so a bad signal can be tried again
    store.put("strava_synced", None)
    store.put("strava_problem", None)


def _keep(store, who, answer):
    store.put("strava", {"id": who["id"], "secret": who["secret"], "access": answer["access_token"],
                         "refresh": answer["refresh_token"], "until": answer["expires_at"]})


def _token(store) -> str:
    s = store.get("strava")
    if not s:
        raise StravaError("Strava isn’t connected.")
    if time.time() > s["until"] - 300:
        _keep(store, s, _call("/api/v3/oauth/token", form={
            "client_id": s["id"], "client_secret": s["secret"], "refresh_token": s["refresh"], "grant_type": "refresh_token"}))
        s = store.get("strava")
    return s["access"]


def _run(a) -> dict:
    return {"id": f"strava-{a['id']}", "source": "strava", "name": a.get("name") or "Run",
            "start": (a.get("start_date_local") or a["start_date"])[:19],
            "metres": float(a.get("distance") or 0), "seconds": float(a.get("moving_time") or 0),
            "heart": a.get("average_heartrate"), "heart_max": a.get("max_heartrate"), "climb": a.get("total_elevation_gain")}


def sync(store) -> int:
    """Brings in what's new, and what changed lately. Returns how many are new."""
    try:
        return _sync(store)
    except Refused as e:
        store.put("strava_problem", str(e))
        raise


def _sync(store) -> int:
    token = _token(store)
    mine = [r for r in store.runs() if r["source"] == "strava"]
    since = None
    if store.get("strava_synced") and mine:
        since = datetime.fromisoformat(mine[0]["start"]) - LOOK_BACK
    found, page = [], 1
    while True:
        q = {"per_page": PAGE, "page": page}
        if since:
            q["after"] = int(since.replace(tzinfo=timezone.utc).timestamp())
        batch = _call(f"/api/v3/athlete/activities?{urllib.parse.urlencode(q)}", token)
        found += [_run(a) for a in batch if (a.get("sport_type") or a.get("type")) in KINDS and a.get("distance")]
        if len(batch) < PAGE:
            break
        page += 1
    # Gone from Strava, so gone here. A day's margin, as `after` is in UTC and starts are local.
    here = {r["id"] for r in found}
    if since:
        edge = (since + timedelta(days=1)).isoformat()
        store.delete_runs([r["id"] for r in mine if r["start"] > edge and r["id"] not in here])
    # An imported file may already have some of these. Strava's knows more.
    store.delete_runs([o["id"] for o in store.runs() if o["source"] != "strava" and any(same(o, r) for r in found)])
    new = store.save_runs(found)
    store.put("strava_problem", None)
    store.put("strava_synced", datetime.now(timezone.utc).isoformat())
    return new


def same(a, b) -> bool:
    """The same run from two places: started within a quarter hour, about as long."""
    gap = abs((datetime.fromisoformat(a["start"]) - datetime.fromisoformat(b["start"])).total_seconds())
    return gap < 900 and abs(a["metres"] - b["metres"]) < 0.1 * max(a["metres"], b["metres"], 1)


def streams(store, rid) -> dict:
    """The second-by-second record of one run. The route is kept as metres from where it began,
    so its shape can be drawn but nothing here says where in the world it was."""
    got = _call(f"/api/v3/activities/{rid.split('-', 1)[1]}/streams?keys=time,distance,heartrate,altitude,latlng&key_by_type=true",
                _token(store))
    out = {k: v["data"] for k, v in got.items() if k in ("time", "distance", "heartrate", "altitude")}
    out["route"] = shape((got.get("latlng") or {}).get("data") or [])
    return out


def shape(places) -> list:
    """[metres east, metres north] of the start for each reading."""
    if len(places) < 2:
        return []
    lat, lng = places[0]
    wide = 111320 * math.cos(math.radians(lat))
    return [[round((b - lng) * wide), round((a - lat) * 111320)] for a, b in places]
