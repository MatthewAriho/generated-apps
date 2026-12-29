import json
import os
import sys
import time
import urllib.parse
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import main  # noqa: E402
from core import drive, google, move, notify, push, words  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pretend import Google  # noqa: E402

MB = 1024 * 1024
ME = {"Tailscale-User-Login": "owner@example.com", "Sec-Fetch-Site": "same-origin", "Origin": "https://nas.example:8443"}


@pytest.fixture
def g(monkeypatch):
    with Google() as pretend:
        pretend.use(google, monkeypatch)
        pretend.person("me")
        yield pretend


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = Store(tmp_path / "data")
    (tmp_path / "Attic").mkdir()
    monkeypatch.setenv("ATTIC_ARCHIVE_DIR", str(tmp_path / "Attic"))
    monkeypatch.setenv("ATTIC_KEY", "secretkey")
    monkeypatch.setenv("ATTIC_OWNER", "Owner@example.com")
    monkeypatch.setattr(main, "_store", s)
    # Reading in the background would make every test a race.
    monkeypatch.setattr(main, "_read_soon", lambda aid: drive.scan(s, aid))
    s.put("google_client", {"id": "x.apps.googleusercontent.com", "secret": "the-client-secret"})
    return s


class Web:
    def __init__(self):
        self.c = TestClient(main.app, base_url="https://nas.example:8443")

    def __call__(self, method, path, ok=True, headers=None, **body):
        r = self.c.request(method, "/secretkey" + path, json=body if method != "GET" else None, headers=ME if headers is None else headers, follow_redirects=False)
        assert (r.status_code < 400) == ok, (r.status_code, r.text)
        return r.json() if "json" in r.headers.get("content-type", "") else r


@pytest.fixture
def web(store):
    return Web()


def connect(g, web, who="me"):
    url = web("POST", "/api/google/begin", paste=False)["url"]
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert q["access_type"] == "offline" and q["redirect_uri"] == "https://nas.example:8443/attic/api/google/back"
    g.codes["code-" + who] = who
    r = web("GET", f"/api/google/back?code=code-{who}&state={q['state']}")
    assert r.headers["location"] == "/attic/#connected", web("GET", "/api/google/problem")
    return "id-" + who


@pytest.fixture
def me(g, web):
    return connect(g, web)


def pick(aid, *fids):
    return [{"account": aid, "id": f} for f in fids]


def moved(web, store, aid, *fids):
    """Asks, says yes, and does it."""
    job = web("POST", "/api/ask/move", files=pick(aid, *fids))
    web("POST", f"/api/jobs/{job['id']}/approve")
    move.work(store)
    return web("GET", f"/api/jobs/{job['id']}")


def saved():
    return sorted(str(p.relative_to(move.root())) for p in move.root().rglob("*") if p.is_file())


# ── who gets in ──
def test_only_the_owner_gets_in(store):
    c = TestClient(main.app, base_url="https://nas.example:8443")

    def ask(path="/secretkey/api/home", method="GET", **change):
        return c.request(method, path, headers={k: v for k, v in {**ME, **change}.items() if v is not None}, json={} if method == "POST" else None).status_code
    assert ask() == 200 and ask("/secretkey/") == 200 and ask("/secretkey") == 200
    assert ask("/api/health") == 200
    for path in ("/api/home", "/", "/attic/api/home", "/wrong/api/home", "/secretkey2/api/home", "//api/home", "/static/app.js"):
        assert ask(path) == 403, path
    who = "Tailscale-User-Login"
    assert ask(**{who: None}) == ask(**{who: ""}) == ask(**{who: "other@example.com"}) == ask(**{"Tailscale-Funnel-Request": "?1"}) == 403


def test_nobody_gets_in_when_it_is_not_set_up(store, monkeypatch):
    c = TestClient(main.app)
    monkeypatch.setenv("ATTIC_OWNER", "")
    assert c.get("/secretkey/api/home", headers={**ME, "Tailscale-User-Login": ""}).status_code == 403
    monkeypatch.setenv("ATTIC_OWNER", "owner@example.com")
    monkeypatch.setenv("ATTIC_KEY", "")
    assert c.get("//api/home", headers=ME).status_code == 403 and c.get("/api/home", headers=ME).status_code == 403


