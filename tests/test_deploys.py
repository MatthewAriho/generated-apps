"""Settings and data outlive the copy of the code that made them.

CineQueue and Bookworm used to keep theirs inside the repo, so a fresh clone
started empty. These run the real deploy.sh files with stand-ins for docker,
sudo, npm and the rest, from an "old" folder and then a "new" one.
"""
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SKIP = shutil.ignore_patterns("node_modules", "dist", "__pycache__", ".env", "*.env", "data", "backups", "*.json", ".pytest_cache")

FAKES = {
    "sudo": 'exec "$@"',
    "npm": '[ "$1 $2" = "run build" ] && mkdir -p ../nginx/dist && cp public/sw.js index.html ../nginx/dist/; echo "npm $*" >> "$CALLS"; exit 0',
    "tailscale": '''case "$*" in
  "status --json") echo '{"Self": {"DNSName": "nas.example.", "UserID": 7}, "User": {"7": {"LoginName": "owner@example.com"}, "8": {"LoginName": "other@example.com"}}}' ;;
  "serve status --json") echo "{\\"AllowFunnel\\": {\\"nas.example:443\\": true, \\"nas.example:8443\\": ${PUBLIC:-false}, \\"nas.example:8444\\": ${PUBLIC:-false}}}" ;;
  *) echo "tailscale $*" >> "$CALLS" ;;
esac''',
    # Knows of one running copy: the folder named in $RUNNING.
    "docker": '''echo "$*" >> "$CALLS"
case "$*" in
  *"ps -aq"*) [ -n "$RUNNING" ] && echo abc ;;
  *working_dir*|*Mounts*) echo "$RUNNING" ;;
  *State.Running*) [ -n "$RUNNING" ] && echo true ;;
esac
exit 0''',
}


@pytest.fixture
def nas(tmp_path):
    class Nas:
        home = tmp_path / "home"
        calls = tmp_path / "calls"

        def __init__(self):
            self.home.mkdir()
            bin_ = tmp_path / "bin"
            bin_.mkdir()
            for name, body in FAKES.items():
                self.fake(name, body)

        def fake(self, name, body):
            f = tmp_path / "bin" / name
            f.write_text(f"#!/bin/bash\n{body}\n")
            f.chmod(0o755)

        def copy(self, app, folder):
            to = tmp_path / folder / "repo" / app
            shutil.copytree(REPO / app, to, ignore=SKIP)
            return to

        def deploy(self, where, running="", healthy=None, ok=True, args=(), **extra):
            if healthy:
                self.fake("curl", f"echo '{json.dumps(healthy, separators=(',', ':'))}'")
            env = {k: v for k, v in os.environ.items() if not k.startswith(("TALLY", "CINEQUEUE", "BOOKWORM", "STRIDE", "ATTIC", "ACORN", "LATCHKEY", "PUBLIC", "SUDO"))}
            env.update(HOME=str(self.home), RUNNING=str(running), CALLS=str(self.calls),
                       PATH=os.pathsep.join([str(tmp_path / "bin"), str(Path(sys.executable).parent), env["PATH"]]))
            env.update(extra)

            def code():
                return {f: f.read_bytes() for f in Path(where).rglob("*")
                        if f.is_file() and not f.is_symlink() and f.suffix in (".js", ".ts", ".py", ".html", ".css", ".yml", ".sh")
                        and "dist" not in f.parts}
            before = code()
            r = subprocess.run(["bash", "deploy.sh", *args], cwd=where, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=60)
            assert (r.returncode == 0) == ok, r.stdout
            # sw.js was rewritten on every deploy, and then git refused to pull.
            assert code() == before, "deploying changed files that are in git"
            return r.stdout
    return Nas()


# ── CineQueue ────────────────────────────────────────────────────────────────
CQ = {"status": "ok", "app": "cinequeue"}


