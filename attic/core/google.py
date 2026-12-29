"""Google sign-in and Drive, for several accounts at once.

Field names and rules come from Google's own description of the Drive API,
https://www.googleapis.com/discovery/v1/apis/drive/v3/rest. How uploads resume was
checked against github.com/rclone/rclone (backend/drive/upload.go)."""
from __future__ import annotations

import http.client
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PAGE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/drive/v3/"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive"
WAIT = 1800
TRIES = 5
CHUNK = 1024 * 1024
UP_CHUNK = 8 * 1024 * 1024  # Google wants a multiple of 256 KB
_renew = threading.Lock()
nap = time.sleep


class GoogleError(Exception):
    """`code` is Google's own word for it, or a number."""

    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


class Offline(GoogleError):
    pass


class SignedOut(GoogleError):
    pass


def _open(request, timeout=60):
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            error = json.loads(body.decode("utf-8"))["error"]
        except (ValueError, KeyError, TypeError):
            error = {}
        if isinstance(error, str):
            error = {"message": error, "errors": [{"reason": error}]}
        why = next((x.get("reason") for x in error.get("errors") or [] if x.get("reason")), None)
        failed = GoogleError(str(error.get("message") or f"Google had a problem ({e.code})."), why or e.code)
        failed.status, failed.headers = e.code, e.headers
        raise failed
    except (OSError, http.client.HTTPException):
        raise Offline("Couldn’t reach Google.")


def _read(response) -> dict:
    try:
        with response as r:
            raw = r.read()
        return json.loads(raw.decode("utf-8")) if raw else {}
    except (OSError, http.client.HTTPException):
        raise Offline("Couldn’t reach Google.")
    except ValueError:
        raise GoogleError("Google’s answer didn’t make sense. Try again later.")


def _form(url, form) -> dict:
    return _read(_open(urllib.request.Request(url, data=urllib.parse.urlencode(form).encode())))


# ── signing in ──
def client(store):
    return store.get("google_client")


def begin(store, back) -> str:
    """Google's page to send the person to. It returns them to `back`."""
    c = client(store)
    if not c:
        raise GoogleError("Add your Google project first.")
    state, now = secrets.token_urlsafe(24), time.time()
    waiting = [x for x in store.get("google_waiting") or [] if x["until"] > now]
    store.put("google_waiting", (waiting + [{"state": state, "back": back, "until": now + WAIT}])[-10:])
    return f"{PAGE}?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": c["id"], "redirect_uri": back, "scope": SCOPE, "state": state,
        # A key that lasts, every time, and a choice of account.
        "access_type": "offline", "prompt": "consent select_account"})


