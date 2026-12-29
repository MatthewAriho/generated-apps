import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database import get_db
from auth import get_current_user
import models
from services.analytics import (
    genre_counts, get_genre_breakdown, get_reading_stats, get_recent_sessions,
    get_speed_over_time, get_streak, sittings,
)
from services.pace import get_pace

router = APIRouter()

# The phone's minutes from UTC, so days turn over at its midnight and not the server's.
Offset = Query(0, ge=-840, le=840)


@router.get("/analytics/overview")
def overview(
    offset: int = Offset,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return get_reading_stats(db, current_user.id, offset)


@router.get("/analytics/speed")
def speed(
    offset: int = Offset,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return get_speed_over_time(db, current_user.id, offset)


@router.get("/analytics/pace")
def pace(
    offset: int = Offset,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """The last eight weeks' speeds, the target, and speed by type of book."""
    return get_pace(db, current_user.id, offset)


@router.get("/analytics/genres")
def genres(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return get_genre_breakdown(db, current_user.id)


@router.get("/analytics/sessions")
def sessions(
    offset: int = Offset,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return get_recent_sessions(db, current_user.id, offset=offset)


@router.get("/analytics/streak")
def streak(
    offset: int = Offset,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Consecutive days with some reading, and which of the last 30 had any."""
    return get_streak(db, current_user.id, offset)


@router.get("/analytics/profile")
def reading_profile(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Build a user reading profile: top genres, reading pace, and recommendations."""
    user_books = db.query(models.UserBook).filter_by(user_id=current_user.id).all()
    top_genres = genre_counts(db, current_user.id).most_common(5)
    total_seconds = sum(s["seconds"] for s in sittings(db, current_user.id))
    total_books_finished = sum(1 for ub in user_books if ub.status == models.ShelfStatus.read)
    avg_days_per_book = 0
    if total_books_finished > 0:
        finished_books = [ub for ub in user_books if ub.status == models.ShelfStatus.read and ub.started_at and ub.finished_at]
        if finished_books:
            total_reading_days = sum((ub.finished_at - ub.started_at).days for ub in finished_books)
            avg_days_per_book = round(total_reading_days / len(finished_books), 1)

    # Recommendations: unread books from user's library matching top genres
    backlog_ids = {ub.book_id for ub in user_books if ub.status == models.ShelfStatus.backlog}

    recommendations = []
    if top_genres and backlog_ids:
        top_genre_names = {g for g, _ in top_genres[:3]}
        for book in db.query(models.Book).filter(models.Book.id.in_(backlog_ids)):
            if not book.genres:
                continue
            try:
                book_genres = set(json.loads(book.genres))
            except Exception:
                continue
            overlap = book_genres & top_genre_names
            if overlap:
                recommendations.append({
                    "book_id": book.id,
                    "title": book.title,
                    "author": book.author,
                    "cover_url": f"/bookworm{book.cover_url}" if book.cover_url else None,
                    "reason": f"You have a lot of {', '.join(sorted(overlap))}",
                })
            if len(recommendations) >= 5:
                break

    # Search suggestions based on top genres
    search_suggestions = [g for g, _ in top_genres[:5]]

    return {
        "top_genres": [{"genre": g, "count": c} for g, c in top_genres],
        "books_finished": total_books_finished,
        "avg_days_per_book": avg_days_per_book,
        "total_hours_read": round(total_seconds / 3600, 1),
        "recommendations": recommendations,
        "search_suggestions": search_suggestions,
    }
