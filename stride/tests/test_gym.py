import io
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import openpyxl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from core import gym, gymread, gymsheet, liftlog, lifts, muscles  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

TODAY = date(2026, 3, 4)  # a Wednesday
NOTES = """Block two
Monday 2nd Mar
Back squat 45x10/95x5/135x1
(8)
Back squat 115x5(8)/x5(9)
Overhead press 45x10/50x5 - 60x8(6)/65x5(10)
Chest supported rows 50x8(9)/55x10(9)/
55x10(9)a

Wednesday
Bench 45x10/75x5/95x3/105x1/110x0
Pulldowns 70x8(8)/x8(hú9)/x6(9)
Calf raise
Hanging leg raise 10(8)/10(10)
"""
DOCUMENT = """My block
Wk\tWeek of\tSquat\tBench
1\tMar 2\t1×3 @ RPE 7 (~100) + 2×4 @ −10%\t3×5 @ RPE 6 (~60 kg)
2\tMar 9\t1×1 @ RPE 8 (~110), then 2×3 @ 80%\tDeload: 2×3 @ 60% (~40)
Then:
Standing calf raise 3×12, 1–2 RIR
Tibialis raise 2×15 (start week 2)
Exercises marked * get one extra set in weeks 2–3. In the week 2 deload, halve the sets and stay at 4 RIR.
Tuesday: Pull (after the run)
Exercise\tSets × reps\tEffort
Lat pulldown*\t4×8–10\t2 RIR
Dead bug + side plank\t2×8/side + 2×30 s/side\tControlled
After that comes some other text.
Not an exercise 3x10
"""


def names(day):
    return [e["name"] for e in day["exercises"]]


# ── reading ──
def test_notes_as_they_are_typed():
    got = gymread.read(NOTES, "lb", TODAY)
    mon, wed = got["programme"]["days"]
    assert (got["programme"]["name"], got["programme"]["unit"], mon["day"], wed["day"]) == ("Block two", "lb", 0, 2)
    assert names(wed) == ["Bench", "Pulldowns", "Calf raise", "Hanging leg raise"] and wed["exercises"][2]["sets"] == []
    assert got["ask"] == [{"exercise": "Pulldowns", "wrote": "x8(hú9)", "rpe": 9.0}] and got["skipped"] == []
    a, b = got["logged"]
    assert (a["date"], b["date"]) == ("2026-03-02", "2026-03-04")
    squat, press, rows = a["exercises"]
    assert lifts.write(squat["sets"]) == "45x10/95x5/135x1(8)/115x5(8)/x5(9)" and [s["warm"] for s in squat["sets"]] == [True, True, False, False, False]
    assert [s["warm"] for s in press["sets"]] == [True, True, False, False] and len(rows["sets"]) == 3
    assert [s["warm"] for s in b["exercises"][0]["sets"]] == [True, True, False, False, False] and b["exercises"][0]["sets"][-1]["reps"] == 0
    assert b["exercises"][2]["sets"][0] == {"w": None, "reps": 10, "rpe": 8.0, "warm": False}


def test_a_year_is_found_from_the_weekday():
    assert gymread.notes_date("Monday 16th Oct", date(2026, 12, 27)) == date(2023, 10, 16)


def test_an_answer_replaces_the_typo():
    got = gymread.read(NOTES, "lb", TODAY, fixes={0: 7.5})
    assert got["logged"][1]["exercises"][1]["sets"][1]["rpe"] == 7.5


@pytest.mark.parametrize("line, is_a_set", [("Curl 3x12", False), ("Curl 3x12, 2 RIR", False), ("Curl 45x10", True), ("Row 90x8(9)/x8", True), ("Plank", False)])
def test_a_plan_and_a_set_look_alike(line, is_a_set):
    assert bool(lifts.is_log(line)) == is_a_set


