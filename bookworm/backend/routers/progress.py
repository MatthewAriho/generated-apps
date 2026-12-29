from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from database import get_db
from auth import get_current_user
import models

router = APIRouter()


class Read(BaseModel):
    """A stretch of the book, timed by the reader. See models.PageRead."""
    start: datetime
    end: datetime
    words: int
    passed: bool
    before: float = 0.0
    chapter: Optional[str] = None


class ProgressUpdate(BaseModel):
    position: str
    percentage: float
    chapter: Optional[str] = None
    at: Optional[datetime] = None  # when the reader was there, if it's only now getting through
    reads: List[Read] = []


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


def words_known(book: models.Book) -> bool:
    """The reader counts the words of an EPUB. A PDF shares out its total, and scans have next to none."""
    return book.file_type != models.FileType.pdf or (book.total_words or 0) >= 20 * (book.total_pages or 1)


def keep_reads(db: Session, user_id: int, book: models.Book, reads: List[Read]) -> None:
    latest = datetime.utcnow() + timedelta(days=1)
    rows = [{
        "user_id": user_id, "book_id": book.id, "started_at": naive_utc(r.start), "ended_at": naive_utc(r.end),
        "seconds_before": max(0.0, r.before), "words": max(0, r.words), "passed": r.passed,
        "words_known": words_known(book), "chapter": (r.chapter or "")[:256] or None,
    } for r in reads if naive_utc(r.start) < naive_utc(r.end) < latest]
    if rows:
        db.execute(insert(models.PageRead).on_conflict_do_nothing(), rows)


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

    keep_reads(db, current_user.id, book, body.reads)

    now = datetime.utcnow()
    at = min(naive_utc(body.at), now) if body.at else now
    if progress.updated_at and at < progress.updated_at:
        # Read without a connection, and since then read further on another device.
        db.commit()
        return {"book_id": book_id, "position": progress.position, "percentage": progress.percentage,
                "updated_at": progress.updated_at}

    before = progress.percentage or 0.0
    progress.position = body.position
    progress.percentage = body.percentage
    progress.updated_at = at
    if body.chapter:
        progress.chapter = body.chapter[:256]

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
