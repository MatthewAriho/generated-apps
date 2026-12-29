"""The day's figures, from the open-source stock-screener project's public feed.

github.com/xang1234/stock-screener (Apache-2.0). It publishes after each close and needs
no key. It's a stranger's file all the same, so everything taken from it is checked here."""
from __future__ import annotations

import gzip
import io
import json
import math
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "https://xang1234.github.io/stock-screener/static-data/"
MARKETS = {"ca": "CA", "us": "US"}
BIG = 40 * 1024 * 1024  # nothing it publishes is near this
# The trade's names for kinds of company, in plain words.
SECTORS = {"Financial Services": "Banks and finance", "Financial": "Banks and finance", "Consumer Defensive": "Everyday goods", "Consumer Cyclical": "Shops, cars and travel", "Real Estate": "Property",
           "Communication Services": "Media and phone companies", "Basic Materials": "Mining and materials", "Industrials": "Industry and transport"}
_FUND = re.compile(r"\b(ETF|ETN|Fund|SPDR|iShares|ProShares|Direxion|Bull|Bear|CDR|Index|Notes|Pref|Preferred|Warrants?|Acquisition|Split Corp)\b", re.I)


class FeedError(Exception):
    pass


def get(path):
    if not re.fullmatch(r"[\w./-]+", path) or ".." in path or path.startswith("/"):
        raise FeedError("The feed gave an address that isn’t its own.")
    return fetch(BASE + path)


def fetch(url, missing=None):
    """One file. `missing` is what to give back if there's no such file, instead of failing."""
    try:
        ask = urllib.request.Request(url, headers={"User-Agent": "Acorn personal app", "Accept-Encoding": "gzip"})
        with urllib.request.urlopen(ask, timeout=60) as r:
            raw = r.read(BIG + 1)
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read(BIG + 1)
        if len(raw) > BIG:
            raise FeedError("The feed sent far more than it should.")
        return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404 and missing is not None:
            return missing
        raise FeedError("The market feed didn’t answer.") from e
    except (OSError, ValueError, EOFError) as e:
        raise FeedError("The market feed didn’t answer.") from e


def many(paths) -> list:
    """Several at once. One that fails is None."""
    def one(path):
        try:
            return get(path)
        except FeedError:
            return None
    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(one, paths))


def num(x, low=-1e15, high=1e15):
    """A number that makes sense, or None."""
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not low <= x <= high:
        return None
    return float(x)


def text(x, most=80) -> str:
    return re.sub(r"\s+", " ", x).strip()[:most] if isinstance(x, str) else ""


def day(x):
    return x if isinstance(x, str) and re.fullmatch(r"20\d\d-[01]\d-[0-3]\d", x) else None


def stock(r, market):
    """One line of the feed, cut down to what Acorn uses."""
    symbol, name, price = text(r.get("symbol"), 16), text(r.get("company_name")), num(r.get("current_price"), 0.0001)
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]*", symbol) or not name or price is None:
        return None
    sector, industry = text(r.get("gics_sector"), 40), text(r.get("gics_industry"), 60)
    spark = [num(v, 0) for v in (r.get("price_sparkline_data") or [])[:60]]
    return {
        "symbol": symbol, "name": name, "market": market, "cur": "CAD" if market == "ca" else "USD", "price": price,
        "company": not _FUND.search(name) and "Exchange Traded" not in industry and "Shell" not in industry,
        "cdr": bool(re.search(r"\bCDR\b", name)),
        "sector": SECTORS.get(sector, sector), "industry": industry,
        "ok": r.get("is_scannable") is True and r.get("data_status") == "complete", "stage": num(r.get("stage")),
        "state": text(r.get("action_state"), 30), "score": num(r.get("composite_score")) or 0,
        "day": num(r.get("price_change_1d")), "week": num(r.get("perf_week")), "month": num(r.get("perf_month")),
        "quarter": num(r.get("perf_3m")), "half": num(r.get("perf_6m")), "above50": num(r.get("ema_50_distance")),
        "below_high": None if num(r.get("week_52_high_distance")) is None else abs(num(r.get("week_52_high_distance"))),
        "strength": num(r.get("rs_rating"), 0, 100), "strength3": num(r.get("rs_rating_3m"), 0, 100), "group": num(r.get("ibd_group_rank"), 1),
        "earnings": num(r.get("eps_growth_yy")), "sales": num(r.get("sales_growth_yy")), "swing": num(r.get("se_atr14_pct"), 0, 100),
        "buyers": num(r.get("se_up_down_volume_ratio_10d"), 0), "quiet": num(r.get("se_quiet_days_10d")) or 0,
        "ready": r.get("se_setup_ready") is True or r.get("se_in_early_zone") is True,
        "worth": num(r.get("market_cap_usd"), 0) or 0, "cap": num(r.get("market_cap"), 0) or 0, "traded": num(r.get("adv_usd"), 0) or 0,
        "spark": spark if len(spark) > 1 and None not in spark else [],
    }


