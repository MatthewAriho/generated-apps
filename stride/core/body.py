"""Your weight: from Withings, or typed in."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

LB = 0.45359237
RECENT = 14      # readings listed before "Show older"
SAME = 0.2       # kg: closer than this is the same


def said(kg, unit) -> str:
    return f"{kg / LB if unit == 'lb' else kg:.1f} {unit}"


def _number(value, wrong):
    try:
        n = float(str(value).strip().replace(",", "."))
    except ValueError:
        raise ValueError(wrong)
    if not math.isfinite(n):
        raise ValueError(wrong)
    return n


def typed(body, unit, today=None) -> dict:
    """One typed reading, checked. There's one for each day, so typing it again corrects it."""
    today = today or date.today()
    kg = _number(body.get("weight"), "Type your weight as a number.") * (LB if unit == "lb" else 1)
    if not 20 <= kg <= 400:
        raise ValueError(f"That weight doesn’t look right in {unit}.")
    fat = body.get("fat")
    if fat is not None and str(fat).strip():
        fat = _number(str(fat).replace("%", ""), "Type body fat as a number, or leave it empty.")
        if not 2 <= fat <= 75:
            raise ValueError("Body fat is a percentage, between 2 and 75.")
    else:
        fat = None
    try:
        day = date.fromisoformat(str(body.get("date") or today))
    except ValueError:
        raise ValueError("Choose a day.")
    if day > today + timedelta(days=1):   # the phone can be a day ahead of the NAS
        raise ValueError("That day hasn’t come yet.")
    return {"id": f"typed-{day}", "source": "typed", "at": f"{day}T00:00:00", "kg": round(kg, 4), "fat": fat}


def days(weights) -> dict:
    """One weight a day: the first from the scale, or else the typed one."""
    out = {}
    for w in sorted(weights, key=lambda w: (w["source"] == "typed", w["at"])):
        out.setdefault(w["at"][:10], w)
    return out


def trend(weights, unit) -> str:
    """This week against four weeks before. One day says little: water alone moves it by a kilo."""
    by = days(weights)
    if not by:
        return ""
    end = date.fromisoformat(max(by))

    def week(last):
        got = [by[d]["kg"] for d in (str(last - timedelta(days=i)) for i in range(7)) if d in by]
        return sum(got) / len(got) if len(got) > 1 else None
    now, then = week(end), week(end - timedelta(days=28))
    if not now or not then:
        return ""
    gap = now - then
    than = "about the same as" if abs(gap) < SAME else f"{said(abs(gap), unit)} {'more' if gap > 0 else 'less'} than"
    return f"Averaged {said(now, unit)} over the week, {than} four weeks before"


def view(weights, unit, today=None, every=False) -> dict:
    today = today or date.today()
    rows = sorted(weights, key=lambda w: (w["at"], w["source"] != "typed"), reverse=True)

    def row(w):
        at = datetime.fromisoformat(w["at"])
        n = w["kg"] / LB if unit == "lb" else w["kg"]
        return {"id": w["id"], "typed": w["source"] == "typed", "date": w["at"][:10], "day": f"{at:%a} {at.day}", "weight": said(w["kg"], unit), "number": f"{n:.1f}",
                "fat": f"{w['fat']:.1f}% body fat" if w["fat"] else "", "fat_number": f"{w['fat']:g}" if w["fat"] else ""}
    months = []
    for w in rows if every else rows[:RECENT]:
        name = f"{datetime.fromisoformat(w['at']):%B %Y}"
        if not months or months[-1]["name"] != name:
            months.append({"name": name, "rows": []})
        months[-1]["rows"].append(row(w))
    top = None
    if rows:
        by = days(rows)
        w = by[max(by)]
        ago = (today - date.fromisoformat(w["at"][:10])).days
        at = datetime.fromisoformat(w["at"])
        when = "Today" if ago <= 0 else "Yesterday" if ago == 1 else f"{at.day} {at:%B}" + (f" {at.year}" if at.year != today.year else "")
        top = {**row(w), "when": when, "trend": trend(rows, unit)}
    return {"unit": unit, "today": today.isoformat(), "top": top, "months": months, "more": 0 if every else max(0, len(rows) - RECENT)}
