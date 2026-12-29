import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "tests")]
import main  # noqa: E402
from core import daily, feed, filings, ideas, lessons, market, notify, proof, push, words  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pretend import HEALTH, Feed, filing, row  # noqa: E402

ME = {"Tailscale-User-Login": "owner@example.com", "Sec-Fetch-Site": "same-origin", "Origin": "https://nas.example:8443"}


class Day(date):
    now = date(2026, 12, 29)

    @classmethod
    def today(cls):
        return cls.now


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    Day.now = date(2026, 12, 29)
    for m in (daily, words, proof, filings):
        monkeypatch.setattr(m, "date", Day)
    return Day


@pytest.fixture
def web_feed(monkeypatch):
    f = Feed()
    monkeypatch.setattr(feed, "get", f)
    monkeypatch.setattr(feed, "fetch", f.fetch)
    monkeypatch.setattr(filings, "PAUSE", 0)
    return f


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = Store(tmp_path / "data")
    monkeypatch.setenv("ACORN_KEY", "secretkey")
    monkeypatch.setenv("ACORN_OWNER", "Owner@example.com")
    monkeypatch.setattr(main, "_store", s)
    monkeypatch.setattr(main, "_trouble", "")
    return s


@pytest.fixture
def web(store):
    c = TestClient(main.app, base_url="https://nas.example:8443")

    def ask(method, path, status=200, headers=ME, **body):
        r = c.request(method, "/secretkey" + path, json=body if method != "GET" else None, headers=headers)
        assert r.status_code == status, r.text
        return r.json() if "json" in r.headers.get("content-type", "") else r
    return ask


def on(f, ca=None, us=None):
    f.day.update({k: v for k, v in (("ca", ca), ("us", us)) if v})


# ── the whole way through ──
def test_a_day_from_feed_to_screen(store, web, web_feed):
    assert web("GET", "/api/today") == {"ready": False, "reading": False, "trouble": ""}
    assert daily.update(store) and not daily.update(store)
    t = web("GET", "/api/today")
    assert t["headline"] == "Both markets are in good shape." and [x["leaves"] for x in t["trees"]] == [12, 12]
    assert {c["when"] for c in t["coming"]} == {"Wednesday 20 Jan"}
    i = web("GET", "/api/ideas")
    assert {x["symbol"] for x in i["short"]} == {"MAPL.TO", "GOOD"}  # not the one that jumped, nor the certificate twice
    assert {f["symbol"]: f["way"] for f in i["funds"]} == {"XEQT.TO": "rising", "ZEB.TO": "falling"}
    c = web("GET", "/api/stocks/GOOD")
    assert c["cdr"]["symbol"] == "GOOD.TO" and "20 Jan" in c["against"][0] and any("US dollars" in a for a in c["against"])
    assert c["plan"]["rows"][1][1] == "US$95.00, 5% down" and c["plan"]["rows"][2][1] == "8 Feb" and c["about"] == "Goodco Inc makes useful things for people who need them."
    assert web("GET", "/api/stocks/JUMP")["verdict"] == "Already jumped"
    assert {f["symbol"] for f in web("GET", "/api/find?q=good")["found"]} == {"GOOD", "GOOD.TO"} and web("GET", "/api/find?q=%25")["found"] == []
    web("GET", "/api/stocks/NOPE", 404)
    seen = json.dumps([t, i, c], ensure_ascii=False)
    assert not re.search(r"\bNone\b|\bnan\b|undefined", seen)


def test_poor_markets_have_no_short_ideas(store, web_feed):
    for h in web_feed.health.values():
        h["breadth_divergence"].update(above_sma200_pct=20, new_high_52week_count=5, new_low_52week_count=300)
        h["components"] = {"dist_from_200dma": -3, "dist_from_50dma": -1}
    daily.update(store)
    i = daily.shown(store)
    assert i["short"] == [] and "poor shape" in i["none"] and i["long"]


def test_mixed_when_few_join_in():
    h = json.loads(json.dumps(HEALTH))
    h["breadth_divergence"]["above_sma200_pct"] = 35
    s = market.state(h)
    assert s["state"] == "mixed" and "so few stocks" in market.advice(s)
    assert market.state({})["state"] is None and "enough" in market.advice(market.state({}))