@pytest.mark.parametrize("split", [False, True])
def test_a_whole_document(split):
    """Some apps copy a table with each cell on a line of its own."""
    p = gymread.read(DOCUMENT.replace("\t", "\n") if split else DOCUMENT, "lb", TODAY)["programme"]
    assert (p["unit"], p["weeks"], p["start"]) == ("kg", 2, "2026-03-02") and [d["title"] for d in p["days"]][0] == "Pull"
    tue, main_lifts = p["days"]
    assert names(tue) == ["Lat pulldown", "Dead bug", "Side plank"] and tue["exercises"][2]["sets"][0]["time"]
    assert [lifts.scheme(e["sets"]) for e in main_lifts["weekly"][1]] == ["1 × 3 at RPE 7, then 2 × 4 at 10% less", "3 × 5, RPE 6"]
    assert [lifts.scheme(e["sets"]) for e in main_lifts["weekly"][2]] == ["1 × 1 at RPE 8, then 2 × 3 at 80%", "2 × 3 at 60%"]
    p["id"] = 1
    assert [e["name"] for e in gym.planned(p, 1, 1)] == ["Squat", "Bench", "Standing calf raise"]
    assert [e["name"] for e in gym.planned(p, 1, 2)][-1] == "Tibialis raise"
    assert [len(gym.planned(p, 0, w)[0]["sets"]) for w in (1, 2)] == [4, 3]  # half of 4, then one more


def test_nothing_to_read():
    for text in ("", "Hello there", "Monday\nWent for a walk today and it was nice"):
        with pytest.raises(ValueError):
            gymread.read(text)


HEAD = ["Main Movements", "Sets", "Reps", "Load", "% of 1 RM", "Actual Load", "RPE", "Notes"]


def book(tabs):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in tabs.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def across(*weeks):
    return [None] + [c for w in weeks for c in list(w) + [None] * (8 - len(w))]


MESO = [[], across(["Week 1"], ["Week 2"]), across(["Monday"], ["Monday"]), across(["Squat day"], ["Squat day"]), across(HEAD, HEAD),
        across(["Comp Squat", 1, 3, "RPE 7", None, 200, 7], ["Comp Squat", 1, 3, "RPE 8"]), across([None, 3, 5, "-10%", None, 180, 7.5], [None, 3, 5, "-10%"]),
        across(["Accessories"], ["Accessories"]), across(["Leg curl", 3, "10-12", None, None, 60], ["Leg curl", 3, "10-12"]),
        across(["Day 2 - Thursday"], ["Day 2 - Thursday"]), across(HEAD, HEAD), across(["Comp Bench", 2, 4, "45 / 99", None, 100, 8], ["Comp Bench", 2, 4, "47.5 / 105"])]
ES_HEAD = ["Type", "Exercise", "Load Used", "Sets", "Reps", "Perscribed RPE", "Actual RPE", "Guidance/\nLoad Range", "Daily E1RM", "Total Stress", "Central Stress"]
ES = [[None, None, "Week 1"] + [None] * 9 + ["Week 2"], ["Monday", None, "Day 1"], ES_HEAD + [h if h != "Exercise" else None for h in ES_HEAD],
      ["Knee", "Comp. Squats", 200, 1, 6, 7, 8, None, None, None, None, "Knee", None, None, 1, 6, 7], ["Wednesday", None, "Day 2"],
      ES_HEAD + [h if h != "Exercise" else None for h in ES_HEAD], ["Press", "Paused bench", None, 2, 5, 6, None, None, None, None, None, "Press", None, None, 2, 5, 6.5]]


