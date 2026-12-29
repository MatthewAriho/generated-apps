"""Which stocks look promising, by fixed rules, with the case for and against each."""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import market
from .words import day, moved, pct

HOLD = 42          # days before a short-term idea is over, whatever it did
MOST = {"good": 5, "mixed": 3}
NEED = {"good": 4, "mixed": 5}  # of the six signals
CDR_ODD = {"LLY", "IBM", "UPS"}  # where the certificate's name isn't how the company's starts


def cost(s) -> float:
    """Percent lost getting in and out from a Canadian-dollar account: the fee each way, and the gap between buying and selling prices."""
    return 3.2 if s["cur"] == "USD" else .3


def certificates(ca, us) -> dict:
    """US symbol -> the Canadian-dollar version of it (a CDR), which has no currency fee."""
    def plain(name):
        return re.sub(r"[^a-z0-9 ]", "", name.lower())
    out, big = {}, sorted((s for s in us.values() if s["company"]), key=lambda s: -s["worth"])
    for c in ca.values():
        if not c["cdr"]:
            continue
        name, base = plain(c["name"].split(" CDR")[0]), c["symbol"][:-3]
        same = us.get(base)
        if same and (base in CDR_ODD or plain(same["name"]).startswith(name.split(" ")[0] + " ")):
            out.setdefault(base, c["symbol"])
            continue
        hit = next((s for s in big if (plain(s["name"]) + " ").startswith(name + " ")), None)
        if hit:
            out.setdefault(hit["symbol"], c["symbol"])
    return out


def signals(s) -> list[dict]:
    """Six things that tend to be there before a good run. `on` is None where the feed doesn't say."""
    out = []

    def add(key, on, yes, no):
        out.append({"key": key, "on": on, "text": yes if on else no})

    h, a, b, g, e, r = s["below_high"], s["strength"], s["buyers"], s["group"], s["earnings"], s["sales"]
    near = None if h is None else h <= 10
    add("high", near, "At its highest price in a year." if h is not None and h < .5 else f"Close to its highest price in a year, {pct(h or 0)} below.", f"{pct(h or 0)} below its highest price in a year.")
    lead = None if a is None or s["strength3"] is None else a >= 80 and s["strength3"] >= 70
    add("lead", lead, f"Has done better than {a or 0:.0f} of every 100 stocks lately.", "Hasn’t clearly beaten most other stocks lately.")
    add("group", None if g is None else g <= 40, "Companies like it are doing well too.", "Companies like it aren’t among the strongest.")
    add("buyers", None if b is None else b >= 1.3, "In the last two weeks more shares changed hands on days it rose than on days it fell.", "The last two weeks don’t show buyers in charge.")
    grow = None if e is None and r is None else (e or 0) >= 20 or (r or 0) >= 15
    add("grow", grow, f"Profit per share {'more than doubled' if (e or 0) >= 100 else f'is up {pct(e)}'} in a year." if (e or 0) >= 20 else f"Sales are up {pct(r or 0)} in a year.", "Neither sales nor profits are growing fast.")
    add("quiet", s["ready"] or s["quiet"] >= 3, "The price has gone quiet near its high. A move out of a quiet spell is where many runs start.", "It hasn’t paused, so there’s no clear place to get in.")
    return out


def jumped(s) -> bool:
    return (s["week"] or 0) >= 12 or (s["month"] or 0) >= 25 or (s["above50"] or 0) >= 15


def early(s) -> bool:
    """Strong, but hasn't run yet."""
    return s["month"] is not None and -5 <= s["month"] < 10 and s["above50"] is not None and 0 <= s["above50"] < 8


def verdict(s) -> tuple:
    """(short name, a sentence) for any stock at all."""
    if not s["ok"] or s["stage"] is None or s["month"] is None or s["above50"] is None:
        return "Not enough to go on", "The feed doesn’t have enough history for this one."
    if jumped(s):
        return "Already jumped", f"It’s {moved(s['month'])} in a month and {pct(s['above50'])} above its 50-day average. Stocks that have just jumped did worst in the feed’s own records."
    if s["state"] in ("exit_risk", "deteriorating") or s["stage"] == 4:
        return "Weak", "It’s falling, or has just broken down. The usual mistake is to buy because it looks cheap."
    if s["stage"] == 2:
        return ("Early strength", "It’s in a steady rise and hasn’t run far yet.") if early(s) else ("Rising", "It’s in a steady rise, and some of the move has happened.")
    return ("Losing steam", "The rise has flattened out. It could go either way from here.") if s["stage"] == 3 else ("Going sideways", "It has no clear direction yet.")


def against(s, reports=None) -> list[str]:
    out = [x["text"] for x in signals(s) if x["on"] is False]
    if reports:
        out.insert(0, f"It reports results on {day(reports)}. The price can jump either way overnight, straight past any exit price.")
    if s["cur"] == "USD":
        out.append("It trades in US dollars. From a Canadian-dollar account, changing money costs about 1.5% to buy and 1.5% to sell.")
    if (s["swing"] or 0) >= 4:
        out.append(f"It’s jumpy: it moves about {pct(s['swing'])} on an ordinary day.")
    out.append("Passing these checks tilts the odds a little. Plenty that pass still lose money.")
    return out


