"""Do the ideas work? Pretend trades, scored after costs against luck and a plain fund."""
from __future__ import annotations

import random
from datetime import date, timedelta

from . import market
from .ideas import cost
from .words import day, money, pct, plural, signed

FUND, FUND_COST = "XEQT.TO", .2
LUCK = 3        # random picks for each idea: more of them, less noise
ENOUGH = 30     # finished ideas before the score says much
GONE = 21       # days without a price before a pretend trade is closed


def record(store, part, ideas):
    """Notes today's ideas. They're bought at the next close, since you couldn't have bought at one that's past."""
    as_of, open_ = part["as_of"], {(r["kind"], r["symbol"]) for r in store.rows("SELECT kind, symbol FROM trades WHERE who = 'rules' AND state IN ('waiting', 'open')")}
    pool = sorted(s["symbol"] for s in part["stocks"].values() if market.liquid(s))
    with store.db() as db:
        for i in ideas:
            s = i["stock"]
            if s["market"] != part["key"] or (i["kind"], s["symbol"]) in open_:
                continue
            row = (part["key"], as_of, i.get("top"), i.get("risk"), i.get("out_by"), as_of)
            sql = "INSERT INTO trades (who, kind, pair, symbol, name, market, picked, top, risk, out_by, seen, why) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
            pair = db.execute(sql, ("rules", i["kind"], None, s["symbol"], s["name"], *row, "")).lastrowid
            luck = random.Random(f"{as_of}{i['kind']}{s['symbol']}")
            for symbol in luck.sample(pool, min(LUCK, len(pool))):
                db.execute(sql, ("random", i["kind"], pair, symbol, part["stocks"][symbol]["name"], *row, ""))


def just_sold(store, as_of) -> set:
    """What fell to its exit price in the last two weeks: buying it straight back is how small losses add up."""
    since = (date.fromisoformat(as_of) - timedelta(days=14)).isoformat()
    return {r["symbol"] for r in store.rows("SELECT symbol FROM trades WHERE who = 'rules' AND why = 'exit' AND seen > ?", since)}


def _split(t, s, as_of) -> float:
    """A share split halves the price and loses nobody anything. 1 if there wasn't one."""
    gap = (date.fromisoformat(as_of) - date.fromisoformat(t["seen"])).days
    said = s["day"] if gap <= 1 else s["week"] if gap <= 7 else s["month"]
    if not t["last"] or said is None or said <= -95:
        return 1
    # What the price should be if only the reported change happened.
    ratio = s["price"] / (t["last"] * (1 + said / 100))
    if .67 < ratio < 1.5:
        return 1
    whole = round(1 / ratio) if ratio < 1 else 1 / round(ratio)
    return 1 / whole if whole and abs(ratio * whole - 1) < .25 else 1


def update(store, part, fund):
    """Moves every pretend trade in this market on by a day. `fund` is the plain fund's latest price."""
    as_of, stocks = part["as_of"], part["stocks"]
    with store.db() as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM trades WHERE market = ? AND state IN ('waiting', 'open') AND seen < ? ORDER BY id", (part["key"], as_of))]
        skipped = set()
        for t in rows:
            s = stocks.get(t["symbol"])
            if t["state"] == "waiting":
                missed = not s or not fund or t["who"] == "rules" and t["top"] and s["price"] > t["top"] or t["pair"] in skipped
                if missed:  # it opened above the buying range, and the rule is not to chase
                    skipped.add(t["id"])
                    db.execute("UPDATE trades SET state = 'missed', seen = ? WHERE id = ?", (as_of, t["id"]))
                else:
                    db.execute("UPDATE trades SET state = 'open', entered = ?, entry = ?, last = ?, seen = ?, fund_in = ?, fund = ? WHERE id = ?", (as_of, s["price"], s["price"], as_of, fund, fund, t["id"]))
                continue
            if not s:
                if (date.fromisoformat(as_of) - date.fromisoformat(t["seen"])).days > GONE:
                    db.execute("UPDATE trades SET state = 'closed', why = 'gone' WHERE id = ?", (t["id"],))
                continue
            split = _split(t, s, as_of)
            entry = t["entry"] * split
            why = ""
            if t["kind"] == "short":
                why = "exit" if s["price"] <= entry * (1 - t["risk"] / 100) else "time" if as_of >= t["out_by"] else ""
            db.execute("UPDATE trades SET entry = ?, last = ?, seen = ?, fund = ?, state = ?, why = ? WHERE id = ?",
                       (entry, s["price"], as_of, fund or t["fund"], "closed" if why else "open", why, t["id"]))


def made(t) -> float:
    """Percent made after costs, as if sold now."""
    return (t["last"] / t["entry"] - 1) * 100 - cost({"cur": "USD" if t["market"] == "us" else "CAD"})


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def score(store, kind) -> dict:
    trades = store.rows("SELECT * FROM trades WHERE kind = ? AND entry IS NOT NULL ORDER BY entered DESC, id DESC", kind)
    mine, luck = [t for t in trades if t["who"] == "rules"], [t for t in trades if t["who"] == "random"]
    done = sum(t["state"] == "closed" for t in mine)
    got = [("rules", "Acorn’s ideas", _mean([made(t) for t in mine])), ("random", "Random stocks", _mean([made(t) for t in luck])),
           ("fund", "One plain fund", _mean([(t["fund"] / t["fund_in"] - 1) * 100 - FUND_COST for t in mine]))]
    waiting = store.row("SELECT COUNT(*) n FROM trades WHERE who = 'rules' AND kind = ? AND state = 'waiting'", kind)["n"]
    if not mine:
        said = f"{plural(waiting, 'idea')} will be bought, on paper, at the next close." if waiting else "Nothing has been tried yet. The first ideas start the count."
    else:
        ahead = got[0][2] - got[2][2]
        beat = f"{pct(ahead)} {'ahead of' if ahead > 0 else 'behind'} the plain fund" if abs(ahead) >= .05 else "level with the plain fund"
        early = done < ENOUGH if kind == "short" else (date.today() - date.fromisoformat(mine[-1]["entered"])).days < 365
        said = f"So far each idea is {beat}, on average. " + (("It’s too early to trust: " + (f"{done} of the first {ENOUGH} have finished." if kind == "short" else "ideas to keep for years need at least one.")) if early
                                                              else "That’s enough to take seriously." + (" Behind means the plain fund is the better home for your money." if ahead < 0 else ""))
    top = max([abs(v) for _, _, v in got if v is not None] or [1]) or 1
    return {"kind": kind, "said": said, "bars": [{"key": k, "name": n, "said": signed(v), "size": round(100 * abs(v) / top), "down": v < 0} for k, n, v in got if v is not None],
            "trades": [_trade(t) for t in mine[:60]]}


ENDED = {"exit": "Fell to its exit price", "time": "Its time was up", "gone": "The feed stopped covering it"}


def _trade(t) -> dict:
    said = f"{day(t['entered'])}, {money(t['entry'], 'USD' if t['market'] == 'us' else 'CAD')}"
    return {"symbol": t["symbol"], "name": t["name"], "made": signed(made(t)), "sub": f"{ENDED[t['why']] if t['state'] == 'closed' else 'Still held'}. Bought {said}"}