def test_a_training_spreadsheet():
    got = gymsheet.read(book({"2026.01.05 Meso I": MESO, "Master Maxes": [["x"]], "Block 1": ES}))
    a, b = (t["programme"] for t in got["tabs"])
    assert (a["name"], a["weeks"], a["start"], [d["day"] for d in a["days"]], a["days"][0]["title"]) == ("Meso I", 2, "2026-01-05", [0, 3], "Squat day")
    assert [(e["name"], lifts.scheme(e["sets"])) for e in a["days"][0]["weekly"][2]] == [("Comp Squat", "1 × 3 at RPE 8, then 3 × 5 at 10% less"), ("Leg curl", "3 × 10–12")]
    bench = a["days"][1]["weekly"][2][0]["sets"][0]
    assert (bench["load"], bench["unit"]) == (47.5, "kg")
    assert [(x["date"], [lifts.write(e["sets"]) for e in x["exercises"]]) for x in got["logged"]] == [
        ("2026-01-05", ["200x3(7)/180x5(7.5)/x5(7.5)/x5(7.5)", "60x10/x10/x10"]), ("2026-01-08", ["100x4(8)/x4(8)"]), ("2026-01-19", ["200x6(8)"])]  # Block 1 follows on
    assert [d["day"] for d in b["days"]] == [0, 2] and lifts.scheme(b["days"][1]["weekly"][2][0]["sets"]) == "2 × 5, RPE 6.5" and got["undated"] == 0
    assert gymsheet.read(book({"Block 1": ES}))["undated"] == 1
    assert gymsheet.read(book({"Block 1": ES}), date(2025, 3, 5))["logged"][0]["date"] == "2025-03-03"
    with pytest.raises(ValueError):
        gymsheet.read(b"not a workbook")


# ── names and muscles ──
def test_names_that_are_the_same_exercise():
    assert muscles.key("Lat pull-downs") == muscles.key("lat pulldown") and muscles.key("Comp Bench Press") == muscles.key("Competition bench")
    assert muscles.key("Close grip bench") != muscles.key("Bench") and muscles.key("Hanging leg raise") != muscles.key("Leg raise")
    assert muscles.worked("Romanian deadlift")[0] == ["hamstrings", "glutes"] and muscles.worked("Leg curl")[0] == ["hamstrings"] and muscles.worked("Something else") == ([], [])


# ── weights ──
def lifted(days_ago, name, *sets, unit="lb", wid=None):
    d = TODAY - timedelta(days=days_ago)
    return {"id": wid or 100 - days_ago, "date": d.isoformat(), "title": "Day", "slot": None, "done": "x", "exercises": [
        {"name": name, "note": "", "sets": [gym.logged_set({"w": w, "reps": r, "rpe": e, "warm": False}, unit) for w, r, e in sets]}]}


def ex(name, plan, how=""):
    return {"name": name, "note": "", "sets": lifts.planned(plan, how, "lb")}


def loads(e, history=(), unit="lb"):
    return [x["w"] for x in gym.suggest(e, list(history), unit, TODAY)]


def test_weights_to_use():
    curl = ex("Curl", "3×8–10", "2 RIR")
    assert loads(curl) == [None] * 3
    assert loads(curl, [lifted(7, "Curls", (30, 10, 8), (30, 9, 8), (30, 8, 9))]) == [30] * 3   # not there yet
    assert loads(curl, [lifted(7, "Curls", *[(30, 10, 8)] * 3)]) == [35] * 3                    # there: a little more
    assert loads(curl, [lifted(7, "Curls", *[(30, 10, 10)] * 3)]) == [30] * 3                   # but it took everything
    top = ex("Squat", "1×3 @ RPE 7 (~100 kg) + 2×4 @ −10%")
    assert loads(top) == [220, 200, 200] and loads(top, unit="kg") == [100, 90, 90]
    top["sets"][0].update(aw=230, au="lb", ar=3, done=True)
    assert loads(top)[1:] == [205, 205]  # from what was really lifted today
    single = ex("Squat", "1×1 @ RPE 8 + 2×3 @ 80%")
    assert loads(single, [lifted(9, "Squat", (200, 1, 10))]) == [185, 160, 160]
    assert loads(single, [lifted(300, "Squat", (200, 1, 10))]) == [200, 175, 175]  # too old to go by, so from today's set


def test_warm_ups_never_pass_the_working_weight():
    e = {"name": "Squat", "note": "", "sets": [{"reps": "5", "lo": 5, "hi": 5, "warm": True, "seed": 250, "seed_unit": "lb"}, {"reps": "5", "lo": 5, "hi": 5, "seed": 300, "seed_unit": "lb"}]}
    assert loads(e, [lifted(7, "Squat", (200, 5, 9.5))]) == [180, 200]


