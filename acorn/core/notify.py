"""Three kinds of notification, and no more: the week, a strong new idea, and a reason to sell."""
from __future__ import annotations

import json
import time
from datetime import datetime

from . import daily, push
from .words import listed

KINDS = {"week": ("The week in brief", "On Sunday morning"), "strong": ("A strong new idea", "In the evening, only in a good market, when one passes every check"),
         "sell": ("Time to decide", "Something you watch is below its exit price, or its time is up")}
EVENING, UNTIL = 18, 22


def settings(store) -> dict:
    kept = store.get("notify") or {}
    return {k: kept.get(k, True) for k in KINDS}


def add(store, key, kind, title, text, link) -> bool:
    if not settings(store)[kind]:
        return False
    return bool(store.run("INSERT OR IGNORE INTO notices (key, kind, title, text, link, made) VALUES (?, ?, ?, ?, ?, ?)", key, kind, title, text, link, time.time()))


def look(store, now=None):
    """Works out what's worth saying. Each thing is said once."""
    now = now or datetime.now()
    latest = store.row("SELECT * FROM days ORDER BY day DESC LIMIT 1")
    if not latest or daily.old(latest["day"]):
        return
    if now.weekday() == 6 and now.hour >= 10:
        title, text = daily.digest(store)
        add(store, f"week:{now:%G-%V}", "week", title, text, "today")
    if not EVENING <= now.hour < UNTIL:
        return
    before = set(json.loads(latest["data"])["before"])
    parts = daily._parts(store)
    strong = [i for i in daily.chosen(parts) if parts[i["stock"]["market"]]["state"]["state"] == "good" and not daily.old(parts[i["stock"]["market"]]["as_of"]) and i["kind"] == "short" and i["on"] == 6 and i["early"] and f"short:{i['symbol']}" not in before]
    # On the very first day everything is new, which isn't news.
    if strong and store.row("SELECT 1 FROM days WHERE day < ?", latest["day"]):
        names = [i["stock"]["name"] for i in strong[:3]]
        add(store, f"strong:{latest['day']}", "strong", "A strong new idea" if len(strong) == 1 else "Strong new ideas", f"{listed(names)} passed all six checks. The case against is there too.", f"stock-{strong[0]['symbol']}" if len(strong) == 1 else "ideas")
    for w, row in zip(daily.watching(store), store.rows("SELECT * FROM watching ORDER BY since DESC, symbol")):
        if w["act"]:
            add(store, f"sell:{w['symbol']}:{row['since']}:{'exit' if w['sub'].startswith('Below') else 'time'}", "sell", f"Time to decide on {w['name']}", f"{w['sub']}. The plan was to sell.", f"stock-{w['symbol']}")


def deliver(store, now=None) -> int:
    """Sends what's waiting, between 8 in the morning and 10 at night."""
    if not 8 <= (now or datetime.now()).hour < UNTIL or not store.row("SELECT 1 FROM phones LIMIT 1"):
        return 0
    n = 0
    for x in store.rows("SELECT * FROM notices WHERE sent IS NULL ORDER BY made"):
        if x["made"] < time.time() - 2 * 86400 or push.send(store, {"title": x["title"], "body": x["text"], "link": x["link"], "tag": x["key"]}):
            store.run("UPDATE notices SET sent = ? WHERE key = ?", time.time(), x["key"])
            n += 1
    return n