def test_cinequeue_new_copy_takes_over_the_running_ones_settings(nas):
    old, new = nas.copy("cinequeue-pwa", "old"), nas.copy("cinequeue-pwa", "new")
    (old / "cinequeue.json").write_text('{"plex_url": "http://plex"}')
    (old / "cinequeue_movies.json").write_text('{"plex": []}')
    nas.deploy(new, running=old, healthy=CQ)
    kept = nas.home / ".cinequeue"
    assert json.loads((kept / "cinequeue.json").read_text())["plex_url"] == "http://plex"
    assert (kept / "cinequeue_movies.json").exists()
    assert f"CINEQUEUE_DATA_DIR={kept}" in (new / ".env").read_text()

    # Changed since, then deployed from yet another copy: never put back.
    (kept / "cinequeue.json").write_text('{"plex_url": "http://newer"}')
    nas.deploy(nas.copy("cinequeue-pwa", "third"), running=old, healthy=CQ)
    assert "newer" in (kept / "cinequeue.json").read_text()


def test_cinequeue_refuses_another_apps_answer(nas):
    nas.fake("sleep", "exit 0")
    nas.deploy(nas.copy("cinequeue-pwa", "one"), healthy={"status": "ok", "app": "tally"}, ok=False)


# ── Bookworm ─────────────────────────────────────────────────────────────────
BW = {"status": "ok", "app": "bookworm"}


def settings(nas):
    lines = (nas.home / ".bookworm/settings.env").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def test_bookworm_new_copy_takes_over_settings_and_library(nas):
    old, new = nas.copy("bookworm", "old"), nas.copy("bookworm", "new")
    (old / ".env").write_text("SECRET_KEY=mine\nDATA_PATH=./data\nPROWLARR_API_KEY=abc=\nDOWNLOADS_PATH=/volume1/torrents\nPUID=1026")
    (old / "data/db").mkdir(parents=True)
    (old / "data/db/main.db").write_text("the library")
    nas.fake("mkdir", 'case "$*" in */volume1/*) exit 0;; esac; exec /bin/mkdir "$@"')
    nas.deploy(new, running=old, healthy=BW)
    s = settings(nas)
    assert (s["SECRET_KEY"], s["PROWLARR_API_KEY"], s["DOWNLOADS_PATH"], s["PUID"]) == ("mine", "abc=", "/volume1/torrents", "1026")
    assert Path(s["DATA_PATH"], "db/main.db").read_text() == "the library"
    assert not s["DATA_PATH"].startswith((str(old), str(new)))
    assert 'CACHE_NAME = "bookworm-' in (new / "nginx/dist/sw.js").read_text()
    assert (new / "nginx/dist/sw.js").read_text() != (new / "frontend/public/sw.js").read_text()
    assert (new / ".env").resolve() == nas.home / ".bookworm/settings.env"

    # The old folder can go now, and a third copy still has everything.
    shutil.rmtree(old)
    nas.deploy(nas.copy("bookworm", "third"), running=new, healthy=BW)
    assert settings(nas) == s and Path(s["DATA_PATH"], "db/main.db").exists()


def test_bookworm_leaves_a_library_that_has_its_own_place(nas, tmp_path):
    app, library = nas.copy("bookworm", "one"), tmp_path / "library"
    (library / "db").mkdir(parents=True)
    (app / ".env").write_text(f"SECRET_KEY=mine\nDATA_PATH={library}\n")
    nas.deploy(app, healthy=BW)
    assert settings(nas)["DATA_PATH"] == str(library) and (library / "db").exists()


def test_bookworm_other_settings_are_set_aside_not_lost(nas):
    nas.deploy(nas.copy("bookworm", "one"), healthy=BW)
    before = settings(nas)
    assert len(before["SECRET_KEY"]) == 64
    two = nas.copy("bookworm", "two")
    (two / ".env").write_text("SECRET_KEY=other\n")
    nas.deploy(two, healthy=BW)
    assert settings(nas) == before and (two / "unused.env").read_text() == "SECRET_KEY=other\n"


@pytest.fixture
def bookworm(nas):
    """One that's been deployed. Call it to deploy again: what was built and restarted."""
    app = nas.copy("bookworm", "one")
    nas.deploy(app, healthy=BW)

    def again(**kw):
        nas.calls.write_text("")
        said = nas.deploy(app, running=app, **{"healthy": BW, **kw})
        did = [c for c in nas.calls.read_text().splitlines() if not c.startswith(("inspect", "tailscale"))]
        return said, did
    again.app = app
    return again