def test_change_from_the_day_before(store, web_feed):
    daily.update(store)
    web_feed.health["us"]["breadth_divergence"]["above_sma200_pct"] = 30
    on(web_feed, us="2026-12-29")
    daily.update(store)
    assert "US went from good to mixed" in daily.today(store)["headline"]


def test_old_figures_are_not_ideas(store, web_feed, clock):
    daily.update(store)
    clock.now = date(2027, 1, 10)
    assert daily.today(store)["old"] and daily.shown(store)["short"] == [] and "too old" in daily.shown(store)["none"]
    assert daily.card(store, "GOOD")["plan"] is None


# ── a feed that misbehaves ──
def test_one_market_failing_leaves_the_other(store, web_feed):
    web_feed.broken = {"markets/us/home"}
    with pytest.raises(feed.FeedError):
        daily.update(store)
    assert [t["key"] for t in daily.today(store)["trees"]] == ["ca"]
    web_feed.broken = set()
    assert daily.update(store) and len(daily.today(store)["trees"]) == 2


@pytest.mark.parametrize("part", ["manifest", "chunk", "charts/index"])
def test_nothing_is_lost_when_it_breaks(store, web_feed, part):
    daily.update(store)
    before = daily.today(store)
    on(web_feed, "2026-12-29", "2026-12-29")
    web_feed.broken = {part}
    with pytest.raises(feed.FeedError):
        daily.update(store)
    assert daily.today(store) == before


def test_half_a_market_is_refused(web_feed):
    web_feed.rows["us"] = web_feed.rows["us"][:200]
    with pytest.raises(feed.FeedError):
        feed.market("us", {"as_of": "2026-12-28", "root": "g/1/markets/us/"})


def test_strange_values_dont_get_in():
    assert feed.stock(row("<b>", "Bad"), "us") is None and feed.stock({**row("A", "B"), "current_price": "12"}, "us") is None
    s = feed.stock({**row("A", "B"), "perf_week": float("nan"), "rs_rating": 900, "price_sparkline_data": [1, None]}, "us")
    assert s["week"] is None and s["strength"] is None and s["spark"] == []
    assert ideas.verdict({**s, "month": None})[0] == "Not enough to go on" and ideas.signals(s)
    for bad in ("../x.json", "/etc/passwd", "https://x.com/a"):
        with pytest.raises(feed.FeedError):
            feed.get(bad)


# ── ideas ──
def test_not_right_before_results(store, web_feed, monkeypatch):
    real = web_feed.__call__
    monkeypatch.setattr(feed, "get", lambda p: json.loads(json.dumps(real(p)).replace('"date": "2027-01-20"', '"date": "2026-12-30"')))
    daily.update(store)
    assert "GOOD" not in {i["symbol"] for i in daily.shown(store)["short"]}


def test_no_more_than_two_of_a_kind(store, web_feed):
    web_feed.rows["us"] += [row(f"T{i}", f"Tech {i} Inc") for i in range(6)]
    daily.update(store)
    part = json.loads(store.row("SELECT data FROM parts WHERE market = 'us'")["data"])
    assert sum(i["kind"] == "short" for i in part["ideas"]) == 2


def test_boom_profits_are_held_against_a_company():
    s = feed.stock(row("OIL", "Tanker Co", gics_sector="Energy"), "us")
    told = ideas.checks(ACCOUNTS, s)
    assert not told[-1][0] and "as good as they get" in told[-1][2]


ACCOUNTS = {"margin": 30, "operating": 35, "roe": 50, "debt": .1, "ahead_pe": 15, "pe": 15}


def test_a_weak_price_doesnt_rule_out_a_sound_company(store, web_feed):
    """Microsoft was kept out of the ideas for years by a few weak weeks."""
    web_feed.set("us", "GOOD", action_state="exit_risk", stage=4, perf_6m=-18.0, rs_rating=20, market_cap_usd=5e10)
    daily.update(store)
    assert "GOOD" in {i["symbol"] for i in daily.shown(store)["long"]}
    c = daily.card(store, "GOOD")
    assert "down 18% in six months" in c["against"][0] and c["plan"] is None and "matters more" in c["said"] and c["years"] == ""