def short(part, state, certs, sold=()) -> list[dict]:
    """Ideas for the next few weeks. None at all in a poor market."""
    if state not in MOST:
        return []
    soon = (date.fromisoformat(part["as_of"]) + timedelta(days=10)).isoformat()
    reporting, found = market.reports(part["calendar"]), []
    for s in part["stocks"].values():
        if s["symbol"] in sold or not market.liquid(s) or s["stage"] != 2 or jumped(s) or s["state"] not in ("watch", "setup_ready") or not s["swing"] or (s["below_high"] or 99) > 15:
            continue
        if part["as_of"] <= (reporting.get(s["symbol"]) or "9") <= soon:
            continue  # days before results it's a coin toss
        on = sum(bool(x["on"]) for x in signals(s))
        if on >= NEED[state]:
            free = s["cur"] == "CAD" or s["symbol"] in certs
            found.append((on + early(s) + free, s["score"], on, s))
    found.sort(key=lambda f: (-f[0], -f[1], f[3]["symbol"]))
    out, sectors, names = [], {}, set()
    for _, _, on, s in found:
        if s["name"] in names or sectors.get(s["sector"], 0) >= 2:
            continue  # two of a kind is one bet, twice
        names.add(s["name"])
        sectors[s["sector"]] = sectors.get(s["sector"], 0) + 1
        risk = min(max(2.5 * s["swing"], 5), 12)
        out.append({**_card(s, certs), "kind": "short", "on": on, "early": early(s), "low": s["price"] * (1 - s["swing"] / 100), "top": s["price"] * (1 + s["swing"] / 200),
                    "risk": risk, "leave": s["price"] * (1 - risk / 100), "out_by": (date.fromisoformat(part["as_of"]) + timedelta(days=HOLD)).isoformat()})
        if len(out) == MOST[state]:
            break
    return out


def _card(s, certs) -> dict:
    return {"symbol": s["symbol"], "stock": s, "cdr": certs.get(s["symbol"]), "for": [x["text"] for x in signals(s) if x["on"]], "against": against(s)}


def hopefuls(part) -> list[dict]:
    """Big growing companies worth checking the accounts of: only those the feed has accounts for."""
    fit = [s for s in part["stocks"].values() if market.liquid(s) and s["symbol"] in part["charts"] and s["worth"] >= (1e9 if part["key"] == "ca" else 5e9)
           and s["stage"] in (1, 2, 3) and s["state"] not in ("exit_risk", "deteriorating") and (s["sales"] or 0) >= 6 and (s["half"] or 0) > 0 and (s["strength"] or 0) >= 55]
    return sorted(fit, key=lambda s: (-min(s["sales"], 40) - (s["strength"] or 0) / 2, s["symbol"]))[:24]


def checks(c, s) -> list[tuple]:
    """What the accounts say. Banks and property borrow as a business, so debt isn't held against them."""
    pe = c["ahead_pe"] or c["pe"]
    out = [(c["margin"] is not None and c["margin"] >= 10, f"Keeps {pct(c['margin'] or 0)} of its sales as profit.", "Keeps little of its sales as profit." if c["margin"] is not None else ""),
           (c["roe"] is not None and c["roe"] >= 12, f"Earns {pct(c['roe'] or 0)} a year on the money its owners have in it.", "Doesn’t earn much on the money its owners have in it." if c["roe"] is not None else ""),
           ((s["sales"] or 0) >= 10, f"Sales are up {pct(s['sales'] or 0)} in a year.", "Sales are growing slowly."),
           (bool(pe) and pe <= 30, f"Costs {pe or 0:.0f} times a year’s profit, which isn’t extreme.", f"Costs {pe:.0f} times a year’s profit, so a lot of growth is already in the price." if pe else "")]
    if s["sector"] not in ("Banks and finance", "Property", "Utilities"):
        out.append((c["debt"] is not None and c["debt"] <= 1, "Doesn’t owe much for its size.", "Owes a lot for its size." if c["debt"] is not None else ""))
    if s["sector"] in ("Energy", "Mining and materials") or "Shipping" in s["industry"]:
        # In a boom these look cheap and profitable, right before they aren't.
        out.append((False, "", "Its profits rise and fall with the price of what it sells or ships. Today’s figures may be as good as they get."))
    return out


def long(pairs, certs, most=5) -> list[dict]:
    """Ideas to hold for years, from (stock, its accounts)."""
    found = []
    for s, c in pairs:
        if not c:
            continue
        told = checks(c, s)
        on = sum(bool(t[0]) for t in told)
        if on >= len(told) - 1 and told[0][0]:
            found.append((on / len(told), s["cur"] == "CAD" or s["symbol"] in certs, s["strength"] or 0, s, c, told))
    found.sort(key=lambda f: (-f[0], -f[1], -f[2], f[3]["symbol"]))
    out, sectors, names = [], {}, set()
    for _, _, _, s, c, told in found:
        if s["name"] in names or sectors.get(s["sector"], 0) >= 2:
            continue
        names.add(s["name"])
        sectors[s["sector"]] = sectors.get(s["sector"], 0) + 1
        against = [t[2] for t in told if not t[0] and t[2]]
        if jumped(s):
            against.append(f"It’s {moved(s['month'] or 0)} in a month. For something you’d keep for years, there’s no rush.")
        if s["cur"] == "USD":
            against.append("It trades in US dollars, so changing money costs about 1.5% when you buy. Over years that matters much less.")
        against.append("Any one company can go wrong in ways no figure shows. A fund that owns everything can’t go to nothing.")
        out.append({"symbol": s["symbol"], "stock": s, "cdr": certs.get(s["symbol"]), "kind": "long", "on": sum(bool(t[0]) for t in told), "early": False,
                    "for": [t[1] for t in told if t[0]], "against": against, "chart": c})
        if len(out) == most:
            break
    return out