def test_one_rep_max():
    assert round(lifts.one_rep_max(200, 1, 8)) == 217 and round(lifts.one_rep_max(100, 5)) == 117 and lifts.one_rep_max(50, 20) is None and lifts.one_rep_max(None, 5) is None


# ── the app ──
@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    return TestClient(main.app)


def add(web, text=NOTES, **more):
    assert web.post("/api/gym/check", json={"text": text}).status_code == 200
    r = web.post("/api/gym/save", json=more)
    assert r.status_code == 200, r.text
    return r.json()


def do(web, wid, *changes):
    return web.post(f"/api/gym/workouts/{wid}", json={"changes": list(changes)})


def test_a_workout_from_start_to_finish(web):
    assert web.get("/api/gym").json()["none"] and add(web)["added"] == 2 and add(web)["added"] == 0  # twice changes nothing
    w = web.post("/api/gym/start", json={"day": 1}).json()
    assert [len(e["sets"]) for e in w["exercises"]] == [4, 3, 3, 2] and w["now"] == [0, 0]  # the miss isn't planned again
    assert web.post("/api/gym/start", json={"day": 1}).json()["id"] == w["id"]
    assert web.get("/api/gym").json()["going"]["id"] == w["id"]
    v = do(web, w["id"], {"e": 1, "s": 0, "w": "75", "r": "8", "rpe": "8,5", "done": True}, {"e": 2, "text": "45x10 - 100x12(8)/x12"}).json()
    assert v["done"] == 4 and v["exercises"][1]["sets"][1]["w"] == "75" and v["exercises"][2]["text"] == "45x10/100x12(8)/x12"
    assert v["exercises"][1]["sets"][0]["rpe"] == "8.5"
    done = web.post(f"/api/gym/workouts/{w['id']}/finish").json()
    assert done["sub"].startswith("3 sets, ")
    g = web.get("/api/gym").json()
    assert g["did"] == 1 and g["going"] is None and g["next"]["i"] == 0 and g["recent"][0]["id"] == w["id"]
    assert web.get("/api/gym/lift", params={"name": "pull-down"}).json()["times"][0]["when"] == "Today"
    assert web.get("/api/gym/progress").json()["muscles"]
    assert web.delete(f"/api/gym/workouts/{w['id']}").status_code == 200 and web.get("/api/gym").json()["did"] == 0
    assert web.post("/api/gym/undelete").status_code == 200 and web.get("/api/gym").json()["did"] == 1


def test_weights_keep_their_unit(web):
    wid = web.post("/api/gym/start", json={}).json()["id"]
    do(web, wid, {"add_exercise": "bench"}, {"e": 0, "s": 0, "w": 100, "r": 5, "done": True})
    assert web.post("/api/settings", json={"unit": "kg"}).status_code == 200
    assert web.get("/api/settings").json()["unit"] == "kg"
    assert web.get(f"/api/gym/workouts/{wid}").json()["exercises"][0]["sets"][0]["w"] == "45.36"
    do(web, wid, {"e": 0, "s": 1, "w": 50, "r": 5, "done": True, "unit": "kg"})
    web.post("/api/settings", json={"unit": "lb"})
    assert [s["w"] for s in web.get(f"/api/gym/workouts/{wid}").json()["exercises"][0]["sets"][:2]] == ["100", "110.23"]
    assert web.post("/api/settings", json={"unit": "stone"}).status_code == 400