def test_one_off_gains_and_leaps_are_held_against_a_company():
    s = feed.stock(row("A", "Atlas Inc"), "us")
    assert ideas.judge(s, ACCOUNTS)["on"] == ideas.judge(s, ACCOUNTS)["of"] == 5
    assert any("outside its main business" in a for a in ideas.judge(s, {**ACCOUNTS, "margin": 69})["against"])
    assert any("keep up" in a for a in ideas.judge({**s, "sales": 73}, ACCOUNTS)["against"])
    odd = ideas.judge(s, {**ACCOUNTS, "roe": 259, "debt": None})
    assert not odd["passed"] and "Several" in "".join(odd["against"]) and not any("259" in x for x in odd["for"])
    assert not ideas.judge(s, {**ACCOUNTS, "margin": None})["passed"]


def test_looking_one_up_says_why_it_isnt_there(store, web_feed):
    web_feed.rows["us"] += [row("SLOW", "Slow Inc", sales_growth_yy=2.0, market_cap_usd=9e10), row("DARK", "Darkco Inc", market_cap_usd=9e10), row("THIN", "Thinco Inc", market_cap_usd=9e10, ibd_group_rank=90)]
    web_feed.bare = {"DARK"}
    daily.update(store)
    said = {k: daily.card(store, k)["years"] for k in ("SLOW", "DARK", "GOOD", "XEQT.TO")}
    assert "6% a year" in said["SLOW"] and "no accounts" in said["DARK"] and "too small" in said["GOOD"] and said["XEQT.TO"] == ""


def test_the_canadian_version_says_how_the_business_does(store, web_feed):
    """Looking up Microsoft opened its CDR, which said nothing about Microsoft."""
    web_feed.rows["ca"].append(row("SLOW.TO", "Slow CDR (CAD Hedged)", currency="CAD"))
    web_feed.rows["us"].append(row("SLOW", "Slow Inc", sales_growth_yy=7.0, market_cap_usd=9e10))
    daily.update(store)
    assert store.get("certs")["SLOW"] == "SLOW.TO"
    said = daily.card(store, "SLOW.TO")["years"]
    assert said.startswith("This is Slow Inc in Canadian dollars. ") and "one of the ideas" in said


def test_a_company_listed_in_both_is_offered_at_home(store, web_feed):
    web_feed.rows["us"].append(row("MAPL", "Maple Tools Limited", 36.0, market_cap_usd=9e10))
    daily.update(store)
    d = daily.shown(store)
    assert "MAPL.TO" in {i["symbol"] for i in d["short"]} and "MAPL" not in {i["symbol"] for i in d["short"] + d["long"]}
    c = daily.card(store, "MAPL")
    assert c["cdr"]["symbol"] == "MAPL.TO" and "Toronto" in c["years"]


# ── accounts from the SEC ──
@pytest.fixture
def nvda(web_feed):
    web_feed.rows["us"].append(row("NVDA", "NVIDIA Corp", 140.0, market_cap=3.3e11, market_cap_usd=3.3e11))
    web_feed.bare = {"NVDA"}
    web_feed.filed = {1045810: filing("NVIDIA CORP")}
    return web_feed


def test_missing_accounts_come_from_the_sec(store, nvda):
    daily.update(store)
    a = json.loads(store.row("SELECT data FROM accounts WHERE symbol = 'NVDA'")["data"])
    assert [round(a[k], 2) for k in ("margin", "roe", "debt", "pe")] == [30, 33, .2, 10] and a["to"] == "2026-09-30"  # 30 + 24 - 21 over 100 + 80 - 70
    assert "NVDA" in {i["symbol"] for i in daily.shown(store)["long"]}
    assert ["Accounts up to", "30 Sep"] in daily.card(store, "NVDA")["facts"]
    # Kept, and priced afresh, rather than asked for again.
    nvda.asked.clear()
    nvda.set("us", "NVDA", market_cap=6.6e11)
    on(nvda, us="2026-12-29")
    daily.update(store)
    assert not any("sec.gov" in u for u in nvda.asked) and any("Costs 20 times" in t for t in daily.card(store, "NVDA")["for"] + json.loads(store.row("SELECT data FROM parts WHERE market = 'us'")["data"])["judged"]["NVDA"]["for"])


