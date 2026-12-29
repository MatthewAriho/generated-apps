# Acorn

What the Canadian and US markets are doing each day, a lesson that fits the day, ideas for weeks and for years with
the case against each, and a score of whether the ideas work. Port 8340, `/acorn`, on Tailscale only, like Attic.

    source ~/appgen/venv/bin/activate   # unless your prompt already says (venv)
    cd acorn && ./deploy.sh     # not with sudo

Then open the address it prints, on a device with Tailscale on. The first figures take about a minute.
Everything is in `~/.acorn`, with a copy a day for a week in `backups`.

**It isn't financial advice, and it can't buy or sell anything.** Every idea comes from a fixed rule.

**Figures** (`core/feed.py`) come from [stock-screener](https://github.com/xang1234/stock-screener) (Apache-2.0), which
publishes after each close and needs no key. Acorn asks once an hour and reads it when there's something new. If it
stops, the last figures stay, marked as old, and short-term ideas stop after five days. There's no second source for prices yet.

**Missing accounts** (`core/filings.py`) come from the US regulator, the SEC: free, no key, kept for 45 days. The feed has
none for many big names, such as Nvidia and Microsoft. `NUMBERS` lists the companies to ask for, including Canadian ones that
are also listed in New York; to add one, look up its CIK on sec.gov. A filing whose company name doesn't match is refused. If
the SEC doesn't answer, the day goes on without it. Other Canadian companies have no free source, so some stay missing.

**Is the market good, mixed or poor?** (`market.state`) Five checks, each worth one either way: direction, how many
stocks are joining in, new highs against lows, nerves (the VIX, US only) and heavy selling. Good needs two more good
than poor, a rising index, and at least 40 of every 100 stocks above their 200-day average. Two more poor is poor, and so is
a falling index with fewer than 40 joining in.

**Ideas for weeks** (`ideas.short`). Real companies that trade enough, in a steady rise, that haven't jumped (12% in a
week, 25% in a month, or 15% above the 50-day average) and don't report within ten days. Of six checks, four are needed in
a good market and five in a mixed one; a poor one gets none. No more than two of a kind. Each has a buying range, an exit price
2.5 ordinary days' moves away (5% to 12%) and a last day, six weeks on. US stocks cost about 3.2% to buy and sell from a
Canadian-dollar account, so the Canadian-dollar version (a CDR) is shown where there is one.

**Ideas for years** (`ideas.judge`, `ideas.long`). The 120 biggest companies in each country with sales up 6% or more, checked on
profit, returns, growth, price and debt. The business decides: a weak share price goes in the case against and rules nothing out.
Also held against a company: living off a commodity price, profit from one-off gains, and sales growing too fast to last. One failed
check is allowed. A company listed in both countries is offered in Toronto. Looking one up says why it isn't an idea.

**Results** (`core/proof.py`). The ideas you're shown are "bought" at the next close, unless already above the range. Each is
compared with three random stocks and with XEQT bought the same day, after costs. Under 30 finished ideas it says it's too early.

**Lessons** (`core/lessons.py`). Sixteen, picked by what the day shows.

**Notifications** (`core/notify.py`): Sunday's summary, a strong new idea, and a reason to sell something you watch.

**Planned, and may never happen: AI.** Nothing here uses it. The public evidence that it beats the market is thin, so it would have to
earn its place: its picks scored on their own in Results, beside the fixed rules, random stocks and XEQT, before any count as
ideas. It would be given what `daily.card` holds: tickers and percentages, nothing about you and no dollar amounts.

Not here yet: goals and the weekly check-in, what you hold, and Uganda.

**Tests:** `python3 -m pytest acorn/tests`. `tests/pretend.py` is a pretend feed that moves on a day at a time.
