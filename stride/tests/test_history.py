"""Old training spreadsheets coming in whole, once; what lifts are called; and copies of everything.
Every sheet here is made up, in the shapes real ones have."""
import io
import json
import sys
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import main  # noqa: E402
from core import backup, gym, gymsheet, muscles  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from test_gym import ES_HEAD, HEAD, across, book, do  # noqa: E402

NO_SETS = ["Type", "Exercise", "Notes", "Load Used", "Reps", "Perscribed RPE", "Actual RPE"]


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    yield TestClient(main._app)
    muscles.NAMES = {}


def es(*lifts, day="Monday", weeks=1):
    """A block in the style with a Type column: one day, the same lifts each week."""
    wide = ES_HEAD + (weeks - 1) * [None if h == "Exercise" else h for h in ES_HEAD]
    rows = [[None, None, "Week 1"], [day, None, "Day 1"], wide]
    for name, load, sets, reps, rpe in lifts:
        one = ["Knee", name, load, sets, reps, 7, rpe, None, None, None, None]
        rows.append(one + (weeks - 1) * [None if i == 1 else v for i, v in enumerate(one)])
    return rows


def did(got):
    return [(x["date"], [(e["name"], [(s["w"], s["reps"], s["rpe"]) for s in e["sets"]]) for e in x["exercises"]]) for x in got["logged"]]


def test_scores_below_a_day_are_not_sets():
    rows = es(("Plank", 45, 1, 30, 8)) + [[None, None, "Fatigue Metric", None, None], ["Soreness", None, 3, None, 4], [None, "DAY 1 TRAC SCORE", 21, 1, 5],
                                          ["Wednesday", None, "Day 2"], ES_HEAD, ["Knee", "Squat", 100, 1, 5, 7, 8]]
    assert did(gymsheet.read(book({"Block 1": rows}), date(2024, 1, 1))) == [("2024-01-01", [("Plank", [(45, 30, 8)])]), ("2024-01-03", [("Squat", [(100, 5, 8)])])]


def test_a_block_without_a_sets_column():
    rows = [["Monday"], NO_SETS, ["Knee", "Squat", None, 100, 5, 7, 8], ["Knee", "Squat", "felt ok", 110, 4, 7, 9]]
    assert did(gymsheet.read(book({"Block 6": rows}), date(2024, 1, 1))) == [("2024-01-01", [("Squat", [(100, 5, 8), (110, 4, 9)])])]


def test_odd_reps_and_weights():
    meso = [across(["Day 1 - Monday"]), across(HEAD), across(["Curl", 2, datetime(2025, 10, 12), "RPE 9", None, 25, 9]), across([None, 1, "RPE 9", "Repeat Load", None, 25, 9]),
            across(["Row", 3, 6, None, None, "140, 120, 130", 8]), across(["Bench", 2, 3, None, None, "115,105", 8]), across(["Press", 2, "AMRAP", None, None, 60, 8]),
            across(["Dip", 1, 8, None, None, 0, 8]), across(["Chin", 1, 8, None, None, 0]), across(["Fly", 1, 8, None, None, "NO"]), across(["Shrug", 1, 8, None, None, "100*"])]
    got = gymsheet.read(book({"2025.09.01 One": meso}))
    assert did(got) == [("2025-09-01", [("Curl", [(25, 10, 9)] * 3), ("Row", [(140, 6, 8), (120, 6, 8), (130, 6, 8)]), ("Bench", [(115, 3, 8), (105, 3, 8)]),
                                        ("Dip", [(None, 8, 8)]), ("Shrug", [(100, 8, None)])])]
    assert got["blocks"][0]["left_out"] == {"reps": 2}
    typed = [across(["Monday"]), across(HEAD), across(["Bench", 2, 3, None, None, 115105, 8]), across(["Row", 1, 5, None, None, 50])]
    assert gymsheet.read(book({"2025.09.01 One": typed}))["blocks"][0]["left_out"] == {"weight": 2}


