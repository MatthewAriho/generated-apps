"""Puts the day together: reads the feed, works everything out, keeps it, and words it for the screens.

Everything here is a fixed rule. An AI would come in at `card`: it already holds the facts for
one stock, as tickers and percentages with nothing about you, and could add to `for` and `against`."""
from __future__ import annotations

import json
from datetime import date, datetime

from . import feed, filings, ideas, lessons, market, proof
from .words import day, moved, money, pct, plural, signed, weekday

STALE = 5  # days, enough for a long weekend


def update(store, fetch=feed) -> bool:
    """Brings in whatever is new. True if anything was."""
    latest = fetch.manifest()
    kept = {r["market"]: r["as_of"] for r in store.rows("SELECT market, as_of FROM parts")}
    new = {k: at for k, at in latest.items() if at["as_of"] > kept.get(k, "")}
    if not new:
        store.put("looked", datetime.now().isoformat(timespec="minutes"))
        return False
    parts, trouble = {}, None
    for k, at in latest.items():  # both, since each is needed to match US companies with their Canadian versions
        try:
            parts[k] = fetch.market(k, at)
        except feed.FeedError as e:
            trouble = e
    if not any(k in parts for k in new):
        raise trouble
    certs = ideas.certificates(parts["ca"]["stocks"], parts["us"]["stocks"]) if len(parts) == 2 else store.get("certs", {})
    home = ideas.at_home(parts["ca"]["stocks"], parts["us"]["stocks"]) if len(parts) == 2 else store.get("home", {})
    certs = {**certs, **home}
    store.put("certs", certs)
    store.put("home", home)
    fund = (parts.get("ca", {}).get("stocks", {}).get(proof.FUND) or {}).get("price") or store.get("fund")
    store.put("fund", fund)
    for k in sorted(new):
        if k in parts:
            _keep(store, fetch, parts[k], certs, home, fund)
    # Only what you're shown is scored, so the score is of what you could have done.
    picked = chosen(_parts(store))
    for k in sorted(new):
        if k in parts:
            proof.record(store, parts[k], picked)
    _compose(store)
    store.put("looked", datetime.now().isoformat(timespec="minutes"))
    if trouble:
        raise trouble
    return True


def _keep(store, fetch, part, certs, home, fund):
    """One market's day."""
    state, stocks = market.state(part["health"]), part["stocks"]
    proof.update(store, part, fund)
    short = ideas.short(part, state["state"], certs, proof.just_sold(store, part["as_of"]) | set(home))
    hopeful = ideas.hopefuls(part, home)  # a Canadian company is offered where it costs least: here
    need = list(dict.fromkeys([i["symbol"] for i in short] + [s["symbol"] for s in hopeful]))
    paths = [s for s in need if s in part["charts"]]
    charts = {s: feed.chart(raw, s) for s, raw in zip(paths, fetch.many([part["charts"][s] for s in paths]))}
    # The feed has full accounts for only some companies. The rest file theirs with the US regulator.
    charts.update(filings.fill(store, [s for s in hopeful if (charts.get(s["symbol"]) or {}).get("margin") is None]))
    reports = market.reports(part["calendar"])
    for i in short:
        i["chart"] = charts.get(i["symbol"])
        when = (i["chart"] or {}).get("reports") or reports.get(i["symbol"])
        if when and part["as_of"] < when <= i["out_by"]:
            i["against"] = ideas.against(i["stock"], when)
    judged = [ideas.judge(s, charts[s["symbol"]]) for s in hopeful if charts.get(s["symbol"])]
    long = ideas.long(judged, stocks, certs, charts)
    data = {"as_of": part["as_of"], "state": state, "sectors": market.sectors(stocks), "movers": market.movers(stocks), "coming": market.coming(part["calendar"], part["as_of"]),
            "indexes": market.indexes(part["key_markets"]), "funds": market.funds(stocks) if part["key"] == "ca" else [], "ideas": short + long, "judged": {j["symbol"]: j for j in judged}}
    with store.db() as db:
        db.execute("DELETE FROM stocks WHERE market = ?", (part["key"],))
        db.executemany("INSERT OR REPLACE INTO stocks VALUES (?, ?, ?, ?, ?)", [(s["symbol"], part["key"], s["name"], s["worth"], json.dumps(s)) for s in stocks.values()])
        db.execute("INSERT OR REPLACE INTO parts VALUES (?, ?, ?)", (part["key"], part["as_of"], json.dumps(data)))


