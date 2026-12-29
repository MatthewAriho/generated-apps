"""Reading figures. Times are stored in UTC; `offset` is the phone's distance from
it in minutes, so a day, week or month starts when it does for the reader."""
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Tuple

from sqlalchemy.orm import Session

import models

# Stretches of one book with less than this between them are one sitting.
SAME_SITTING = timedelta(minutes=5)

# What counts as reading. Times are in seconds, speeds in words a minute.
FASTEST = 600       # words that went by faster were flicked past: they and their time are left out
SLOWEST = 50        # a sitting slower than this wasn't timed properly
SPEED_NEEDS = 180   # a shorter sitting says nothing about speed
PATIENCE = 3        # words left showing for longer than this many times the usual were left lying there
ANY_PAGE = 30       # but any page may take this long: a picture has no words
TYPICAL = 200       # until enough has been read to know better
ENOUGH_READS = 20


def calculate_wpm(words_read: float, duration_seconds: float) -> int:
    return round(words_read / duration_seconds * 60) if duration_seconds > 0 else 0


def weighted_median(pairs: List[Tuple[float, float]]) -> float:
    """The middle value of (value, weight) pairs, or 0. One odd sitting can't pull it far."""
    half, so_far = sum(w for _, w in pairs) / 2, 0.0
    for value, weight in sorted(pairs):
        so_far += weight
        if so_far >= half:
            return value
    return 0


def timed_reads(db: Session, user_id: int) -> List[Dict[str, Any]]:
    """Stretches the reader timed, less what wasn't reading."""
    P = models.PageRead
    rows = (  # columns, not objects: there can be tens of thousands
        db.query(P.book_id, P.started_at, P.ended_at, P.seconds_before, P.words, P.passed, P.words_known)
        .filter(P.user_id == user_id)
        .all()
    )
    speeds = []
    for r in rows:
        wpm = calculate_wpm(r.words, (r.ended_at - r.started_at).total_seconds() + r.seconds_before)
        if r.passed and r.words_known and SLOWEST <= wpm <= FASTEST:
            speeds.append((wpm, r.words))
    usual = weighted_median(speeds) if len(speeds) >= ENOUGH_READS else TYPICAL

    out = []
    for r in rows:
        took = (r.ended_at - r.started_at).total_seconds()
        whole = took + r.seconds_before
        limit = max(ANY_PAGE, PATIENCE * r.words / usual * 60)
        flicked = r.passed and calculate_wpm(r.words, whole) > FASTEST
        counts = r.passed and r.words_known and not flicked
        out.append({
            "book_id": r.book_id, "start": r.started_at, "end": r.ended_at,
            "seconds": 0 if flicked else min(took, limit), "flicked": took if flicked else 0,
            "words": r.words if counts else 0, "timed": min(whole, limit) if counts else 0, "exact": True,
        })
    return out


def older_reads(db: Session, user_id: int) -> List[Dict[str, Any]]:
    """Reading from before pages were timed, when only whole stretches were kept."""
    R = models.ReadingSession
    rows = db.query(R.book_id, R.started_at, R.ended_at, R.words_read).filter(R.user_id == user_id).all()
    out = []
    for r in rows:
        if not r.started_at or not r.ended_at or r.ended_at <= r.started_at:
            continue
        seconds, words = (r.ended_at - r.started_at).total_seconds(), r.words_read or 0
        out.append({"book_id": r.book_id, "start": r.started_at, "end": r.ended_at, "seconds": seconds,
                    "flicked": 0, "words": words, "timed": seconds, "exact": False})
    return out


def join_up(reads: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Stretches of one book close together, as one sitting."""
    out: List[Dict[str, Any]] = []
    for r in sorted(reads, key=lambda r: r["start"]):
        last = out[-1] if out else None
        if last and last["book_id"] == r["book_id"] and r["start"] - last["end"] < SAME_SITTING:
            last["end"] = max(last["end"], r["end"])
            for k in ("seconds", "flicked", "words", "timed"):
                last[k] += r[k]
        else:
            out.append(dict(r))
    return out


def sittings(db: Session, user_id: int, offset: int = 0) -> List[Dict[str, Any]]:
    """Reading as a person would count it, oldest first, in local time.

    `seconds` is time spent reading and `flicked` time spent flicking through. A sitting
    with no `seconds` wasn't reading, and `wpm` is 0 when its speed can't be relied on.
    `exact` is whether it was timed page by page."""
    older = join_up(older_reads(db, user_id))
    for s in older:
        # Flicking can't be told from reading inside one of these, so it goes as a whole.
        if calculate_wpm(s["words"], s["seconds"]) > FASTEST:
            s.update(flicked=s["seconds"], seconds=0, words=0, timed=0)
    out = sorted(older + join_up(timed_reads(db, user_id)), key=lambda s: s["start"])
    shift = timedelta(minutes=offset)
    for s in out:
        s["start"] += shift
        s["end"] += shift
        wpm = calculate_wpm(s["words"], s["timed"])
        s["wpm"] = wpm if s["timed"] >= SPEED_NEEDS and SLOWEST <= wpm <= FASTEST else 0
    return out


def speed_of(items: List[Dict[str, Any]]) -> int:
    """The usual speed over some sittings, longer ones counting for more."""
    return round(weighted_median([(s["wpm"], s["timed"]) for s in items if s["wpm"]]))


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
        "usual_wpm": speed_of(read),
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
        if not s["seconds"]:
            continue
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
    recent = [s for s in sittings(db, user_id, offset) if s["seconds"] + s["flicked"] >= 60][-limit:][::-1]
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
        "duration_minutes": max(1, round((s["seconds"] or s["flicked"]) / 60)),
        "words_read": s["words"],
        "wpm": s["wpm"],
        "left_out": not s["seconds"],  # went by too fast to have been read
    } for s in recent]


def get_streak(db: Session, user_id: int, offset: int = 0) -> Dict[str, Any]:
    active = {s["start"].date() for s in sittings(db, user_id, offset) if s["seconds"]}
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
