"""A pretend feed, in the real one's format, that can be moved on a day at a time."""
import copy


def row(symbol, name, price=50.0, ca=False, **more):
    return {"symbol": symbol, "company_name": name, "current_price": price, "gics_sector": "Technology", "gics_industry": "Software", "is_scannable": True, "data_status": "complete",
            "stage": 2, "action_state": "watch", "composite_score": 60, "price_change_1d": 1.0, "perf_week": 2.0, "perf_month": 5.0, "perf_3m": 12.0, "perf_6m": 20.0, "ema_50_distance": 4.0,
            "week_52_high_distance": 2.0, "rs_rating": 90, "rs_rating_3m": 85, "ibd_group_rank": 10, "eps_growth_yy": 30.0, "sales_growth_yy": 20.0, "se_atr14_pct": 2.0,
            "se_up_down_volume_ratio_10d": 1.6, "se_quiet_days_10d": 4, "se_setup_ready": False, "se_in_early_zone": True, "market_cap_usd": 9e9, "adv_usd": 5e7,
            "price_sparkline_data": [1.0, 1.1, 1.05], **more}


def dull(n, ca):
    end = ".TO" if ca else ""
    return [row(f"D{i}{end}", f"Dull {i} Inc", 20.0 + i % 9, stage=1, rs_rating=40, rs_rating_3m=40, gics_sector=["Energy", "Healthcare", "Technology", "Utilities"][i % 4], perf_month=float(i % 4)) for i in range(n)]


HEALTH = {"breadth_divergence": {"above_sma200_pct": 60, "new_high_52week_count": 200, "new_low_52week_count": 50, "index_off_high_pct": -1}, "components": {"dist_from_200dma": 3, "dist_from_50dma": 1}, "vix": 15.0, "distribution_day_count": 2}


class Feed:
    def __init__(self):
        self.asked, self.broken, self.filed, self.bare = [], set(), {}, set()
        self.day = {"ca": "2026-12-28", "us": "2026-12-28"}
        self.health = {"ca": copy.deepcopy(HEALTH), "us": copy.deepcopy(HEALTH)}
        self.rows = {"ca": dull(320, True) + [row("MAPL.TO", "Maple Tools Ltd.", ca=True), row("XEQT.TO", "iShares Core Equity ETF Portfolio", 40.0, adv_usd=None, market_cap_usd=None),
                                              row("ZEB.TO", "BMO Equal Weight Banks Index ETF", 40.0, perf_month=-3.0, ema_50_distance=-2.0), row("GOOD.TO", "Goodco CDR (CAD Hedged)", 12.0)],
                     "us": dull(320, False) + [row("GOOD", "Goodco Inc", 100.0), row("JUMP", "Jumpy Corp", perf_week=30.0, perf_month=60.0, ema_50_distance=40.0)]}

    def fetch(self, url, missing=None):
        """The SEC's side: `filed` is number -> its answer."""
        self.asked.append(url)
        if "sec.gov" in self.broken:
            from core.feed import FeedError
            raise FeedError("no")
        return self.filed.get(int(url[-15:-5]), missing)

    def __call__(self, path):
        self.asked.append(path)
        if any(b in path for b in self.broken):
            from core.feed import FeedError
            raise FeedError("The market feed didn’t answer.")
        if path == "manifest.json":
            return {"data_root": "g/1/", "markets": {k.upper(): {"as_of_date": d} for k, d in self.day.items()}}
        m = path.split("/")[3]
        if path.endswith("home.json"):
            return {"market_health_exposure": self.health[m], "key_markets": [{"symbol": "SPY", "change_1d": -.2}, {"symbol": "FX:ODD", "change_1d": 1}],
                    "earnings_calendar": {"weeks": [{"days": [{"date": "2027-01-20", "entries": [{"symbol": "GOOD", "name": "Goodco Inc", "market_cap_usd": 9e9}]}]}]}}
        if path.endswith("scan/manifest.json"):
            return {"rows_total": len(self.rows[m]), "chunks": [{"path": f"markets/{m}/scan/chunks/chunk-0001.json"}]}
        if "chunks" in path:
            return {"rows": copy.deepcopy(self.rows[m])}
        if path.endswith("charts/index.json"):
            return {"symbols": [{"symbol": r["symbol"], "path": f"markets/{m}/charts/{r['symbol']}.json"} for r in self.rows[m] if r["symbol"] not in self.bare]}
        symbol = path.rsplit("/", 1)[1][:-5]
        return {"symbol": symbol, "bars": [{"date": f"2026-12-{d:02}", "close": 40.0 + d} for d in range(1, 29)],
                "fundamentals": {"profit_margin": 20, "roe": 20, "debt_to_equity": .3, "forward_pe": 20, "next_earnings_date": "2027-01-20", "description": "Goodco Inc makes useful things for people who need them. It has 9 offices."}}

    def set(self, market, symbol, **new):
        next(r for r in self.rows[market] if r["symbol"] == symbol).update(new)


def filing(name, sold=100.0, made=30.0, owned=100.0, owed=20.0, run=None, tag="NetIncomeLoss", wrong=None):
    """Accounts as the SEC has them: a full year, then this year so far and the same part of last year."""
    def flow(x):
        spans = [("2025-01-01", "2025-12-31", x, "10-K"), ("2025-01-01", "2025-09-30", x * .7, "10-Q"), ("2026-01-01", "2026-09-30", x * .8, "10-Q"), ("2026-07-01", "2026-09-30", x * .3, "10-Q")]
        return {"units": {"USD": [{"start": a, "end": b, "val": v * 1e9, "form": f, "filed": b} for a, b, v, f in spans]}}

    def point(x):
        return {"units": {"USD": [{"end": "2026-09-30", "val": x * 1e9, "form": "10-Q", "filed": "2026-11-01"}]}}
    books = {"Revenues": flow(sold), tag: flow(made), "StockholdersEquity": point(owned), "LongTermDebt": point(owed), "OperatingIncomeLoss": flow(run or made * 1.3)}
    if wrong:
        books[tag]["units"]["USD"].append({"start": "2025-01-01", "end": "2025-12-31", "val": wrong, "form": "DEF 14A", "filed": "2026-04-01"})
    return {"entityName": name, "facts": {"us-gaap": books}}
