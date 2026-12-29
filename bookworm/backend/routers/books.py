import os
import json
import shutil
from datetime import datetime
from typing import Literal, Optional, List
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from auth import get_current_user
import models
from services.kinds import kind_of
from services.wordcount import correct_words
from services.metadata import extract_epub_metadata, extract_pdf_metadata, fetch_openlibrary_cover

router = APIRouter()

DATA_PATH = os.getenv("DATA_PATH", "/data")


class ShelfRequest(BaseModel):
    status: str
    rating: Optional[int] = None


class BookUpdateRequest(BaseModel):
    title: Optional[str] = None
    author: Optional[str] = None
    genres: Optional[List[str]] = None
    kind: Optional[Literal["fiction", "general", "dense"]] = None
    total_words: Optional[int] = Field(None, ge=1, le=20_000_000)


class BookResponse(BaseModel):
    id: int
    title: str
    author: Optional[str]
    isbn: Optional[str]
    cover_url: Optional[str]
    file_type: str
    total_pages: Optional[int]
    total_words: Optional[int]
    genres: Optional[List[str]]
    kind: Optional[str] = None
    kind_guessed: bool = False
    added_at: datetime
    shelf_status: Optional[str] = None
    progress_percentage: Optional[float] = None
    rating: Optional[int] = None
    chapter: Optional[str] = None
    last_read_at: Optional[datetime] = None
    keep_reading: bool = False

    class Config:
        from_attributes = True



# Embedded PDF/epub titles are often junk — converter watermarks ("Converted to
# PDF by ..."), stray newlines, or the producing tool's name. A bad title here
# becomes the book's name in the library, so fall back to the filename when the
# extracted value looks untrustworthy.
_JUNK_TITLE_PATTERNS = (
    "converted to", "converted by", "created by", "microsoft word",
    "untitled", "document1", "pdfcreator", "calibre",
)


def _clean_title(raw: Optional[str], fallback: str) -> str:
    title = " ".join((raw or "").split())  # collapses newlines/tabs too
    if len(title) < 3:
        return fallback
    low = title.lower()
    if any(p in low for p in _JUNK_TITLE_PATTERNS):
        return fallback
    # Mostly-symbol strings like "->MKM<-" aren't titles.
    if sum(c.isalnum() or c.isspace() for c in title) < len(title) * 0.6:
        return fallback
    return title


def book_to_response(book: models.Book, user_book: Optional[models.UserBook], progress: Optional[models.ReadingProgress]) -> dict:
    genres = []
    if book.genres:
        try:
            genres = json.loads(book.genres)
        except Exception:
            genres = []
    return {
        "id": book.id,
        "title": book.title,
        "author": book.author,
        "isbn": book.isbn,
        "cover_url": f"/bookworm{book.cover_url}" if book.cover_url else None,
        "file_type": book.file_type.value if hasattr(book.file_type, "value") else book.file_type,
        "total_pages": book.total_pages,
        "total_words": book.total_words,
        "genres": genres,
        "kind": kind_of(book),
        "kind_guessed": not book.kind,
        "added_at": book.added_at,
        "shelf_status": user_book.status.value if user_book and hasattr(user_book.status, "value") else (user_book.status if user_book else None),
        "progress_percentage": progress.percentage if progress else None,
        "rating": user_book.rating if user_book else None,
        "chapter": progress.chapter if progress else None,
        "last_read_at": progress.updated_at if progress else None,
    }