def test_weeks_a_few_rows_apart_keep_their_own_days():
    a = [["Monday"], HEAD, ["Squat", 1, 5, None, None, 100], ["Tuesday"], HEAD, ["Bench", 1, 5, None, None, 60], [], []]
    b = [["Monday"], HEAD, ["Squat", 1, 5, None, None, 105], ["Belt squat", 1, 5, None, None, 50], ["Leg curl", 1, 5, None, None, 20], ["Tuesday"], HEAD, ["Bench", 1, 5, None, None, 65]]
    got = gymsheet.read(book({"2025.09.01 One": [across(x, y) for x, y in zip(a, b)]}))
    assert [(d, [n for n, _ in e]) for d, e in did(got)] == [("2025-09-01", ["Squat"]), ("2025-09-02", ["Bench"]), ("2025-09-08", ["Squat", "Belt squat", "Leg curl"]), ("2025-09-09", ["Bench"])]


def test_a_day_named_twice_is_its_own_day():
    rows = es(("Squat", 100, 1, 5, 8)) + es(("Squat", 90, 1, 5, 7), day="Friday")[1:] + es(("Squat", 80, 1, 5, 7))[1:]
    assert [d for d, _ in did(gymsheet.read(book({"Block 1": rows}), date(2024, 1, 1)))] == ["2024-01-01", "2024-01-05", "2024-01-06"]


def blocks(tabs, **how):
    return [(b["name"], b["start"], b["how"]) for b in gymsheet.place(gymsheet.read_book(book(tabs)), **how)["blocks"]]


def test_when_blocks_were():
    one, two, three = (es(("Squat", 100, 1, 5, 8), weeks=n) for n in (1, 2, 3))
    plan = [["Week 1", datetime(2025, 2, 2)], ["Week 2", datetime(2025, 2, 9)], ["Pivot", datetime(2025, 2, 16)], ["Week 1", datetime(2025, 2, 23)], ["Week 1", datetime(2025, 3, 2)], ["Week 2", datetime(2025, 3, 9)]]
    tabs = {"Block 1": three, "Pivot 1": one, "Return of someone": one, "Block 2": two, "Block 3": one, "Block 4": two, "Meet plan": plan}
    # The calendar gives 2, 1 and 2 weeks, and only blocks 2 to 4 fit; a return leads up to the next.
    assert blocks(tabs) == [("Block 1", None, ""), ("Pivot 1", None, ""), ("Return of someone", "2025-01-27", "before"), ("Block 2", "2025-02-03", "calendar"),
                            ("Block 3", "2025-02-24", "calendar"), ("Block 4", "2025-03-03", "calendar")]
    assert blocks(tabs, first=date(2024, 5, 8))[:2] == [("Block 1", "2024-05-06", "after"), ("Pivot 1", "2024-05-27", "after")]
    assert blocks(tabs, starts={"Block 1": date(2024, 6, 3)})[:2] == [("Block 1", "2024-06-03", "chosen"), ("Pivot 1", "2024-06-24", "after")]
    # A year typed wrong; two tabs with one date, the first leading up to the next or the last following on.
    m = [across(["Monday"]), across(HEAD), across(["Squat", 1, 5, None, None, 100])]
    assert blocks({"2025.12.29 A": m, "2025.01.26 B": m, "2026.03.02 C": m}) == [("2025.12.29 A", "2025-12-29", "tab"), ("2025.01.26 B", "2026-01-26", "year"), ("2026.03.02 C", "2026-03-02", "tab")]
    assert blocks({"2026.03.02 A": m, "2026.03.02 B": m, "2026.06.01 C": m, "2026.06.01 D": m}) == [
        ("2026.03.02 A", "2026-03-02", "tab"), ("2026.03.02 B", "2026-05-25", "twice"), ("2026.06.01 C", "2026-06-01", "tab"), ("2026.06.01 D", "2026-06-08", "twice")]


def bring(web, tabs, *changes):
    found = web.post("/api/gym/file?old=true", content=book(tabs)).json()
    for c in changes:
        found = web.post("/api/gym/dates", json=c).json()
    return found, web.post("/api/gym/save", json={"plan": False}).json()


def days(web):
    return sorted(w["date"] for w in main.store().workouts())