def _parts(store) -> dict:
    return {r["market"]: json.loads(r["data"]) for r in store.rows("SELECT * FROM parts ORDER BY market")}


def _compose(store):
    """The day's read, kept so that tomorrow can say what changed."""
    parts = _parts(store)
    today = max(p["as_of"] for p in parts.values())
    was = store.row("SELECT data FROM days WHERE day < ? ORDER BY day DESC LIMIT 1", today)
    before = json.loads(was["data"])["states"] if was else {}
    all_ideas, coming = chosen(parts), [c for p in parts.values() for c in p["coming"]]
    lesson = lessons.choose(store, today, lessons.reasons(parts, all_ideas, coming, [m for p in parts.values() for m in p["movers"]]))
    old = store.row("SELECT data FROM days WHERE day = ?", today)
    seen = json.loads(old["data"])["ideas"] if old else []
    data = {"headline": market.headline(parts, before), "states": {k: p["state"]["state"] for k, p in parts.items()}, "lesson": lesson,
            "ideas": sorted(set(seen) | {f"{i['kind']}:{i['symbol']}" for i in all_ideas}), "before": json.loads(was["data"])["ideas"] if was else []}
    store.run("INSERT OR REPLACE INTO days VALUES (?, ?)", today, json.dumps(data))


# ── what the screens show ──
def old(as_of) -> bool:
    return (date.today() - date.fromisoformat(as_of)).days > STALE


def today(store) -> dict:
    parts, latest = _parts(store), store.row("SELECT * FROM days ORDER BY day DESC LIMIT 1")
    if not parts or not latest:
        return {"ready": False}
    d = json.loads(latest["data"])
    trees = []
    for k in ("ca", "us"):
        if k not in parts:
            continue
        p, s = parts[k], parts[k]["state"]
        trees.append({"key": k, "name": market.NAMES[k].replace("The ", ""), "state": s["state"] or "unknown", "said": market.STATES.get(s["state"], "Not known"), "leaves": round((s["above"] or 0) / 5), "above": s["above"] is not None and f"{s['above']:.0f}%",
                      "advice": market.advice(s), "checks": s["checks"], "when": day(p["as_of"]),
                      "sectors": [{"name": x["name"], "said": signed(x["month"]), "sub": f"{x['above']} of every 100 are above their 50-day average"} for x in p["sectors"]]})
    late = max(p["as_of"] for p in parts.values())
    ups = [{"symbol": m["symbol"], "name": m["name"], "sub": m["sector"], "said": signed(m["day"])} for k in ("us", "ca") if k in parts for m in parts[k]["movers"]]
    coming = sorted((c for p in parts.values() for c in p["coming"] if c["day"] >= date.today().isoformat()), key=lambda c: (c["day"], -c["worth"]))
    return {"ready": True, "date": weekday(late), "old": old(late), "headline": d["headline"], "trees": trees, "lesson": lessons.view(store, d["lesson"]["id"], d["lesson"]["today"]),
            "indexes": [{"name": i["name"], "said": signed(i["day"])} for k in ("ca", "us") if k in parts for i in parts[k]["indexes"]], "movers": ups,
            "coming": [{"symbol": c["symbol"], "name": c["name"], "when": weekday(c["day"])} for c in coming[:8]], "strength": strength(parts), "watching": watching(store)}


def strength(parts) -> str:
    """Where the rise is, in a sentence."""
    out = []
    for k, p in parts.items():
        kinds = p["sectors"]
        if len(kinds) >= 3:
            out.append(f"In {market.NAMES[k].replace('The', 'the')}, {kinds[0]['name'].lower()} did best over the last month (typically {moved(kinds[0]['month'])}) and {kinds[-1]['name'].lower()} did worst ({moved(kinds[-1]['month'])}).")
    return " ".join(out)


def chosen(parts) -> list[dict]:
    """The best five of each kind, from both markets."""
    every = [i for p in parts.values() for i in p["ideas"]]
    short = sorted((i for i in every if i["kind"] == "short"), key=lambda i: (-(i["on"] + i["early"] + (i["stock"]["cur"] == "CAD" or bool(i["cdr"]))), i["symbol"]))[:5]
    long = [i for i in every if i["kind"] == "long"]
    # Turn about, so one market doesn't push the other out.
    return short + sorted(long, key=lambda i: ([x for x in long if x["stock"]["market"] == i["stock"]["market"]].index(i), i["stock"]["market"]))[:5]


