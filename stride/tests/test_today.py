import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from core import gymread, plan, today  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

WED = date(2026, 3, 4)
RUNS = plan.read("Week 1\nTue: 5 km easy\nWed: 8×1' hard / 2' walk\nThu: gym\nSat: 10 km\nWeek 2\nTue: 6 km easy\nSat: 12 km\n", date(2026, 3, 2), WED)
GYM = {**gymread.read("Monday\nSquat 3x5\nWednesday\nBench 3x8\nRow 3x8\n", "lb", WED)["programme"], "id": "g", "start": None}


def run(day, km=5.0, seconds=1800):
    return {"id": f"strava-{day}", "source": "strava", "name": "Morning run", "start": f"{day}T07:00:00", "metres": km * 1000, "seconds": seconds, "heart": 150, "heart_max": None, "climb": 5}


def workout(day, slot=None, wid=1):
    return {"id": wid, "date": day, "title": "Bench day", "slot": slot, "done": "x", "imported": 0,
            "exercises": [{"name": "Bench", "note": "", "sets": [{"reps": "8", "lo": 8, "hi": 8, "aw": 100, "au": "lb", "ar": 8, "ae": 8, "done": True}] * 3}]}


def see(runs=(), history=(), feelings=None, p=RUNS, g=GYM, day=None, ticks=None):
    return today.view(p, ticks or {}, list(runs), g, list(history), None, feelings or {}, day, WED)


def test_a_day_has_its_run_and_its_workout():
    v = see()
    assert v["name"] == "Today" and v["main"]["kind"] == "run" and v["main"]["timer"] and v["main"]["parts"]
    assert [x["title"] for x in v["others"]] == ["Wednesday"] and v["others"][0]["workout"] == {"i": 1, "week": 1}
    marks = [[m["kind"] for m in s["marks"]] for s in v["strip"]]
    assert marks == [["gym"], ["run"], ["run", "gym"], [], [], ["run"], []]  # the gym plan's own days win over "gym" in the running plan
    assert v["next"][0]["when"] == "Saturday" and v["next"][0]["title"] == "Easy run 10 km"
    assert [m["kind"] for m in see(g=None)["strip"][3]["marks"]] == ["gym"]


def test_what_was_done_shows_on_its_day():
    v = see([run("2026-03-04")], [workout("2026-03-04", "g:2026-03-02:1")])
    assert v["main"] is None and v["head"]["title"] == "Done for today" and all(x["done"] for x in v["others"]) and v["extra"] == []
    assert v["others"][0]["run"]["km"] == "5.00" and v["others"][1]["id"] == 1
    # Monday's run did Tuesday's: it shows there as done, and on Monday as recorded.
    late = [run("2026-03-02")]
    assert see(late, day=date(2026, 3, 3))["others"][0]["done"] and see(late, day=date(2026, 3, 2))["extra"][0]["title"] == "Morning run"
    free = see(history=[workout("2026-03-05")], day=date(2026, 3, 5))
    assert free["name"] == "Tomorrow" and free["extra"][0]["kind"] == "gym" and free["strip"][3]["marks"] == [{"kind": "gym", "done": True}]


def test_rest_days_and_no_plans():
    v = see(day=date(2026, 3, 6))
    assert v["head"]["title"] == "Rest day" and v["load"] is None and v["ahead"]
    v = see(p=None, g=None)
    assert v["head"]["title"] == "No plan yet" and v["next"] == [] and v["load"] is None and not v["any"]


def test_a_gym_plan_without_weekdays_says_whats_next():
    g = {**gymread.read("Day 1\nSquat 3x5\nDay 2\nBench 3x8\n", "lb", WED)["programme"], "id": "g", "start": None}
    assert see(g=g)["loose"]["title"] == "Day 1"
    assert see(g=g, history=[workout("2026-03-03", "g:2026-03-02:0")])["loose"]["title"] == "Day 2"
    p = plan.read("Week 1\nWed: gym\n", date(2026, 3, 2), WED)
    v = see(p=p, g=g)
    assert v["loose"] is None and v["main"]["title"] == "Day 1" and v["main"]["workout"]["i"] == 0


def test_the_three_weeks():
    last, this, nxt = see([run("2026-02-25"), run("2026-03-03", 5.2)], [workout("2026-02-26")])["weeks"]
    assert last["run"] == {"done": 1, "of": 0} and last["gym"] == {"done": 1, "of": 0} and last["km"] == {"done": 5, "of": 0}
    assert this["run"] == {"done": 1, "of": 3} and this["gym"] == {"done": 0, "of": 2} and this["km"]["of"] > 15
    assert nxt["run"] == {"done": 0, "of": 2} and nxt["km"]["of"] == 18


def test_how_much_compared_with_usual():
    month = [run(str(WED - timedelta(days=n))) for n in range(8, 36, 4)]
    assert see(month[:1])["load"]["title"] == "Too early to compare"
    assert see(month)["load"]["text"].startswith("Nothing in the last 7 days")
    lots = month + [run(str(WED - timedelta(days=n))) for n in range(0, 7)]
    v = see(lots, feelings={"2026-03-04": "tired"})["load"]
    assert v["title"] == "Much more than usual" and v["bar"] == 100 and "easy" in v["tip"]
    assert see(lots)["load"]["tip"] == "7 days in a row without a rest day."
    assert "two days" in see(month, feelings={"2026-03-04": "tired", "2026-03-03": "sore"})["load"]["tip"]
    assert see(month, feelings={"2026-03-04": "good"})["load"]["tip"] == ""


def test_the_page_and_how_i_feel(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    web, now = TestClient(main.app), date.today()
    feel = lambda day, x: web.post("/api/feel", json={"day": str(day) if day else None, "feel": x}).status_code  # noqa: E731
    assert web.get("/api/today").json()["feel"] is None and feel(None, "tired") == 200 and web.get("/api/today").json()["feel"] == "tired"
    assert feel(now - timedelta(days=1), "great") == 200 and web.get(f"/api/today?day={now - timedelta(days=1)}").json()["feel"] == "great"
    assert feel(None, None) == 200 and web.get("/api/today").json()["feel"] is None
    assert feel(now + timedelta(days=1), "good") == 400 and feel(None, "?") == 400 and feel(None, ["x"]) == 400 and feel("x", "good") == 400
    assert web.get("/api/today?day=what").status_code == 400 and web.get("/api/today?day=9999-12-31").status_code == 400
