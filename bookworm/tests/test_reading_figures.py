"""What Bookworm says about someone's reading: speed, streaks, finished books.

Speed was always 0 (the reader never sent any words), every 30-second save was
listed as a session of its own, days changed at midnight in London, and nothing
but a tap on the shelf could finish a book. Then flicking through a book counted as
reading it, and so did a phone put down with a book open."""
from datetime import datetime, timedelta

import pytest

NOW = datetime(2025, 1, 6, 12)


def save(reader, book, percentage, **more):
    r = reader.call("POST", f"/progress/{book}", json={"position": "here", "percentage": percentage, **more})
    assert r.status_code == 200, r.text
    return r.json()


def read(start, seconds, words=120, passed=True, before=0):
    """A stretch as the reader sends it: a page of 120 words, unless told otherwise."""
    return {"start": f"{start.isoformat()}Z", "end": f"{(start + timedelta(seconds=seconds)).isoformat()}Z",
            "words": words, "passed": passed, "before": before}


def pages(start, count, seconds, **more):
    return [read(start + timedelta(seconds=seconds * i), seconds, **more) for i in range(count)]


def figures(reader):
    return reader.call("GET", "/analytics/overview").json()


def lately(reader):
    return reader.call("GET", "/analytics/sessions").json()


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


def test_speed_comes_from_the_words_gone_by(reader):
    book = reader.add_book()
    save(reader, book, 10, reads=pages(NOW, 20, 36))  # 120 words in 36 seconds
    f = figures(reader)
    assert f["usual_wpm"] == 200 and f["total_words_read"] == 2400 and f["total_hours_read"] == 0.2


def test_flicking_through_counts_for_nothing(reader):
    """Scrolling through a book to try the app out once made a week of 1,511 words a minute."""
    book = reader.add_book()
    save(reader, book, 10, reads=pages(NOW, 20, 36) + pages(NOW + timedelta(minutes=12), 100, 2))
    f, sat = figures(reader), lately(reader)
    assert f["usual_wpm"] == 200 and f["total_words_read"] == 2400
    assert len(sat) == 1 and sat[0]["duration_minutes"] == 12 and not sat[0]["left_out"]


def test_a_sitting_of_nothing_but_flicking_says_so(reader):
    book = reader.add_book()
    save(reader, book, 10, reads=pages(datetime.utcnow() - timedelta(minutes=5), 100, 2))
    f, (sat,) = figures(reader), lately(reader)
    assert f["usual_wpm"] == 0 and f["total_words_read"] == 0 and f["total_hours_read"] == 0
    assert sat["left_out"] and sat["wpm"] == 0 and sat["duration_minutes"] == 3
    assert not reader.call("GET", "/analytics/streak").json()["today_active"]


def test_a_page_left_open_is_not_read_all_night(reader):
    book = reader.add_book()
    save(reader, book, 10, reads=pages(NOW, 20, 36) + [read(NOW + timedelta(minutes=12), 8 * 3600)])
    # Three times the usual 36 seconds, and no more.
    assert lately(reader)[0]["duration_minutes"] == 14
    assert 180 <= figures(reader)["usual_wpm"] <= 200


def test_the_page_you_stop_on_is_time_but_not_speed(reader):
    book = reader.add_book()
    save(reader, book, 10, reads=pages(NOW, 20, 36) + [read(NOW + timedelta(minutes=12), 60, passed=False)])
    assert lately(reader)[0]["duration_minutes"] == 13
    assert figures(reader)["usual_wpm"] == 200 and figures(reader)["total_words_read"] == 2400


def test_a_page_begun_before_a_break_is_not_a_fast_one(reader):
    book = reader.add_book()
    save(reader, book, 10, reads=[read(NOW, 30, passed=False), read(NOW + timedelta(hours=1), 6, before=30)])
    assert figures(reader)["total_words_read"] == 120  # 36 seconds in all, not 6