def test_bookworm_with_nothing_new_restarts_nothing(bookworm):
    (bookworm.app / "README.md").write_text("Something else")
    (bookworm.app / "tests/test_new.py").write_text("")
    (bookworm.app / "backend/__pycache__").mkdir()
    (bookworm.app / "backend/__pycache__/main.pyc").write_text("x")
    said, did = bookworm()
    assert did == [] and "Nothing has changed" in said


def test_bookworm_rebuilds_only_the_part_that_changed(bookworm):
    (bookworm.app / "frontend/node_modules").mkdir()
    page, server = bookworm.app / "frontend/src/main.ts", bookworm.app / "backend/main.py"
    page.write_text(page.read_text() + "\n// new\n")
    assert bookworm()[1] == ["npm run build", "compose build bookworm-web", "compose up -d --no-deps bookworm-web"]
    server.write_text(server.read_text() + "\n# new\n")
    # nginx keeps the old address of the server until it restarts, and says 502.
    assert bookworm()[1] == ["compose build bookworm-api", "compose up -d --no-deps bookworm-api", "restart bookworm-web"]
    page.write_text(page.read_text() + "\n// newer\n")
    server.write_text(server.read_text() + "\n# newer\n")
    assert bookworm()[1] == ["npm run build", "compose build bookworm-api bookworm-web", "compose up -d --no-deps bookworm-api",
                             "compose up -d --no-deps bookworm-web", "restart bookworm-web"]
    assert bookworm()[1] == []
    lock = bookworm.app / "frontend/package.json"
    lock.write_text("{}")  # the copies here come without .json files
    assert bookworm()[1][:2] == ["npm install", "npm run build"]


FULL = "compose down --remove-orphans"


def test_bookworm_does_it_all_when_it_has_to(bookworm, nas):
    assert FULL in bookworm(args=["--all"])[1] and bookworm()[1] == []
    kept = nas.home / ".bookworm/settings.env"
    kept.write_text(kept.read_text() + "PROWLARR_API_KEY=new\n")
    assert FULL in bookworm()[1] and bookworm()[1] == []
    file = bookworm.app / "docker-compose.yml"
    file.write_text(file.read_text() + "\n# new\n")
    assert FULL in bookworm()[1] and bookworm()[1] == []
    nas.calls.write_text("")
    nas.deploy(bookworm.app, running="", healthy=BW)  # stopped by hand, or after a restart of the NAS
    assert FULL in nas.calls.read_text()
    assert "Use ./deploy.sh" in nas.deploy(bookworm.app, ok=False, args=["--al"])


def test_bookworm_does_it_all_after_one_that_broke(bookworm, nas):
    nas.fake("sleep", "exit 0")
    server = bookworm.app / "backend/main.py"
    server.write_text(server.read_text() + "\n# broken\n")
    # It answers when asked if it's up, and not after the restart.
    nas.fake("curl", f"""grep -q "up -d" "$CALLS" || echo '{json.dumps(BW, separators=(',', ':'))}'""")
    assert "restart bookworm-web" in bookworm(healthy=None, ok=False)[1]
    assert FULL in bookworm()[1]
    # Pages that don't build leave the ones that are up alone.
    page = bookworm.app / "frontend/src/main.ts"
    page.write_text(page.read_text() + "\nbroken(\n")
    nas.fake("npm", 'case "$*" in "run build") exit 1;; esac')
    assert not any("compose" in c for c in bookworm(ok=False)[1])


