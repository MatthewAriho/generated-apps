"""Speed by week, the target, and types of book (services/pace.py, kinds.py, wordcount.py)."""
from datetime import datetime, timedelta

import pytest

from test_reading_figures import pages, sat_down, save

TODAY = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
MONDAY = TODAY - timedelta(days=TODAY.weekday())


def sit(reader, book, days_ago, wpm, count=20):
    """A sitting read page by page: 120 words at a time."""
    save(reader, book, 10, reads=pages(TODAY - timedelta(days=days_ago), count, 7200 / wpm))


def pace(reader):
    r = reader.call("GET", "/analytics/pace")
    assert r.status_code == 200, r.text
    return r.json()


def test_nothing_is_shown_before_there_is_enough(reader):
    p = pace(reader)
    assert len(p["weeks"]) == 8 and not any(w["wpm"] or w["note"] for w in p["weeks"])
    assert p["target"] is None and p["kinds"] == [] and p["untyped"] == []
    book = reader.add_book()
    sit(reader, book, 21, 200, count=10)  # 6 minutes in the week
    p = pace(reader)
    assert not any(w["wpm"] for w in p["weeks"]) and p["target"] is None


def test_weeks_say_how_they_compare(reader):
    book = reader.add_book()
    for weeks_ago, wpm in ((5, 180), (4, 190), (2, 200)):
        save(reader, book, 10, reads=pages(MONDAY - timedelta(weeks=weeks_ago), 20, 7200 / wpm))
    p = pace(reader)
    assert [w["wpm"] for w in p["weeks"]] == [None, None, 180, 190, None, 200, None, None]
    assert p["weeks"][-1]["name"] == "this week"
    first = p["weeks"][2]
    since = datetime.fromisoformat(first["week"])
    assert p["target"]["wpm"] == 210 and first["note"] == "30 short of your target"
    assert p["weeks"][5]["note"] == f"10 short of your target, and up 20 since {since:%B} {since.day}"


def test_the_target_comes_from_before_until_two_weeks_are_timed(reader):
    book = reader.add_book()
    sat_down(reader, book, *(TODAY - timedelta(days=d) for d in (40, 41, 42)), minutes=20, words=3900)  # 195
    assert pace(reader)["target"] == {"wpm": 215, "usual": 195}
    for d in (3, 2, 1):
        sit(reader, book, d, 160)
    assert pace(reader)["target"] == {"wpm": 215, "usual": 195}


def test_the_target_then_stays_put(reader):
    book = reader.add_book()
    sat_down(reader, book, *(TODAY - timedelta(days=d) for d in (40, 41, 42)), minutes=20, words=3900)
    for d in (30, 28, 26):
        sit(reader, book, d, 160)
    assert pace(reader)["target"] == {"wpm": 175, "usual": 160}
    for d in (6, 5, 4, 3, 2):
        sit(reader, book, d, 240)
    assert pace(reader)["target"] == {"wpm": 175, "usual": 160}


def test_flicking_makes_no_target(reader):
    book = reader.add_book()
    sat_down(reader, book, *(TODAY - timedelta(days=d) for d in (40, 41, 42)), minutes=10, words=15_110)
    p = pace(reader)
    assert p["target"] is None and p["untyped"] == []


def test_speed_by_type(reader):
    novel, essays, unknown = (reader.add_book(t) for t in ("Novel", "Essays", "Unknown"))
    reader.call("PATCH", f"/books/{novel}", json={"genres": ["Science Fiction"]})
    reader.call("PATCH", f"/books/{essays}", json={"kind": "dense"})
    for d in (1, 2, 3):
        sit(reader, novel, d, 240)
    for d in (4, 5):
        sit(reader, essays, d, 160)
    sit(reader, unknown, 6, 200)
    p = pace(reader)
    assert p["kinds"] == [{"kind": "fiction", "wpm": 240}]  # two sittings aren't enough
    assert p["untyped"] == [{"id": unknown, "title": "Unknown"}]
    sit(reader, essays, 7, 160)
    assert pace(reader)["kinds"][1] == {"kind": "dense", "wpm": 160}


@pytest.mark.parametrize("title,genres,kind", [
    ("Dune", ["Science Fiction", "Classics"], "fiction"),
    ("The Time Machine", ["Time travel -- Fiction"], "fiction"),
    ("On Liberty", ["Political science", "Liberty"], "dense"),
    ("How Fiction Works", ["English fiction -- History and criticism"], "dense"),
    ("Sophie's World", ["Philosophical fiction"], "fiction"),
    ("Educated", ["Biography & Autobiography"], "general"),
    ("Atomic Habits", ["Self-Help", "Nonfiction"], "general"),
    ("Clean Code", ["Computers"], "dense"),
    ("Normal People: A Novel", [], "fiction"),
    ("Critique of Pure Reason", [], "dense"),
    ("Lawn Dogs", ["Lawns"], None),
    ("Something", ["English", "General"], None),
])
def test_guessing_the_type(backend, title, genres, kind):
    import json
    import models
    from services.kinds import guess
    assert guess(models.Book(title=title, genres=json.dumps(genres))) == kind


def test_a_guess_can_be_put_right(reader):
    book = reader.add_book()
    r = reader.call("PATCH", f"/books/{book}", json={"genres": ["Fantasy"]}).json()
    assert r["kind"] == "fiction" and r["kind_guessed"]
    r = reader.call("PATCH", f"/books/{book}", json={"kind": "dense"}).json()
    assert r["kind"] == "dense" and not r["kind_guessed"]
    assert reader.call("PATCH", f"/books/{book}", json={"kind": "poem"}).status_code == 422


def test_putting_a_word_count_right_puts_past_speeds_right(reader):
    import models
    from database import SessionLocal
    book = reader.add_book(total_pages=100, words=10_000)  # really 20,000
    with SessionLocal() as db:
        db.query(models.Book).filter_by(id=book).update({"file_type": models.FileType.pdf})
        db.commit()
    save(reader, book, 10, reads=pages(TODAY - timedelta(days=1), 10, 60, words=100))
    usual = lambda: reader.call("GET", "/analytics/overview").json()["usual_wpm"]
    assert usual() == 100
    assert reader.call("PATCH", f"/books/{book}", json={"total_words": 20_000}).json()["total_words"] == 20_000
    assert usual() == 200
    assert reader.call("PATCH", f"/books/{book}", json={"total_words": 0}).status_code == 422


def test_a_scan_gets_a_speed_once_its_words_are_known(reader):
    import models
    from database import SessionLocal
    book = reader.add_book(total_pages=100, words=0)
    with SessionLocal() as db:
        db.query(models.Book).filter_by(id=book).update({"file_type": models.FileType.pdf, "total_words": None})
        db.commit()
    save(reader, book, 10, reads=pages(TODAY - timedelta(days=1), 10, 60, words=250))
    assert reader.call("GET", "/analytics/overview").json()["usual_wpm"] == 0
    reader.call("PATCH", f"/books/{book}", json={"total_words": 20_000})
    assert reader.call("GET", "/analytics/overview").json()["usual_wpm"] == 200


def test_an_epub_does_not_need_its_word_count(reader):
    book = reader.add_book()
    sit(reader, book, 1, 200)
    reader.call("PATCH", f"/books/{book}", json={"total_words": 45_000})
    assert reader.call("GET", "/analytics/overview").json()["usual_wpm"] == 200
