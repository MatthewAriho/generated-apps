"""Accounts from the US regulator (the SEC), for companies the feed has none for.

Free, no key. Canadian companies that are also listed in New York file there too.
data.sec.gov has every figure a company has filed; this picks out the last twelve months."""
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta

from . import feed
from .words import plain

FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
KEEP, RETRY = 45, 7   # days: accounts change four times a year
MOST = 80             # companies in one go, so the first day isn't endless
PAUSE = .2            # the SEC asks for no more than ten requests a second
SALES = ("RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax", "Revenues", "RevenuesNetOfInterestExpense", "SalesRevenueNet", "Revenue")
PROFIT = ("NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic")
OPERATING = ("OperatingIncomeLoss", "ProfitLossFromOperatingActivities")
OWNED = ("StockholdersEquity", "EquityAttributableToOwnersOfParent", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "Equity")
DEBT = (("LongTermDebtNoncurrent", "LongTermDebtCurrent"), ("LongTermDebt",), ("LongTermDebtAndCapitalLeaseObligations", "LongTermDebtAndCapitalLeaseObligationsCurrent"), ("NoncurrentPortionOfNoncurrentBorrowings", "CurrentPortionOfNoncurrentBorrowings"), ("Borrowings",))
# The SEC goes by number, not ticker. These are the big ones the feed tends to have no accounts for;
# to add another, look the company up on sec.gov and copy its CIK. A wrong one does no harm: the
# name on the filing has to match (`same`).
NUMBERS = {
    "NVDA": 1045810, "MSFT": 789019, "GOOGL": 1652044, "GOOG": 1652044, "JPM": 19617, "AMD": 2488, "GE": 40545, "BAC": 70858, "PM": 1413329, "RTX": 101829, "NFLX": 1065280, "TXN": 97476, "CRWD": 1535527,
    "MS": 895421, "TM": 1094517, "DELL": 1571996, "LRCX": 707549, "APH": 820313, "BLK": 2012383, "KLAC": 319201, "NEE": 753308, "ADI": 6281, "DE": 315189, "SCHW": 316709, "TJX": 109198,
    "ISRG": 1035267, "BX": 1393818, "MRVL": 1835632, "CB": 896159, "VRTX": 875320, "ACN": 1467373, "PGR": 80661, "ETN": 1551182, "BA": 12927, "UBER": 1543151, "CRM": 1108524, "LOW": 60667,
    "SCCO": 1001838, "PH": 76334, "MDT": 1613103, "SYK": 310764, "BKNG": 1075531, "NEM": 1164727, "SNOW": 1640147, "EQIX": 1101239, "COF": 927628, "PWR": 1050915, "WM": 823768, "GLW": 24741,
    "TSM": 1046179, "ARM": 1973239, "UBS": 1610520, "BNY": 1390777, "AAPL": 320193, "AMZN": 1018724, "META": 1326801, "TSLA": 1318605, "AVGO": 1730168, "LLY": 59478, "WMT": 104169, "V": 1403161,
    "MA": 1141391, "ORCL": 1341439, "XOM": 34088, "JNJ": 200406, "HD": 354950, "PG": 80424, "ABBV": 1551152, "KO": 21344, "COST": 909832, "CSCO": 858877, "IBM": 51143, "CVX": 93410, "WFC": 72971,
    "ABT": 1800, "MCD": 63908, "INTC": 50863, "DIS": 1744489, "PEP": 77476, "MRK": 310158, "TMO": 97745, "ADBE": 796343, "QCOM": 804328, "CAT": 18230, "GS": 886982, "AXP": 4962, "T": 732717,
    "VZ": 732712, "UNH": 731766, "PLTR": 1321655, "NOW": 1373715, "INTU": 896878, "AMAT": 6951, "HON": 773840, "UNP": 100885, "SPGI": 64040, "C": 831001, "PFE": 78003, "BSX": 885725, "DHR": 313616,
    "AMGN": 318154, "GILD": 882095, "PANW": 1327567, "SBUX": 829224, "NKE": 320187,
    # Canadian companies that are listed in New York as well
    "RY.TO": 1000275, "TD.TO": 947263, "BMO.TO": 927971, "BNS.TO": 9631, "CM.TO": 1045520, "AEM.TO": 2809, "ABX.TO": 756894, "CCO.TO": 1009001, "CLS.TO": 1030894, "PAAS.TO": 771992, "AGI.TO": 1178819,
    "HBM.TO": 1322422, "TFII.TO": 1588823, "ELD.TO": 918608, "BTO.TO": 1429937, "SSRM.TO": 921638, "DOO.TO": 1748797, "SHOP.TO": 1594805, "ENB.TO": 895728, "CNQ.TO": 1017413, "SU.TO": 311337,
    "TRP.TO": 1232384, "CP.TO": 16875, "CNR.TO": 16868, "MFC.TO": 1086888, "SLF.TO": 1097362,
}


def same(theirs, ours) -> bool:
    """Whether a filing is this company's: nearly the same name, give or take an ending."""
    a, b = plain(feed.text(theirs)).split(), plain(ours).split()
    n = min(len(a), len(b), 3)
    # "Schwab Charles" is Charles Schwab, and GE Aerospace files as General Electric.
    return bool(n) and (sorted(a[:n]) == sorted(b[:n]) or len(b[0]) > 1 and "".join(w[0] for w in a) == b[0])


# Yearly and quarterly accounts only. Schwab's 2025 profit is a thousand times too small in a letter to its shareholders.
FORMS = re.compile(r"(10-K|10-Q|20-F|40-F|6-K)(/A)?")


