"""Viewing statistics, from what Plex has recorded and what you marked as seen."""

from collections import Counter
from datetime import date, datetime

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_BLANK = (None, "", "Unknown", "Other", "?")


def _date(text):
    try:
        return datetime.strptime(str(text or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _count(movies, field):
    counts = Counter(m[field] for m in movies if m.get(field) not in _BLANK)
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0


def compute(plex, watchlist, seen=(), saved=(), today=None):
    """seen / saved: films marked on Suggest that aren't in the library lists."""
    today = today or date.today()
    in_plex = [m for m in plex if m.get("watched")]
    watched = in_plex + list(seen)
    dates = [d for m in in_plex if (d := _date(m.get("watched_at")))]
    this_year = [d for d in dates if d.year == today.year]
    months = Counter(d.month for d in this_year)
    weekdays = Counter(d.weekday() for d in dates)
    base = watched or list(plex)
    wanted = list(watchlist) + list(saved)

    return {
        "summary": {
            "watched": len(watched),
            "watched_this_year": len(this_year),
            "hours": round(sum(m.get("runtime") or 0 for m in watched) / 60),
            "plex_count": len(plex),
            "watchlist_count": len(wanted),
            "on_both": sum(1 for m in wanted if m.get("on_plex")),
        },
        "this_year": {
            "year": str(today.year),
            "watched": len(this_year),
            "from_watchlist": sum(1 for m in in_plex if m.get("on_lb")
                                  and (d := _date(m.get("watched_at"))) and d.year == today.year),
            "added_to_watchlist": sum(1 for m in wanted if (
                d := _date(m.get("lb_added") or m.get("saved_at"))) and d.year == today.year),
            "months": [months[i] for i in range(1, today.month + 1)],
        },
        "progress": {
            "watched": len(in_plex), "total": len(plex),
            "plex_pct": round(100 * len(in_plex) / len(plex)) if plex else 0,
        },
        # Which films the breakdowns below describe, so the screen can say so.
        "basis": "watched" if watched else "library",
        "genres": _count(base, "genre"),
        "countries": _count(base, "country"),
        "directors": [(n, c) for n, c in _count(base, "director") if c > 1][:5],
        "watch_days": [(DAYS[i], weekdays[i]) for i in range(7)] if dates else [],
        "avg_rating": round(_mean([m["rating"] for m in base if m.get("rating")]), 1),
        "avg_runtime": round(_mean([m["runtime"] for m in base if m.get("runtime")])),
    }