def test_other_sites_cannot_use_your_browser(store):
    c = TestClient(main.app, base_url="https://nas.example:8443")
    login = {"Tailscale-User-Login": "owner@example.com"}
    # Your public apps are on the same machine's name: "same-site", another port.
    for site, origin in (("same-site", "https://nas.example"), ("cross-site", "https://evil.example"), (None, "https://evil.example"), (None, "null"), (None, None)):
        h = {**login, **({"Sec-Fetch-Site": site} if site else {}), **({"Origin": origin} if origin else {})}
        assert c.post("/secretkey/api/look", headers=h).status_code == 403, h
    assert c.get("/secretkey/api/home", headers={**login, "Sec-Fetch-Site": "same-site"}).status_code == 403
    assert c.get("/secretkey/api/archive/1/file", headers={**login, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}).status_code == 403
    # Following a link to it is fine, and so is coming back from Google.
    assert c.get("/secretkey/", headers={**login, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}).status_code == 200
    assert c.get("/secretkey/api/google/back?state=x", headers={**login, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}, follow_redirects=False).status_code == 303


# ── connecting ──
def test_connecting_and_reading(g, web, me):
    a, = web("GET", "/api/home")["accounts"]
    assert (a["email"], a["name"], a["said"]) == ("me@example.com", "me", "0 bytes of 15 GB")
    connect(g, web)  # again: the same account, not a second one
    assert len(web("GET", "/api/home")["accounts"]) == 1


def test_a_sign_in_that_was_not_started_here_is_refused(g, web, store):
    g.codes["c"] = "me"
    assert web("GET", "/api/google/back?code=c&state=made-up").headers["location"] == "/attic/#not-connected"
    url = web("POST", "/api/google/begin", paste=True)["url"]
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert q["redirect_uri"].startswith("http://localhost:8330/")
    back = f"http://localhost:8330/attic/api/google/back?state={q['state']}&code=c&scope=x"
    web("POST", "/api/google/paste", address=back)
    assert len(store.accounts()) == 1
    web("POST", "/api/google/paste", ok=False, address=back)  # once only
    web("POST", "/api/google/paste", ok=False, address="hello")


def test_the_drive_box_left_unticked(g, web, store):
    g.on("scope", lambda g, f: "openid")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(web("POST", "/api/google/begin")["url"]).query))
    g.codes["c"] = "me"
    web("GET", f"/api/google/back?code=c&state={q['state']}")
    assert "ticked" in web("GET", "/api/google/problem")["said"] and not store.accounts()


def test_signed_out_says_so_and_connecting_again_mends_it(g, web, store, me):
    g.out.add("me")
    store.run("UPDATE accounts SET until = 0")
    with pytest.raises(google.SignedOut):
        drive.scan(store, me)
    n = web("GET", "/api/home")["needs"]
    assert n[0]["title"] == "Connect me again" and not n[0]["later"]
    g.out.clear()
    connect(g, web)
    assert web("GET", "/api/home")["needs"] == []


def test_keys_never_leave_the_server(g, web, me):
    for path in ("/api/home", "/api/settings", "/api/review", "/api/files", "/api/jobs"):
        said = json.dumps(web("GET", path))
        assert not any(x in said for x in ("lasting-", "key-me", "the-client-secret", "secretkey")), path


# ── pointing out ──
def test_what_the_rules_point_to(g, web, store, me):
    old, new = "2020-01-01T00:00:00.000Z", datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z")
    big = dict(size=300 * MB, mime="video/mp4")
    g.add("me", "Old.mp4", **big, when=old)
    g.add("me", "Small.mp4", size=5 * MB, mime="video/mp4", when=old)
    g.add("me", "Watched lately.mp4", **big, when=old, viewed=new)
    g.add("me", "Put in lately.mp4", **big, when=old, created=new)
    g.add("me", "Shared.mp4", **big, when=old, shared=["Sam"])
    g.add("me", "Notes", mime="application/vnd.google-apps.document", when=old)
    g.add("me", "Gone.mp4", **big, when=old, trashed=True)
    g.add("me", "Scan.PDF", size=2 * MB, when=old)
    g.add("me", "Free.pdf", b"", when=old)
    drive.scan(store, me)
    assert [f["name"] for f in drive.pointed_out(store)] == ["Old.mp4", "Scan.PDF"]
    cards = web("GET", "/api/review")["rules"]
    assert [(r["name"], r["files"], r["size"]) for r in cards] == [("Big videos", "1 file", "300 MB"), ("Old documents", "1 file", "2 MB"), ("Old archives", "0 files", "0 bytes")]
    assert cards[0]["about"] == "Video over 100 MB, not opened for a year"
    shared = web("GET", "/api/files?view=shared")
    assert [f["sub"] for f in shared["files"]] == ["me, changed Jan 2020, shared with Sam"]
    everything = web("GET", "/api/files")
    assert everything["docs"] == 1 and {f["name"] for f in everything["files"]} == {"Old.mp4", "Small.mp4", "Watched lately.mp4", "Put in lately.mp4", "Scan.PDF", "Free.pdf"}
    assert [f["name"] for f in web("GET", "/api/files?q=_ld")["files"]] == [] and len(web("GET", "/api/files?kind=video&mb=100")["files"]) == 3