def test_a_newer_copy_updates_its_blocks(web):
    tabs = {"Block 1": es(("Squat", 100, 1, 5, 8)), "Block 2": es(("Squat", 105, 1, 5, 8))}
    found = web.post("/api/gym/file?old=true", content=book(tabs)).json()
    assert (found["undated"], found["ready"], found["logged"]) == (2, False, 0)
    found, r = bring(web, tabs, {"first": "2024-01-01"})
    assert found["ready"] and r == {"added": 2, "updated": 0} and days(web) == ["2024-01-01", "2024-01-08"]
    assert bring(web, tabs)[1] == {"added": 0, "updated": 0}  # its first day is remembered
    # Block 2 is put right and moved, and Block 3 is new. Nothing is there twice.
    tabs = {"Block 1": tabs["Block 1"], "Block 2": es(("Squat", 107, 1, 5, 8)), "Block 3": es(("Squat", 110, 1, 5, 8))}
    found, r = bring(web, tabs, {"name": "Block 2", "start": "2024-02-05"})
    assert [(b["had"], b["how"]) for b in found["blocks"]] == [(True, "after"), (True, "chosen"), (False, "after")]
    assert days(web) == ["2024-01-01", "2024-02-05", "2024-02-12"]
    web.post("/api/gym/unimport")
    assert days(web) == ["2024-01-01", "2024-01-08"]
    assert [b["had"] for b in web.post("/api/gym/file?old=true", content=book(tabs)).json()["blocks"]] == [True, True, False]


def test_a_workout_changed_here_stays(web):
    tabs = {"2024.01.01 A": es(("Squat", 100, 1, 5, 8))}
    bring(web, tabs)
    wid = main.store().workouts()[0]["id"]
    do(web, wid, {"e": 0, "s": 0, "w": 120, "r": 5, "done": True})
    bring(web, {"2024.01.01 A": es(("Squat", 101, 1, 5, 8))})
    assert [w["exercises"][0]["sets"][0]["aw"] for w in main.store().workouts()] == [120]


def test_leaving_a_block_out(web):
    tabs = {"2024.01.01 A": es(("Squat", 100, 1, 5, 8)), "2024.02.05 B": es(("Squat", 100, 1, 5, 8))}
    found, r = bring(web, tabs, {"name": "2024.01.01 A", "on": False})
    assert [b["on"] for b in found["blocks"]] == [False, True] and r["added"] == 1 and days(web) == ["2024-02-05"]
    web.post("/api/gym/file?old=true", content=book(tabs))
    assert web.post("/api/gym/dates", json={"name": "no such"}).status_code == 400
    assert web.post("/api/gym/dates", json={"name": "2024.01.01 A", "start": "2999-01-01"}).status_code == 400


def test_a_database_from_before_blocks_were_kept(tmp_path):
    import sqlite3
    db = sqlite3.connect(str(tmp_path / "stride.db"))
    db.execute("CREATE TABLE workouts (id INTEGER PRIMARY KEY, date TEXT NOT NULL, title TEXT NOT NULL, slot TEXT, done TEXT, imported INTEGER NOT NULL DEFAULT 0, exercises TEXT NOT NULL)")
    db.execute("INSERT INTO workouts VALUES (1, '2024-01-01', 'A', NULL, '2024-01-01', 1, '[]')")
    db.commit()
    db.close()
    assert Store(tmp_path).workouts()[0]["source"] is None


# ── names ──
def test_joining_and_splitting_names(web):
    bring(web, {"2024.01.01 A": es(("Hamstring curls", 50, 2, 10, 8), ("Leg curl", 60, 1, 10, 8), ("Comp. bench", 100, 1, 5, 8), ("Competition Bench Press", 105, 1, 5, 8), ("Paused bench", 90, 1, 5, 8))})
    n = web.get("/api/gym/names").json()
    pair = [n["ask"][0][x]["key"] for x in "ab"]
    assert [(p["a"]["name"], p["b"]["name"]) for p in n["ask"]] == [("Hamstring curls", "Leg curl")] and [len(g["names"]) for g in n["joined"]] == [2]
    assert web.get("/api/gym/past").json()["names"] == 1
    n = web.post("/api/gym/names", json={"join": pair}).json()
    assert n["ask"] == [] and {g["name"] for g in n["joined"]} == {"Hamstring curls", "Comp. bench"}
    assert len(web.get("/api/gym/lift?name=leg%20curl").json()["times"][0]["sets"].split(",")) == len(web.get("/api/gym/lift?name=hamstring%20curl").json()["times"][0]["sets"].split(","))
    n = web.post("/api/gym/names", json={"split": "Leg curl"}).json()
    assert n["ask"] == [] and [g["name"] for g in n["joined"]] == ["Comp. bench"]  # split by hand, so it doesn't ask again
    n = web.post("/api/gym/names", json={"split": "Competition Bench Press"}).json()  # one that Stride joined itself
    assert n["joined"] == [] and n["ask"] == [] and len(n["lifts"]) == 5
    for bad in ({"join": pair[:1]}, {"join": [pair[0], pair[0]]}, {"join": ["x", "y"]}, {"split": "no"}, {}):
        assert web.post("/api/gym/names", json=bad).status_code == 400
    assert muscles.worked("Leg curl")[0] == ["hamstrings"]


