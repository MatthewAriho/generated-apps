"""Weight and body fat from Withings. Nothing else is asked for.

Checked against github.com/home-assistant/core and joostlek/python-withings, which use the
same addresses. Withings answers 200 to everything: what went wrong is in "status"."""
from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

PAGE = "https://account.withings.com/oauth2_user/authorize2"
SITE = "https://wbsapi.withings.net"
WEIGHT, FAT = 1, 6
SOMEONE = 1                      # the scale wasn't sure who stood on it
WAIT = 1800
LOOK_BACK = timedelta(days=30)   # looked at again each time, for readings changed or deleted since
_one = threading.Lock()          # the key changes each time it's renewed, so never two at once


class WithingsError(Exception):
    pass


class Refused(WithingsError):
    pass


def _call(path, form, token=None) -> dict:
    request = urllib.request.Request(SITE + path, data=urllib.parse.urlencode(form).encode(),
                                     headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(request, timeout=30) as r:
            answer = json.loads(r.read().decode("utf-8"))
        status = answer["status"]
    except urllib.error.HTTPError as e:
        raise WithingsError(f"Withings had a problem ({e.code}). Try again later.")
    except (OSError, ValueError, KeyError, TypeError):
        raise WithingsError("Couldn’t reach Withings.")
    if status == 0:
        return answer.get("body") or {}
    why = str(answer.get("error") or "")[:150]
    if status == 601:
        raise WithingsError("Withings asked for a break. Try again in a few minutes.")
    if status in (100, 101, 102, 200, 214, 277, 401) or "invalid" in why.lower() and not token:
        raise Refused(f"Withings didn’t accept the connection. Connect it again.{f' It said: {why}.' if why else ''}")
    raise WithingsError(f"Withings had a problem ({status}). Try again later.")


def connected(store) -> bool:
    return bool((store.get("withings") or {}).get("refresh"))


def begin(store, client_id, client_secret, back) -> str:
    """The Withings page to send the person to. It returns them to `back`."""
    state, now = secrets.token_urlsafe(24), time.time()
    before = [x for x in (store.get("withings_waiting") or {}).get("states", []) if x[1] > now]
    store.put("withings_waiting", {"id": client_id, "secret": client_secret, "back": back, "states": (before + [[state, now + WAIT]])[-10:]})
    return f"{PAGE}?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": back, "scope": "user.metrics", "state": state})


def finish(store, code, state):
    """Straight away: Withings' code lasts half a minute."""
    waiting = store.get("withings_waiting") or {}
    until = next((u for known, u in waiting.get("states", []) if secrets.compare_digest(known.encode(), (state or "").encode())), None)
    if until is None or time.time() > until:
        raise WithingsError("That took too long. Connect Withings again.")
    try:
        if not code:
            raise WithingsError("Withings wasn’t allowed to share your weight.")
        with _one:
            _keep(store, waiting, _call("/v2/oauth2", {
                "action": "requesttoken", "grant_type": "authorization_code", "client_id": waiting["id"],
                "client_secret": waiting["secret"], "code": code, "redirect_uri": waiting["back"]}))
    except WithingsError as e:
        store.put("withings_problem", str(e))
        raise
    for key in ("withings_waiting", "withings_synced", "withings_problem"):
        store.put(key, None)


def _keep(store, who, answer):
    try:
        store.put("withings", {"id": who["id"], "secret": who["secret"], "access": answer["access_token"],
                               "refresh": answer["refresh_token"], "until": time.time() + int(answer["expires_in"])})
    except (KeyError, TypeError, ValueError):
        raise WithingsError("Withings’ answer didn’t make sense. Try again later.")


def _token(store, fresh=False) -> str:
    s = store.get("withings")
    if not s:
        raise WithingsError("Withings isn’t connected.")
    if fresh or time.time() > s["until"] - 300:
        _keep(store, s, _call("/v2/oauth2", {"action": "requesttoken", "grant_type": "refresh_token", "client_id": s["id"],
                                             "client_secret": s["secret"], "refresh_token": s["refresh"]}))
        s = store.get("withings")
    return s["access"]


def reading(group):
    """One time on the scale, or None if it isn't your weight."""
    if group.get("category", 1) != 1 or group.get("attrib") == SOMEONE:
        return None
    got = {m["type"]: m["value"] * 10.0 ** m["unit"] for m in group.get("measures") or []}
    kg = got.get(WEIGHT)
    if not kg or not 5 <= kg <= 500:
        return None
    # The NAS's own time zone, like every other date in Stride.
    return {"id": f"withings-{group['grpid']}", "source": "withings", "at": datetime.fromtimestamp(group["date"]).isoformat(timespec="seconds"),
            "kg": round(kg, 4), "fat": round(got[FAT], 2) if got.get(FAT) else None}


def sync(store, every=True) -> int:
    """Brings in what's new, or with `every`, looks through all of it. Returns how many are new."""
    with _one:
        try:
            return _sync(store, every)
        except Refused as e:
            store.put("withings_problem", str(e))
            raise


def _sync(store, every) -> int:
    last, since = store.get("withings_synced"), 1
    if last and not every:
        since = int((datetime.fromisoformat(last) - LOOK_BACK).timestamp())
    form = {"action": "getmeas", "meastypes": f"{WEIGHT},{FAT}", "category": 1, "startdate": since, "enddate": int(time.time()) + 86400}
    token, renewed, found = _token(store), False, []
    for _ in range(500):  # pages
        try:
            body = _call("/measure", form, token)
        except Refused:
            if renewed:
                raise
            token, renewed = _token(store, fresh=True), True
            continue
        try:
            found += [r for r in map(reading, body.get("measuregrps") or []) if r]
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            raise WithingsError("Withings’ answer didn’t make sense. Try again later.")
        if not body.get("more"):
            break
        form["offset"] = body.get("offset")
    else:
        raise WithingsError("Withings sent too much at once. Try again later.")
    new = store.sync_weights("withings", datetime.fromtimestamp(since).isoformat(timespec="seconds"), found)
    store.put("withings_problem", None)
    store.put("withings_synced", datetime.now(timezone.utc).isoformat())
    return new