def _why(i) -> str:
    """The reason that tells it apart: how it's growing, or how it compares."""
    if i["kind"] == "long":
        return next(t for t in i["for"] if t.startswith("Sales")) if any(t.startswith("Sales") for t in i["for"]) else i["for"][0]
    on = {x["key"]: x["text"] for x in ideas.signals(i["stock"]) if x["on"]}
    return on.get("grow") or on.get("lead") or i["for"][0]


def _line(i, before) -> dict:
    s = i["stock"]
    return {"symbol": s["symbol"], "name": s["name"], "kind": i["kind"], "price": money(s["price"], s["cur"]), "where": market.NAMES[s["market"]].replace("The ", ""), "early": i["early"],
            "new": bool(before) and f"{i['kind']}:{s['symbol']}" not in before, "why": _why(i), "spark": s["spark"],
            "sub": f"{i['on']} of 6 checks" if i["kind"] == "short" else s["industry"]}


def shown(store) -> dict:
    """The Ideas tab."""
    parts, latest = _parts(store), store.row("SELECT * FROM days ORDER BY day DESC LIMIT 1")
    if not parts or not latest:
        return {"ready": False}
    before, late = json.loads(latest["data"])["before"], max(p["as_of"] for p in parts.values())
    picked = chosen(parts)
    short, long = [i for i in picked if i["kind"] == "short" and not old(late)], [i for i in picked if i["kind"] == "long"]
    none = ("These figures are too old to act on." if old(late) else "The markets are in poor shape, so there’s nothing worth the risk today." if all(p["state"]["state"] == "poor" for p in parts.values())
            else "Nothing passed enough of the checks today. That’s normal, and waiting is a choice too.")
    poor = [market.NAMES[k] for k, p in parts.items() if p["state"]["state"] == "poor"]
    return {"ready": True, "when": day(late), "short": [_line(i, before) for i in short], "none": none, "note": f"{poor[0]} is in poor shape, so there are no short-term ideas from there today." if len(poor) == 1 and short else "",
            "long": [_line(i, before) for i in long], "funds": [{"symbol": f["symbol"], "name": f["name"], "way": f["way"], "text": f["text"], "short": f["symbol"].replace(".TO", "")} for p in parts.values() for f in p["funds"]]}


def find(store, words) -> list[dict]:
    words = " ".join(str(words).split())[:40]
    if not words:
        return []
    like = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = store.rows("""SELECT symbol, name, market FROM stocks WHERE symbol LIKE ?1 || '%' ESCAPE '\\' OR name LIKE ?1 || '%' ESCAPE '\\' OR name LIKE '% ' || ?1 || '%' ESCAPE '\\'
        ORDER BY symbol != upper(?2) AND symbol != upper(?2) || '.TO', worth DESC LIMIT 25""", like, words)
    return [{"symbol": r["symbol"], "name": r["name"], "where": market.NAMES[r["market"]].replace("The ", "")} for r in rows]