def test_mistakes_are_refused_and_change_nothing(web):
    wid = web.post("/api/gym/start", json={}).json()["id"]
    assert web.post(f"/api/gym/workouts/{wid}/finish").json()["detail"] == "Tick a set first."
    do(web, wid, {"add_exercise": "bench"})
    for c in ({"e": 0, "s": 0, "w": "9000"}, {"e": 0, "s": 0, "r": "-1"}, {"e": 0, "s": 0, "rpe": "11"}, {"e": 0, "s": 0, "done": True}, {"e": 5, "s": 0}, {"e": 0, "s": 9},
              {"e": 0, "text": "lots"}, {"e": 0, "text": "9000x5"}, {"add_exercise": " "}, {"e": True, "s": 0}, {"e": 0, "s": 0, "w": "nan"}):
        r = do(web, wid, c)
        assert r.status_code == 400 and isinstance(r.json()["detail"], str), c
    assert web.get(f"/api/gym/workouts/{wid}").json()["done"] == 0
    assert do(web, 999, {"e": 0}).status_code == 404 and web.get("/api/gym/day?day=0").status_code == 404
    for bad in ({"tab": 4}, {"start": "soon"}, {"fixes": {"0": 20}}, {"fixes": [1]}):
        web.post("/api/gym/check", json={"text": NOTES})
        assert web.post("/api/gym/save", json=bad).status_code == 400, bad


def test_the_running_plan_gym_day_goes_with_the_workout(web):
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    day = f"{today:%A}"
    web.post("/api/plan", json={"text": f"Week 1\n{day}: Pull\nWeek 2\n{day}: Pull", "start": monday.isoformat()})
    assert "workout" not in web.get("/api/plan").json()["days"][0]["items"][0]
    add(web, f"{day}\nRow 3x10\n")
    item = web.get("/api/plan").json()["days"][0]["items"][0]
    assert item["workout"] == {"i": 0, "week": 1} and not item["done"]
    wid = web.post("/api/gym/start", json={"day": 0}).json()["id"]
    do(web, wid, {"e": 0, "s": 0, "w": 50, "r": 10, "done": True})
    web.post(f"/api/gym/workouts/{wid}/finish")
    assert web.get("/api/plan").json()["days"][0]["items"][0]["done"]
    web.delete(f"/api/gym/workouts/{wid}")
    assert not web.get("/api/plan").json()["days"][0]["items"][0]["done"]


def test_a_spreadsheet_brings_its_plan_and_history(web):
    r = web.post("/api/gym/file", content=book({"2026.01.05 Meso I": MESO})).json()
    assert r["logged"] == 2 and r["tabs"][0]["weeks"] == 2
    assert web.post("/api/gym/save", json={"tab": 0, "start": "2026-01-07"}).json() == {"added": 2, "updated": 0}
    g = web.get("/api/gym?week=2").json()
    assert g["week"] == 2 and g["dates"] == "12 to 18 January" and [d["day"] for d in g["days"]] == ["Mon", "Thu"]
    assert web.post("/api/gym/file", content=b"x").status_code == 400


def test_an_older_database_gets_the_new_table(tmp_path):
    s = Store(tmp_path)
    with s._db() as db:
        db.execute("DROP TABLE workouts")
    assert Store(tmp_path).workouts() == []


# ── old logs ──
@pytest.mark.parametrize("line, day", [("16 Oct", "2025-10-16"), ("16/10/23", "2023-10-16"), ("Mon 16/10", "2023-10-16"), ("2024-10-16 Push", "2024-10-16"), ("October 16th, 2024", "2024-10-16"),
                                       ("16th of october", "2025-10-16"), ("3/1/26", "2026-01-03")])
def test_the_ways_a_day_is_written(line, day):
    got = gymread.read(f"{line}\nSquat 100x5(8)\n", "lb", TODAY)
    assert [x["date"] for x in got["logged"]] == [day] and not got["logged"][0]["guessed"]


def test_the_month_can_come_first():
    got = gymread.read("1/3/26\nSquat 100x5(8)\n1/20/26\nSquat 100x5(8)\n", "lb", TODAY)
    assert [x["date"] for x in got["logged"]] == ["2026-01-03", "2026-01-20"]