def test_rules_and_not_now(g, web, store, me):
    f = g.add("me", "Song.flac", size=50 * MB)
    g.add("me", "Song 2.flac", size=60 * MB)
    drive.scan(store, me)
    web("POST", "/api/rules", ok=False, name="All", kinds=[])
    rid = web("POST", "/api/rules", name="Music", kinds=["audio", "nonsense"], mb=10, days=365, accounts=["someone else"])["id"]
    assert rid == 4 and web("GET", f"/api/rules/{rid}")["total"] == "2 files, 110 MB"
    web("POST", "/api/later", keys=[f"file:{me}:{f}"], days=90)
    assert web("GET", f"/api/rules/{rid}")["total"] == "1 file, 60 MB"
    web("POST", "/api/later", keys=[f"rule:{rid}"], days=30)
    assert drive.pointed_out(store) == [] and web("GET", "/api/home")["needs"] == []
    web("POST", "/api/later", keys=[f"rule:{rid}"], days=0)
    assert len(drive.pointed_out(store)) == 1
    web("DELETE", f"/api/rules/{rid}")
    assert web("POST", "/api/rules", kinds=["audio"])["id"] == 5  # an old "not now" can't land on a new rule


def test_boxes_add_up():
    gb = 1024 ** 3
    for used, d, trash, go, limit in ((91, 56, 4, 24, 100), (14.1, 10.2, .6, 5.9, 15), (6.2, 3.1, 0, 1.2, 15), (0, 0, 0, 0, 15), (.01, .01, 0, 0, 15), (20, 20, 0, 1, 15)):
        a = {"limit": limit * gb, "used": used * gb, "drive": d * gb, "trash": trash * gb}
        b = drive.boxes(a, go * gb)
        assert all(n >= 0 for n in b.values()) and sum(b.values()) == min(20, max(round(used / limit * 20), 1 if used else 0)), b
    assert drive.boxes({"limit": None, "used": 5, "drive": 1, "trash": 0}, 0) == {}


# ── moving: permission ──
def test_rules_and_looking_move_nothing(g, web, store, me):
    g.add("me", "Old.mp4", size=300 * MB, mime="video/mp4")
    drive.scan(store, me)
    g.calls.clear()
    for path in ("/api/home", "/api/review", "/api/rules/1", "/api/files", "/api/duplicates", "/api/settings", "/api/jobs"):
        web("GET", path)
    notify.look(store, datetime(2026, 12, 27, 12))
    drive.scan(store, me)
    assert not move.work(store)
    assert {m for m, _, _ in g.calls} == {"GET"} and not any(q.get("alt") for _, _, q in g.calls) and saved() == []


def test_asking_is_not_a_yes(g, web, store, me):
    f = g.add("me", "a.zip", b"abc" * 1000)
    drive.scan(store, me)
    job = web("POST", "/api/ask/move", files=pick(me, f))
    assert (job["files"], job["state"]) == ("1 file", "asked")
    assert not move.work(store) and saved() == [] and not g.files[f]["trashed"]
    web("POST", f"/api/jobs/{job['id']}/cancel")
    web("POST", f"/api/jobs/{job['id']}/approve", ok=False)
    # A question from an hour ago is too old for a yes.
    job = web("POST", "/api/ask/move", files=pick(me, f))
    store.run("UPDATE jobs SET asked = asked - 3700")
    web("POST", f"/api/jobs/{job['id']}/approve", ok=False)
    assert not move.work(store)


def test_the_yes_is_only_for_the_files_that_were_shown(g, web, store, me):
    a, b = g.add("me", "a.zip", b"a" * 5000), g.add("me", "b.zip", b"b" * 5000)
    drive.scan(store, me)
    job = web("POST", "/api/ask/move", files=pick(me, a))
    web("POST", f"/api/jobs/{job['id']}/approve")
    web("POST", f"/api/jobs/{job['id']}/approve", ok=False)  # not twice
    g.add("me", "found later.zip", b"c" * 5000)
    drive.scan(store, me)
    move.work(store)
    assert [f["name"] for f in g.files.values() if f["trashed"]] == ["a.zip"] and not g.files[b]["trashed"]


