"""Short lessons, each brought up on a day the market shows it."""
from __future__ import annotations

from datetime import date, timedelta

from .words import listed, moved, pct

# id: (title, what it says, question, answers, which is right, why)
LESSONS = {
    "breadth": ("How many are joining in", "An index can rise because a few giant companies do, while most stocks fall. So it helps to ask how many stocks are rising, not just whether the index is. A usual test: what share of stocks are above their own average price for the last 200 days? Over half is healthy.",
                "The index is up for the month, but only 30 of every 100 stocks are above their 200-day average. What does that suggest?", ["A few big companies are doing the lifting", "Nearly everything is rising", "The index is wrong"], 0, "A handful of large companies can carry an index. A rise that few stocks share is easier to knock over."),
    "average": ("The 50-day and 200-day averages", "Prices jump about from day to day. The average over 50 days shows the last couple of months, and over 200 days most of a year. A price above both is in a rise. Below both, it’s in a fall. It’s a simple test, but it keeps you from arguing with what the price is doing.",
                "A stock is above its 200-day average but has dropped below its 50-day one. What’s going on?", ["A long rise has weakened lately", "It’s been falling for a year", "It has never been stronger"], 0, "The long view is still up, and the last couple of months aren’t."),
    "fear": ("What the VIX tells you", "The VIX measures how big a swing traders expect in large US stocks over the next month, from what they pay for protection. Under 20 is calm. Over 30 is fear. It says how rough the ride may be, not which way it goes.",
             "The VIX jumps from 15 to 35. What do you know?", ["Traders expect big moves", "Prices will fall tomorrow", "Now is the time to buy"], 0, "It only says that big moves are expected. They can be up as well as down."),
    "heavy": ("Days of heavy selling", "When an index falls on more trading than the day before, large investors are often the ones selling, because only they move that much. One such day means little. Several in a few weeks often come before a weaker market.",
              "Why does the amount of trading matter on a down day?", ["It hints that big investors are selling", "More trading always means a rise", "It doesn’t matter"], 0, "A fall on light trading can be a lack of buyers. A fall on heavy trading means someone large wants out."),
    "highs": ("New highs against new lows", "Each day some stocks reach their highest price in a year and others their lowest. In a healthy market the highs win easily. When lows win while the index still looks fine, trouble is often spreading underneath.",
              "The index is near its high, but more stocks are at new lows than new highs. That is…", ["A warning", "Good news", "Impossible"], 0, "The index is being held up by few stocks, while many are already falling."),
    "chasing": ("Why not to chase a jump", "A stock that has just leapt is the one everybody hears about, and that’s the trouble. In the records Acorn’s feed keeps, stocks picked because they had just jumped did among the worst. A study of stocks that Robinhood users piled into found they lost about 5% on average in the next 20 days.",
                "A stock you’ve been told about is up 30% this week. What have the records tended to show for people buying now?", ["Below-average results", "Another 30%", "No risk"], 0, "By the time it’s news, the early buyers are the ones selling to you."),
    "exit": ("Choose the way out before you go in", "Before you buy, decide the price that would prove you wrong, and sell if it closes below that. It’s far easier to decide while you’re calm. Losses grow unevenly: after losing 10% you need 11% to get back, and after losing 50% you need 100%.",
             "You lose 50% on a stock. How much must it rise to get you back to even?", ["100%", "50%", "75%"], 0, "Half of $100 is $50, and $50 has to double to become $100 again."),
    "fee": ("What changing money costs", "From a Canadian-dollar account, Wealthsimple takes 1.5% when you buy a US stock and 1.5% when you sell. So a US stock has to rise about 3% before you’re even. Over ten years that hardly matters. Over six weeks it can eat most of a gain.",
            "You buy a US stock from a Canadian-dollar account, it rises 3%, and you sell. About how much did you make?", ["Close to nothing", "3%", "1.5%"], 0, "1.5% each way takes about 3%, which was the whole gain."),
    "cdr": ("US companies in Canadian dollars", "A CDR is a slice of a big foreign company, sold in Toronto in Canadian dollars. There’s no currency fee. It’s also protected from most of the swings between the two currencies, for a cost of up to about 0.6% a year that’s built into its price. Not every company has one.",
            "For a few weeks in a US company, why might a CDR beat the US share?", ["No currency fee each way", "It pays bigger dividends", "It can’t fall"], 0, "It follows the same company, so it can fall just as far. What you save is the fee."),
    "sectors": ("Money moves between kinds of company", "Stocks of one kind tend to move together. Oil companies share the oil price, and banks share interest rates. So a good company in a weak group has the wind against it, and holding five stocks from one group is closer to one big bet than five.",
                "You own five different gold miners. How spread out are you?", ["Hardly: they move together", "Very: five companies", "Completely"], 0, "They all depend mostly on the gold price."),
    "results": ("The day a company reports", "Four times a year a company says how it did. The price can jump or drop 10% or more overnight, before you can do anything, so an exit price won’t protect you. What counts is how the results compare with what people expected, which is why good results can still sink a stock.",
                "A company reports record profits and its stock drops 8%. How can that be?", ["People expected even more", "The numbers must be false", "Profits don’t matter"], 0, "The expected good news was in the price already."),
    "index": ("What you’re up against", "Over ten years, more than nine in ten funds run by professionals did worse than simply holding the whole market. That’s why Acorn compares every idea with one plain fund. Picking stocks is a good way to learn, best done with a part of your money that you could stand to lose.",
              "Your picks made 8% in a year when a whole-market fund made 12%. How did you do?", ["You fell 4% behind", "You did well, 8% is good", "You can’t compare them"], 0, "The fund took no work and spread the risk, so it’s the fair thing to measure against."),
    "few": ("A few stocks make most of the money", "Over the last century about 4 in every 100 US stocks made all the gains above plain savings. Most of the rest did little or lost. That’s why finding a winner is hard, why it pays to let one run, and why a fund that owns everything always has the winners in it.",
            "Why does a fund that owns every stock do so well?", ["It’s sure to own the few big winners", "Its manager picks well", "It avoids every loser"], 0, "It holds the losers too, but the few huge winners make up for them."),
    "size": ("How much to put in one idea", "Decide what you could lose before what you could gain. Say you’d accept losing $20 on one idea, and its exit price is 10% below. Then put in $200, since 10% of $200 is $20. A jumpier stock needs a further exit price, and so a smaller amount.",
             "You’re willing to lose $30, and the exit price is 6% below. How much do you put in?", ["$500", "$300", "$180"], 0, "6% of $500 is $30."),
    "tfsa": ("Trading a lot inside a TFSA", "Gains in a TFSA are normally tax-free. But if you trade so often that it looks like a business, the Canada Revenue Agency can tax it as one. There’s no fixed number of trades. They look at how often you trade, how briefly you hold and how much time you spend on it.",
             "Which of these is most likely to look like a business?", ["Buying and selling most days", "Buying a fund every month", "Holding ten stocks for years"], 0, "Frequent trades held briefly are what they look for."),
    "nothing": ("Doing nothing is a decision too", "There’s no prize for being busy. Each trade costs something, and a poor market drags down good companies along with bad ones. Waiting for better odds, with the money in a savings fund or a broad index fund, is a real choice.",
                "Acorn has no short-term ideas today. What’s the sensible reading?", ["The odds are poor right now", "The app is broken", "Pick something anyway"], 0, "An idea every day would mean lowering the bar on the bad days."),
}


