"""What needs you: on the front page, and as notifications. Neither ever moves anything."""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta

from . import drive, move, push, tools, words

KINDS = {"review": ("Files to review", "Once a week, on Sunday"), "full": ("An account is filling up", "At 80%, 90%, or full within a month"),
         "gone": ("About to be deleted for good", "3 days before Drive empties its trash"), "done": ("A move finished", ""),
         "tools": ("A file is ready", "From Tools, when it took over a minute"), "stopped": ("A move stopped", "It needs you to continue"), "again": ("Connect again", "Google signed an account out")}
QUIET = {"from": "22:00", "until": "08:00"}
WARN = 3


def settings(store) -> dict:
    s = store.get("notify") or {}
    return {"on": {k: s.get("on", {}).get(k, True) for k in KINDS}, "quiet": {**QUIET, **s.get("quiet", {})}}


def is_quiet(store, now=None) -> bool:
    q, at = settings(store)["quiet"], (now or datetime.now()).strftime("%H:%M")
    a, b = q["from"], q["until"]
    return a <= at < b if a <= b else at >= a or at < b


def _full(store):
    """(account, percent, days left or None) for those worth a word."""
    out = []
    for a in store.accounts():
        if a["limit"] and a["used"] is not None:
            pct, days = a["used"] / a["limit"] * 100, drive.full_in(store, a["id"], a["limit"])
            soon = days if days is not None and days <= 30 else None
            if pct >= 80 or soon is not None:
                out.append((a, pct, soon))
    return out


def _leaving(store):
    """Files Attic put in the trash that Drive deletes in the next few days."""
    edge = time.time() - (move.TRASH_DAYS - WARN) * 86400
    return store.rows("SELECT * FROM archive WHERE trashed IS NOT NULL AND gone = 0 AND trashed < ?", edge)


def _lost(rows):
    return sum(not move.whole(a) for a in rows)


def needs(store) -> list[dict]:
    """The front page's list, most pressing first."""
    out, hidden = [], store.hidden()

    def add(key, title, sub, link, later=True):
        if not later or key not in hidden:
            out.append({"key": key, "title": title, "sub": sub, "link": link, "later": later})

    for a in store.accounts():
        if a["lost"]:
            add(f"again:{a['id']}", f"Connect {a['name']} again", "Google signed it out", "accounts", later=False)
    for j in store.rows("SELECT * FROM jobs WHERE state = 'stopped'"):
        add(f"stopped:{j['id']}", "A move stopped" if j["kind"] == "move" else "Attic had to stop", j["problem"] or "", f"job-{j['id']}", later=False)
    if store.accounts() and move.ready():
        add("nas", "Choose where files go", move.ready(), "nas", later=False)
    left = _leaving(store)
    if left:
        lost = _lost(left)
        add("gone", f"{words.plural(len(left), 'file')} about to be deleted for good", f"{words.plural(lost, 'copy', 'copies')} missing from the NAS" if lost else "The copies on the NAS are there", "trash", later=not lost)
    found = drive.pointed_out(store)
    if found:
        add("review", f"{words.plural(len(found), 'file')} to review", f"{words.size(sum(f['quota'] for f in found))} your rules point to", "review")
    for a, pct, soon in _full(store):
        free = f"{words.size(max(a['limit'] - a['used'], 0))} left"
        if pct >= 80:
            add(f"full:{a['id']}", f"{a['name']} is {min(int(pct), 100)}% full", free, f"account-{a['id']}")
        else:
            add(f"full:{a['id']}", f"{a['name']} fills up in about {words.plural(max(round(soon), 1), 'day')}", f"At the last month’s pace. {free}", f"account-{a['id']}")
    if not store.get("second_copy") and store.row("SELECT 1 FROM archive LIMIT 1"):
        add("copy", "The NAS has the only copy", "Set up a second one, in case the NAS fails", "copy")
    return out


def add(store, key, kind, title, text, link, sent=None) -> bool:
    """Once for each thing that happens, whatever `tick` comes round again."""
    if not settings(store)["on"][kind]:
        return False
    return bool(store.run("INSERT OR IGNORE INTO notices (key, kind, title, text, link, made, sent) VALUES (?, ?, ?, ?, ?, ?, ?)", key, kind, title, text, link, time.time(), sent))