def test_the_sec_being_down_changes_nothing_else(store, nvda):
    nvda.broken = {"sec.gov"}
    assert daily.update(store) and daily.shown(store)["short"] and not store.rows("SELECT * FROM accounts")


def test_wrong_company_or_odd_filings_are_refused(store, nvda):
    s = feed.stock(row("NVDA", "NVIDIA Corp", market_cap=3.3e11), "us")
    good = filings.read(filing("NVIDIA CORP"), s)
    assert filings.read(filing("Rogers Corp"), s) is None and filings.read({}, s) is None and filings.read({"entityName": "NVIDIA CORP", "facts": {}}, s) is None
    # Schwab's letter to shareholders gave its profit in thousands, as if in dollars.
    assert filings.read(filing("NVIDIA CORP", wrong=8852000), s) == good
    assert filings.read(filing("NVIDIA CORP", made=-5.0), s)["pe"] is None and filings.read(filing("NVIDIA CORP", owned=-5.0), s)["roe"] is None


def test_names_that_are_written_differently():
    for theirs, ours in (("SCHWAB CHARLES CORP", "Charles Schwab Corp"), ("GENERAL ELECTRIC COMPANY", "GE Aerospace"), ("ROYAL BANK OF CANADA", "Royal Bank of Canada"), ("TORONTO DOMINION BANK", "Toronto-Dominion Bank (The)"), ("JPMORGAN CHASE & CO", "JPMorgan Chase & Co"), ("ARM HOLDINGS PLC /UK", "Arm Holdings Plc ADR"), ("LOWE'S COMPANIES INC", "Lowe's Cos. Inc")):
        assert filings.same(theirs, ours), theirs
    for theirs, ours in (("Bank of Montreal", "Bank of Nova Scotia (The)"), ("Rogers Corp", "Roche Holding"), ("", "GE Aerospace"), ("Alphabet Inc.", "NVIDIA Corp")):
        assert not filings.same(theirs, ours), theirs


def test_every_idea_has_a_case_against(store, web_feed):
    daily.update(store)
    for i in daily.chosen(daily._parts(store)):
        assert i["for"] and i["against"] and all(i["for"] + i["against"])


def test_certificates_match_the_right_company():
    def s(symbol, name, m, worth=1e9):
        return {**feed.stock(row(symbol, name), m), "worth": worth}
    ca = {x["symbol"]: x for x in (s("VISA.TO", "Visa CDR (CAD Hedged)", "ca"), s("ROG.TO", "Roche CDR (CAD Hedged)", "ca"), s("LLY.TO", "Eli Lilly CDR (CAD Hedged)", "ca"), s("APPS.TO", "AppLovin CDR (CAD Hedged)", "ca"))}
    us = {x["symbol"]: x for x in (s("V", "Visa Inc", "us"), s("ROG", "Rogers Corp", "us"), s("LLY", "Lilly(Eli) & Co", "us"), s("APPS", "Digital Turbine Inc", "us"), s("APP", "Applovin Corp", "us"))}
    assert ideas.certificates(ca, us) == {"V": "VISA.TO", "LLY": "LLY.TO", "APP": "APPS.TO"}


# ── the pretend trades ──
def trade(store, symbol="GOOD", who="rules", kind="short"):
    return store.row("SELECT * FROM trades WHERE symbol = ? AND who = ? AND kind = ? ORDER BY id DESC", symbol, who, kind)


def test_bought_at_the_next_close_and_sold_at_the_exit(store, web_feed):
    daily.update(store)
    assert trade(store)["state"] == "waiting" and store.row("SELECT COUNT(*) n FROM trades WHERE who = 'random' AND kind = 'short'")["n"] == 6
    on(web_feed, us="2026-12-29")
    web_feed.set("us", "GOOD", current_price=100.5)
    daily.update(store)
    assert (trade(store)["state"], trade(store)["entry"], trade(store)["fund_in"]) == ("open", 100.5, 40.0)
    on(web_feed, "2026-12-30", "2026-12-30")
    web_feed.set("us", "GOOD", current_price=94.0, price_change_1d=-6.5)
    web_feed.set("ca", "XEQT.TO", current_price=42.0)
    daily.update(store)
    t = trade(store)
    assert t["state"] == "closed" and t["why"] == "exit" and round(proof.made(t), 1) == round((94 / 100.5 - 1) * 100 - 3.2, 1)
    assert "GOOD" not in {i["symbol"] for i in daily.shown(store)["short"]}  # nor bought straight back
    s = proof.score(store, "short")
    assert "too early" in s["said"] and [b["key"] for b in s["bars"]] == ["rules", "random", "fund"] and "Fell to its exit price" in s["trades"][0]["sub"] + s["trades"][-1]["sub"]