def shuffled(key) -> list[int]:
    """The answers' order on screen, the same each time, so the right one isn't always first."""
    n = len(LESSONS[key][3])
    turn = sum(map(ord, key)) % n
    return list(range(turn, n)) + list(range(turn))


def reasons(parts, ideas, coming, movers) -> dict:
    """Which lessons today's market shows: id -> (how well, what today shows)."""
    out = {}

    def fits(key, much, said):
        if much > out.get(key, (0, ""))[0]:
            out[key] = (much, said)

    for key, p in parts.items():
        s, name = p["state"], {"ca": "Canada", "us": "the US"}[key]
        if s["above"] is not None and (s["above"] < 40 or s["above"] > 65):
            fits("breadth", 6 if s["above"] < 40 else 4, f"In {name}, {s['above']:.0f} of every 100 stocks are above their 200-day average today.")
        if (s["fear"] or 0) >= 20:
            fits("fear", 9 if s["fear"] >= 28 else 6, f"The VIX is {s['fear']:.0f} today.")
        if (s.get("heavy") or 0) >= 4:
            fits("heavy", 7, f"{name[0].upper() + name[1:]} has had {s['heavy']:.0f} days of heavy selling in five weeks.")
        if s.get("lows") and s["lows"] > 1.25 * (s["highs"] or 0):
            fits("highs", 6, f"In {name}, {s['highs']:.0f} stocks are at their highest price in a year today, and {s['lows']:.0f} at their lowest.")
        if s["state"] == "poor":
            fits("nothing", 8, f"{name[0].upper() + name[1:]} is in poor shape today, so there are no new short-term ideas there.")
        kinds = p["sectors"]
        if len(kinds) > 3 and kinds[0]["month"] - kinds[-1]["month"] >= 8:
            fits("sectors", 5, f"In {name} this month, {kinds[0]['name'].lower()} is typically {moved(kinds[0]['month'])}, and {kinds[-1]['name'].lower()} {moved(kinds[-1]['month'])}.")
        if any(c["key"] == "direction" and c["mark"] == 0 for c in s["checks"]):
            fits("average", 6, f"The main index in {name} is above one of these averages and below the other today.")
    big = next((m for m in movers if m["day"] >= 8), None)
    if big:
        fits("chasing", 6, f"{big['name']} is up {pct(big['day'])} in a day.")
    if len(coming) >= 2:
        fits("results", 5, f"{listed([c['name'] for c in sorted(coming, key=lambda c: -c['worth'])[:2]])} report soon.")
    shorts = [i for i in ideas if i["kind"] == "short"]
    if any(i["stock"]["cur"] == "USD" and not i["cdr"] for i in shorts):
        fits("fee", 4, "Some of today’s ideas trade in US dollars.")
    if any(i["cdr"] for i in ideas):
        one = next(i for i in ideas if i["cdr"])
        fits("cdr", 4, f"{one['stock']['name']}, one of today’s ideas, has one: {one['cdr'].replace('.TO', '')}.")
    if shorts:
        fits("exit", 3, f"{shorts[0]['stock']['name']}, one of today’s ideas, has its exit price {pct(shorts[0]['risk'])} below today’s.")
        fits("size", 3, f"With {shorts[0]['stock']['name']}, risking $20 would mean putting in about ${20 / shorts[0]['risk'] * 100:,.0f}.")
    for key in ("index", "few", "tfsa", "average"):
        fits(key, 1, "")
    return out