def finished(store, job):
    """Called when a job ends."""
    items = store.rows("SELECT * FROM items WHERE job = ?", job["id"])
    link = f"job-{job['id']}"
    if job["state"] == "stopped":
        return add(store, f"stopped:{job['id']}:{int(job['finished'])}", "stopped", "A move stopped" if job["kind"] == "move" else "Attic had to stop", job["problem"] or "", link)
    if job["state"] != "done":
        return None  # you stopped it, so you know
    done, left = [i for i in items if i["state"] == "done"], [i for i in items if i["state"] == "left"]
    n, more = words.plural(len(done), "file"), f" {words.plural(len(left), 'file')} stayed where {'it was' if len(left) == 1 else 'they were'}." if left else ""
    held = words.size(sum(json.loads(i["was"]).get("quota") or 0 for i in done))
    title = {"move": f"{n} moved to the NAS", "duplicates": f"{words.plural(len(done), 'duplicate')} moved to Drive’s trash", "empty": "Drive’s trash is emptied", "swap": f"{n} swapped for {'a smaller one' if len(done) == 1 else 'smaller ones'}", "back": "Your file is back in Drive"}[job["kind"]]
    if not done:
        title = "Nothing was moved" if job["kind"] in ("move", "duplicates") else "Nothing was swapped" if job["kind"] == "swap" else "That didn’t work"
    return add(store, f"done:{job['id']}", "done", title, (f"{held} copied and checked." if job["kind"] == "move" and done else f"{held} freed." if job["kind"] == "empty" and done else "") + more, link)


def made(store, chore):
    """Called when a job in Tools ends. Quick ones finish while you watch."""
    if chore["state"] == "stopped" or chore["finished"] - chore["asked"] < 60:
        return None
    t = tools.tell(store, chore)
    if chore["state"] == "failed":
        return add(store, f"tools:{chore['id']}", "tools", "That didn’t work", f"{t['title']}. {t['problem']}", f"chore-{chore['id']}")
    return add(store, f"tools:{chore['id']}", "tools", f"{t['name']} {'is' if len(t['outs']) == 1 else 'are'} ready", (f"{t['now']}, was {t['was']}. " if t["smaller"] else "") + "Kept for a day, or until you save it.", f"chore-{chore['id']}")


def look(store, now=None):
    """Turns what needs you into notifications, each once."""
    now, hidden = now or datetime.now(), store.hidden()
    if now.weekday() == 6 and now.hour >= 10 and "review" not in hidden:
        found = drive.pointed_out(store)
        if found:
            add(store, f"review:{now:%G-%V}", "review", f"{words.plural(len(found), 'file is', 'files are')} ready to review", f"They would free {words.size(sum(f['quota'] for f in found))}. Nothing moves until you say so.", "review")
    full = {a["id"]: (a, pct, soon) for a, pct, soon in _full(store)}
    for a in store.accounts():
        if a["lost"]:
            add(store, f"again:{a['id']}:{int(a['lost'])}", "again", f"{a['name']} needs connecting again", "Attic can’t see its files until you do.", "accounts")
        pct = a["used"] / a["limit"] * 100 if a["limit"] and a["used"] is not None else 0
        for step in (80, 90):  # told again only after it's been well below
            if pct < step - 5:
                store.run("DELETE FROM notices WHERE key = ?", f"full:{a['id']}:{step}")
        if a["id"] not in full or f"full:{a['id']}" in hidden:
            continue
        could = sum(f["quota"] for f in drive.pointed_out(store) if f["account"] == a["id"])
        text = f"{words.size(max(a['limit'] - a['used'], 0))} left." + (f" {words.size(could)} there could move." if could else "")
        if pct >= 80:
            step = 90 if pct >= 90 else 80
            if step == 90:  # straight past both is one notification
                add(store, f"full:{a['id']}:80", "full", "", "", "", sent=time.time())
            add(store, f"full:{a['id']}:{step}", "full", f"{a['name']} is {min(int(pct), 100)}% full", text, f"account-{a['id']}")
        else:
            add(store, f"soon:{a['id']}:{now:%Y-%m}", "full", f"{a['name']} could be full in about {words.plural(max(round(full[a['id']][2]), 1), 'day')}", text, f"account-{a['id']}")
    left = _leaving(store)
    if left:
        fresh = [a for a in left if add(store, f"gone:{a['id']}:{int(a['trashed'])}", "gone", "", "", "trash", sent=time.time())]
        if fresh:  # one notification for all of them
            lost = _lost(fresh)
            add(store, f"gone:{now:%Y-%m-%d-%H%M}", "gone", f"{words.plural(len(fresh), 'file')} about to be deleted for good",
                f"Drive empties them from its trash in {WARN} days. " + (f"{words.plural(lost, 'copy is', 'copies are')} missing from the NAS, so look now." if lost else "The copies on the NAS are there."), "trash")


def deliver(store, now=None) -> int:
    """Sends what's waiting, unless it's quiet."""
    if is_quiet(store, now) or not store.row("SELECT 1 FROM phones LIMIT 1"):
        return 0
    n = 0
    for x in store.rows("SELECT * FROM notices WHERE sent IS NULL ORDER BY made"):
        if x["made"] < time.time() - 3 * 86400 or push.send(store, {"title": x["title"], "body": x["text"], "link": x["link"], "tag": x["key"]}):
            store.run("UPDATE notices SET sent = ? WHERE key = ?", time.time(), x["key"])
            n += 1
    store.run("DELETE FROM notices WHERE made < ? AND kind NOT IN ('full', 'gone')", (datetime.now() - timedelta(days=120)).timestamp())
    return n


def later(store, key, days):
    store.run("INSERT OR REPLACE INTO later VALUES (?, ?)", key, (date.today() + timedelta(days=days)).isoformat())
