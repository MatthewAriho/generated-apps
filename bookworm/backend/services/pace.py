"""Speed as the Stats page shows it: by week, against a target, and by type of book.

Nothing is shown until there's enough reading behind it."""
from collections import defaultdict
from datetime import timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

import models
from services.analytics import sittings, speed_of, today
from services.kinds import KINDS, kind_of

WEEKS = 8                       # on the chart
WEEK_NEEDS = 600                # seconds of reading before a week has a speed
ENOUGH = 3                      # sittings before a type of book, or the target, has one
STRETCH = 1.10                  # the target is this much over the usual speed
SETTLES = timedelta(days=14)    # of page by page timing, and then the target is set by that


def target(items: List[Dict[str, Any]], now) -> Optional[Dict[str, int]]:
    """What to aim for. `items` are the sittings that have a speed, oldest first.

    Set by the first two weeks timed page by page; until those are over, by reading from
    before, if there's enough. It then stays put: going up depends on the weekly check."""
    exact, older = [s for s in items if s["exact"]], [s for s in items if not s["exact"]]
    base = older if len(older) >= ENOUGH else exact
    if len(exact) >= ENOUGH:
        until = exact[0]["start"] + SETTLES
        if now >= until.date():
            base = exact[:max(ENOUGH, sum(s["start"] < until for s in exact))]
    if len(base) < ENOUGH:
        return None
    usual = speed_of(base)
    return {"wpm": round(usual * STRETCH / 5) * 5, "usual": usual}


def week_note(wpm: int, goal: Optional[int], first: Optional[Dict[str, Any]]) -> str:
    said = []
    if goal:
        said.append("on your target" if wpm == goal else
                    f"{abs(wpm - goal)} {'short of' if wpm < goal else 'over'} your target")
    if first:
        change = wpm - first["wpm"]
        said.append(f"{'up' if change > 0 else 'down'} {abs(change)} since {first['date']}" if change else
                    f"the same as {first['date']}")
    text = ", and ".join(said)
    return text[:1].upper() + text[1:]


def get_pace(db: Session, user_id: int, offset: int = 0) -> Dict[str, Any]:
    read = [s for s in sittings(db, user_id, offset) if s["seconds"]]
    fast = [s for s in read if s["wpm"]]
    now = today(offset)
    goal = target(fast, now)

    by_week = defaultdict(list)
    for s in fast:
        day = s["start"].date()
        by_week[day - timedelta(days=day.weekday())].append(s)
    this = now - timedelta(days=now.weekday())
    weeks: List[Dict[str, Any]] = []
    first = None
    for i in range(WEEKS - 1, -1, -1):
        monday = this - timedelta(weeks=i)
        items = by_week.get(monday, [])
        wpm = speed_of(items) if sum(s["timed"] for s in items) >= WEEK_NEEDS else 0
        week = {"week": monday.isoformat(), "label": f"{monday:%b} {monday.day}", "date": f"{monday:%B} {monday.day}",
                "name": "this week" if monday == this else f"week of {monday:%b} {monday.day}", "wpm": wpm or None}
        week["note"] = week_note(wpm, goal and goal["wpm"], first) if wpm else ""
        if wpm and not first:
            first = week
        weeks.append(week)

    books = {b.id: b for b in db.query(models.Book).filter(models.Book.id.in_({s["book_id"] for s in read}))}
    kinds = {i: kind_of(b) for i, b in books.items()}
    by_kind = defaultdict(list)
    for s in fast:
        by_kind[kinds.get(s["book_id"])].append(s)
    return {
        "weeks": weeks,
        "target": goal,
        "kinds": [{"kind": k, "wpm": speed_of(by_kind[k])} for k in KINDS if len(by_kind[k]) >= ENOUGH],
        # Read, but left out of the speeds by type until someone says what they are.
        "untyped": [{"id": i, "title": b.title} for i, b in sorted(books.items()) if not kinds[i]],
    }
