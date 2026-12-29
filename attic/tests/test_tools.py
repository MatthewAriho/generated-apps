"""The Tools tab, with a pretend box doing the work. The real one is in test_box.py."""
import json
import os
import threading
import time

import pytest
from .test_attic import MB, g, me, saved, store, web  # noqa: F401

import main
from core import drive, move, notify, tools


class Box:
    """Answers jobs the way tools/worker.py does. `does` can change what it says or leaves."""

    def __init__(self, store):
        self.at, self.does, self.jobs, self.off = tools.folder(store, "jobs"), {}, [], threading.Event()
        self.info = {"pictures": {"w": 40, "h": 30}, "pdf": {"pages": 3, "text": True, "limits": False}, "video": {"seconds": 840, "levels": {"little": 60, "medium": 30, "lot": None}}}
        tools.set_up(store)
        self.files = tools.folder(store, "files")
        self.alive()
        threading.Thread(target=self.loop, daemon=True).start()

    def alive(self, ago=0):
        (self.at / "alive.json").write_text(json.dumps({"at": time.time() - ago, "chip": False}))

    def loop(self):
        while not self.off.is_set():
            for lane in ("quick", "slow"):
                for d in sorted((self.at / lane).iterdir()) if (self.at / lane).is_dir() else []:
                    if (d / "job.json").exists() and not (d / "end.json").exists():
                        try:
                            self.answer(d, json.loads((d / "job.json").read_text()))
                        except FileNotFoundError:
                            pass
            time.sleep(.01)

    def answer(self, d, job):
        self.jobs.append(job)
        (d / "out").mkdir(exist_ok=True)
        end = self.does[job["do"]](d, job) if job["do"] in self.does else self.usual(d, job)
        if end is not None:
            (d / "end.part").write_text(json.dumps(end))
            os.rename(str(d / "end.part"), str(d / "end.json"))

    def usual(self, d, job):
        f = job["files"][0]
        if job["do"] == "look":
            for n in ("view.jpg", "p1.jpg", "p2.jpg", "p3.jpg"):
                (d / "out" / n).write_bytes(b"jpg")
            return {"ok": True, "info": {"locked": True} if "locked" in f["name"] else self.info.get(f["kind"], {})}
        if job["do"] == "try":
            (d / "out" / "view.jpg").write_bytes(b"jpg")
            return {"ok": True, "info": {"size": 100 - job["opt"].get("much", 50)}}
        out = []
        for n, f in enumerate(job["files"]):
            data = (self.files / f["id"]).read_bytes()
            (d / "out" / str(n)).write_bytes(data[:max(len(data) // 3, 1)])
            out.append({"file": str(n), "name": f["name"].rpartition(".")[0] + (".mp4" if f["kind"] == "video" else "." + job["opt"].get("to", f["end"])), "of": n})
        return {"ok": True, "out": out, "left": []}


@pytest.fixture
def box(store, tmp_path, monkeypatch):  # noqa: F811
    (tmp_path / "nas" / "Photos").mkdir(parents=True)
    monkeypatch.setenv("ATTIC_NAS_ROOT", str(tmp_path / "nas"))
    b = Box(store)
    yield b
    b.off.set()


def wait(web, ids, state="ready"):  # noqa: F811
    for _ in range(300):
        got = web("GET", "/api/pieces?ids=" + ",".join(ids))
        if all(f["state"] in (state, "failed") for f in got["files"]):
            assert all(f["state"] == state for f in got["files"]), got["files"]
            return got
        time.sleep(.02)
    raise AssertionError(got)


def send(web, name, data, step=tools.PIECE):  # noqa: F811
    pid = web("POST", "/api/pieces", **{"from": "phone", "name": name, "size": len(data)})["ids"][0]
    at = 0
    while at < len(data):
        at = put(web, pid, at, data[at:at + step]).json()["got"]
    return pid


def put(web, pid, at, data):  # noqa: F811
    from .test_attic import ME
    return web.c.request("PUT", f"/secretkey/api/pieces/{pid}?at={at}", content=data, headers=ME)


def do(web, store, what, ids, ok=True, **opt):  # noqa: F811
    wait(web, ids)
    c = web("POST", "/api/chores", what=what, files=ids, opt=opt)
    assert tools.work(store, nap=lambda s: time.sleep(.01))
    c = web("GET", f"/api/chores/{c['id']}")
    assert (c["state"] == "done") == ok, c
    return c


def body(web, pid):  # noqa: F811
    return web("GET", f"/api/pieces/{pid}/file?save=true").content


# ── getting files in ──
def test_from_the_phone_in_parts(web, store, box):  # noqa: F811
    data = bytes(range(256)) * 40
    pid = web("POST", "/api/pieces", **{"from": "phone", "name": "Letter.docx", "size": len(data)})["ids"][0]
    assert put(web, pid, 0, data[:4000]).json()["got"] == 4000
    assert put(web, pid, 0, data[:4000]).json()["got"] == 4000, "sent twice counts once"
    assert put(web, pid, 6000, data[6000:]).json()["got"] == 4000, "a gap is not filled in"
    assert web("GET", f"/api/pieces?ids={pid}")["files"][0]["state"] == "coming"
    assert put(web, pid, 4000, data[4000:]).json()["got"] == len(data)
    wait(web, [pid])
    assert tools.path(store, pid).read_bytes() == data
    assert put(web, pid, 0, b"x" * 50).json()["got"] == len(data) and tools.path(store, pid).read_bytes() == data
    other = web("POST", "/api/pieces", **{"from": "phone", "name": "a.pdf", "size": 10})["ids"][0]
    assert put(web, other, 0, b"x" * 11).status_code == 409
    assert put(web, other, 0, b"x" * (tools.PIECE + 1)).status_code == 413
    for bad in ({"name": "run.exe", "size": 5}, {"name": "a.pdf", "size": 0}, {"name": "a.pdf", "size": -1}, {"name": "a.pdf", "size": "9"}):
        web("POST", "/api/pieces", ok=False, **{"from": "phone", **bad})


def test_kept_as_it_is_whatever_it_is(web, store, box):  # noqa: F811
    """Sharing to the NAS as it is said a photo Attic couldn't read couldn't be saved either."""
    box.does = {"look": lambda d, j: {"ok": False, "problem": "damaged"}}
    for name in ("odd.heic", "notes.xyz"):
        pid = web("POST", "/api/pieces", **{"from": "phone", "name": name, "size": 3, "keep": True})["ids"][0]
        put(web, pid, 0, b"abc")
        wait(web, [pid])
        web("POST", f"/api/pieces/{pid}/save", to="nas", where="Photos")


def test_from_drive_is_checked(g, web, store, me, box):  # noqa: F811
    a, b = g.add("me", "Photo.jpg", b"p" * 5000), g.add("me", "Shared.pdf", b"s" * 900, shared=["Sam"])
    drive.scan(store, me)
    assert [f["name"] for f in web("GET", "/api/drive?tool=convert")["files"]] == ["Photo.jpg", "Shared.pdf"]
    assert [f["name"] for f in web("GET", "/api/drive?tool=lock")["files"]] == ["Shared.pdf"]
    once = []
    g.on("download", lambda g, f: {"cut": 1000} if not once.append(1) and len(once) < 3 else None)
    ids = web("POST", "/api/pieces", **{"from": "drive", "files": [{"account": me, "id": a}, {"account": me, "id": b}]})["ids"]
    wait(web, ids)
    assert tools.path(store, ids[0]).read_bytes() == b"p" * 5000
    g.on("download", lambda g, f: {"data": b"q" * 5000})
    pid, = web("POST", "/api/pieces", **{"from": "drive", "files": [{"account": me, "id": a}]})["ids"]
    assert "changed in Drive" in wait(web, [pid], "failed")["files"][0]["problem"]
    assert not g.files[a]["trashed"] and saved() == []


def test_the_nas_stays_inside_the_shared_folders(web, store, box, tmp_path):  # noqa: F811
    nas = tmp_path / "nas"
    (nas / "Photos/a.jpg").write_bytes(b"jpg" * 100)
    (nas / "Photos/run.sh").write_text("x")
    (nas / "homes/me/.attic").mkdir(parents=True)
    (nas / "homes/me/.attic/key.pdf").write_text("secret")
    (nas / "@eaDir").mkdir()
    (tmp_path / "outside.pdf").write_text("secret")
    (nas / "Photos/link.pdf").symlink_to(tmp_path / "outside.pdf")
    (nas / "Photos/hidden.pdf").symlink_to(nas / "homes/me/.attic/key.pdf")
    (nas / "Photos/up").symlink_to(tmp_path)
    top = web("GET", "/api/nas")
    assert [f["name"] for f in top["folders"]] == ["homes", "Photos"] and top["up"] is None and not top["write"]
    at = web("GET", "/api/nas?at=Photos&tool=smaller")
    assert "a.jpg" in [f["name"] for f in at["files"]] and "run.sh" not in [f["name"] for f in at["files"]] and at["up"] == ""
    assert web("GET", "/api/nas?at=homes/me")["folders"] == []
    for bad in ("..", "Photos/../..", "homes/me/.attic", "Photos/up", "@eaDir", "../outside.pdf"):
        web("GET", f"/api/nas?at={bad}", ok=False)
    pid, = web("POST", "/api/pieces", **{"from": "nas", "places": ["Photos/a.jpg"]})["ids"]
    wait(web, [pid])
    assert tools.path(store, pid).read_bytes() == b"jpg" * 100
    for bad in ("Photos/link.pdf", "Photos/hidden.pdf", "homes/me/.attic/key.pdf", "/etc/passwd", "Photos/none.pdf", "Photos"):
        web("POST", "/api/pieces", ok=False, **{"from": "nas", "places": [bad]})
        if bad != "Photos":
            web("POST", f"/api/pieces/{pid}/save", ok=False, to="nas", where=bad)
    web("POST", f"/api/pieces/{pid}/save", ok=False, to="nas", where="")  # the top isn't a shared folder


# ── doing things to them ──
def test_smaller_then_saved_everywhere(g, web, store, me, box, tmp_path):  # noqa: F811
    (tmp_path / "nas/Photos/Trip.jpg").write_bytes(b"already here")
    pid = send(web, "Trip.jpg", b"t" * 3000)
    got = wait(web, [pid])
    assert got["to"][:2] == [["pdf", "PDF"], ["png", "PNG"]] and "smaller" in got["fits"] and "lock" not in got["fits"]
    assert web("GET", f"/api/pieces/{pid}/try?much=30")["bytes"] == 70
    c = do(web, store, "smaller", [pid], much=30)
    assert (c["was"], c["now"], c["smaller"], c["swap"]) == ("3 KB", "1,000 bytes", True, []), c
    out = c["outs"][0]["id"]
    assert box.jobs[-1]["opt"] == {"much": 30} and body(web, out) == b"t" * 1000
    web("POST", f"/api/pieces/{out}/save", to="nas", where="Photos")
    web("POST", f"/api/pieces/{out}/save", to="drive", where=me)
    for _ in range(200):
        s = web("GET", f"/api/pieces?ids={out}")["files"][0]["saves"]
        if all(x["state"] != "going" for x in s):
            break
        time.sleep(.02)
    assert [(x["to"], x["state"], x["name"]) for x in s] == [("Photos", "done", "Trip (2).jpg"), ("Drive, me", "done", "Trip.jpg")]
    assert (tmp_path / "nas/Photos/Trip.jpg").read_bytes() == b"already here" and (tmp_path / "nas/Photos/Trip (2).jpg").read_bytes() == b"t" * 1000
    assert [f["data"] for f in g.files.values()] == [b"t" * 1000] and web("GET", "/api/places")["last"] == "Photos"
    assert sorted(p.name for p in (tmp_path / "nas/Photos").iterdir()) == ["Trip (2).jpg", "Trip.jpg"]


def test_what_is_refused(web, store, box):  # noqa: F811
    pdf, pic, doc, shut = (send(web, n, b"x" * 90) for n in ("a.pdf", "b.png", "c.docx", "locked.pdf"))
    wait(web, [pdf, pic, doc, shut])
    assert web("GET", f"/api/pieces?ids={pdf},{pic}")["to"] == [["jpg", "JPG"]]
    assert web("GET", f"/api/pieces?ids={shut}")["to"] == []
    n = len(box.jobs)
    for what, files, opt in (("smaller", [doc], {"level": "lot"}), ("smaller", [pdf], {}), ("smaller", [pdf], {"level": "huge"}), ("convert", [doc], {"to": "png"}), ("convert", [pdf, doc], {"to": "docx"}), ("join", [pdf], {}),
                             ("lock", [pdf], {}), ("lock", [pdf], {"password": "a\nb"}), ("unlock", [pdf], {"password": "a"}), ("lock", [shut], {"password": "a"}), ("smaller", [shut], {"level": "lot"}), ("smaller", [], {"level": "lot"}),
                             ("smaller", ["nothing"], {"level": "lot"}), ("rm -rf", [pdf], {}), ("pages", [pdf], {"new": [[[0, 4, 0]]]}), ("pages", [pdf], {"new": [[[1, 1, 0]]]}), ("pages", [pdf], {"new": [[[0, 1, 45]]]}), ("pages", [pdf], {"new": []}), ("pages", [pdf], {"new": "x"})):
        web("POST", "/api/chores", ok=False, what=what, files=files, opt=opt)
    assert len(box.jobs) == n and not store.rows("SELECT * FROM chores")


def test_joining_and_pages(web, store, box):  # noqa: F811
    a, b = send(web, "Lease.pdf", b"a" * 90), send(web, "Meter.jpg", b"b" * 90)
    do(web, store, "join", [a, b])
    assert box.jobs[-1]["do"] == "pages" and box.jobs[-1]["opt"] == {"new": [{"name": "Lease joined.pdf", "pages": [[0, None, 0], [1, None, 0]]}]}
    do(web, store, "pages", [a, b], new=[[[0, 3, 90], [1, 1, 0]], [[0, 1, -90]]])
    assert box.jobs[-1]["opt"]["new"] == [{"name": "Lease edited.pdf", "pages": [[0, 3, 90], [1, 1, 0]]}, {"name": "Lease part 2.pdf", "pages": [[0, 1, 270]]}]


def test_a_password_is_never_kept(web, store, box):  # noqa: F811
    pid = send(web, "a.pdf", b"x" * 90)
    do(web, store, "lock", [pid], password="open sesame")
    assert box.jobs[-1]["opt"] == {"password": "open sesame"}
    assert b"open sesame" not in b"".join(p.read_bytes() for p in store.path.parent.rglob("*") if p.is_file())
    c = web("POST", "/api/chores", what="lock", files=[pid], opt={"password": "open sesame"})
    tools._words.clear()  # Attic restarted
    assert tools.work(store, nap=lambda s: time.sleep(.01))
    assert "needs the password again" in web("GET", f"/api/chores/{c['id']}")["problem"]


def test_a_box_gone_bad_cannot_reach_out(web, store, box, tmp_path):  # noqa: F811
    """The box opens files from anywhere. If one took it over, all it can do is leave things here."""
    secret = tmp_path / "secret"
    secret.write_text("secret")
    (tmp_path / "sneaky").mkdir()
    (tmp_path / "sneaky/0").write_text("secret")

    def link(d, job):
        (d / "out/0").symlink_to(secret)
        return {"ok": True, "out": [{"file": "0", "name": "a.pdf"}]}

    def folder(d, job):
        (d / "out").rmdir()
        (d / "out").symlink_to(tmp_path / "sneaky")
        return {"ok": True, "out": [{"file": "0", "name": "a.pdf"}]}

    def climb(d, job):
        return {"ok": True, "out": [{"file": "../../../../../attic.db", "name": "a.pdf"}]}

    def pipe(d, job):
        os.mkfifo(str(d / "out/0"))
        return {"ok": True, "out": [{"file": "0", "name": "a.pdf"}]}
    pid = send(web, "a.pdf", b"x" * 90)
    for bad in (link, folder, climb, pipe, lambda d, j: {"ok": True, "out": []}, lambda d, j: {"ok": True, "out": "x"}, lambda d, j: {"ok": True}):
        box.does = {"smaller": bad}
        c = do(web, store, "smaller", [pid], ok=False, level="lot")
        assert c["state"] == "failed" and not c["outs"]
    assert secret.read_text() == "secret" and (tmp_path / "sneaky/0").exists() and store.path.exists()
    # A name is only a name.
    box.does = {"smaller": lambda d, j: (d / "out/0").write_bytes(b"hi") and {"ok": True, "out": [{"file": "0", "name": "../../etc/<b>.pdf"}]}}
    assert do(web, store, "smaller", [pid], level="lot")["outs"][0]["name"] == "_._.._etc__b_.pdf"
    # Links where Attic writes and reads.
    slow = box.at / "slow"
    for x in slow.iterdir():
        assert x.name.startswith(".") is False
    slow.rmdir()
    slow.symlink_to(tmp_path / "sneaky")
    assert tools._told(store, "slow", "0") == {}
    tools._clear(store, "slow", "0")
    assert (tmp_path / "sneaky/0").exists()


def test_only_one_at_a_time_and_stopping(web, store, box):  # noqa: F811
    pid = send(web, "a.mov", b"x" * 90)
    wait(web, [pid])

    def slowly(d, job):
        if (d / "stop").exists():
            return {"ok": False, "stopped": True}
        (d / "now.part").write_text('{"share": 0.4}')
        os.rename(str(d / "now.part"), str(d / "now.json"))
    box.does = {"smaller": slowly}
    a, b, c = (web("POST", "/api/chores", what="smaller", files=[pid], opt={"level": x})["id"] for x in tools.LEVELS)
    t = threading.Thread(target=tools.work, args=(store,), kwargs={"nap": lambda s: time.sleep(.01)})
    t.start()
    for _ in range(200):
        if web("GET", f"/api/chores/{a}")["share"] == 40:
            break
        time.sleep(.02)
    page = web("GET", "/api/tools")
    assert [x["state"] for x in page["going"]] == ["running", "queued", "queued"] and page["going"][0]["share"] == 40
    web("POST", f"/api/chores/{b}/stop")
    web("POST", f"/api/chores/{a}/stop")
    t.join(5)
    assert [web("GET", f"/api/chores/{x}")["state"] for x in (a, b, c)] == ["stopped", "stopped", "queued"]
    web("DELETE", f"/api/chores/{c}", ok=False)
    web("DELETE", f"/api/chores/{b}")
    box.does = {}
    assert tools.work(store, nap=lambda s: time.sleep(.01)) and web("GET", f"/api/chores/{c}")["state"] == "done"


def test_a_restart_in_the_middle(web, store, box):  # noqa: F811
    pid = send(web, "a.mov", b"x" * 90)
    wait(web, [pid])
    cid = web("POST", "/api/chores", what="smaller", files=[pid], opt={"level": "lot"})["id"]

    def pulled(s):
        if any(j["do"] == "smaller" for j in box.jobs):
            raise KeyboardInterrupt
        time.sleep(.01)
    box.does = {"smaller": lambda d, j: None}
    clear, tools._clear = tools._clear, lambda *a: None  # a real stop runs no clean-up
    try:
        with pytest.raises(KeyboardInterrupt):
            tools.work(store, nap=pulled)
    finally:
        tools._clear = clear
    store.run("UPDATE chores SET state = 'running' WHERE id = ?", cid)
    box.does = {}
    assert tools.work(store, nap=lambda s: time.sleep(.01)) and web("GET", f"/api/chores/{cid}")["state"] == "done"
    store.run("UPDATE pieces SET saves = ? WHERE id = ?", json.dumps([{"n": "1", "to": "Photos", "state": "going", "share": 0}]), pid)
    tools.wake_up(store)
    assert web("GET", f"/api/pieces?ids={pid}")["files"][0]["saves"][0]["state"] == "failed"


def test_when_the_tools_are_not_running(web, store, box):  # noqa: F811
    box.alive(ago=600)
    pid = send(web, "a.pdf", b"x" * 90)
    assert wait(web, [pid])["files"][0]["asleep"]
    web("POST", "/api/chores", what="smaller", files=[pid], opt={"level": "lot"})
    assert not tools.work(store) and "deploy.sh" in web("GET", "/api/tools")["asleep"] and not web("GET", "/api/tools")["up"]
    box.alive()
    assert tools.work(store, nap=lambda s: time.sleep(.01))


def test_kept_for_a_day(web, store, box):  # noqa: F811
    pid, busy = send(web, "a.pdf", b"x" * 90), send(web, "b.pdf", b"x" * 90)
    c = do(web, store, "smaller", [pid], level="lot")
    out = c["outs"][0]["id"]
    tools.tidy(store)
    assert tools.path(store, pid).exists() and tools.path(store, out).exists() and tools.views(store, pid).exists()
    wait(web, [busy])
    web("POST", "/api/chores", what="smaller", files=[busy], opt={"level": "lot"})
    tools.tidy(store, time.time() + tools.KEEP + 60)
    assert not tools.path(store, pid).exists() and not tools.path(store, out).exists() and not tools.views(store, pid).exists()
    assert tools.path(store, busy).exists(), "still in line"
    assert not store.row("SELECT 1 FROM chores WHERE id = ?", c["id"])
    web("GET", f"/api/chores/{c['id']}", ok=False)


def test_told_when_it_took_a_while(web, store, box):  # noqa: F811
    pid = send(web, "Flat.mov", b"x" * 3000)
    c = do(web, store, "smaller", [pid], level="lot")
    row = store.row("SELECT * FROM chores WHERE id = ?", c["id"])
    assert notify.made(store, row) is None
    assert notify.made(store, {**row, "asked": row["asked"] - 300})
    n = store.row("SELECT * FROM notices")
    assert (n["title"], n["link"]) == ("Flat.mp4 is ready", f"chore-{c['id']}") and "was 3 KB" in n["text"]


def test_results_cannot_act_as_attic(web, store, box):  # noqa: F811
    pid = send(web, "a.txt", b"<script>")
    wait(web, [pid])
    r = web("GET", f"/api/pieces/{pid}/file")
    assert r.headers["content-disposition"].startswith("attachment") and "sandbox" in r.headers["content-security-policy"]
    for bad in ("..%2f..%2fattic.db", "try-m1.json", "p1.jpg"):
        web("GET", f"/api/pieces/{pid}/view/{bad}", ok=False)


# ── swapping ──
@pytest.fixture
def small(g, web, store, me, box):  # noqa: F811
    """A video in Drive, and its smaller one."""
    fid = g.add("me", "Flat tour.mov", b"big!" * MB, "video/quicktime", shared=["Sam"], when="2021-03-04T05:06:07.000Z")
    drive.scan(store, me)
    pid, = web("POST", "/api/pieces", **{"from": "drive", "files": [{"account": me, "id": fid}]})["ids"]
    c = do(web, store, "smaller", [pid], level="medium")
    assert c["swap"] == [c["outs"][0]["id"]]
    return fid, c


def swap(web, store, c):  # noqa: F811
    j = web("POST", "/api/ask/swap", made=c["swap"])
    web("POST", f"/api/jobs/{j['id']}/approve")
    move.work(store)
    return web("GET", f"/api/jobs/{j['id']}")


BIG = b"big!" * MB


def in_drive(g, fid):  # noqa: F811
    f = g.files[fid]
    return f["name"], f["data"], f["trashed"]


def test_swapping_keeps_the_link_and_the_original(g, web, store, small):  # noqa: F811
    fid, c = small
    j = web("POST", "/api/ask/swap", made=c["swap"])
    assert (j["kind"], j["size"], j["small"], j["shared"], j["to"]) == ("swap", "4 MB", "1.3 MB", 1, "Attic, me") and j["frees"] == "2.7 MB"
    assert in_drive(g, fid)[1] == BIG and not saved(), "asking does nothing"
    web("POST", f"/api/jobs/{j['id']}/approve")
    move.work(store)
    j = web("GET", f"/api/jobs/{j['id']}")
    assert j["state"] == "done" and j["done"] == 1 and j["freed"] == "2.7 MB"
    assert in_drive(g, fid) == ("Flat tour.mp4", BIG[:len(BIG) // 3], False) and g.files[fid]["shared"] == ["Sam"] and g.files[fid]["when"] == "2021-03-04T05:06:07.000Z"
    assert saved() == ["me_example.com/Flat tour.mov"] or len(saved()) == 1
    assert (move.root() / saved()[0]).read_bytes() == BIG
    a, = web("GET", "/api/archive")["files"]
    assert a["original"] == "Swapped for a smaller one"
    c = web("GET", f"/api/chores/{c['id']}")
    assert c["swap"] == [] and c["swapping"] == j["id"]
    web("POST", "/api/ask/swap", ok=False, made=[c["outs"][0]["id"]])
    # And back again, under the same link.
    back = web("POST", "/api/ask/back", archive=a["id"], account="id-me")
    web("POST", f"/api/jobs/{back['id']}/approve")
    move.work(store)
    assert in_drive(g, fid) == ("Flat tour.mov", BIG, False) and len(g.files) == 1
    assert web("GET", "/api/archive")["files"][0]["original"] == "It’s in Drive, in me"


def test_the_smaller_one_can_move_later(g, web, store, small, me):  # noqa: F811
    fid, c = small
    swap(web, store, c)
    j = web("POST", "/api/ask/move", files=[{"account": me, "id": fid}])
    web("POST", f"/api/jobs/{j['id']}/approve")
    move.work(store)
    assert g.files[fid]["trashed"] and len(saved()) == 2


@pytest.mark.parametrize("when", ["before", "during the copy", "just before the end"])
def test_a_file_that_changed_is_never_swapped(g, web, store, small, when):  # noqa: F811
    fid, c = small
    j = web("POST", "/api/ask/swap", made=c["swap"])
    web("POST", f"/api/jobs/{j['id']}/approve")
    new = b"new work"
    if when == "before":
        g.change(fid, new)
    elif when == "during the copy":
        g.on("download", lambda g, f: g.change(fid, new))
    else:
        looks = []
        g.on("looked", lambda g, f: looks.append(1) or len(looks) == 1 and g.change(fid, new))
    move.work(store)
    j = web("GET", f"/api/jobs/{j['id']}")
    assert j["done"] == 0 and j["left"] == 1 and g.files[fid]["data"] == new, j


def test_a_damaged_upload_puts_the_original_back(g, web, store, small):  # noqa: F811
    fid, c = small
    n = []
    g.on("upload", lambda g, up: "spoil" if not n.append(1) and len(n) == 1 else None)
    j = swap(web, store, c)
    assert j["left"] == 1 and "put back" in j["items"][0]["sub"] and in_drive(g, fid) == ("Flat tour.mov", BIG, False)


def test_both_ways_damaged_says_where_the_original_is(g, web, store, small):  # noqa: F811
    fid, c = small
    g.on("upload", lambda g, up: "spoil")
    j = swap(web, store, c)
    assert j["state"] == "stopped" and "safe on the NAS" in j["problem"] and (move.root() / saved()[0]).read_bytes() == BIG


def test_dropped_lines_and_the_power_going(g, web, store, small, monkeypatch):  # noqa: F811
    fid, c = small
    n = []
    g.on("upload", lambda g, up: "drop" if not n.append(1) and len(n) < 3 else None)
    j = web("POST", "/api/ask/swap", made=c["swap"])
    web("POST", f"/api/jobs/{j['id']}/approve")
    real = store.run

    def off(sql, *a):
        if "SET swapped" in sql:
            raise KeyboardInterrupt  # after Drive has it, before it's written down
        return real(sql, *a)
    monkeypatch.setattr(store, "run", off)
    with pytest.raises(KeyboardInterrupt):
        move.work(store)
    monkeypatch.setattr(store, "run", real)
    assert g.files[fid]["data"] == BIG[:len(BIG) // 3]
    sent = len(g.uploads)
    move.work(store)
    j = web("GET", f"/api/jobs/{j['id']}")
    assert j["state"] == "done" and j["done"] == 1 and len(g.uploads) == sent, "not sent again"


def test_the_smaller_one_waits_while_a_swap_does(g, web, store, small):  # noqa: F811
    fid, c = small
    j = web("POST", "/api/ask/swap", made=c["swap"])
    web("POST", f"/api/jobs/{j['id']}/approve")
    tools.tidy(store, time.time() + tools.KEEP + 60)
    assert tools.path(store, c["swap"][0]).exists()
    web("DELETE", f"/api/chores/{c['id']}", ok=False)
    tools.path(store, c["swap"][0]).write_bytes(b"tampered")
    move.work(store)
    assert web("GET", f"/api/jobs/{j['id']}")["left"] == 1 and in_drive(g, fid)[1] == BIG


def test_only_what_attic_made_smaller_can_be_swapped_in(g, web, store, me, box):  # noqa: F811
    fid = g.add("me", "a.pdf", b"a" * 900)
    drive.scan(store, me)
    pid, = web("POST", "/api/pieces", **{"from": "drive", "files": [{"account": me, "id": fid}]})["ids"]
    other = send(web, "b.pdf", b"b" * 900)
    made = [do(web, store, "scan", [pid])["outs"][0]["id"], do(web, store, "smaller", [other], level="lot")["outs"][0]["id"]]
    for x in (*made, pid, "nothing"):
        web("POST", "/api/ask/swap", ok=False, made=[x])


def test_a_database_from_before_the_tools(tmp_path):
    import sqlite3
    from core.store import Store
    (tmp_path / "old").mkdir()
    db = sqlite3.connect(str(tmp_path / "old/attic.db"))
    db.execute("CREATE TABLE archive (id INTEGER PRIMARY KEY, account TEXT NOT NULL, file TEXT NOT NULL, name TEXT NOT NULL, place TEXT)")
    db.execute("INSERT INTO archive VALUES (1, 'a', 'f', 'Clip.mp4', 'x')")
    db.commit()
    db.close()
    for _ in range(2):
        assert Store(tmp_path / "old").row("SELECT name, swapped FROM archive") == {"name": "Clip.mp4", "swapped": None}


def test_sharing_with_an_old_copy_of_the_app(web):  # noqa: F811
    assert web("POST", "/share").headers["location"] == "/attic/#share-again"
    assert main.tools is tools