@pytest.mark.parametrize("change, why", [
    (lambda g, f: g.change(f, b"new"), "changed"), (lambda g, f: g.files[f].update(name="b.zip"), "changed"), (lambda g, f: g.files[f].update(shared=["Sam"]), "shared"),
    (lambda g, f: g.files[f].update(trashed=True), "already"), (lambda g, f: g.files.pop(f), "any more")])
def test_a_file_that_changed_after_the_yes_is_left_alone(g, web, store, me, change, why):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    job = web("POST", "/api/ask/move", files=pick(me, f))
    web("POST", f"/api/jobs/{job['id']}/approve")
    change(g, f)
    move.work(store)
    job = web("GET", f"/api/jobs/{job['id']}")
    assert job["items"][0]["state"] == "left" and why in job["items"][0]["sub"] and saved() == []
    assert not any(m == "PATCH" for m, _, _ in g.calls)


# ── moving: the copy ──
def test_moving(g, web, store, me):
    top = g.folder("me", "Trips")
    sub = g.folder("me", "Rome: 2019/spring", top)
    f = g.add("me", "Clip.mp4", os.urandom(3 * MB + 7), "video/mp4", parent=sub, when="2019-04-02T09:00:00.000Z")
    drive.scan(store, me)
    job = moved(web, store, me, f)
    assert (job["state"], job["items"][0]["sub"]) == ("done", "Moved and checked")
    assert saved() == ["me@example.com/Trips/Rome_ 2019_spring/Clip.mp4"]
    p = move.root() / saved()[0]
    assert p.read_bytes() == g.files[f]["data"] and datetime.utcfromtimestamp(p.stat().st_mtime).year == 2019
    assert g.files[f]["trashed"]
    a, = web("GET", "/api/archive")["files"]
    assert a["here"] and a["original"].startswith("In Drive’s trash until")
    assert web("GET", f"/api/archive/{a['id']}/file").content == g.files[f]["data"]
    assert web("GET", "/api/files")["files"] == []
    assert [n["key"] for n in web("GET", "/api/home")["needs"]] == ["copy"]


def test_the_copy_is_checked_before_the_original_goes(g, web, store, me):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    g.on("download", lambda g, f: {"data": b"b" * 5000})
    job = moved(web, store, me, f)
    assert job["items"][0]["state"] == "left" and "didn’t match" in job["items"][0]["sub"] and not g.files[f]["trashed"] and saved() == []


def test_a_line_that_drops_goes_on_from_there(g, web, store, me):
    data = os.urandom(2 * MB)
    f = g.add("me", "a.zip", data)
    drive.scan(store, me)
    cuts = [700_000, 1_500_000]
    g.on("download", lambda g, f: {"cut": cuts.pop(0)} if cuts else {})
    assert moved(web, store, me, f)["state"] == "done"
    assert (move.root() / saved()[0]).read_bytes() == data
    assert sum(1 for _, _, q in g.calls if q.get("alt")) == 3


def test_google_out_of_reach_stops_and_the_same_yes_goes_on(g, web, store, me):
    data = os.urandom(MB)
    f = g.add("me", "a.zip", data)
    drive.scan(store, me)
    g.on("download", lambda g, f: {"cut": 300_000})
    job = moved(web, store, me, f)
    assert job["state"] == "stopped" and "couldn’t be reached" in job["problem"] and not g.files[f]["trashed"]
    assert web("GET", "/api/home")["needs"][0]["title"] == "A move stopped"
    g.hooks.clear()
    web("POST", f"/api/jobs/{job['id']}/continue")
    g.calls.clear()
    move.work(store)
    assert g.files[f]["trashed"] and (move.root() / saved()[0]).read_bytes() == data


def test_restarting_in_the_middle(g, web, store, me):
    """The app died after copying: it carries on, and doesn't copy twice."""
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)

    class Dead(BaseException):
        pass

    def die(*a):
        raise Dead
    real = google.set_trashed
    google.set_trashed = die
    try:
        with pytest.raises(Dead):
            moved(web, store, me, f)
    finally:
        google.set_trashed = real
    assert not g.files[f]["trashed"] and len(saved()) == 1
    g.calls.clear()
    assert move.work(store)
    assert g.files[f]["trashed"] and len(saved()) == 1 and not any(q.get("alt") for _, _, q in g.calls)