def chart(raw, symbol):
    """Six months of closes and the company's accounts, for one stock."""
    if not isinstance(raw, dict) or raw.get("symbol") != symbol:
        return None
    f = raw.get("fundamentals") if isinstance(raw.get("fundamentals"), dict) else {}
    bars = [[day(b.get("date")), num(b.get("close"), 0.0001)] for b in raw.get("bars") or [] if isinstance(b, dict)]
    about = text(f.get("description_yfinance") or f.get("description"), 600)
    return {"closes": [b for b in bars if None not in b][-130:], "about": (re.match(r"(.{40,}?[a-z)]\.)(?= [A-Z]|$)", about) or [""])[0],
            "margin": num(f.get("profit_margin")), "operating": num(f.get("operating_margin")), "roe": num(f.get("roe")), "debt": num(f.get("debt_to_equity"), 0), "pe": num(f.get("pe_ratio"), 0),
            "ahead_pe": num(f.get("forward_pe"), 0), "dividend": num(f.get("dividend_yield"), 0, 40), "reports": day(f.get("next_earnings_date"))}


def manifest() -> dict:
    m = get("manifest.json")
    root = m.get("data_root") if isinstance(m, dict) else None
    if not isinstance(root, str) or not isinstance(m.get("markets"), dict):
        raise FeedError("The market feed has changed, and Acorn can’t read it.")
    out = {}
    for key, name in MARKETS.items():
        one = m["markets"].get(name)
        if isinstance(one, dict) and day(one.get("as_of_date")):
            out[key] = {"as_of": one["as_of_date"], "root": f"{root}markets/{key}/"}
    if not out:
        raise FeedError("The market feed has nothing for Canada or the US.")
    return out


def market(key, at) -> dict:
    """Everything for one market on one day."""
    root = at["root"]
    home, scan, charts = get(root + "home.json"), get(root + "scan/manifest.json"), get(root + "charts/index.json")
    try:
        # Some paths start at the market, some at the data's own folder.
        top = root.split("markets/")[0]
        parts = many([top + c["path"] for c in scan["chunks"][:40]])
        if None in parts:
            raise FeedError("Part of the day’s figures didn’t arrive.")
        stocks = {}
        for part in parts:
            for r in (part["rows"] if isinstance(part, dict) else part):
                s = stock(r, key)
                if s:
                    stocks[s["symbol"]] = s
        if len(stocks) < 300 or len(stocks) < .8 * (num(scan.get("rows_total")) or 0):
            raise FeedError("Too much of the day’s figures is missing.")
        return {"key": key, "as_of": at["as_of"], "stocks": stocks, "health": home.get("market_health_exposure") or {},
                "key_markets": home.get("key_markets") or [], "calendar": home.get("earnings_calendar") or {},
                "charts": {c["symbol"]: top + c["path"] for c in charts["symbols"]}}
    except (KeyError, TypeError, AttributeError) as e:
        raise FeedError("The market feed has changed, and Acorn can’t read it.") from e
