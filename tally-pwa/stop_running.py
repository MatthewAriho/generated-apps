"""Stop whichever Tally is running, before deploy.sh starts the new one.

    sudo python3 stop_running.py PORT DATA_DIR

Finds it by who is listening on the port. Searching by command line relied on
pgrep and pkill, which not every NAS has, and couldn't stop a copy in Docker:
that comes straight back. Runs as root so it can see everyone's programs.
If the running copy kept its data somewhere else, that is brought over first.
"""
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time


def listeners(port):
    """Process ids listening on a TCP port."""
    sockets = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table) as fh:
                rows = [line.split() for line in fh][1:]
        except OSError:
            continue
        sockets |= {f"socket:[{r[9]}]" for r in rows if r[3] == "0A" and int(r[1].rsplit(":", 1)[1], 16) == port}
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")) if sockets else ():
        try:
            if any(os.readlink(f"/proc/{pid}/fd/{fd}") in sockets for fd in os.listdir(f"/proc/{pid}/fd")):
                found.append(int(pid))
        except OSError:
            pass  # gone already, or not ours to see
    return found


def read(pid, name):
    try:
        with open(f"/proc/{pid}/{name}", "rb") as fh:
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def container_of(cgroup):
    """The Docker container a /proc/PID/cgroup belongs to, or None."""
    m = re.search(r"docker[/-]([0-9a-f]{64})", cgroup)
    return m.group(1) if m else None


def bring_data(pid, data_dir):
    """The running copy's data is the current data, wherever it kept it."""
    env = dict(x.split("=", 1) for x in read(pid, "environ").split("\0") if "=" in x)
    folder = env.get("TALLY_DATA_DIR") or os.path.join(env.get("HOME", "/root"), ".tally")
    live, ours = f"/proc/{pid}/root{folder}/tally.db", os.path.join(data_dir, "tally.db")
    if not os.path.exists(live) or (os.path.exists(ours) and os.path.samefile(live, ours)):
        return
    new = f"{ours}.new"
    if os.path.exists(new):
        os.remove(new)
    src, dst = sqlite3.connect(live), sqlite3.connect(new)
    src.backup(dst)
    src.close()
    dst.close()
    if os.path.exists(ours):
        aside = os.path.join(data_dir, f"tally-before-{int(time.time())}.db")
        old, copy = sqlite3.connect(ours), sqlite3.connect(aside)
        old.backup(copy)  # not a rename: recent changes can still be in the -wal file
        old.close()
        copy.close()
        for extra in ("-wal", "-shm"):
            if os.path.exists(ours + extra):
                os.remove(ours + extra)
        print(f"   {ours} wasn't the one in use. It's kept as {aside}")
        give_back(aside)
    os.replace(new, ours)
    give_back(ours)
    print(f"   Brought the running copy's data over from {folder}")


def give_back(path):
    """sudo made it; it should belong to whoever ran deploy.sh."""
    if os.environ.get("SUDO_UID"):
        os.chown(path, int(os.environ["SUDO_UID"]), int(os.environ.get("SUDO_GID", -1)))


def main(port, data_dir):
    for pid in listeners(port):
        command = read(pid, "cmdline").replace("\0", " ").strip()
        if "main:app" not in command:
            sys.exit(f"ERROR: port {port} belongs to something that isn't Tally: {command or 'unknown'} (process {pid})")
        bring_data(pid, data_dir)
        box = container_of(read(pid, "cgroup"))
        print(f"   Stopping process {pid}{f' in Docker container {box[:12]}' if box else ''}")
        if box:  # stopped, not deleted; and it mustn't come back at the next restart
            subprocess.run(["docker", "update", "--restart=no", box], check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["docker", "stop", box], check=True, stdout=subprocess.DEVNULL)
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    for i in range(40):
        left = listeners(port)
        if not left:
            return
        if i == 20:
            for pid in left:
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.5)
    sys.exit(f"ERROR: port {port} is still taken, by process {listeners(port)}")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