def test_the_power_going_just_after_the_original_went(g, web, store, me, monkeypatch):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)

    class Dead(BaseException):
        pass
    real = google.set_trashed

    def trash_then_die(*a):
        real(*a)
        raise Dead
    with monkeypatch.context() as m:
        m.setattr(google, "set_trashed", trash_then_die)
        with pytest.raises(Dead):
            moved(web, store, me, f)
    move.work(store)
    assert web("GET", "/api/jobs/1")["items"][0]["state"] == "done" and g.files[f]["trashed"]
    assert web("GET", "/api/archive")["files"][0]["original"].startswith("In Drive’s trash until")


def test_a_newer_version_in_the_trash_is_not_called_copied(g, web, store, me):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    moved(web, store, me, f)
    g.change(f, b"newer work")
    assert web("POST", "/api/ask/empty", account=me)["ours"] == 0


@pytest.mark.parametrize("when", ["download", "before trash"])
def test_changed_while_it_was_being_moved(g, web, store, me, when):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    g.on(when, lambda g, x: g.change(x["id"], b"newer work") if x["data"] != b"newer work" else None)
    job = moved(web, store, me, f)
    assert job["items"][0]["state"] == "left" and not g.files[f]["trashed"] and g.files[f]["data"] == b"newer work"
    assert "hanged" in job["items"][0]["sub"] and not list(move.parts().iterdir())


def test_a_full_nas(g, web, store, me, monkeypatch):
    a, b = g.add("me", "a.zip", b"a" * 5000), g.add("me", "b.zip", b"b" * 4000)
    drive.scan(store, me)
    monkeypatch.setattr(move.shutil, "disk_usage", lambda p: type("U", (), {"free": move.SPARE + 100}))
    job = moved(web, store, me, a, b)
    assert job["state"] == "stopped" and "nearly full" in job["problem"] and not g.files[a]["trashed"] and not g.files[b]["trashed"]


def test_no_folder_on_the_nas(g, web, store, me, monkeypatch):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    job = web("POST", "/api/ask/move", files=pick(me, f))
    web("POST", f"/api/jobs/{job['id']}/approve")
    gone = move.root().with_name("not there")
    monkeypatch.setenv("ATTIC_ARCHIVE_DIR", str(gone))
    move.work(store)
    assert web("GET", f"/api/jobs/{job['id']}")["state"] == "stopped" and not gone.exists() and not g.files[f]["trashed"]
    web("POST", "/api/ask/move", ok=False, files=pick(me, f))


def test_signed_out_in_the_middle(g, web, store, me):
    a, b = g.add("me", "a.zip", b"a" * 5000), g.add("me", "b.zip", b"b" * 4000)
    drive.scan(store, me)
    g.on("before trash", lambda g, f: g.out.add("me"))
    job = moved(web, store, me, a, b)
    assert job["state"] == "stopped" and "signed this account out" in job["problem"] and not g.files[b]["trashed"]
    g.out.clear()
    g.hooks.clear()
    connect(g, web)
    web("POST", f"/api/jobs/{job['id']}/continue")
    move.work(store)
    assert g.files[a]["trashed"] and g.files[b]["trashed"] and len(saved()) == 2


def test_google_being_busy_is_waited_out(g, web, store, me):
    f = g.add("me", "a.zip", b"a" * 5000)
    n = [0]

    def busy(g, path):
        n[0] += 1
        return (403, "userRateLimitExceeded") if n[0] % 3 == 1 else (503, "backendError") if n[0] % 3 == 2 else None
    g.on("any", busy)
    drive.scan(store, me)
    assert moved(web, store, me, f)["state"] == "done"


def test_one_that_google_refuses_does_not_stop_the_rest(g, web, store, me):
    a, b = g.add("me", "a.zip", b"a" * 5000), g.add("me", "b.zip", b"b" * 4000)
    drive.scan(store, me)
    g.on("download", lambda g, f: {"no": (403, "cannotDownloadAbusiveFile")} if f["id"] == a else {})
    job = moved(web, store, me, a, b)
    assert job["state"] == "done" and (job["done"], job["left"]) == (1, 1) and "harmful" in job["items"][0]["sub"] and not g.files[a]["trashed"]


def test_stopping_after_this_file(g, web, store, me):
    a, b = g.add("me", "a.zip", b"a" * 5000), g.add("me", "b.zip", b"b" * 4000)
    drive.scan(store, me)
    job = web("POST", "/api/ask/move", files=pick(me, a, b))
    web("POST", f"/api/jobs/{job['id']}/approve")
    g.on("before trash", lambda g, f: move.stop(store, job["id"]))
    move.work(store)
    job = web("GET", f"/api/jobs/{job['id']}")
    assert job["state"] == "ended" and g.files[a]["trashed"] and not g.files[b]["trashed"]


