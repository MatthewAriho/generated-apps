"""What state a market is in, and what's moving: fixed rules, each with its reason."""
from __future__ import annotations

from .feed import day, num, text
from .words import listed, moved, pct, plural

NAMES = {"ca": "Canada", "us": "The US"}
STATES = {"good": "Good", "mixed": "Mixed", "poor": "Poor"}
WANTED = {"^GSPTSE": "Canada’s main index", "SPY": "S&P 500, big US companies", "QQQ": "Nasdaq 100, mostly tech", "IWM": "Small US companies", "GLD": "Gold", "TLT": "US government bonds"}
# Listed in Toronto in Canadian dollars, so buying one costs no currency fee.
FUNDS = {"XEQT.TO": "The whole world in one fund", "XIC.TO": "All of Canada", "VFV.TO": "S&P 500, big US companies", "XQQ.TO": "Nasdaq 100, mostly tech", "XEF.TO": "Europe, Japan and Australia",
         "XEC.TO": "Emerging markets", "XIT.TO": "Canadian tech", "XEG.TO": "Canadian oil and gas", "ZEB.TO": "Canadian banks", "XGD.TO": "Gold miners", "XRE.TO": "Canadian property",
         "XUT.TO": "Canadian utilities", "XMA.TO": "Canadian mining and materials", "XST.TO": "Canadian food and grocery", "XHC.TO": "Healthcare worldwide", "ZLB.TO": "Steady Canadian companies", "VDY.TO": "Canadian dividend payers", "ZAG.TO": "Canadian bonds"}


def state(health) -> dict:
    """Good, mixed or poor. Each check is worth one either way."""
    b, parts = health.get("breadth_divergence") or {}, health.get("components") or {}
    checks = []

    def check(key, good, bad, title, said):
        checks.append({"key": key, "mark": 1 if good else -1 if bad else 0, "title": title, "text": said})

    far, near = num(parts.get("dist_from_200dma")), num(parts.get("dist_from_50dma"))
    if far is not None and near is not None:
        up, down = far > 0 and near > 0, far < 0 and near < 0
        check("direction", up, down, "Direction", "The index is above its average for both the last 50 and the last 200 days." if up else "The index is below its average for both the last 50 and the last 200 days." if down else "The index is above one of its averages, 50 days or 200 days, and below the other.")
    above = num(b.get("above_sma200_pct"), 0, 100)
    if above is not None:
        check("breadth", above >= 50, above < 40, "How many are joining in", f"{above:.0f} of every 100 stocks are above their own average for the last 200 days.")
    highs, lows = num(b.get("new_high_52week_count"), 0), num(b.get("new_low_52week_count"), 0)
    if highs is not None and lows is not None and highs + lows:
        check("highs", highs > 1.25 * lows, lows > 1.25 * highs, "New highs and lows", f"{plural(int(highs), 'stock')} at the highest price in a year, {int(lows):,} at the lowest.")
    fear = num(health.get("vix"), 1, 200)
    if fear is not None:
        check("fear", fear < 20, fear > 28, "Nerves", f"The VIX, which measures how big a swing traders expect, is {fear:.0f}. " + ("Under 20 is calm." if fear < 20 else "Over 28 is worried." if fear > 28 else "Between 20 and 28 is uneasy."))
    heavy = num(health.get("distribution_day_count"), 0, 60)
    if heavy is not None:
        check("selling", heavy <= 3, heavy >= 6, "Heavy selling", f"{plural(int(heavy), 'day')} of heavy selling in the last five weeks. " + ("Three or fewer is normal." if heavy <= 3 else "Six or more is a warning." if heavy >= 6 else "Four or five is worth noticing."))
    total, marks = sum(c["mark"] for c in checks), {c["key"]: c["mark"] for c in checks}
    if len(checks) < 3:
        return {"state": None, "checks": checks, "above": above, "fear": fear}
    good = total >= 2 and marks.get("direction", 0) > 0 and marks.get("breadth", 0) >= 0
    # A falling index that few stocks escape is poor, however calm traders are about it.
    poor = total <= -2 or marks.get("direction", 0) < 0 and marks.get("breadth", 0) < 0
    return {"state": "good" if good else "poor" if poor else "mixed", "checks": checks, "above": above, "fear": fear,
            "heavy": heavy, "highs": highs, "lows": lows, "off_high": num(b.get("index_off_high_pct"), -100, 0)}


def liquid(s) -> bool:
    """A real company that trades enough to get out of."""
    ca = s["market"] == "ca"
    return s["ok"] and s["company"] and s["price"] >= (2 if ca else 5) and s["traded"] >= (1e6 if ca else 1e7) and s["worth"] >= (2e8 if ca else 5e8)


