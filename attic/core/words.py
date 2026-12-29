"""Sizes, dates and counts, as people say them."""
from __future__ import annotations

from datetime import date, datetime

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def size(n) -> str:
    """Google counts 1,024 to the next unit, so its 15 GB is this 15 GB."""
    n = float(n or 0)
    if n < 1024:
        return plural(int(n), "byte")
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024
        if n < 1023.5 or unit == "TB":
            break
    said = f"{n:.0f}" if n >= 100 or unit == "KB" else f"{n:.1f}"
    return f"{said[:-2] if said.endswith('.0') else said} {unit}"


def plural(n, one, many=None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def month(iso) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{MONTHS[d.month - 1]} {d.year}"


def day(when) -> str:
    d = datetime.fromtimestamp(when).date()
    ago = (date.today() - d).days
    return "today" if ago == 0 else "yesterday" if ago == 1 else f"{d.day} {MONTHS[d.month - 1]}" + ("" if d.year == date.today().year else f" {d.year}")


def span(days) -> str:
    return {182: "6 months", 365: "a year", 730: "2 years", 1095: "3 years"}.get(days, plural(days, "day"))


def minutes(seconds) -> str:
    m = round(seconds / 60)
    return "Under a minute" if m < 1 else f"About {m} min" if m < 90 else f"About {plural(round(m / 60), 'hour')}"