def test_names(g, web, store, me):
    names = ["same.txt", "same.txt", "Same.TXT", "../../etc/passwd", "..", ".hidden", "a/b\\c.txt", "nul\x00.txt", "é" * 200 + ".mp4", "@eaDir", "  .  ", "CON?.txt", "no ending"]
    fids = [g.add("me", n, f"{i}".encode() * 50) for i, n in enumerate(names)]
    bad = g.folder("me", "../..")
    fids.append(g.add("me", "deep.txt", b"deep", parent=bad))
    drive.scan(store, me)
    job = moved(web, store, me, *fids)
    assert (job["done"], job["left"]) == (len(fids), 0)
    got = saved()
    assert len(got) == len(fids) and all(p.startswith("me@example.com/") and ".." not in p.split("/") and len(p.split("/")[-1].encode()) <= 143 for p in got)
    assert {"me@example.com/same.txt", "me@example.com/same (2).txt", "me@example.com/Same (3).TXT"} <= set(got)
    for a in store.rows("SELECT * FROM archive"):
        assert (move.root() / a["place"]).read_bytes() == g.files[a["file"]]["data"]


# ── the other things that need a yes ──
def test_duplicates(g, web, store, me):
    g.person("two")
    two = connect(g, web, "two")
    a, b, c = g.add("me", "x.pdf", b"same" * 99, when="2021-01-01T00:00:00.000Z"), g.add("two", "x copy.pdf", b"same" * 99), g.add("me", "y.pdf", b"else" * 99)
    drive.scan(store, me)
    drive.scan(store, two)
    group, = web("GET", "/api/duplicates")["groups"]
    assert [f["id"] for f in group["files"]] == [a, b]
    keep = pick(me, a)[0]
    web("POST", "/api/ask/duplicates", ok=False, keep=keep, files=pick(me, c))
    web("POST", "/api/ask/duplicates", ok=False, keep=keep, files=pick(me, a))
    job = web("POST", "/api/ask/duplicates", keep=keep, files=pick(two, b))
    assert not g.files[b]["trashed"]
    web("POST", f"/api/jobs/{job['id']}/approve")
    g.files[a]["trashed"] = True  # the one to keep went away in between
    move.work(store)
    assert not g.files[b]["trashed"]
    g.files[a]["trashed"] = False
    job = web("POST", "/api/ask/duplicates", keep=keep, files=pick(two, b))
    web("POST", f"/api/jobs/{job['id']}/approve")
    move.work(store)
    assert g.files[b]["trashed"] and not g.files[a]["trashed"]


def test_emptying_the_trash_deletes_only_what_was_shown(g, web, store, me):
    f = g.add("me", "a.zip", b"a" * 5000)
    mine = g.add("me", "mine.txt", b"x", trashed=True)
    folder = g.folder("me", "Old things")
    inside = g.add("me", "inside.txt", b"y", parent=folder)
    g.files[folder]["trashed"] = True
    drive.scan(store, me)
    moved(web, store, me, f)
    job = web("POST", "/api/ask/empty", account=me)
    assert (job["count"], job["ours"]) == (4, 1)
    late = g.add("me", "late.txt", b"z", trashed=True)
    web("POST", f"/api/jobs/{job['id']}/approve")
    move.work(store)
    assert set(g.files) == {late} and not {f, mine, folder, inside} & set(g.files)
    assert "/drive/v3/files/trash" not in [p for _, p, _ in g.calls]
    assert web("GET", "/api/archive")["files"][0]["original"] == "Deleted from Drive"


def test_the_trash_is_not_emptied_if_the_nas_copy_is_missing(g, web, store, me):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    moved(web, store, me, f)
    copy = move.root() / saved()[0]
    job = web("POST", "/api/ask/empty", account=me)
    web("POST", f"/api/jobs/{job['id']}/approve")
    copy.unlink()  # after the yes
    move.work(store)
    assert f in g.files
    assert "aren’t" in web("POST", "/api/ask/empty", ok=False, account=me)["detail"] or "isn’t" in web("POST", "/api/ask/empty", ok=False, account=me)["detail"]


# ── putting back ──
def back(web, store, aid):
    a = web("GET", "/api/archive")["files"][0]
    job = web("POST", "/api/ask/back", archive=a["id"], account=aid)
    web("POST", f"/api/jobs/{job['id']}/approve")
    move.work(store)
    return web("GET", f"/api/jobs/{job['id']}")


