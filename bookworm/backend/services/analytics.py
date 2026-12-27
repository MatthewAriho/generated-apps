"""Reading figures. Times are stored in UTC; `offset` is the phone's distance from
it in minutes, so a day, week or month starts when it does for the reader."""
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List

from sqlalchemy.orm import Session

import models

# The reader saves every 30 seconds, and each save used to be a row of its own. Rows for one book
# with less than this between them are one sitting.
SAME_SITTING = timedelta(minutes=5)


def calculate_wpm(words_read: int, duration_seconds: float) -> int:
    return round(words_read / duration_seconds * 60) if duration_seconds > 0 else 0


def sittings(db: Session, user_id: int, offset: int = 0) -> List[Dict[str, Any]]:
    """Reading sessions as a person would count them, oldest first, in local time."""
    R = models.ReadingSession
    rows = (  # columns, not objects: there can be tens of thousands
        db.query(R.book_id, R.started_at, R.ended_at, R.words_read, R.pages_read)
        .filter(R.user_id == user_id)
        .order_by(R.started_at)
        .all()
    )
    shift = timedelta(minutes=offset)
    out: List[Dict[str, Any]] = []
    for r in rows:
        if not r.started_at or not r.ended_at or r.ended_at <= r.started_at:
            continue
        start, end = r.started_at + shift, r.ended_at + shift
        seconds = (end - start).total_seconds()
        last = out[-1] if out else None
        if last and last["book_id"] == r.book_id and start - last["end"] < SAME_SITTING:
            last["end"] = max(last["end"], end)
            last["seconds"] += seconds
            last["words"] += r.words_read or 0
            last["pages"] += r.pages_read or 0
        else:
            out.append({"book_id": r.book_id, "start": start, "end": end, "seconds": seconds,
                        "words": r.words_read or 0, "pages": r.pages_read or 0})
    return out


def speed_of(items: List[Dict[str, Any]]) -> int:
    """Words a minute. Sittings from before words were counted say nothing about speed."""
    known = [s for s in items if s["words"] > 0]
    return calculate_wpm(sum(s["words"] for s in known), sum(s["seconds"] for s in known))


def today(offset: int = 0) -> date:
    return (datetime.utcnow() + timedelta(minutes=offset)).date()


def get_reading_stats(db: Session, user_id: int, offset: int = 0) -> Dict[str, Any]:
    mine = db.query(models.UserBook).filter_by(user_id=user_id).all()
    shelves = Counter(ub.status for ub in mine)
    month = today(offset).replace(day=1)
    shift = timedelta(minutes=offset)
    read = sittings(db, user_id, offset)
    return {
        "total_books": len(mine),
        "books_read": shelves[models.ShelfStatus.read],
        "books_reading": shelves[models.ShelfStatus.reading],
        "books_backlog": shelves[models.ShelfStatus.backlog],
        "total_hours_read": round(sum(s["seconds"] for s in read) / 3600, 1),
        "total_words_read": sum(s["words"] for s in read),
        "avg_wpm": speed_of(read),
        # A book moved back to Reading keeps its old finish date, so check the shelf too.
        "books_this_month": sum(
            1 for ub in mine
            if ub.status == models.ShelfStatus.read and ub.finished_at
            and (ub.finished_at + shift).date() >= month
        ),
    }


def get_speed_over_time(db: Session, user_id: int, offset: int = 0) -> List[Dict[str, Any]]:
    weeks: Dict[date, List[Dict[str, Any]]] = defaultdict(list)
    for s in sittings(db, user_id, offset):
        day = s["start"].date()
        weeks[day - timedelta(days=day.weekday())].append(s)
    return [
        {"week": monday.isoformat(), "label": f"{monday:%b} {monday.day}", "wpm": speed_of(items),
         "hours": round(sum(s["seconds"] for s in items) / 3600, 1)}
        for monday, items in sorted(weeks.items())
    ]


def genre_counts(db: Session, user_id: int) -> Counter:
    counts: Counter = Counter()
    rows = (
        db.query(models.Book.genres)
        .join(models.UserBook, models.UserBook.book_id == models.Book.id)
        .filter(models.UserBook.user_id == user_id)
    )
    for (genres,) in rows:
        try:
            counts.update({g for g in json.loads(genres or "[]") if g})
        except (ValueError, TypeError):
            pass
    return counts


def get_genre_breakdown(db: Session, user_id: int) -> List[Dict[str, Any]]:
    """How many of your books each genre covers. A book can have several."""
    books = db.query(models.UserBook).filter_by(user_id=user_id).count() or 1
    return [
        {"genre": g, "count": c, "percentage": round(c / books * 100, 1)}
        for g, c in genre_counts(db, user_id).most_common()
    ]


def get_recent_sessions(db: Session, user_id: int, limit: int = 20, offset: int = 0) -> List[Dict[str, Any]]:
    recent = [s for s in sittings(db, user_id, offset) if s["seconds"] >= 60][-limit:][::-1]
    ids = {s["book_id"] for s in recent}
    titles = dict(db.query(models.Book.id, models.Book.title).filter(models.Book.id.in_(ids)).all())
    now = today(offset)

    def day(d: date) -> str:
        ago = (now - d).days
        if ago <= 0:
            return "Today"
        return "Yesterday" if ago == 1 else f"{d:%b} {d.day}" + ("" if d.year == now.year else f", {d.year}")

    return [{
        "book_id": s["book_id"],
        "book_title": titles.get(s["book_id"], "A deleted book"),
        "day": day(s["start"].date()),
        "started_at": s["start"].isoformat(),
        "ended_at": s["end"].isoformat(),
        "duration_minutes": round(s["seconds"] / 60),
        "words_read": s["words"],
        "pages_read": s["pages"],
        "wpm": calculate_wpm(s["words"], s["seconds"]),
    } for s in recent]


def get_streak(db: Session, user_id: int, offset: int = 0) -> Dict[str, Any]:
    active = {s["start"].date() for s in sittings(db, user_id, offset)}
    now, one = today(offset), timedelta(days=1)

    # Not having read yet today doesn't end a streak.
    current, d = 0, now if now in active else now - one
    while d in active:
        current, d = current + 1, d - one

    longest = run = 0
    for d in sorted(active):
        run = run + 1 if d - one in active else 1
        longest = max(longest, run)

    last_30 = [now - timedelta(days=i) for i in range(29, -1, -1)]
    return {
        "current_streak": current,
        "longest_streak": longest,
        "today_active": now in active,
        "heatmap": [{"date": d.isoformat(), "active": d in active} for d in last_30],
    }
