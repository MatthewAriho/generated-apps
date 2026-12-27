"""A Bookworm with an empty library in a temporary folder, for tests that call it."""
import importlib
import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"


@pytest.fixture(scope="session")
def backend():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    pytest.importorskip("sqlalchemy")
    data = tempfile.mkdtemp()
    for d in ("db", "books", "covers"):
        os.makedirs(f"{data}/{d}")
    os.environ.update(DATA_PATH=data, BACKUP_PATH=f"{data}/backups", SECRET_KEY="tests-only")
    sys.path.insert(0, str(BACKEND))
    here = os.getcwd()
    os.chdir(data)
    try:
        main = importlib.import_module("main")
        from fastapi.testclient import TestClient
        with TestClient(main.app) as client:
            yield client
    finally:
        os.chdir(here)


class Reader:
    """Someone with an account."""
    count = 0

    def __init__(self, client):
        Reader.count += 1
        self.name, self.password, self.client = f"reader{Reader.count}", "a good password", client
        client.post("/api/auth/register", json={"username": self.name, "password": self.password})
        self.headers = self.sign_in(self.password)

    def sign_in(self, password):
        r = self.client.post("/api/auth/login", data={"username": self.name, "password": password})
        return {"Authorization": f"Bearer {r.json()['access_token']}"} if r.status_code == 200 else None

    def call(self, method, path, **kw):
        return self.client.request(method, f"/api{path}", headers=self.headers, **kw)

    def add_book(self, title="A Book", total_pages=300, words=90_000):
        """Straight into the tables: importing real files is not what's tested here."""
        import models
        from database import SessionLocal
        with SessionLocal() as db:
            user = db.query(models.User).filter_by(username=self.name).one()
            book = models.Book(title=title, author="Someone", file_path=f"/nowhere/{title}", file_type="epub",
                               total_pages=total_pages, total_words=words)
            db.add(book)
            db.flush()
            db.add(models.UserBook(user_id=user.id, book_id=book.id, status=models.ShelfStatus.backlog))
            db.commit()
            return book.id


@pytest.fixture
def reader(backend):
    return Reader(backend)