def test_names_that_are_never_offered():
    def alike(a, b):
        return muscles.alike(muscles.loose(muscles.plain(a)), muscles.loose(muscles.plain(b)))
    assert muscles.key("CG Bench") == muscles.key("Close grip bench press") and muscles.key("RDLs") == muscles.key("Romanian deadlift") and muscles.key("2ct pause squats") == muscles.key("2 Count Pause Squat")
    assert alike("Pushdown", "Pushdwon") and not alike("2ct pause bench", "3ct pause bench") and not alike("Paused bench", "Bench") and not alike("Incline bench", "Decline bench") and not alike("Front squat", "Back squat")


# ── copies ──
def test_a_copy_each_day_thinned_out(tmp_path):
    s, day = Store(tmp_path), date(2026, 1, 1)
    for i in range(400):
        backup.copy(s, today=day + timedelta(days=i))
    got = sorted(p.stem[7:] for p in (tmp_path / "backups").glob("*.db"))
    assert got[-14:] == [(day + timedelta(days=i)).isoformat() for i in range(386, 400)] and 24 <= len(got) <= 27
    assert backup.last(s) == got[-1] and backup.copy(s, today=day + timedelta(days=399)) is None
    assert not list((tmp_path / "backups").glob("*.part"))


def test_download_and_bring_back(web, tmp_path):
    bring(web, {"2024.01.01 A": es(("Squat", 100, 2, 5, 8), ("=1+1", 5, 1, 5, 8))})
    s = main.store()
    s.put("strava_key", {"secret": "do-not-leak"})
    s.put("lift_names", {"squat": "knee bend"})
    s.save_runs([{"id": "a", "start": "2026-01-02T08:00:00", "name": "Morning", "metres": 5000, "seconds": 1500, "source": "file"}])
    r = web.get("/api/backup")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert "do-not-leak" not in "".join(z.read(n).decode() for n in z.namelist()) and "attachment" in r.headers["content-disposition"]
    assert z.read("gym sets.csv").decode("utf-8-sig").splitlines()[1] == "2024-01-01,Monday,Squat,1,100,lb,5,,8,,2024.01.01 A"
    was = s.workouts(), s.runs()
    s.delete_workout(was[0][0]["id"])
    s.delete_runs(["a"])
    s.put("lift_names", {})
    look = web.post("/api/restore", content=r.content).json()
    assert (look["workouts"], look["runs"], look["here"]) == (1, 1, {"workouts": 0, "runs": 0}) and s.workouts() == []
    assert web.post("/api/restore?sure=true", content=r.content).status_code == 200
    assert (s.workouts(), s.runs()) == was and s.get("strava_key") and muscles.key("Squat") == "knee bend"
    assert len(list((tmp_path / "backups").glob("stride-before-restore-*.db"))) == 1


def test_a_file_that_is_not_ours_changes_nothing(web):
    bring(web, {"2024.01.01 A": es(("Squat", 100, 2, 5, 8))})
    good = json.loads(zipfile.ZipFile(io.BytesIO(web.get("/api/backup").content)).read("stride.json"))

    def pack(d):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("stride.json", d if isinstance(d, str) else json.dumps(d))
        return out.getvalue()
    for bad in (b"no", pack("[]"), pack("{}"), pack({**good, "app": "other"}), pack({**good, "version": 2}), pack({**good, "workouts": [{"date": "x"}]}), pack({**good, "runs": [5]}),
                pack({**good, "workouts": good["workouts"] * 2})):
        assert web.post("/api/restore?sure=true", content=bad).status_code == 400
    assert len(main.store().workouts()) == 1
    assert gym.pretty("2024-01-01") == "1 Jan 2024"
