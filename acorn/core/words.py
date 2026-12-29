"""Prices, percentages, dates and counts, as people say them."""
from __future__ import annotations

import re
from datetime import date

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()


def plural(n, one, many=None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def pct(x) -> str:
    """How much, without the direction."""
    x = abs(x)
    said = f"{x:.1f}" if x < 9.95 else f"{x:,.0f}"
    return f"{said[:-2] if said.endswith('.0') else said}%"


def signed(x) -> str:
    return "0%" if abs(x) < .05 else ("+" if x > 0 else "−") + pct(x)


def moved(x) -> str:
    return "flat" if abs(x) < .05 else ("up " if x > 0 else "down ") + pct(x)


def money(x, currency="CAD") -> str:
    places = 3 if x < 1 else 2
    return ("US$" if currency == "USD" else "$") + f"{x:,.{places}f}"


def day(iso) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {MONTHS[d.month - 1]}" + ("" if abs((date.today() - d).days) < 200 else f" {d.year}")


def weekday(iso) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def listed(things) -> str:
    things = list(things)
    return " and ".join([", ".join(things[:-1]), things[-1]] if len(things) > 1 else things)


_ENDINGS = re.compile(r"\b(incorporated|inc|limited|ltd|corporation|corp|company|co|plc|the|new|nv|sa|de|cda|ny|uk|adr|cos|companies)\b")


def plain(name) -> str:
    """A company's name without the parts that different lists write differently."""
    return " ".join(_ENDINGS.sub(" ", re.sub(r"[^a-z0-9& ]", " ", name.lower().replace(".", ""))).split())