# ── Tally ────────────────────────────────────────────────────────────────────
def test_tally_new_copy_replaces_the_running_one(nas):
    """The script looked for "--port=8310" but started "--port 8310": the old copy
    kept the port and answered for the new one, and the deploy said it was live."""
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8310)) == 0:
            pytest.skip("Tally is running here")
    pytest.importorskip("fastapi")
    if not shutil.which("curl"):
        pytest.skip("no curl")

    sys.path.insert(0, str(REPO / "tally-pwa"))
    import stop_running

    def folder():
        pid, = stop_running.listeners(8310)
        return Path(os.readlink(f"/proc/{pid}/cwd")), pid

    nas.fake("pgrep", "exit 127")  # not every NAS has it, and it used to matter
    nas.fake("pkill", "exit 127")
    old, new = nas.copy("tally-pwa", "old"), nas.copy("tally-pwa", "new")
    pid = None
    try:
        nas.deploy(old)
        assert folder()[0] == old
        db = nas.home / ".tally/tally.db"
        urllib.request.urlopen("http://127.0.0.1:8310/api/dashboard").read()  # makes the database
        made = db.stat().st_ino
        nas.deploy(new)
        where, pid = folder()
        assert where == new and db.stat().st_ino == made
        sw = urllib.request.urlopen("http://127.0.0.1:8310/sw.js").read().decode()
        assert re.search(r'BUILD_ID = "\d{10}"', sw)

        # One that kept its data elsewhere: what was in use stays in use, the other is kept.
        os.kill(pid, 15)
        time.sleep(1)
        elsewhere = nas.home / "elsewhere"
        elsewhere.mkdir()
        subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", "8310"], cwd=str(old),
                         env={**os.environ, "TALLY_DATA_DIR": str(elsewhere)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            time.sleep(0.25)
            if stop_running.listeners(8310):
                break
        urllib.request.urlopen("http://127.0.0.1:8310/api/dashboard").read()
        with sqlite3.connect(str(elsewhere / "tally.db")) as c:
            c.execute("CREATE TABLE the_live_one (x)")
        nas.deploy(new)
        where, pid = folder()
        assert where == new
        with sqlite3.connect(str(db)) as c:
            assert c.execute("SELECT 1 FROM sqlite_master WHERE name = 'the_live_one'").fetchone()
        assert len(list(db.parent.glob("tally-before-*.db"))) == 1
    finally:
        if pid is None:
            try:
                pid = folder()[1]
            except ValueError:
                pass
        if pid:
            os.kill(pid, 15)
            time.sleep(0.5)


def test_stride_new_copy_replaces_the_running_one(nas):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8320)) == 0:
            pytest.skip("Stride is running here")
    pytest.importorskip("fastapi")
    if not shutil.which("curl"):
        pytest.skip("no curl")
    sys.path.insert(0, str(REPO / "stride"))
    from stop_running import listeners
    old, new = nas.copy("stride", "old"), nas.copy("stride", "new")

    def ask(path, **kw):
        return json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8320/stride/api/" + path, **kw)).read())
    try:
        nas.deploy(old)
        assert ask("settings", data=b'{"voice": false}', method="POST")["voice"] is False
        nas.deploy(new)
        pid, = listeners(8320)
        assert Path(os.readlink(f"/proc/{pid}/cwd")) == new
        assert ask("settings")["voice"] is False and (nas.home / ".stride/stride.db").exists()
    finally:
        for pid in listeners(8320):
            os.kill(pid, 15)


def test_attic_new_copy_replaces_the_running_one_and_stays_private(nas):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8330)) == 0:
            pytest.skip("Attic is running here")
    pytest.importorskip("fastapi")
    pytest.importorskip("cryptography")
    if not shutil.which("curl"):
        pytest.skip("no curl")
    sys.path.insert(0, str(REPO / "stride"))
    from stop_running import listeners
    old, new = nas.copy("attic", "old"), nas.copy("attic", "new")
    kept = nas.home / ".attic"

    def ask(path, who="owner@example.com", **kw):
        headers = {"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json", **({"Tailscale-User-Login": who} if who else {})}
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8330/" + path, headers=headers, **kw)).read())
        except urllib.error.HTTPError as e:
            return e.code
    try:
        nas.fake("docker", "exit 1")  # no Docker, and Attic is live all the same
        said = nas.deploy(old)
        assert "Attic is live, but its Tools tab" in said
        key = (kept / "key").read_text().strip()
        assert len(key) == 48 and kept.stat().st_mode & 0o777 == 0o700 and (kept / "key").stat().st_mode & 0o777 == 0o600
        assert key not in said and "owner@example.com" in said and "https://nas.example:8443/attic/" in said
        assert f"tailscale serve --bg --https=8443 --set-path /attic http://127.0.0.1:8330/{key}" in nas.calls.read_text()
        assert "funnel" not in nas.calls.read_text()
        with open("/proc/net/tcp") as fh:  # this machine only: 127.0.0.1, not every address
            assert [r.split()[1].split(":")[0] for r in fh if ":208A " in r and " 0A " in r] == ["0100007F"]
        assert ask("api/home") == ask(f"{key}/api/home", who=None) == ask(f"{key}/api/home", who="other@example.com") == 403
        assert isinstance(ask(f"{key}/api/copy", data=b'{"on": true}', method="POST"), dict)
        nas.deploy(new)
        pid, = listeners(8330)
        assert Path(os.readlink(f"/proc/{pid}/cwd")) == new and (kept / "key").read_text().strip() == key
        assert ask(f"{key}/api/settings")["copy"] and key not in (kept / "server.log").read_text()
    finally:
        for pid in listeners(8330):
            os.kill(pid, 15)