def test_not_chased_above_its_range(store, web_feed):
    daily.update(store)
    on(web_feed, us="2026-12-29")
    web_feed.set("us", "GOOD", current_price=108.0, price_change_1d=8.0)
    daily.update(store)
    first = store.row("SELECT * FROM trades WHERE symbol = 'GOOD' AND who = 'rules' AND kind = 'short' ORDER BY id")
    assert first["state"] == "missed"
    assert {r["state"] for r in store.rows("SELECT state FROM trades WHERE pair = ?", first["id"])} == {"missed"}  # luck sits out the same ones


def test_sold_when_its_time_is_up(store, web_feed):
    daily.update(store)
    for d in ("2026-12-29", "2027-02-08"):
        on(web_feed, us=d)
        daily.update(store)
    assert store.row("SELECT * FROM trades WHERE symbol = 'GOOD' AND who = 'rules' AND kind = 'short' ORDER BY id")["why"] == "time"


@pytest.mark.parametrize("price,change,entry", [(50.5, 1.0, 50.0), (10.1, 1.0, 10.0), (1010.0, 1.0, 1000.0), (60.0, -40.0, 100.0)])
def test_a_split_is_not_a_loss(store, web_feed, price, change, entry):
    daily.update(store)
    on(web_feed, us="2026-12-29")
    daily.update(store)
    on(web_feed, us="2026-12-30")
    web_feed.set("us", "GOOD", current_price=price, price_change_1d=change)
    daily.update(store)
    t = store.row("SELECT * FROM trades WHERE symbol = 'GOOD' AND who = 'rules' AND kind = 'short' ORDER BY id")
    assert round(t["entry"], 2) == entry and (t["state"] == "closed") == (change < 0)


# ── lessons ──
def test_lessons_come_round_without_repeating(store):
    seen = [lessons.choose(store, f"2027-01-{d:02}", {"index": (1, "")})["id"] for d in range(1, 17)]
    assert len(set(seen)) == 16 == len(lessons.LESSONS)
    assert lessons.choose(store, "2027-01-16", {})["id"] == seen[-1]
    assert lessons.choose(store, "2027-03-01", {"index": (1, "")})["id"] == "index"


def test_lessons_are_whole():
    for k, (title, said, ask, answers, right, why) in lessons.LESSONS.items():
        assert title and said and ask and why and 0 <= right < len(answers) and sorted(lessons.shuffled(k)) == list(range(len(answers)))
    assert len({lessons.shuffled(k).index(v[4]) for k, v in lessons.LESSONS.items()}) == 3


def test_answering_once(store, web, web_feed):
    daily.update(store)
    l = web("GET", "/api/today")["lesson"]
    assert "right" not in l and l["given"] is None
    done = web("POST", f"/api/lessons/{l['id']}", answer=1)
    assert done["given"] == 1 and done["right"] == 0 and web("POST", f"/api/lessons/{l['id']}", answer=0)["given"] == 1
    web("POST", f"/api/lessons/{l['id']}", 400, answer=9)