def _days(f) -> int:
    return (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days


def _facts(raw, tag, over_time):
    """(currency, its figures), the later filing winning where one was corrected."""
    best = None
    for book in ("us-gaap", "ifrs-full"):
        for unit, given in (((raw.get("facts") or {}).get(book) or {}).get(tag) or {}).get("units", {}).items():
            if not re.fullmatch(r"[A-Z]{3}", unit):
                continue
            kept = {}
            for f in sorted((f for f in given if isinstance(f, dict) and FORMS.fullmatch(str(f.get("form")))), key=lambda f: str(f.get("filed"))):
                if feed.day(f.get("end")) and bool(feed.day(f.get("start"))) == over_time and feed.num(f.get("val")) is not None:
                    kept[(f.get("start"), f["end"])] = {"start": f.get("start"), "end": f["end"], "val": float(f["val"])}
            if kept and (not best or max(f["end"] for f in kept.values()) > max(f["end"] for f in best[1])):
                best = unit, list(kept.values())
    return best


def year(facts, to="9999"):
    """(total for the last twelve months, up to when), or for the twelve before `to`. Quarters aren't all filed on their
    own, so it's the last full year, plus this year so far, less the same part of last year."""
    facts = [f for f in facts if f["end"] <= to]
    whole = [f for f in facts if 350 <= _days(f) <= 380]
    if not whole:
        return None
    last = max(whole, key=lambda f: f["end"])
    begun = date.fromisoformat(last["end"])
    since = [f for f in facts if f["end"] > last["end"] and abs((date.fromisoformat(f["start"]) - begun).days) <= 10 and _days(f) < 350]
    if since:
        so_far = max(since, key=lambda f: f["end"])
        then = date.fromisoformat(so_far["end"]) - timedelta(days=365)
        same = [f for f in facts if abs((date.fromisoformat(f["end"]) - then).days) <= 10 and abs(_days(f) - _days(so_far)) <= 10]
        if same:
            return last["val"] + so_far["val"] - same[0]["val"], so_far["end"]
    return last["val"], last["end"]


def read(raw, s):
    """The same figures the feed gives for a stock, or None if these are too old or too thin."""
    def flows(tags):
        return [x for x in (_facts(raw, t, True) for t in tags) if x]

    def standing(tag, unit, to):
        got = _facts(raw, tag, False)
        now = [f["val"] for f in got[1] if f["end"] == to] if got and got[0] == unit else []
        return now[0] if now else None

    if not isinstance(raw, dict) or not same(raw.get("entityName"), s["name"]):
        return None
    # Companies change which label they use, so take the pair that both reach furthest.
    pairs = []
    for n, (unit, profits) in enumerate(flows(PROFIT)):
        for money, sales in flows(SALES):
            ends = [y[1] for y in (year(sales), year(profits)) if y]
            if unit == money and len(ends) == 2:
                a, b = year(sales, min(ends)), year(profits, min(ends))
                if a and b and a[1] == b[1] and a[0] > 0:
                    pairs.append((a[1], -n, a[0], b[0], unit))
    if not pairs:
        return None
    to, _, sold, made, unit = max(pairs)
    run = next((y[0] for u, got in flows(OPERATING) if u == unit for y in [year(got, to)] if y and y[1] == to), None)
    if (date.today() - date.fromisoformat(to)).days > 500:
        return None
    owned = next((v for v in (standing(t, unit, to) for t in OWNED) if v is not None), None)
    owed = None
    for tags in DEBT:
        parts = [v for v in (standing(t, unit, to) for t in tags) if v is not None]
        if parts:
            owed = sum(parts)
            break
    size = s["cap"] if unit == s["cur"] else s["worth"] if unit == "USD" else None
    sound = owned is not None and owned > 0
    return {"closes": [], "about": "", "margin": 100 * made / sold, "operating": None if run is None else 100 * run / sold, "roe": 100 * made / owned if sound else None, "debt": owed / owned if sound and owed is not None else None,
            # Canadian miners often keep their books in US dollars.
            "pe": size / made if made > 0 and size else None, "cap": s["cap"], "ahead_pe": None, "dividend": None, "reports": None, "to": to}


def fill(store, stocks) -> dict:
    """Symbol -> accounts, from what's kept or from the SEC. Trouble there never stops the day's figures."""
    out, ask, now = {}, [], date.today()
    kept = {r["symbol"]: r for r in store.rows("SELECT * FROM accounts")}
    for s in stocks:
        r = kept.get(s["symbol"])
        data = json.loads(r["data"]) if r else None
        if data:
            out[s["symbol"]] = {**data, "pe": data["pe"] * s["cap"] / data["cap"] if data["pe"] and data["cap"] and s["cap"] else data["pe"]}  # at today's price
        if not r or (now - date.fromisoformat(r["asked"])).days >= (KEEP if data else RETRY):
            ask.append(s)
    lost = 0
    for s in [s for s in ask if s["symbol"] in NUMBERS][:MOST]:
        time.sleep(PAUSE)
        try:
            got = read(feed.fetch(FACTS.format(NUMBERS[s["symbol"]]), missing={}), s)
            lost = 0
        except feed.FeedError:
            lost += 1
            if lost == 3:
                break
            continue
        except (ValueError, TypeError, AttributeError, KeyError):
            got = None  # filed in a way this can't read
        if got:
            out[s["symbol"]] = got
        store.run("INSERT OR REPLACE INTO accounts VALUES (?, ?, ?)", s["symbol"], now.isoformat(), json.dumps(got))
    return out