# Docker with a memory: which images it has, and which box is running.
BOXES = r'''echo "$*" >> "$CALLS"; H="$HOME/docker"; mkdir -p "$H"
case "$1 $2" in
  "version "*) [ -z "$NO_DOCKER" ] ;;
  "inspect "*) [ -e "$H/box" ] && echo "true $(cat "$H/box")" ;;
  "image inspect") grep -qx "$3" "$H/images" 2>/dev/null ;;
  "images "*) cat "$H/images" 2>/dev/null; true ;;
  "build "*) [ -z "$BAD_BUILD" ] && echo "$3" >> "$H/images" ;;
  "rmi "*) grep -vx "$2" "$H/images" > "$H/i"; mv "$H/i" "$H/images" ;;
  "rm "*) rm -f "$H/box" ;;
  "run "*) for A in "$@"; do case "$A" in
      attic=*) echo "${A#attic=}" > "$H/box" ;;
      BUILD=*) B="${A#BUILD=}" ;;
      *:/jobs) W="${A%:/jobs}" ;;
    esac; done; echo "{\"at\": 1, \"build\": \"$B\"}" > "$W/alive.json" ;;
esac'''


def test_attic_tools_are_built_and_restarted_only_when_they_change(nas):
    app, data, images = nas.copy("attic", "one"), nas.home / ".attic", nas.home / "docker/images"
    nas.fake("docker", BOXES)

    def start(ok=True, **extra):
        nas.calls.write_text("")
        env = {k: v for k, v in os.environ.items() if not k.startswith("BOX_")}
        env.update(HOME=str(nas.home), CALLS=str(nas.calls), PATH=f"{nas.calls.parent / 'bin'}{os.pathsep}{env['PATH']}", **extra)
        r = subprocess.run(["bash", str(app / "tools/start.sh"), str(data)], env=env, timeout=30,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        assert (r.returncode == 0) == ok, r.stdout
        calls = nas.calls.read_text().splitlines()
        return [c.split()[0] for c in calls if c.split()[0] in ("build", "run", "rmi")], r.stdout, calls

    did, said, calls = start()
    assert did == ["build", "run"] and "650 MB" in said
    run, = [c for c in calls if c.startswith("run")]
    assert "--network none" in run and f"--user {os.getuid()}:{os.getgid()}" in run and f"{data}/work/files:/files:ro" in run

    # The same again, and with a change that isn't theirs: left alone, whatever they're in the middle of.
    assert start()[0] == []
    (app / "main.py").write_text("# changed")
    assert start()[0] == []
    # A change to how it's started needs no build.
    with open(app / "tools/run.sh", "a") as f:
        f.write("\n# changed\n")
    assert start()[0] == ["run"]
    # A new version replaces the old one, once it's running.
    with open(app / "tools/do.py", "a") as f:
        f.write("\n# changed\n")
    assert start()[0] == ["build", "run", "rmi"] and len(images.read_text().split()) == 1
    # A build that fails leaves the old box running.
    with open(app / "tools/do.py", "a") as f:
        f.write("\n# again\n")
    before = (nas.home / "docker/box").read_text()
    assert "run" not in start(ok=False, BAD_BUILD="1")[0] and (nas.home / "docker/box").read_text() == before
    assert "Container Manager" in start(ok=False, NO_DOCKER="1")[1]


def test_acorn_new_copy_replaces_the_running_one_and_stays_private(nas):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8340)) == 0:
            pytest.skip("Acorn is running here")
    pytest.importorskip("fastapi")
    pytest.importorskip("cryptography")
    if not shutil.which("curl"):
        pytest.skip("no curl")
    sys.path.insert(0, str(REPO / "stride"))
    from stop_running import listeners
    old, new, kept = nas.copy("acorn", "old"), nas.copy("acorn", "new"), nas.home / ".acorn"

    def ask(path, who="owner@example.com", **kw):
        headers = {"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json", "Tailscale-User-Login": who}
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8340/" + path, headers=headers, **kw)).read())
        except urllib.error.HTTPError as e:
            return e.code
    try:
        said = nas.deploy(old)
        key = (kept / "key").read_text().strip()
        assert key not in said and "https://nas.example:8443/acorn/" in said and "ttic" not in said
        assert f"tailscale serve --bg --https=8443 --set-path /acorn http://127.0.0.1:8340/{key}" in nas.calls.read_text() and "funnel" not in nas.calls.read_text()
        assert ask("api/today") == ask(f"{key}/api/today", who="other@example.com") == 403
        assert ask(f"{key}/api/notify", data=b'{"week": false}', method="POST") == {}
        nas.deploy(new)
        pid, = listeners(8340)
        assert Path(os.readlink(f"/proc/{pid}/cwd")) == new and (kept / "key").read_text().strip() == key
        assert ask(f"{key}/api/settings")["kinds"][0][3] is False
    finally:
        for pid in listeners(8340):
            os.kill(pid, 15)