def choose(store, today, why) -> dict:
    """The lesson for the day: the best fit that hasn't come up lately."""
    had = {r["id"]: r["shown"] for r in store.rows("SELECT * FROM lessons")}
    again = next((k for k, v in had.items() if v == today and k in LESSONS), None)
    if again:
        return {"id": again, "today": why.get(again, (0, ""))[1]}
    old = (date.fromisoformat(today) - timedelta(days=30)).isoformat()
    fresh = [k for k in LESSONS if k not in had]
    # Once they've all been, the longest ago comes round again.
    fits = [k for k in why if k in fresh] or fresh or sorted((k for k in why if had[k] < old), key=had.get)[:3] or sorted(had, key=had.get)[:1]
    key = max(fits, key=lambda k: (why.get(k, (0, ""))[0], -list(LESSONS).index(k)))
    store.run("INSERT INTO lessons (id, shown) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET shown = excluded.shown", key, today)
    return {"id": key, "today": why.get(key, (0, ""))[1]}


def view(store, key, today="") -> dict:
    title, said, ask, answers, right, why = LESSONS[key]
    row = store.row("SELECT * FROM lessons WHERE id = ?", key)
    given = row["answer"] if row else None
    return {"id": key, "title": title, "text": said, "today": today, "ask": ask, "answers": [[n, answers[n]] for n in shuffled(key)],
            "given": given, **({"right": right, "why": why} if given is not None else {})}