def test_putting_back_from_the_trash_keeps_the_same_file(g, web, store, me):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    moved(web, store, me, f)
    assert "trash" in back(web, store, me)["items"][0]["sub"] and not g.files[f]["trashed"] and len(g.files) == 1
    assert web("GET", "/api/archive")["files"][0]["original"] == "It’s in Drive, in me"
    assert moved(web, store, me, f)["state"] == "done" and len(saved()) == 1  # and away again, without a second copy


def test_putting_back_after_it_was_deleted(g, web, store, me, monkeypatch):
    monkeypatch.setattr(google, "UP_CHUNK", 256 * 1024)
    folder, data = g.folder("me", "Work"), os.urandom(MB + 9)
    f = g.add("me", "a.zip", data, parent=folder)
    drive.scan(store, me)
    moved(web, store, me, f)
    del g.files[f]
    drive.scan(store, me)
    drops = [1, 1]
    g.on("upload", lambda g, u: "drop" if drops and len(u["data"]) and drops.pop() else None)
    assert back(web, store, me)["state"] == "done"
    new, = [x for x in g.files.values() if x["name"] == "a.zip"]
    assert new["data"] == data and new["parent"] == folder and len(saved()) == 1


def test_putting_back_into_another_account(g, web, store, me):
    g.person("two")
    two = connect(g, web, "two")
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    moved(web, store, me, f)
    g.on("upload", lambda g, u: "spoil")
    assert back(web, store, two)["items"][0]["state"] == "left"
    assert [x for x in g.files.values() if x["who"] == "two"][0]["trashed"] and len(saved()) == 1
    g.hooks.clear()
    assert back(web, store, two)["items"][0]["state"] == "done" and g.files[f]["trashed"]


# ── opening ──
def test_an_archived_web_page_is_never_run(g, web, store, me):
    f = g.add("me", "page.html", b"<script>1</script>", "text/html")
    drive.scan(store, me)
    moved(web, store, me, f)
    r = web("GET", "/api/archive/1/file")
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["content-disposition"].startswith("attachment") and "sandbox" in r.headers["content-security-policy"]


# ── notifications ──
def notices(store):
    return [r["title"] for r in store.rows("SELECT * FROM notices WHERE title != '' ORDER BY made, rowid")]


def test_notifications_once_each(g, web, store, me):
    g.add("me", "Old.mp4", size=300 * MB, mime="video/mp4")
    g.limit["me"], g.extra["me"] = 1000 * MB, 550 * MB
    drive.scan(store, me)
    sat, sun = datetime(2026, 12, 26, 12), datetime(2026, 12, 27, 12)
    notify.look(store, sat)
    assert notices(store) == ["me is 85% full"]
    for _ in range(3):
        notify.look(store, sun)
    assert notices(store) == ["me is 85% full", "1 file is ready to review"]
    g.extra["me"] = 650 * MB
    drive.scan(store, me)
    notify.look(store, sun)
    notify.look(store, sun + timedelta(hours=1))
    assert notices(store)[2:] == ["me is 95% full"]
    g.extra["me"] = 0
    drive.scan(store, me)
    notify.look(store, sat)
    g.extra["me"] = 650 * MB  # emptied, then filled again: straight past 80 and 90 is one
    drive.scan(store, me)
    notify.look(store, sat)
    assert notices(store) == ["1 file is ready to review", "me is 95% full"]


def test_filling_up_within_a_month(g, web, store, me):
    g.limit["me"], g.extra["me"] = 1000 * MB, 700 * MB
    drive.scan(store, me)
    for n in range(1, 15):
        store.run("INSERT INTO usage VALUES (?, ?, ?)", me, (date.today() - timedelta(days=n)).isoformat(), (700 - 20 * n) * MB)
    notify.look(store, datetime(2026, 12, 26, 12))
    assert notices(store) == ["me could be full in about 15 days"]


def test_about_to_be_deleted_for_good(g, web, store, me):
    fids = [g.add("me", f"{n}.zip", n.encode() * 5000) for n in "ab"]
    drive.scan(store, me)
    moved(web, store, me, *fids)
    notify.look(store, datetime(2026, 12, 26, 12))
    assert notices(store) == []
    store.run("UPDATE archive SET trashed = trashed - ?", 27.5 * 86400)
    for _ in range(2):
        notify.look(store, datetime(2026, 12, 26, 12))
    assert notices(store) == ["2 files about to be deleted for good"]
    (move.root() / saved()[0]).unlink()
    assert "missing" in [n for n in web("GET", "/api/home")["needs"] if n["key"] == "gone"][0]["sub"]