@pytest.mark.parametrize("name", ["attic", "acorn", "latchkey"])
def test_private_apps_will_not_start_in_the_open(nas, name):
    app = nas.copy(name, "one")
    nas.fake("tailscale", FAKES["tailscale"].replace("${PUBLIC:-false}", "true"))
    assert "open to the internet" in nas.deploy(app, ok=False)
    # A NAS signed in with a tag belongs to nobody.
    nas.fake("tailscale", FAKES["tailscale"].replace('"UserID": 7', '"UserID": 7, "Tags": ["tag:nas"]'))
    assert "whose NAS" in nas.deploy(app, ok=False)
    assert not (nas.home / f".{name}").exists()


def test_latchkey_new_copy_keeps_the_vault_on_a_port_of_its_own(nas):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8350)) == 0:
            pytest.skip("Latchkey is running here")
    pytest.importorskip("fastapi")
    if not shutil.which("curl"):
        pytest.skip("no curl")
    sys.path.insert(0, str(REPO / "stride"))
    from stop_running import listeners
    old, new, kept = nas.copy("latchkey", "old"), nas.copy("latchkey", "new"), nas.home / ".latchkey"

    def vault(key):
        headers = {"Sec-Fetch-Site": "same-origin", "Tailscale-User-Login": "owner@example.com"}
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:8350/{key}api/vault", headers=headers)).read())
        except urllib.error.HTTPError as e:
            return e.code
    try:
        said = nas.deploy(old)
        key = (kept / "key").read_text().strip()
        assert key not in said and "https://nas.example:8444/latchkey/" in said
        # Pages at the same address and port can read each other, so nothing else may use this one.
        assert f"tailscale serve --bg --https=8444 --set-path /latchkey http://127.0.0.1:8350/{key}" in nas.calls.read_text() and "funnel" not in nas.calls.read_text()
        assert not [f for f in REPO.glob("*/deploy.sh") if f.parent.name != "latchkey" and "8444" in f.read_text()]
        assert vault("") == 403 and vault(key + "/")["version"] == 0
        with sqlite3.connect(str(kept / "latchkey.db")) as db:
            db.execute("INSERT INTO vaults VALUES (7, 'x', '{}')")
        nas.deploy(new)
        pid, = listeners(8350)
        assert Path(os.readlink(f"/proc/{pid}/cwd")) == new and vault(key + "/")["version"] == 7
    finally:
        for pid in listeners(8350):
            os.kill(pid, 15)


def test_tally_knows_a_copy_in_docker():
    sys.path.insert(0, str(REPO / "tally-pwa"))
    from stop_running import container_of
    box = "ab" * 32
    assert container_of(f"4:memory:/docker/{box}\n") == box
    assert container_of(f"0::/system.slice/docker-{box}.scope\n") == box
    assert container_of("0::/user.slice/session-1.scope\n") is None