def finish(store, code, state, error="") -> str:
    """Returns the account's id."""
    waiting = store.get("google_waiting") or []
    mine = next((x for x in waiting if secrets.compare_digest(x["state"].encode(), (state or "").encode())), None)
    if not mine or time.time() > mine["until"]:
        raise GoogleError("That took too long. Connect the account again.")
    store.put("google_waiting", [x for x in waiting if x is not mine])
    if not code:
        raise GoogleError("Google didn’t connect the account." + (" You chose not to allow it." if error == "access_denied" else f" It said: {error[:80]}." if error else ""))
    c = client(store)
    try:
        got = _form(TOKEN, {"grant_type": "authorization_code", "code": code, "client_id": c["id"], "client_secret": c["secret"], "redirect_uri": mine["back"]})
    except Offline:
        raise
    except GoogleError as e:
        raise GoogleError("Google didn’t accept the client secret. Check it in Settings." if e.code == "invalid_client" else f"Google didn’t accept the connection. It said: {e}.")
    if SCOPE not in got.get("scope", "").split():
        raise GoogleError("Attic needs the box for Google Drive ticked on Google’s page. Connect the account again and tick it.")
    if not got.get("refresh_token"):
        raise GoogleError("Google didn’t give a lasting connection. Connect the account again.")
    about = _read(_open(urllib.request.Request(API + "about?fields=user(permissionId,emailAddress,displayName)", headers={"Authorization": "Bearer " + got["access_token"]})))["user"]
    aid, email = about["permissionId"], about.get("emailAddress") or "Google account"
    until = time.time() + int(got.get("expires_in", 3000))
    with store.db() as db:
        if db.execute("UPDATE accounts SET email = ?, refresh = ?, access = ?, until = ?, problem = NULL, lost = NULL WHERE id = ?",
                      (email, got["refresh_token"], got["access_token"], until, aid)).rowcount == 0:
            taken = {r["folder"].lower() for r in db.execute("SELECT folder FROM accounts")}
            name = email.partition("@")[0]
            folder = base = re.sub(r"[^\w.@+-]", "_", email).strip(".") or "account"
            n = 2
            while folder.lower() in taken:
                folder, n = f"{base}-{n}", n + 1
            db.execute("INSERT INTO accounts (id, email, name, folder, refresh, access, until) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (aid, email, name, folder, got["refresh_token"], got["access_token"], until))
    return aid


def forget(store, aid):
    """Disconnects. What was moved stays on the NAS, and in the list."""
    a = store.account(aid)
    if a and a["refresh"]:
        try:
            _form(REVOKE, {"token": a["refresh"]})
        except GoogleError:
            pass  # gone from here either way
    with store.db() as db:
        for table, col in (("accounts", "id"), ("files", "account"), ("usage", "account")):
            db.execute(f"DELETE FROM {table} WHERE {col} = ?", (aid,))


def _signed_out(store, aid):
    said = "Google signed this account out. Connect it again."
    store.run("UPDATE accounts SET problem = ?, lost = COALESCE(lost, ?) WHERE id = ?", said, time.time(), aid)
    return SignedOut(said, "signed_out")


def token(store, aid, stale=None) -> str:
    with _renew:
        a = store.account(aid)
        if not a or not a["refresh"]:
            raise SignedOut("That account isn’t connected.", "signed_out")
        if a["access"] and a["access"] != stale and time.time() < a["until"] - 120:
            return a["access"]
        c = client(store) or {}
        try:
            got = _form(TOKEN, {"grant_type": "refresh_token", "refresh_token": a["refresh"], "client_id": c.get("id", ""), "client_secret": c.get("secret", "")})
        except Offline:
            raise
        except GoogleError as e:
            if e.code in ("invalid_grant", "invalid_client", "unauthorized_client"):
                raise _signed_out(store, aid)
            raise
        store.run("UPDATE accounts SET access = ?, until = ?, problem = NULL, lost = NULL WHERE id = ?", got["access_token"], time.time() + int(got.get("expires_in", 3000)), aid)
        return got["access_token"]


# ── asking Drive ──
def ask(store, aid, url, method="GET", body=None, headers=None, raw=False, tries=TRIES):
    """Tries again when Google is busy, or the key has just run out."""
    url = url if url.startswith("http") else API + url
    stale, asked_new = None, False
    for n in range(tries):
        key = token(store, aid, stale)
        h = {"Authorization": "Bearer " + key, **(headers or {})}
        data = body
        if isinstance(body, dict):
            data, h["Content-Type"] = json.dumps(body).encode(), "application/json; charset=UTF-8"
        try:
            r = _open(urllib.request.Request(url, data=data, headers=h, method=method))
            return r if raw else _read(r)
        except Offline:
            if n == tries - 1:
                raise
        except GoogleError as e:
            status = getattr(e, "status", 0)
            if status == 401:
                if asked_new:
                    raise _signed_out(store, aid)
                stale, asked_new = key, True
                continue
            busy = status == 429 or status >= 500 or e.code in ("rateLimitExceeded", "userRateLimitExceeded")
            if not busy or n == tries - 1:
                raise
        nap(min(2 ** n, 30) + secrets.randbelow(500) / 1000)
    raise Offline("Couldn’t reach Google.")


FIELDS = ("id,name,mimeType,size,quotaBytesUsed,md5Checksum,sha256Checksum,headRevisionId,modifiedTime,createdTime,viewedByMeTime,"
          "ownedByMe,shared,trashed,parents,capabilities(canTrash,canDownload),permissions(type,emailAddress,displayName,role)")


def file(store, aid, fid) -> dict:
    return ask(store, aid, f"files/{urllib.parse.quote(fid, safe='')}?" + urllib.parse.urlencode({"fields": FIELDS}))


def every(store, aid, trashed=False):
    """Every file this account owns. Things others own don't count against it."""
    page = None
    while True:
        q = {"q": f"'me' in owners and trashed = {'true' if trashed else 'false'}", "pageSize": 1000, "spaces": "drive", "fields": f"nextPageToken,incompleteSearch,files({FIELDS})"}
        got = ask(store, aid, "files?" + urllib.parse.urlencode({**q, **({"pageToken": page} if page else {})}))
        yield from got.get("files") or []
        page = got.get("nextPageToken")
        if not page:
            return


def quota(store, aid) -> dict:
    return ask(store, aid, "about?fields=storageQuota").get("storageQuota") or {}


def set_trashed(store, aid, fid, yes) -> dict:
    return ask(store, aid, f"files/{urllib.parse.quote(fid, safe='')}?" + urllib.parse.urlencode({"fields": FIELDS}), "PATCH", {"trashed": yes})


def delete(store, aid, fid):
    ask(store, aid, f"files/{urllib.parse.quote(fid, safe='')}", "DELETE")


def download(store, aid, fid, start=0):
    """The bytes from `start` on. The caller checks the status: 206 means Google agreed to start there."""
    return ask(store, aid, f"files/{urllib.parse.quote(fid, safe='')}?alt=media", headers={"Range": f"bytes={start}-"} if start else None, raw=True)


def upload(store, aid, path, meta, mime, total, progress=lambda n: None, over=None, last=lambda: None) -> dict:
    """Sends a file up in pieces, asking Google where to go on from if the line drops.
    With `over`, it takes the place of that file's contents, and `last` is called just
    before the piece that makes it so."""
    first = ask(store, aid, UPLOAD + (f"/{urllib.parse.quote(over, safe='')}" if over else "") + "?" + urllib.parse.urlencode({"uploadType": "resumable", "fields": FIELDS}), "PATCH" if over else "POST", meta,
                {"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(total)}, raw=True)
    with first:
        to = first.headers["Location"]
    at, misses = 0, 0
    with open(str(path), "rb") as fh:
        while True:
            fh.seek(at)
            piece = fh.read(min(UP_CHUNK, total - at)) if not misses else b""
            if piece and at + len(piece) == total:
                last()
            rng = f"bytes {at}-{at + len(piece) - 1}/{total}" if piece else f"bytes */{total}"
            try:
                return _read(_open(urllib.request.Request(to, data=piece, method="PUT", headers={"Content-Range": rng, "Content-Type": mime}), timeout=180))
            except GoogleError as e:
                status = getattr(e, "status", 0)
                if status == 308:
                    m = re.match(r"bytes=0-(\d+)", e.headers.get("Range") or "")
                    was, at, misses = at, int(m.group(1)) + 1 if m else 0, 0
                    if at > was:
                        progress(at)
                elif (isinstance(e, Offline) or status >= 500 or status == 429) and misses < TRIES:
                    misses += 1
                    nap(min(2 ** misses, 30))
                else:
                    raise