def test_days_without_a_date_are_worked_out():
    """They were dropped without a word."""
    text = "Week 1\nMonday\nSquat 100x5(8)\nWednesday\nBench 80x5(8)\nWeek 2\nMonday\nSquat 105x5(8)\n"
    got = gymread.read(text, "lb", TODAY)
    assert got["undated"] == 3 and got["logged"] == [] and all("Week" not in n for d in got["programme"]["days"] for n in names(d))
    days = lambda t, **k: [x["date"] for x in gymread.read(t, "lb", TODAY, **k)["logged"]]  # noqa: E731
    assert days(text, first=date(2025, 6, 2)) == ["2025-06-02", "2025-06-04", "2025-06-09"]
    lead = "Monday\nSquat 100x5(8)\nWednesday 11th June 2025\nBench 80x5(8)\nFriday\nRow 80x5(8)\n"
    assert days(lead) == ["2025-06-09", "2025-06-11", "2025-06-13"]
    newest_first = "Friday 13 June 2025\nRow 80x5(8)\nWednesday\nBench 80x5(8)\nMonday 9 June 2025\nSquat 100x5(8)\nFriday\nRow 75x5(8)\n"
    assert days(newest_first) == ["2025-06-13", "2025-06-11", "2025-06-09", "2025-06-06"]
    assert days("Day 1\nSquat 100x5(8)\nDay 2\nRow 80x5(8)\n", first=date(2025, 6, 3)) == ["2025-06-03", "2025-06-05"]


@pytest.mark.parametrize("wrote, means", [("255x5x3", "255x5/x5/x5"), ("3x5x255", "255x5/x5/x5"), ("185x5 @8/x5 @8.5", "185x5(8)/x5(8.5)"), ("BWx10/x8", "10/8"), ("100kg x 5", "100x5")])
def test_other_ways_to_write_sets(wrote, means):
    assert lifts.write(lifts.written(wrote)[0]) == means and lifts.is_log(f"Pull up {wrote}")


def old(web, text, **more):
    r = web.post("/api/gym/check", json={"text": text, "old": True, **more})
    return r.json() if r.status_code != 200 else (r.json(), web.post("/api/gym/save", json={"plan": False}).json())[1]


def test_old_notes_leave_the_plan_alone_and_can_be_undone(web):
    add(web)
    before = web.get("/api/gym/past").json()["months"]
    plan_was = web.get("/api/gym").json()["days"]
    more = "Monday 2nd Mar 2026\nBack squat 200x5(8)\nMonday 9 June 2025\nCurl 30x10(8)\n"
    assert old(web, more) == {"added": 1, "updated": 1} and old(web, more) == {"added": 0, "updated": 0}
    assert web.get("/api/gym").json()["days"] == plan_was and web.get("/api/gym").json()["past"] == 3
    old(web, "Monday 16 June 2025\nCurl 30x10(8)\n")
    assert web.post("/api/gym/unimport").status_code == 200 and web.get("/api/gym").json()["past"] == 3
    assert web.post("/api/gym/unimport").status_code == 400
    assert "no finished sets" in old(web, "Monday\nCurl 3x12\n")["detail"] and len(before) == 1
    assert web.post("/api/gym/check", json={"text": more, "first": "2999-01-01"}).status_code == 400


def test_undo_puts_back_what_was_replaced(web):
    old(web, "Monday 9 June 2025\nCurl 30x10(8)\n")
    old(web, "Monday 9 June 2025\nCurl 35x10(8)\nRow 50x5(8)\n")
    web.post("/api/gym/unimport")
    assert web.get("/api/gym/lift?name=curl").json()["times"][0]["sets"] == "30 lb for 10" and web.get("/api/gym").json()["past"] == 1


def test_what_was_logged_here_is_never_replaced(web):
    wid = web.post("/api/gym/start", json={}).json()["id"]
    do(web, wid, {"add_exercise": "curl"}, {"e": 0, "s": 0, "w": 40, "r": 9, "done": True})
    web.post(f"/api/gym/workouts/{wid}/finish")
    assert old(web, f"{date.today()}\nCurl 30x10(8)\n") == {"added": 0, "updated": 0}