def test_short_sittings_say_nothing_about_speed(reader):
    book = reader.add_book()
    save(reader, book, 10, reads=pages(datetime.utcnow() - timedelta(minutes=3), 4, 36))
    assert figures(reader)["usual_wpm"] == 0 and figures(reader)["total_words_read"] == 480
    assert lately(reader)[0]["wpm"] == 0 and not lately(reader)[0]["left_out"]
    assert reader.call("GET", "/analytics/streak").json()["today_active"]


def test_one_odd_sitting_does_not_move_the_usual_speed(reader):
    book = reader.add_book()
    for day in range(6):
        save(reader, book, 10, reads=pages(NOW + timedelta(days=day), 20, 36))
    save(reader, book, 10, reads=pages(NOW + timedelta(days=6), 20, 13))  # 554
    assert figures(reader)["usual_wpm"] == 200


def test_the_same_reading_sent_twice_counts_once(reader):
    """The phone sends it again when it didn't hear back."""
    book, reads = reader.add_book(), pages(NOW, 20, 36)
    save(reader, book, 10, reads=reads)
    save(reader, book, 10, reads=reads + pages(NOW + timedelta(minutes=12), 5, 36))
    assert figures(reader)["total_words_read"] == 3000


def test_reading_done_offline_does_not_undo_a_later_place(reader):
    book, now = reader.add_book(), datetime.utcnow()
    save(reader, book, 50, at=f"{now.isoformat()}Z")
    earlier = now - timedelta(hours=2)
    r = save(reader, book, 20, at=f"{earlier.isoformat()}Z", reads=pages(earlier, 20, 36))
    assert r["percentage"] == 50 and reader.call("GET", f"/progress/{book}").json()["percentage"] == 50
    assert figures(reader)["total_words_read"] == 2400


def test_a_pdf_of_pictures_has_time_but_no_words(reader):
    import models
    from database import SessionLocal
    book = reader.add_book(total_pages=300, words=40)
    with SessionLocal() as db:
        db.query(models.Book).filter_by(id=book).update({"file_type": models.FileType.pdf})
        db.commit()
    save(reader, book, 10, reads=pages(NOW, 20, 60, words=250))
    f = figures(reader)
    assert f["total_words_read"] == 0 and f["usual_wpm"] == 0 and f["total_hours_read"] == 0.3


def test_stretches_close_together_are_one_sitting(reader):
    book = reader.add_book()
    save(reader, book, 8, reads=pages(NOW, 10, 60) + pages(NOW + timedelta(hours=3), 5, 60))
    assert [s["duration_minutes"] for s in lately(reader)] == [5, 10]


def test_older_sittings_are_cleaned_up_too(reader):
    book = reader.add_book()
    sat_down(reader, book, NOW, minutes=20, words=4000)
    sat_down(reader, book, NOW + timedelta(days=1), minutes=10, words=15_110)  # flicked through
    sat_down(reader, book, NOW + timedelta(days=2), minutes=60, words=100)  # left open
    f, sat = figures(reader), lately(reader)
    assert f["usual_wpm"] == 200 and f["total_words_read"] == 4100
    assert [(s["wpm"], s["left_out"]) for s in sat] == [(0, False), (0, True), (200, False)]
    assert max(w["wpm"] for w in reader.call("GET", "/analytics/speed").json()) == 200


def test_deleting_a_book_takes_its_reading_along(reader):
    import models
    from database import SessionLocal
    book = reader.add_book()
    save(reader, book, 10, reads=pages(NOW, 3, 36))
    assert reader.call("DELETE", f"/books/{book}").status_code < 300
    with SessionLocal() as db:
        assert db.query(models.PageRead).filter_by(book_id=book).count() == 0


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
        conn.execute(text("ALTER TABLE books DROP COLUMN kind"))
    init_db()
    init_db()  # and again, once it's there
    with engine.begin() as conn:
        assert "chapter" in {r[1] for r in conn.execute(text("PRAGMA table_info(reading_progress)"))}
        assert "kind" in {r[1] for r in conn.execute(text("PRAGMA table_info(books)"))}
