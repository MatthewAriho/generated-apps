"""Runs inside the tools box. Takes jobs from /jobs and leaves the results there.

The app and the box share two folders and nothing else: /files, which the box can only
read, and /jobs. A job is a folder with job.json in it. "quick" is for looking at files and
trying a size while someone waits; "slow" is the real work, one at a time.

  slow/7/job.json   what to do          slow/7/stop      put there to stop it
  slow/7/now.json   how far it is       slow/7/out/      what it made
  slow/7/end.json   finished, and how it went
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import do

JOBS, FILES = Path(os.environ.get("JOBS", "/jobs")), Path(os.environ.get("FILES", "/files"))


def write(path, data):
    part = path.with_suffix(".part")
    part.write_text(json.dumps(data))
    os.replace(part, path)


class Job:
    """What the functions in do.py get to work with."""

    def __init__(self, folder):
        self.folder, self.told = folder, 0
        self.job = json.loads((folder / "job.json").read_text())
        self.opt = self.job.get("opt") or {}
        self.out, self.tmp = folder / "out", folder / "tmp"
        for d in (self.out, self.tmp):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir()
        # By their own endings: several of the programs go by the name.
        self.files = []
        for n, f in enumerate(self.job["files"]):
            at = self.tmp / f"in{n}.{f['end']}"
            at.symlink_to(FILES / f["id"])
            self.files.append({**f, "at": at, "stem": f["name"].rpartition(".")[0] or f["name"]})

    def say(self, share):
        """0 to 1, or None if there's no telling."""
        if time.time() - self.told > .5:
            self.told = time.time()
            write(self.folder / "now.json", {"share": share})
        self.check()

    def check(self):
        if (self.folder / "stop").exists():
            raise do.Stopped

    def run(self, *cmd, line=None, ok=(0,), also=None):
        """Runs a program, passing each line it says to `line`. Returns everything it said."""
        env = {**os.environ, "HOME": str(self.tmp), "TMPDIR": str(self.tmp), **(also or {})}
        p = subprocess.Popen([str(c) for c in cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                             cwd=str(self.tmp), env=env, start_new_session=True, preexec_fn=lambda: os.nice(10))
        said, done = [], threading.Event()

        def watch():
            while not done.wait(.3):
                if (self.folder / "stop").exists():
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    return
        threading.Thread(target=watch, daemon=True).start()
        try:
            for x in p.stdout:
                said.append(x.rstrip())
                del said[:-4000]
                if line:
                    line(x.strip())
        except BaseException:
            os.killpg(p.pid, signal.SIGKILL)
            raise
        finally:
            code = p.wait()
            done.set()
        self.check()
        if code not in ok:
            if code in (-9, 137):
                raise do.Sorry("It needed more memory than the NAS can spare.")
            raise do.Broke(code, "\n".join(said[-40:]))
        self.code = code
        return "\n".join(said)


def one(folder):
    tries = folder / "tries"
    n = int(tries.read_text()) if tries.exists() else 0
    if n >= 2:  # it took the box down with it, twice
        return write(folder / "end.json", {"ok": False, "problem": "This file stopped the tools each time, so Attic gave up on it."})
    tries.write_text(str(n + 1))
    end = {}
    try:
        job = Job(folder)
        made = getattr(do, "do_" + job.job["do"])(job) or {}
        end = {"ok": True, **made}
    except do.Stopped:
        end = {"ok": False, "stopped": True}
    except do.Sorry as e:
        end = {"ok": False, "problem": str(e)}
    except do.Broke as e:
        print(f"{folder.name}: {e.args[1]}", file=sys.stderr)
        end = {"ok": False, "problem": "That file couldn’t be read. It may be damaged, or not what its name says."}
    except MemoryError:
        end = {"ok": False, "problem": "It needed more memory than the NAS can spare."}
    except OSError as e:
        traceback.print_exc()
        end = {"ok": False, "problem": "The NAS is full." if e.errno == 28 else "That file couldn’t be read. It may be damaged, or not what its name says."}
    except Exception:
        traceback.print_exc()
        end = {"ok": False, "problem": "That file couldn’t be read. It may be damaged, or not what its name says."}
    shutil.rmtree(folder / "tmp", ignore_errors=True)
    if not end["ok"]:
        shutil.rmtree(folder / "out", ignore_errors=True)
    if folder.exists():
        write(folder / "end.json", end)


def lane(name):
    top = JOBS / name
    while True:
        try:
            top.mkdir(parents=True, exist_ok=True)
            ready = sorted((d for d in top.iterdir() if (d / "job.json").is_file() and not (d / "end.json").exists()), key=lambda d: d.stat().st_mtime)
            if ready:
                one(ready[0])
                continue
        except FileNotFoundError:
            pass  # taken away while it was being looked at
        except Exception:
            traceback.print_exc()
            time.sleep(5)
        time.sleep(.15)


def main():
    JOBS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(JOBS)) as d:
        do.CHIP = do.chip(d)
    print("Video chip:", do.CHIP or "not used", flush=True)
    for name in ("quick", "slow"):
        threading.Thread(target=lane, args=(name,), daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *a: os._exit(0))
    while True:
        write(JOBS / "alive.json", {"at": time.time(), "chip": bool(do.CHIP), "build": os.environ.get("BUILD", "")})
        time.sleep(3)


if __name__ == "__main__":
    main()
