"""What Bookworm says about someone's reading: speed, streaks, finished books.

Speed was always 0 (the reader never sent any words), every 30-second save was
listed as a session of its own, days changed at midnight in London, and nothing
but a tap on the shelf could finish a book."""
from datetime import datetime, timedelta

import pytest

NOW = datetime(2030, 1, 1, 12)


def save(reader, book, percentage, start=None, minutes=0.5, **more):
    times = {}
    if start:
        times = {"session_start": f"{start.isoformat()}Z", "session_end": f"{(start + timedelta(minutes=minutes)).isoformat()}Z"}
    r = reader.call("POST", f"/progress/{book}", json={"position": "here", "percentage": percentage, **times, **more})
    assert r.status_code == 200, r.text
    return r.json()


def sat_down(reader, book, *starts, minutes=20, words=5000):
    """Reading that already happened."""
    import models
    from database import SessionLocal
    with SessionLocal() as db:
        user = db.query(models.User).filter_by(username=reader.name).one()
        for s in starts:
            db.add(models.ReadingSession(user_id=user.id, book_id=book, started_at=s,
                                         ended_at=s + timedelta(minutes=minutes), words_read=words))
        db.commit()


def test_speed_comes_from_how_far_the_book_moved(reader):
    book = reader.add_book(words=100_000)
    save(reader, book, 10, NOW)
    for i in range(1, 11):  # 0.125% of 100,000 words every half minute
        save(reader, book, 10 + i * 0.125, NOW + timedelta(seconds=30 * i))
    stats = reader.call("GET", "/analytics/overview").json()
    assert 220 <= stats["avg_wpm"] <= 250


def test_a_jump_is_not_reading(reader):
    book = reader.add_book(words=100_000)
    save(reader, book, 1, NOW)
    save(reader, book, 60, NOW + timedelta(seconds=30))
    save(reader, book, 20, NOW + timedelta(seconds=60))
    assert reader.call("GET", "/analytics/overview").json()["total_words_read"] <= 1000


def test_saves_in_a_row_are_one_sitting(reader):
    import models
    from database import SessionLocal
    book = reader.add_book()
    for i in range(20):
        save(reader, book, 5 + i / 10, NOW + timedelta(seconds=30 * i))
    save(reader, book, 8, NOW + timedelta(hours=3), minutes=5)
    sessions = reader.call("GET", "/analytics/sessions").json()
    assert [s["duration_minutes"] for s in sessions] == [5, 10]
    with SessionLocal() as db:
        assert db.query(models.ReadingSession).filter_by(book_id=book).count() == 2


def test_old_half_minute_rows_are_one_sitting_too(reader):
    book = reader.add_book()
    sat_down(reader, book, *(NOW + timedelta(seconds=30 * i) for i in range(20)), minutes=0.5, words=0)
    sessions = reader.call("GET", "/analytics/sessions").json()
    assert len(sessions) == 1 and sessions[0]["duration_minutes"] == 10


def test_days_are_the_readers_own(reader):
    """Half past nine in the evening, five hours behind UTC, is still today."""
    book = reader.add_book()
    local_midnight = (datetime.utcnow() - timedelta(hours=5)).replace(hour=0, minute=0, second=0, microsecond=0)
    evening = local_midnight - timedelta(hours=2, minutes=30) + timedelta(hours=5)
    sat_down(reader, book, evening, evening - timedelta(days=1))
    streak = reader.call("GET", "/analytics/streak?offset=-300").json()
    assert streak["current_streak"] == 2 and not streak["today_active"]
    assert [d["active"] for d in streak["heatmap"]][-3:] == [True, True, False]
    assert reader.call("GET", "/analytics/sessions?offset=-300").json()[0]["day"] == "Yesterday"


def test_a_missed_day_ends_a_streak_but_not_the_best(reader):
    book, now = reader.add_book(), datetime.utcnow()
    sat_down(reader, book, *(now - timedelta(days=d) for d in (3, 4, 5, 6)))
    streak = reader.call("GET", "/analytics/streak").json()
    assert (streak["current_streak"], streak["longest_streak"]) == (0, 4)


def test_reading_to_the_end_finishes_a_book_once(reader):
    book = reader.add_book()
    assert not save(reader, book, 97)["finished"]
    assert save(reader, book, 98.5)["finished"]
    assert reader.call("GET", f"/books/{book}").json()["shelf_status"] == "read"
    reader.call("POST", f"/books/{book}/shelf", json={"status": "reading"})  # Undo
    assert not save(reader, book, 99)["finished"]
    assert reader.call("GET", f"/books/{book}").json()["shelf_status"] == "reading"


def test_looking_at_the_last_page_does_not_finish_a_book(reader):
    book = reader.add_book()
    save(reader, book, 12)
    assert not save(reader, book, 100)["finished"]


def test_library_says_where_you_are(reader):
    first, second, third = (reader.add_book(t) for t in ("One", "Two", "Three"))
    save(reader, first, 30, chapter="Chapter 4")
    save(reader, second, 10)
    save(reader, first, 31, chapter="Chapter 5")
    books = {b["id"]: b for b in reader.call("GET", "/books").json()}
    assert [i for i, b in books.items() if b["keep_reading"]] == [first]
    assert books[first]["chapter"] == "Chapter 5" and books[first]["last_read_at"]
    assert not books[third]["last_read_at"]


@pytest.mark.parametrize("rating,status", [(4, 200), (6, 400), (-1, 400)])
def test_rating(reader, rating, status):
    book = reader.add_book()
    r = reader.call("POST", f"/books/{book}/shelf", json={"status": "reading", "rating": rating})
    assert r.status_code in ({200} if status == 200 else {400})
    if status == 200:
        assert r.json()["rating"] == rating
        assert reader.call("POST", f"/books/{book}/shelf", json={"status": "reading", "rating": 0}).json()["rating"] is None


def test_changing_password(reader):
    path = "/users/me/password"
    assert reader.call("POST", path, json={"current": "wrong", "new": "long enough"}).status_code == 400
    assert reader.call("POST", path, json={"current": reader.password, "new": "short"}).status_code == 400
    assert reader.call("POST", path, json={"current": reader.password, "new": "another good one"}).status_code == 204
    assert not reader.sign_in(reader.password) and reader.sign_in("another good one")


def test_health_names_the_app(backend):
    """Sibling apps have answered on each other's ports before."""
    assert backend.get("/api/health").json()["app"] == "bookworm"


def test_a_library_from_before_chapters_still_opens(backend):
    from sqlalchemy import text
    from database import engine, init_db
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE reading_progress DROP COLUMN chapter"))
    init_db()
    init_db()  # and again, once it's there
    with engine.begin() as conn:
        assert "chapter" in {r[1] for r in conn.execute(text("PRAGMA table_info(reading_progress)"))}