@router.post("/books/upload", response_model=BookResponse, status_code=201)
async def upload_book(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    ext = Path(file.filename).suffix.lower().lstrip(".")
    if ext not in ("epub", "pdf"):
        raise HTTPException(status_code=400, detail="Only epub and pdf files are supported")

    # Save file
    books_dir = Path(f"{DATA_PATH}/books")
    books_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"{datetime.utcnow().timestamp()}_{file.filename.replace(' ', '_')}"
    file_path = books_dir / safe_name

    with open(file_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    # Extract metadata
    meta = {}
    try:
        if ext == "epub":
            meta = extract_epub_metadata(str(file_path))
        else:
            meta = extract_pdf_metadata(str(file_path))
    except Exception as e:
        meta = {"title": Path(file.filename).stem, "author": None, "isbn": None}

    # Fetch/save cover
    cover_url = None
    cover_bytes = meta.get("cover_bytes")
    if not cover_bytes and meta.get("isbn"):
        cover_bytes = fetch_openlibrary_cover(meta["isbn"])
    if not cover_bytes and meta.get("title"):
        cover_bytes = fetch_openlibrary_cover(meta["title"])

    if cover_bytes:
        covers_dir = Path(f"{DATA_PATH}/covers")
        covers_dir.mkdir(parents=True, exist_ok=True)
        cover_filename = f"{safe_name}.jpg"
        cover_path = covers_dir / cover_filename
        with open(cover_path, "wb") as f:
            f.write(cover_bytes)
        cover_url = f"/covers/{cover_filename}"

    book = models.Book(
        title=_clean_title(meta.get("title"), Path(file.filename).stem),
        author=meta.get("author"),
        isbn=meta.get("isbn"),
        cover_url=cover_url,
        file_path=str(file_path),
        file_type=models.FileType(ext),
        total_pages=meta.get("total_pages"),
        total_words=meta.get("total_words"),
        genres=json.dumps(meta.get("genres", [])),
        added_by=current_user.id,
    )
    db.add(book)
    db.commit()
    db.refresh(book)

    # Add to user's shelf as backlog
    user_book = models.UserBook(
        user_id=current_user.id,
        book_id=book.id,
        status=models.ShelfStatus.backlog,
    )
    db.add(user_book)
    db.commit()
    db.refresh(user_book)

    return book_to_response(book, user_book, None)


def scan_library_folder(db: Session, owner_id: int) -> dict:
    """Import book files that arrived in the library folder without an upload.

    Until now the ONLY way a book entered Bookworm was POST /books/upload, so
    anything Bookshelf downloaded into the shared /books volume stayed invisible
    here — the file sat on disk, tracked by Bookshelf, while Bookworm's library
    never knew about it. This walks the folder and imports whatever isn't
    already in the database.

    Matched by absolute file path, so re-scanning is safe and idempotent.
    Shared by the HTTP endpoint and the background scheduler.
    """
    books_dir = Path(f"{DATA_PATH}/books")
    books_dir.mkdir(parents=True, exist_ok=True)

    known = {row[0] for row in db.query(models.Book.file_path).all() if row[0]}
    imported: List[str] = []
    skipped = 0
    failed: List[dict] = []

    for path in sorted(books_dir.rglob("*")):
        if not path.is_file():
            continue
        ext = path.suffix.lower().lstrip(".")
        if ext not in ("epub", "pdf"):
            continue
        if str(path) in known:
            skipped += 1
            continue

        try:
            meta = (extract_epub_metadata(str(path)) if ext == "epub"
                    else extract_pdf_metadata(str(path)))
        except Exception:
            meta = {"title": path.stem, "author": None, "isbn": None}

        cover_url = None
        cover_bytes = meta.get("cover_bytes")
        if not cover_bytes and meta.get("isbn"):
            cover_bytes = fetch_openlibrary_cover(meta["isbn"])
        if not cover_bytes and meta.get("title"):
            cover_bytes = fetch_openlibrary_cover(meta["title"])
        if cover_bytes:
            covers_dir = Path(f"{DATA_PATH}/covers")
            covers_dir.mkdir(parents=True, exist_ok=True)
            cover_filename = f"{path.stem}.jpg"
            with open(covers_dir / cover_filename, "wb") as fh:
                fh.write(cover_bytes)
            cover_url = f"/covers/{cover_filename}"

        try:
            book = models.Book(
                title=_clean_title(meta.get("title"), path.stem),
                author=meta.get("author"),
                isbn=meta.get("isbn"),
                cover_url=cover_url,
                file_path=str(path),
                file_type=models.FileType(ext),
                total_pages=meta.get("total_pages"),
                total_words=meta.get("total_words"),
                genres=json.dumps(meta.get("genres", [])),
                added_by=owner_id,
            )
            db.add(book)
            db.commit()
            db.refresh(book)
            db.add(models.UserBook(
                user_id=owner_id,
                book_id=book.id,
                status=models.ShelfStatus.backlog,
            ))
            db.commit()
            imported.append(book.title)
        except Exception as e:  # noqa: BLE001 — report it, don't abort the scan
            db.rollback()
            failed.append({"file": path.name, "error": str(e)[:200]})

    return {
        "imported": len(imported),
        "titles": imported,
        "already_known": skipped,
        "failed": failed,
    }


@router.post("/books/scan")
def scan_library(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Manual trigger for the library folder scan."""
    return scan_library_folder(db, current_user.id)


@router.get("/books", response_model=List[BookResponse])
def list_books(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    mine = {ub.book_id: ub for ub in db.query(models.UserBook).filter_by(user_id=current_user.id)}
    progress = {p.book_id: p for p in db.query(models.ReadingProgress).filter_by(user_id=current_user.id)}
    result = [book_to_response(b, mine.get(b.id), progress.get(b.id)) for b in db.query(models.Book).all()]
    # The one to offer first: whatever was read last and isn't finished.
    open_books = [r for r in result if r["shelf_status"] == "reading"]
    if open_books:
        latest = max(open_books, key=lambda r: r["last_read_at"] or datetime.min)
        latest["keep_reading"] = True
    return result


@router.get("/books/{book_id}", response_model=BookResponse)
def get_book(
    book_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    book = db.query(models.Book).filter_by(id=book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    ub = db.query(models.UserBook).filter_by(user_id=current_user.id, book_id=book.id).first()
    prog = db.query(models.ReadingProgress).filter_by(user_id=current_user.id, book_id=book.id).first()
    return book_to_response(book, ub, prog)


@router.delete("/books/{book_id}", status_code=204)
def delete_book(
    book_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    book = db.query(models.Book).filter_by(id=book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    # Remove file
    try:
        if os.path.exists(book.file_path):
            os.remove(book.file_path)
    except Exception:
        pass
    db.query(models.UserBook).filter_by(book_id=book_id).delete()
    db.query(models.ReadingProgress).filter_by(book_id=book_id).delete()
    db.query(models.ReadingSession).filter_by(book_id=book_id).delete()
    db.query(models.PageRead).filter_by(book_id=book_id).delete()
    db.delete(book)
    db.commit()


@router.patch("/books/{book_id}", response_model=BookResponse)
def update_book(
    book_id: int,
    req: BookUpdateRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    book = db.query(models.Book).filter_by(id=book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    if req.title is not None:
        book.title = req.title
    if req.author is not None:
        book.author = req.author
    if req.genres is not None:
        book.genres = json.dumps(req.genres)
    if req.kind is not None:
        book.kind = req.kind
    if req.total_words is not None:
        correct_words(db, book, req.total_words)

    db.commit()
    db.refresh(book)

    ub = db.query(models.UserBook).filter_by(user_id=current_user.id, book_id=book.id).first()
    prog = db.query(models.ReadingProgress).filter_by(user_id=current_user.id, book_id=book.id).first()
    return book_to_response(book, ub, prog)


@router.post("/books/{book_id}/shelf", response_model=BookResponse)
def update_shelf(
    book_id: int,
    req: ShelfRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    book = db.query(models.Book).filter_by(id=book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    valid_statuses = [s.value for s in models.ShelfStatus]
    if req.status not in valid_statuses:
        raise HTTPException(status_code=400, detail=f"Status must be one of {valid_statuses}")

    ub = db.query(models.UserBook).filter_by(user_id=current_user.id, book_id=book_id).first()
    if not ub:
        ub = models.UserBook(user_id=current_user.id, book_id=book_id)
        db.add(ub)

    ub.status = models.ShelfStatus(req.status)
    if req.rating is not None:
        if not 0 <= req.rating <= 5:
            raise HTTPException(status_code=400, detail="Rate a book from 1 to 5.")
        ub.rating = req.rating or None  # 0 takes the rating off
    if req.status == "reading" and not ub.started_at:
        ub.started_at = datetime.utcnow()
    if req.status == "read" and not ub.finished_at:
        ub.finished_at = datetime.utcnow()

    db.commit()
    db.refresh(ub)

    prog = db.query(models.ReadingProgress).filter_by(user_id=current_user.id, book_id=book_id).first()
    return book_to_response(book, ub, prog)