def test_liftlog_history_comes_across(web, tmp_path, monkeypatch):
    monkeypatch.setenv("LIFTLOG_DATA", str(tmp_path))
    assert web.get("/api/gym/past").json()["liftlog"] is False and web.post("/api/gym/liftlog", json={}).status_code == 400
    one = {"exercise": "Squat", "date": "2025-02-03", "weight": 100.0, "reps": 5, "unit": "kg", "rpe": 8, "date_is_estimated": True}
    f = tmp_path / "liftlog_sets.json"
    f.write_text(json.dumps({"meta": {"schema": 2}, "sets": [one, {**one, "exercise": "Bench", "unit": "lb"}, one, {"odd": 1}]}))
    found = web.post("/api/gym/liftlog", json={}).json()
    assert found["logged"] == 1 and found["guessed"] == 1 and found["look"][0]["exercises"] == [{"name": "Squat", "sets": "100 kg for 5, 5"}, {"name": "Bench", "sets": "100 lb for 5"}]
    assert web.post("/api/gym/save", json={"plan": False}).json()["added"] == 1
    assert web.get("/api/gym/lift?name=squat").json()["times"][0]["sets"] == "220.5 lb for 5, 5"


def test_liftlogs_first_version_is_put_right(web, tmp_path, monkeypatch):
    """It was turned away, though only the unit and some dates in it are wrong."""
    monkeypatch.setenv("LIFTLOG_DATA", str(tmp_path))
    f = tmp_path / "liftlog_sets.json"

    def sets(tab, *days, guess=False, unit="kg", sheet="a.xlsx"):
        return [{"exercise": "Squat", "date": d, "weight": 225.0, "reps": 5, "unit": unit, "rpe": 8, "date_is_estimated": guess, "source_sheet": sheet, "source_tab": tab} for d in days]

    def load(*some, first=None, meta=None):
        f.write_text(json.dumps({"meta": meta or {"sources": []}, "sets": sum(some, [])}))
        return web.post("/api/gym/liftlog", json={"first": first}).json()

    got = load(sets("2025.03.03 One", "2025-03-03", "2025-03-05"))
    assert got["look"][0]["exercises"][0]["sets"] == "225 lb for 5" and "miss some weeks" in got["note"] and got["undated"] == 0
    assert web.post("/api/gym/save", json={"plan": False}).json()["added"] == 2
    # One a later version read before it kept a version number: right already.
    assert load(sets("x", "2025-03-03", unit="lb") + sets("x", "2025-03-04", unit="kg") + sets("x", "2025-03-05", unit="lb"))["look"][1]["exercises"][0]["sets"] == "225 kg for 5"
    # The year typed wrong in the middle one.
    assert [d["when"] for d in load(sets("a", "2025-12-29"), sets("b", "2025-01-27"), sets("c", "2026-03-02"))["look"]] == ["Mon 29 Dec 2025", "Mon 26 Jan 2026", "Mon 2 Mar 2026"]
    # Blocks with no date ask for the first, then follow on.
    blocks = sets("Block 1", "2000-01-03", "2000-01-12", guess=True), sets("Block 2", "2000-03-27", guess=True)
    assert (load(*blocks)["undated"], load(*blocks)["logged"]) == (3, 0)
    got = load(*blocks, first="2024-05-08")
    assert [d["when"] for d in got["look"]] == ["Mon 6 May 2024", "Wed 15 May 2024", "Mon 20 May 2024"] and got["undated"] == 0 and got["guessed"] == 3
    assert load(blocks[0], sets("d", "2025-03-03", sheet="b.xlsx"))["logged"] == 1
    assert "any sets" in load([])["detail"] and web.post("/api/gym/liftlog", json={"first": "x"}).status_code == 400
    assert load(["odd", {"date": 5}], sets("a", "2025-03-03"))["logged"] == 1
    assert load(sets("a", "2025-03-03"), meta={"schema": 2})["note"] == ""