def sectors(stocks) -> list[dict]:
    """Kinds of company, best month first."""
    kinds = {}
    for s in stocks.values():
        if liquid(s) and s["sector"] and s["month"] is not None and s["above50"] is not None:
            kinds.setdefault(s["sector"], []).append(s)
    out = []
    for name, group in kinds.items():
        if len(group) >= 6:
            months = sorted(s["month"] for s in group)
            out.append({"name": name, "month": months[len(months) // 2], "above": round(100 * sum(s["above50"] > 0 for s in group) / len(group)), "count": len(group)})
    return sorted(out, key=lambda x: -x["month"])


def movers(stocks) -> list[dict]:
    """The big companies that moved most in the day: to know about, not to chase."""
    floor = 2e9 if any(s["market"] == "ca" for s in stocks.values()) else 1e10
    big = sorted((s for s in stocks.values() if liquid(s) and s["worth"] >= floor and s["day"] is not None), key=lambda s: s["day"])
    picked = [s for s in big[::-1][:3] if s["day"] >= 3] + [s for s in big[:3] if s["day"] <= -3]
    return [{k: s[k] for k in ("symbol", "name", "day", "sector")} for s in picked]


def coming(calendar, as_of) -> list[dict]:
    """Big companies about to report."""
    out = []
    for week in calendar.get("weeks") or []:
        for d in week.get("days") or []:
            when = day(d.get("date"))
            for e in d.get("entries") or []:
                worth = num(e.get("market_cap_usd"), 0) or 0
                if when and when > as_of and worth >= 1e9 and text(e.get("symbol")):
                    out.append({"symbol": text(e["symbol"], 16), "name": text(e.get("name")), "day": when, "worth": worth})
    return sorted(sorted(out, key=lambda e: -e["worth"])[:8], key=lambda e: e["day"])


def reports(calendar) -> dict:
    return {text(e.get("symbol"), 16): day(d.get("date")) for w in calendar.get("weeks") or [] for d in w.get("days") or [] for e in d.get("entries") or []}


def indexes(key_markets) -> list[dict]:
    out = []
    for k in key_markets:
        change = num(k.get("change_1d"), -90, 900)
        if k.get("symbol") in WANTED and change is not None:
            out.append({"symbol": k["symbol"], "name": WANTED[k["symbol"]], "day": change})
    return out


def funds(stocks) -> list[dict]:
    """Index funds, by where each one is heading."""
    out = []
    for symbol, name in FUNDS.items():
        s = stocks.get(symbol)
        if not s or None in (s["month"], s["quarter"], s["above50"]):
            continue
        month, quarter, above = s["month"], s["quarter"], s["above50"]
        # A fund that hardly moves, such as bonds, is steady whichever way it leans.
        small = abs(month) < 1 and abs(quarter) < 3
        way = "steady" if small else "turning" if month > 0 and above > 0 and quarter < 0 else "rising" if month > 0 and above > 0 else "falling" if month < 0 and above < 0 else "slipping" if above < 0 or month < 0 else "steady"
        said = {"turning": f"Down over three months, but up {pct(month)} in the last one and back above its 50-day average. That can be an early turn, or a false start.",
                "rising": f"Up {pct(month)} in a month and {pct(quarter)} in three, and above its 50-day average.",
                "falling": f"Down {pct(month)} in a month, and below its 50-day average.",
                "slipping": f"{moved(month).capitalize()} in a month and {moved(quarter)} in three, and {'below' if above < 0 else 'above'} its 50-day average.",
                "steady": f"{moved(month).capitalize()} in a month and {moved(quarter)} in three."}[way]
        out.append({"symbol": symbol, "name": name, "fund": s["name"], "way": way, "month": month, "quarter": quarter, "text": said})
    order = ["turning", "rising", "steady", "slipping", "falling"]
    return sorted(out, key=lambda f: (order.index(f["way"]), -f["month"]))


def headline(parts, before) -> str:
    """The day in a sentence or two."""
    known = {k: p["state"]["state"] for k, p in parts.items() if p["state"]["state"]}
    if not known:
        return "There isn’t enough to say what state the markets are in today."
    changed = [f"{NAMES[k]} went from {before[k]} to {v}" for k, v in known.items() if before.get(k) and before[k] != v]
    if len(set(known.values())) == 1 and len(known) == 2:
        said = {"good": "Both markets are in good shape.", "mixed": "Both markets are mixed.", "poor": "Both markets are in poor shape."}[next(iter(known.values()))]
    else:
        said = listed([f"{NAMES[k] if not n else NAMES[k].replace('The', 'the')} is {v if v == 'mixed' else 'in ' + v + ' shape'}" for n, (k, v) in enumerate(known.items())]) + "."
    return said + (f" {listed(changed)}." if changed else "")


ADVICE = {"good": "Most stocks have the wind behind them, so new short-term ideas have better odds than usual.",
          "mixed": "Some parts are rising and others aren’t, so Acorn asks more of a new idea and shows fewer.",
          "poor": "Most stocks fall together in a market like this, even good ones. Acorn shows no new short-term ideas here until it improves."}


def advice(s) -> str:
    said = ADVICE.get(s["state"], "The feed doesn’t say enough about this market today.")
    few = any(c["key"] == "breadth" and c["mark"] < 0 for c in s["checks"])
    if s["state"] == "mixed" and few and sum(c["mark"] for c in s["checks"]) >= 2:
        said += " Most checks are fine, but it isn’t called good while so few stocks are joining in."
    return said
