"""How many words a book has, and putting that right."""
from sqlalchemy.orm import Session

import models


def pdf_page(total_words, total_pages):
    """Words on a page of a PDF, and whether that's known. ReaderPdf.ts shares them out the same way."""
    share = int((total_words or 0) / (total_pages or 1) + 0.5)
    return (share, True) if share >= 20 else (250, False)


def words_known(book: models.Book) -> bool:
    """The reader counts the words of an EPUB. A PDF shares out its total, and scans have next to none."""
    return book.file_type != models.FileType.pdf or pdf_page(book.total_words, book.total_pages)[1]


def correct_words(db: Session, book: models.Book, total: int) -> None:
    """Sets a book's word count, and with it the words of past reading that came from the old one."""
    old = book.total_words
    if total == old:
        return
    if old:
        R = models.ReadingSession
        for r in db.query(R).filter(R.book_id == book.id, R.words_read > 0):
            r.words_read = round(r.words_read * total / old)
    if book.file_type == models.FileType.pdf:
        was, _ = pdf_page(old, book.total_pages)
        now, known = pdf_page(total, book.total_pages)
        for p in db.query(models.PageRead).filter_by(book_id=book.id):
            p.words, p.words_known = round(p.words * now / was), known
    book.total_words = total
