"""A pretend Google, over real HTTP, that can be told to misbehave.

    with Google() as g:  g.add("me", "Clip.mp4", b"...")  g.on("download", lambda g, f: ...)
"""
import hashlib
import json
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FOLDER = "application/vnd.google-apps.folder"
SCOPE = "https://www.googleapis.com/auth/drive"


class Google:
    def __init__(self):
        self.files, self.calls, self.people, self.codes, self.uploads = {}, [], {}, {}, {}
        self.out, self.hooks, self.n = set(), {}, 0
        self.limit = {}
        self.extra = {}   # Photos and Gmail
        google = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                try:
                    google.answer(self)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            do_POST = do_PATCH = do_PUT = do_DELETE = do_GET
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def __exit__(self, *a):
        self.server.shutdown()
        self.server.server_close()

    def use(self, google, monkeypatch=None):
        put = monkeypatch.setattr if monkeypatch else setattr
        for name, path in (("TOKEN", "/token"), ("REVOKE", "/revoke"), ("API", "/drive/v3/"), ("UPLOAD", "/upload/drive/v3/files")):
            put(google, name, self.url + path)
        put(google, "nap", lambda s: None)

    # ── what's in it ──
    def person(self, who, limit=15 * 1024 ** 3, extra=0):
        self.people[who] = f"{who}@example.com"
        self.limit[who], self.extra[who] = limit, extra

    def add(self, who, name, data=b"", mime="application/octet-stream", when="2020-05-01T10:00:00.000Z", viewed=None, parent=None, shared=(), trashed=False, size=None, created=None, fid=None):
        self.n += 1
        fid = fid or f"{who}-{self.n}"
        self.files[fid] = {"id": fid, "who": who, "name": name, "data": data, "mime": mime, "when": when, "viewed": viewed, "parent": parent, "shared": list(shared), "trashed": trashed,
                           "head": f"r{self.n}", "says": size, "created": created or when}
        return fid

    def folder(self, who, name, parent=None):
        return self.add(who, name, mime=FOLDER, parent=parent)

    def change(self, fid, data):
        self.n += 1
        self.files[fid].update(data=data, head=f"r{self.n}")

    def on(self, what, do):
        self.hooks[what] = do

    def hook(self, what, f=None):
        return self.hooks[what](self, f) if what in self.hooks else None

    def is_trashed(self, f):
        while f:
            if f["trashed"]:
                return True
            f = self.files.get(f["parent"])
        return False

    def show(self, f):
        native = f["mime"].startswith("application/vnd.google-apps")
        size = f["says"] if f["says"] is not None else len(f["data"])
        out = {"id": f["id"], "name": f["name"], "mimeType": f["mime"], "modifiedTime": f["when"], "createdTime": f["created"], "ownedByMe": True, "shared": bool(f["shared"]), "trashed": self.is_trashed(f),
               "parents": [f["parent"] or "root-" + f["who"]], "capabilities": {"canTrash": True, "canDownload": True}, "quotaBytesUsed": "0" if native else str(size),
               "permissions": [{"type": "user", "role": "owner", "displayName": "Me"}] + [{"type": "user", "role": "reader", "displayName": p} for p in f["shared"]]}
        if f["viewed"]:
            out["viewedByMeTime"] = f["viewed"]
        if not native:
            out.update(size=str(size), headRevisionId=f["head"], md5Checksum=hashlib.md5(f["data"] if f["says"] is None else f["id"].encode()).hexdigest())
        return out

    def quota(self, who):
        mine = [f for f in self.files.values() if f["who"] == who]
        used = lambda fs: sum(int(self.show(f)["quotaBytesUsed"]) for f in fs)  # noqa: E731
        q = {"usageInDrive": str(used(mine)), "usageInDriveTrash": str(used(f for f in mine if self.is_trashed(f))), "usage": str(used(mine) + self.extra[who])}
        return {**q, **({"limit": str(self.limit[who])} if self.limit[who] else {})}

    # ── answering ──
    def answer(self, h):
        u = urllib.parse.urlsplit(h.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        body = h.rfile.read(int(h.headers.get("Content-Length") or 0))
        self.calls.append((h.command, u.path, q))

        def say(code, data=None, **headers):
            raw = json.dumps(data).encode() if data is not None else b""
            h.send_response(code)
            for k, v in headers.items():
                h.send_header(k.replace("_", "-"), v)
            h.send_header("Content-Length", str(len(raw)))
            h.end_headers()
            h.wfile.write(raw)

        def no(code, reason, message=None):
            say(code, {"error": {"code": code, "message": message or reason, "errors": [{"reason": reason}]}})

        if u.path == "/token":
            f = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
            if f.get("client_secret") != "the-client-secret":
                return say(401, {"error": "invalid_client"})
            if f["grant_type"] == "authorization_code":
                who = self.codes.pop(f["code"], None)
                if not who:
                    return say(400, {"error": "invalid_grant", "error_description": "Bad Request"})
                return say(200, {"access_token": f"key-{who}", "refresh_token": f"lasting-{who}", "expires_in": 3599, "scope": self.hook("scope") or SCOPE})
            who = f["refresh_token"][8:]
            return say(400, {"error": "invalid_grant"}) if who in self.out else say(200, {"access_token": f"key-{who}", "expires_in": 3599, "scope": SCOPE})
        if u.path == "/revoke":
            return say(200, {})
        if u.path.startswith("/up/"):
            return self.receive(h, u.path[4:], body, say, no)
        who = (h.headers.get("Authorization") or "")[11:]
        if who not in self.people or who in self.out:
            return no(401, "authError")
        busy = self.hook("any", u.path)
        if busy:
            return no(*busy)
        if u.path.startswith("/upload/drive/v3/files"):
            over = urllib.parse.unquote(u.path[len("/upload/drive/v3/files/"):])
            if over and (h.command != "PATCH" or over not in self.files or self.files[over]["who"] != who):
                return no(404, "notFound")
            self.n += 1
            self.uploads[str(self.n)] = {"who": who, "meta": json.loads(body), "data": b"", "over": over, "size": int(h.headers["X-Upload-Content-Length"])}
            return say(200, {}, Location=f"{self.url}/up/{self.n}")
        path = u.path[len("/drive/v3/"):]
        if path == "about":
            return say(200, {"user": {"permissionId": "id-" + who, "emailAddress": self.people[who], "displayName": who}} if "user" in q["fields"] else {"storageQuota": self.quota(who)})
        if path == "files":
            if "in parents" in q["q"]:
                return say(200, {"files": [{"id": f["id"]} for f in self.files.values() if f["parent"] == q["q"].split("'")[1]]})
            want = "trashed = true" in q["q"]
            mine = [f for f in list(self.files.values()) if f["who"] == who and self.is_trashed(f) == want]
            at, n = int(q.get("pageToken", 0)), 3 if len(mine) < 50 else 1000  # small pages, so there's always a second
            return say(200, {"files": [self.show(f) for f in mine[at:at + n]], **({"nextPageToken": str(at + n)} if at + n < len(mine) else {})})
        f = self.files.get(urllib.parse.unquote(path[len("files/"):]))
        if not f or f["who"] != who:
            return no(404, "notFound")
        if q.get("alt") == "media":
            return self.give(h, f, no)
        if h.command == "DELETE":
            del self.files[f["id"]]
            return say(204)
        if h.command == "PATCH":
            self.hook("before trash", f)
            f["trashed"] = json.loads(body)["trashed"]
            return say(200, self.show(f))
        shown = self.show(f)
        self.hook("looked", f)
        return say(200, shown)

    def give(self, h, f, no):
        m = re.match(r"bytes=(\d+)-", h.headers.get("Range") or "")
        at = int(m.group(1)) if m else 0
        does = self.hook("download", f) or {}
        if does.get("no"):
            return no(*does["no"])
        data = does.get("data", f["data"])
        h.send_response(206 if m else 200)
        h.send_header("Content-Length", str(len(data) - at))
        h.end_headers()
        stop = does.get("cut")
        h.wfile.write(data[at:stop] if stop else data[at:])
        if stop:
            h.wfile.flush()
            h.close_connection = True
            h.connection.close()

    def receive(self, h, uid, body, say, no):
        up, m = self.uploads[uid], re.match(r"bytes (?:(\d+)-(\d+)|\*)/(\d+)", h.headers["Content-Range"])
        does = self.hook("upload", up)
        if does == "drop":  # keeps half of what came, then the line goes
            up["data"] += body[:len(body) // 2 // 4 * 4]
            h.close_connection = True
            return h.connection.close()
        if m.group(1) and int(m.group(1)) == len(up["data"]):
            up["data"] += body
        if len(up["data"]) < up["size"]:
            return say(308, None, **({"Range": f"bytes=0-{len(up['data']) - 1}"} if up["data"] else {}))
        meta = up["meta"]
        if up["over"]:  # new contents, same file: same link, same sharing
            f = self.files[up["over"]]
            self.change(f["id"], up["data"] if does != "spoil" else b"spoiled")
            f.update(name=meta.get("name", f["name"]), mime=meta.get("mimeType", f["mime"]), when=meta.get("modifiedTime") or "2026-12-01T00:00:00.000Z")
            return say(200, self.show(f))
        fid = self.add(up["who"], meta["name"], up["data"] if does != "spoil" else b"spoiled", when=meta.get("modifiedTime") or "2026-12-01T00:00:00.000Z", parent=(meta.get("parents") or [None])[0])
        return say(200, self.show(self.files[fid]))
