from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from auth import get_current_user
import models

router = APIRouter()


class ProgressUpdate(BaseModel):
    position: str
    percentage: float
    words_read: Optional[int] = 0
    pages_read: Optional[int] = 0
    session_start: Optional[datetime] = None
    session_end: Optional[datetime] = None
    chapter: Optional[str] = None


class ProgressResponse(BaseModel):
    book_id: int
    position: Optional[str]
    percentage: float
    updated_at: datetime
    finished: bool = False  # this update finished the book

    class Config:
        from_attributes = True


def naive_utc(t: datetime) -> datetime:
    """As the database keeps times: UTC, without saying so."""
    return t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo else t


FINISHED_AT = 98.0
NEARLY_THERE = 80.0
FASTEST_WPM = 700


def read_since(book, before: float, after: float, start: datetime, end: datetime):
    """Words and pages read between two saves, from how far the book moved on.

    The reader can't count words, and used to send none, so every speed was 0.
    A move too big to have been read in the time is a jump, and counts as nothing.
    """
    share = (after - before) / 100
    if share <= 0:
        return 0, 0
    minutes = max(0.0, (end - start).total_seconds() / 60)
    # One screenful can be finished in the first second of the interval.
    limit = 600 + FASTEST_WPM * minutes
    words = round(share * (book.total_words or 0))
    pages = round(share * (book.total_pages or 0))
    if words > limit or pages > 3 + 4 * minutes:
        return 0, 0
    return words, pages


@router.get("/progress/{book_id}", response_model=ProgressResponse)
def get_progress(
    book_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    book = db.query(models.Book).filter_by(id=book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    progress = db.query(models.ReadingProgress).filter_by(
        user_id=current_user.id, book_id=book_id
    ).first()

    if not progress:
        return {"book_id": book_id, "position": None, "percentage": 0.0, "updated_at": datetime.utcnow()}
    return {"book_id": book_id, "position": progress.position, "percentage": progress.percentage, "updated_at": progress.updated_at}


@router.post("/progress/{book_id}", response_model=ProgressResponse)
def update_progress(
    book_id: int,
    body: ProgressUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    book = db.query(models.Book).filter_by(id=book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    progress = db.query(models.ReadingProgress).filter_by(
        user_id=current_user.id, book_id=book_id
    ).first()

    if not progress:
        progress = models.ReadingProgress(user_id=current_user.id, book_id=book_id)
        db.add(progress)

    before = progress.percentage or 0.0
    progress.position = body.position
    progress.percentage = body.percentage
    progress.updated_at = datetime.utcnow()
    if body.chapter:
        progress.chapter = body.chapter[:256]

    # Log session if times provided
    if body.session_start and body.session_end:
        start, end = naive_utc(body.session_start), naive_utc(body.session_end)
        words, pages = read_since(book, before, body.percentage, start, end)
        # Carry straight on from the last save rather than add a row every 30 seconds.
        last = (
            db.query(models.ReadingSession)
            .filter_by(user_id=current_user.id, book_id=book_id)
            .order_by(models.ReadingSession.ended_at.desc())
            .first()
        )
        if last and abs((start - last.ended_at).total_seconds()) < 5 and end > last.ended_at:
            last.ended_at = end
            last.words_read = (last.words_read or 0) + words
            last.pages_read = (last.pages_read or 0) + pages
        elif end > start:
            db.add(models.ReadingSession(
                user_id=current_user.id, book_id=book_id, started_at=start, ended_at=end,
                words_read=words, pages_read=pages,
            ))

    # Update shelf status to reading if not already read
    ub = db.query(models.UserBook).filter_by(user_id=current_user.id, book_id=book_id).first()
    if ub and ub.status == models.ShelfStatus.backlog:
        ub.status = models.ShelfStatus.reading
        ub.started_at = ub.started_at or datetime.utcnow()

    # Reaching the end finishes the book. Jumping there from the contents doesn't,
    # and once moved back to Reading it isn't finished again on the next save.
    finished = bool(
        body.percentage >= FINISHED_AT > before >= NEARLY_THERE
        and ub and ub.status != models.ShelfStatus.read
    )
    if finished:
        ub.status = models.ShelfStatus.read
        ub.finished_at = datetime.utcnow()

    db.commit()
    db.refresh(progress)
    return {"book_id": book_id, "position": progress.position, "percentage": progress.percentage, "updated_at": progress.updated_at,
            "finished": finished}