def test_a_finished_move_and_switches(g, web, store, me):
    f, h = g.add("me", "a.zip", b"a" * 5000), g.add("me", "b.zip", b"b" * 5000)
    drive.scan(store, me)
    for fid, on in ((f, True), (h, False)):
        web("POST", "/api/notify", on={"done": on, "junk": True}, quiet={"from": "21:30", "until": "nonsense"})
        job = web("POST", "/api/ask/move", files=pick(me, fid))
        web("POST", f"/api/jobs/{job['id']}/approve")
        move.work(store, lambda j: notify.finished(store, j))
    assert notices(store) == ["1 file moved to the NAS"]
    assert web("GET", "/api/settings")["notify"]["quiet"] == {"from": "21:30", "until": "08:00"}


def test_quiet_hours_hold_them_until_morning(store, monkeypatch):
    sent = []
    monkeypatch.setattr(push, "send", lambda s, m: sent.append(m["title"]) or 1)
    store.run("INSERT INTO phones VALUES ('e', 'p', 'a', 0)")
    notify.add(store, "k", "done", "Hello", "", "home")
    for h, m in ((22, 0), (23, 59), (0, 0), (7, 59)):
        assert notify.deliver(store, datetime(2026, 1, 1, h, m)) == 0
    assert notify.deliver(store, datetime(2026, 1, 1, 8, 0)) == 1 and notify.deliver(store, datetime(2026, 1, 1, 9)) == 0 and sent == ["Hello"]


def test_a_phone_can_read_what_is_sent():
    """The worked example in RFC 8291, Appendix A."""
    from cryptography.hazmat.primitives.asymmetric import ec
    mine = ec.derive_private_key(int.from_bytes(push.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), push.CURVE)
    got = push.encrypt(b"When I grow up, I want to be a watermelon", push.unb64("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
                       push.unb64("BTBZMqHH6r4Tts7J_aSIgg"), mine, push.unb64("DGv6ra1nlYgDCS1FRnbzlw"))
    assert push.b64(got) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
                             "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_only_real_push_services(web):
    keys = {"p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", "auth": "BTBZMqHH6r4Tts7J_aSIgg"}
    for bad in ("http://fcm.googleapis.com/x", "https://localhost/x", "https://evilfcm.googleapis.com.example/x", "https://notfcm.googleapis.com.evil/x", "https://fcm.googleapis.com:8443/x"):
        web("POST", "/api/push", ok=False, endpoint=bad, keys=keys)
    web("POST", "/api/push", endpoint="https://fcm.googleapis.com/fcm/send/x", keys=keys)
    web("POST", "/api/push", ok=False, endpoint="https://fcm.googleapis.com/fcm/send/x", keys={"p256dh": "AAAA", "auth": "x"})


def test_words():
    gb = 1024 ** 3
    assert [words.size(n) for n in (0, 1, 900, 2048, 740 * MB, 1023.9 * MB, 1.9 * gb, 15 * gb, 186.4 * gb, 2.5 * 1024 * gb)] == ["0 bytes", "1 byte", "900 bytes", "2 KB", "740 MB", "1 GB", "1.9 GB", "15 GB", "186 GB", "2.5 TB"]


def test_disconnecting_keeps_the_archive(g, web, store, me):
    f = g.add("me", "a.zip", b"a" * 5000)
    drive.scan(store, me)
    moved(web, store, me, f)
    web("DELETE", f"/api/accounts/{me}")
    assert store.accounts() == [] and web("GET", "/api/archive")["files"][0]["sub"].startswith("An account you disconnected") and len(saved()) == 1
    store.backup()
    assert len(list((store.path.parent / "backups").iterdir())) == 1


def test_a_phone_with_the_old_version_gets_the_new_one(web, monkeypatch, tmp_path):
    """Un-hashed files need an address that changes with their contents, or a phone runs old code in a new page."""
    import re
    import shutil
    folder = tmp_path / "static"
    shutil.copytree(main._STATIC, folder)
    monkeypatch.setattr(main, "_STATIC", folder)
    old = web("GET", "/")
    assert "no-cache" in old.headers["cache-control"] and not re.search(r'static/[^"]*\.(?:js|css)"', old.text)
    (folder / "app.js").write_text("new")
    assert web("GET", "/").text != old.text
    monkeypatch.setenv("ATTIC_BUILD", "123")
    assert 'BUILD_ID = "123"' in web("GET", "/sw.js").text