@pytest.mark.parametrize("app", ["tally-pwa", "cinequeue-pwa", "bookworm", "stride", "attic", "acorn", "latchkey"])
def test_not_with_sudo(nas, app):
    """Run with sudo, they left files that belong to root, and git pull failed."""
    nas.fake("id", "echo 0")
    said = nas.deploy(nas.copy(app, "one"), ok=False, SUDO_USER="someone")
    assert "without sudo" in said and not nas.calls.exists() and not list(nas.home.iterdir())


def test_tally_takes_back_a_venv_that_belongs_to_root(nas, tmp_path):
    venv = tmp_path / "venv"
    venv.mkdir()
    nas.fake("id", "echo 1026")
    nas.fake("chown", 'echo "chown $*" >> "$CALLS"; case "$*" in */venv) exit 1;; esac')
    nas.deploy(nas.copy("tally-pwa", "one"), ok=False, VIRTUAL_ENV=str(venv))
    assert f"chown -R 1026:1026 {venv}" in nas.calls.read_text()


@pytest.mark.skipif(os.geteuid() != 0 or not shutil.which("setpriv"), reason="needs root, to make files that belong to it")
@pytest.mark.parametrize("app, health", [("bookworm", BW), ("cinequeue-pwa", CQ)])
def test_works_without_sudo_after_a_deploy_with_it(nas, tmp_path, app, health):
    """A normal person's deploy, over a folder and settings that root locked."""
    where = nas.copy(app, "one")
    kept = nas.home / (".bookworm" if app == "bookworm" else ".cinequeue")
    kept.mkdir()
    name = "settings.env" if app == "bookworm" else "cinequeue.json"
    (kept / name).write_text("SECRET_KEY=current\n")
    (where / (".env" if app == "bookworm" else name)).write_text("SECRET_KEY=old\n")
    locked = [kept] + ([where / "frontend", where / "nginx"] if app == "bookworm" else [])
    nas.fake("curl", f"echo '{json.dumps(health, separators=(',', ':'))}'")
    nas.fake("npm", FAKES["npm"])
    # sudo that really is root: a helper outside the sandboxed user, over a pipe.
    ask, answer = tmp_path / "ask", tmp_path / "answer"
    ask.mkdir()
    answer.mkdir()
    nas.fake("sudo", f"""n=$$; printf '%s\\0' "$@" > {ask}/$n.part; mv {ask}/$n.part {ask}/$n
while [ ! -e {answer}/$n.code ]; do /bin/sleep 0.01; done
cat {answer}/$n.out; exit $(cat {answer}/$n.code)""")
    for f in [tmp_path, *tmp_path.rglob("*")]:
        os.chown(str(f), 12345, 12345)
    for d in locked:
        for f in [d, *d.rglob("*")]:
            os.chown(str(f), 0, 0)
            f.chmod(0o700 if f.is_dir() else 0o600)
    top = [p for p in tmp_path.parents if str(p).startswith("/tmp/")]
    modes = [(p, p.stat().st_mode) for p in top]
    env = dict(HOME=str(nas.home), RUNNING="", CALLS=str(nas.calls), PATH=f"{tmp_path}/bin:/usr/bin:/bin")
    try:
        for p in top:
            p.chmod(0o755)
        with open(str(tmp_path / "log"), "w+") as log:
            run = subprocess.Popen(["setpriv", "--reuid=12345", "--regid=12345", "--clear-groups", "bash", "deploy.sh"],
                                   cwd=str(where), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            end = time.time() + 40
            while run.poll() is None and time.time() < end:
                for q in [q for q in ask.iterdir() if q.suffix != ".part"]:
                    args = q.read_bytes().decode().split("\0")[:-1]
                    q.unlink()
                    r = subprocess.run(args, env=env, cwd=str(where), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                    (answer / f"{q.name}.out").write_bytes(r.stdout)
                    (answer / f"{q.name}.tmp").write_text(str(r.returncode))
                    (answer / f"{q.name}.tmp").rename(answer / f"{q.name}.code")
                time.sleep(0.01)
            run.poll() is None and run.kill()
            log.seek(0)
            assert run.wait() == 0, log.read()
    finally:
        for p, mode in modes:
            p.chmod(mode & 0o777)
    assert "SECRET_KEY=current" in (kept / name).read_text(), "the settings in use were replaced"