def card(store, symbol):
    """Everything about one stock: the case for, the case against, and the numbers to act by."""
    s, parts = store.stock(symbol), _parts(store)
    if not s:
        return None
    p = parts.get(s["market"], {})
    mine = {i["kind"]: i for i in p.get("ideas", []) if i["symbol"] == symbol}
    i, long = mine.get("short"), mine.get("long")
    name, said = ideas.verdict(s)
    certs, judged = store.get("certs", {}), p.get("judged", {}).get(symbol)
    home = store.get("home", {}).get(symbol)
    years = "It’s judged by its Toronto listing, where it costs you less to buy." if home else ideas.years(s, judged, long)
    of = store.stock(next((us for us, ca in certs.items() if ca == symbol), "")) if s["cdr"] else None
    if of:  # the Canadian-dollar version of a US stock: the business is judged over there
        there = parts.get("us", {})
        shown = any(x["symbol"] == of["symbol"] and x["kind"] == "long" for x in there.get("ideas", []))
        years = f"This is {of['name']} in Canadian dollars. " + ("It’s one of the ideas for years." if shown else ideas.years(of, there.get("judged", {}).get(of["symbol"]), False))
    chart = (i or long or {}).get("chart") or {}
    if long and not i and name in ("Weak", "Losing steam", "Going sideways"):
        said = "The price isn’t rising at the moment. For something you’d keep for years, the business matters more."
    out = {"symbol": symbol, "short": symbol.replace(".TO", ""), "name": s["name"], "price": money(s["price"], s["cur"]), "when": day(p["as_of"]) if p else "", "day": signed(s["day"]) if s["day"] is not None else "",
           "verdict": name, "said": said, "about": chart.get("about") or "", "watched": bool(store.row("SELECT 1 FROM watching WHERE symbol = ?", symbol)),
           "facts": [[n, v] for n, v in (("Kind", s["industry"] or s["sector"]), ("Last week", _s(s["week"])), ("Last month", _s(s["month"])), ("Last 3 months", _s(s["quarter"])), ("Last 6 months", _s(s["half"])),
                                         ("An ordinary day’s move", pct(s["swing"]) if s["swing"] else None), ("Next results", day(chart["reports"]) if chart.get("reports") else None), ("Accounts up to", day((judged or {})["to"]) if (judged or {}).get("to") else None)) if v],
           "closes": chart.get("closes") or [], "money": "US$" if s["cur"] == "USD" else "$", "kinds": list(mine), "plan": None, "years": years.strip()}
    if s["company"] and s["ok"]:
        out["for"], out["against"] = (i or {}).get("for") or [x["text"] for x in ideas.signals(s) if x["on"]], (i or {}).get("against") or ideas.against(s)
    else:  # a fund: company checks don't apply
        out["for"], out["against"] = [], []
    if long:
        if not i:
            out["for"], out["against"] = long["for"], long["against"]
    if i and not old(p["as_of"]):
        c = ideas.cost(s)
        lose = i["risk"] + c
        out["plan"] = {"rows": [["Buy between", f"{money(i['low'], s['cur'])} and {money(i['top'], s['cur'])}"], ["Sell if it closes below", f"{money(i['leave'], s['cur'])}, {pct(i['risk'])} down"], ["Sell anyway by", day(i["out_by"])], ["Costs to buy and sell", f"About {pct(c)}" + (" (0.3% for the Canadian-dollar version)" if symbol in certs else "")]],
                       "leave": i["leave"], "said": f"If it goes above {money(i['top'], s['cur'])} before you buy, let it go. With $100 in it, hitting the exit price loses about ${lose:.0f}, costs included. It can fall past that overnight."}
    if s["cur"] == "USD" and symbol in certs:
        out["cdr"] = {"symbol": certs[symbol], "short": certs[symbol].replace(".TO", ""), "text": "The same company in Canadian dollars, with no currency fee."}
    return out


def _s(x):
    return None if x is None else signed(x)


def watch(store, symbol, on):
    if not on:
        return store.run("DELETE FROM watching WHERE symbol = ?", symbol)
    s = store.stock(symbol)
    if not s:
        return 0
    i = next((i for i in _parts(store).get(s["market"], {}).get("ideas", []) if i["symbol"] == symbol and i["kind"] == "short"), {})
    return store.run("INSERT OR REPLACE INTO watching VALUES (?, ?, ?, ?, ?)", symbol, date.today().isoformat(), s["price"], i.get("leave"), i.get("out_by"))


def watching(store) -> list[dict]:
    out = []
    for w in store.rows("SELECT * FROM watching ORDER BY since DESC, symbol"):
        s = store.stock(w["symbol"])
        if not s:
            out.append({"symbol": w["symbol"], "name": w["symbol"], "sub": "The feed doesn’t cover it any more", "said": "", "act": False})
            continue
        leave, due = w["leave"] is not None and s["price"] <= w["leave"], bool(w["out_by"]) and w["out_by"] <= date.today().isoformat()
        out.append({"symbol": s["symbol"], "name": s["name"], "act": leave or due, "said": signed(s["day"]) if s["day"] is not None else "",
                    "sub": f"Below its exit price of {money(w['leave'], s['cur'])}" if leave else f"Its time was up on {day(w['out_by'])}" if due else f"{ideas.verdict(s)[0]}. {moved((s['price'] / w['price'] - 1) * 100).capitalize()} since {day(w['since'])}"})
    return out


def digest(store) -> tuple:
    """The week in a line or two."""
    days = [json.loads(r["data"]) for r in store.rows("SELECT data FROM days ORDER BY day DESC LIMIT 5")]
    if not days:
        return None
    short = {i for d in days for i in d["ideas"] if i.startswith("short:")}
    text = f"{plural(len(short), 'short-term idea')} this week. " if short else "No short-term ideas passed the checks this week. "
    act = sum(w["act"] for w in watching(store))
    return days[0]["headline"], text + (f"{plural(act, 'stock')} you’re watching {'needs' if act == 1 else 'need'} a decision." if act else f"This week’s lesson: {lessons.LESSONS[days[0]['lesson']['id']][0].lower()}.")