# ── watching and notifications ──
def test_told_when_to_sell_once(store, web, web_feed, clock, monkeypatch):
    daily.update(store)
    web("POST", "/api/stocks/GOOD/watch", on=True)
    web("POST", "/api/stocks/NOPE/watch", 404, on=True)
    evening = datetime(2026, 12, 29, 19)
    notify.look(store, evening)
    assert not store.rows("SELECT * FROM notices WHERE kind = 'sell'")
    on(web_feed, us="2026-12-29")
    web_feed.set("us", "GOOD", current_price=90.0, price_change_1d=-10.0)
    daily.update(store)
    notify.look(store, datetime(2026, 12, 29, 12))
    assert not store.rows("SELECT * FROM notices WHERE kind = 'sell'")  # evenings only
    notify.look(store, evening)
    notify.look(store, evening)
    n, = store.rows("SELECT * FROM notices WHERE kind = 'sell'")
    assert "Goodco" in n["title"] and "US$95.00" in n["text"] and n["link"] == "stock-GOOD"
    sent = []
    monkeypatch.setattr(push, "send", lambda s, m: sent.append(m) or 1)
    store.run("INSERT INTO phones VALUES ('x', 'x', 'x', 1)")
    assert notify.deliver(store, datetime(2026, 12, 29, 23)) == 0 and notify.deliver(store, evening) == len(sent) > 0 == notify.deliver(store, evening)


def test_the_week_and_strong_ideas(store, web_feed, clock):
    daily.update(store)
    notify.look(store, datetime(2026, 12, 29, 19))
    assert not store.rows("SELECT * FROM notices")  # the first day, everything would be new
    web_feed.rows["us"].append(row("NEWW", "Newcomer Inc", gics_sector="Healthcare"))
    on(web_feed, us="2026-12-29")
    daily.update(store)
    notify.look(store, datetime(2026, 12, 29, 19))
    assert "Newcomer" in store.row("SELECT * FROM notices WHERE kind = 'strong'")["text"]
    clock.now = date(2027, 1, 3)
    notify.look(store, datetime(2027, 1, 3, 11))
    assert store.row("SELECT * FROM notices WHERE kind = 'week'")["title"]
    store.run("DELETE FROM notices")
    store.put("notify", {"week": False})
    notify.look(store, datetime(2027, 1, 3, 11))
    assert not store.rows("SELECT * FROM notices WHERE kind = 'week'")


# ── who gets in, and the page ──
def test_only_you(store, web):
    c = TestClient(main.app, base_url="https://nas.example:8443")
    assert c.get("/api/health").json()["app"] == "acorn"
    assert c.get("/api/today", headers=ME).status_code == 403  # without the key
    for bad in ({}, {**ME, "Tailscale-User-Login": "other@example.com"}, {**ME, "Tailscale-Funnel-Request": "?1"}, {**ME, "Sec-Fetch-Site": "same-site"}, {**ME, "Origin": "https://elsewhere.example"}):
        assert c.get("/secretkey/api/today", headers=bad).status_code == 403, bad


def test_page_names_its_files_by_contents(web):
    page = web("GET", "/").text
    assert len(re.findall(r'/acorn/static/[\w-]+\.(?:js|css)\?v=[0-9a-f]{12}"', page)) == 4
    sw = web("GET", "/sw.js").text
    assert 'OURS = "acorn-"' in sw and sw.count("startsWith(OURS)") == sw.count("caches.delete") and "attic-" not in sw
    assert web("GET", "/manifest.json")["scope"] == "/acorn/"


def test_colours_are_readable():
    def light(c):
        r, g, b = (x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)))
        return .2126 * r + .7152 * g + .0722 * b

    def contrast(a, b):
        a, b = sorted((light(a), light(b)))
        return (b + .05) / (a + .05)
    css = (APP / "static/style.css").read_text()
    bright, dark = [dict((k, v if len(v) == 7 else "#" + "".join(c * 2 for c in v[1:])) for k, v in re.findall(r"(--[\w-]+): (#[0-9a-f]{3,6})", b)) for b in re.findall(r":root[^{]*\{(.*?)\}", css, re.S)]
    for t in (bright, {**bright, **dark}):
        t["white"] = "#ffffff"
        for a, b in (("--ink", "--bg"), ("--ink", "--surface"), ("--muted", "--bg"), ("--muted", "--surface"), ("--accent", "--bg"), ("--accent", "--surface"), ("--on-accent", "--accent"), ("--ink", "--line"), ("white", "--band"), ("--on-band", "--band"), ("--snack-ink", "--snack"), ("--snack-act", "--snack")):
            assert contrast(t[a], t[b]) >= 4.5, (a, b)


def test_family_js_is_the_same():
    assert (APP / "static/family.js").read_text() == (APP.parent / "tally-pwa/static/family.js").read_text()
