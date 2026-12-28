import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from core import gym, gymread, plan, recovery, today  # noqa: E402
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
    assert v["head"]["title"] == "Rest day" and v["recovery"] is None and v["ahead"]
    v = see(p=None, g=None)
    assert v["head"]["title"] == "No plan yet" and v["next"] == [] and v["recovery"] is None and not v["any"]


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


MONTH = [run(str(WED - timedelta(days=n))) for n in range(1, 36, 4)]


def nights(last=7.0, pulse=52, days=40, until=0):
    """Forty ordinary nights, and then last night."""
    out = [{"day": str(WED - timedelta(days=n)), "start": "", "end": "", "asleep": 7 + (n % 3) / 10, "pulse": 52 + n % 3} for n in range(until, days)]
    return [{**n, "asleep": last, "pulse": pulse} if n["day"] == str(WED) else n for n in out]


def rec(feel=None, runs=MONTH, eased=None, going=None, **kw):
    return today.view(RUNS, {}, list(runs), GYM, [], going, {str(WED): feel} if feel else {}, None, WED, nights(**kw), eased)


def test_recovery_says_what_is_off():
    v = rec()
    assert (v["recovery"]["title"], v["recovery"]["text"], v["swap"]) == ("Recovered", "You slept about as much as usual and your resting heart rate is normal.", None)
    assert [(r["name"], r["value"]) for r in v["recovery"]["rows"]] == [("Sleep last night", "7 h"), ("Resting heart rate", "52 bpm"), ("Training, last 7 days", "1 h")]
    assert all(33 <= r["at"] <= 67 for r in v["recovery"]["rows"])
    v = rec(last=6)["recovery"]
    assert (v["title"], v["text"]) == ("Mostly recovered", "You slept an hour less than usual.") and v["rows"][0]["at"] < 33
    v = rec(last=6, pulse=59)["recovery"]
    assert (v["title"], v["text"]) == ("Take it easier today", "You slept an hour less than usual and your resting heart rate is up by 6.")
    assert rec("sore", last=6)["recovery"]["text"] == "You slept an hour less than usual and you feel sore."
    v = rec("unwell")
    assert v["recovery"]["title"] == "Rest today" and v["swap"] is None
    assert rec(last=9)["recovery"]["title"] == "Recovered" and "more than usual" in rec(last=9)["recovery"]["text"]
    daily = [run(str(WED - timedelta(days=n))) for n in range(7)] + MONTH[2:]
    assert "trained much more than usual this week" in rec(runs=daily)["recovery"]["text"] and "7 days in a row" in rec(runs=daily)["recovery"]["text"]


def test_last_night_can_be_late_and_the_one_before_is_not_used():
    v = rec(until=1)["recovery"]
    assert v["title"] == "Waiting for last night" and v["rows"][0]["value"] == "Nothing yet" and v["rows"][0]["at"] is None
    v = rec("tired", until=1)["recovery"]
    assert v["title"] == "Waiting for last night" and v["text"].endswith("You feel tired.")
    v = rec("tired", until=1, runs=[run(str(WED - timedelta(days=n))) for n in range(0, 6)] + MONTH[2:])["recovery"]
    assert v["title"] == "Take it easier today"
    assert "No sleep lately" == rec(until=6)["recovery"]["title"] and "26 February" in rec(until=6)["recovery"]["text"]


def test_recovery_with_little_to_go_on():
    assert rec(days=5)["recovery"]["title"] == "Too early to compare" and rec(days=5)["recovery"]["rows"][0]["at"] is None
    none = see(MONTH)["recovery"]
    assert none["title"] == "Your usual amount of training" and none["phone"] and len(none["rows"]) == 1
    assert see(MONTH[:1])["recovery"]["title"] == "Too early to compare"
    assert see(feelings={"2026-03-04": "tired"})["recovery"]["rows"] == [] and see()["recovery"] is None
    no_heart = [{**n, "pulse": None} for n in nights()]
    assert today.view(RUNS, {}, [], GYM, [], None, {}, None, WED, no_heart)["recovery"]["text"] == "You slept about as much as usual."


def test_an_easier_day_leaves_the_plan_alone():
    low = rec(last=6, pulse=59)
    assert low["swap"] == {"on": False, "label": "Ease today’s run and workout", "say": "", "run": True, "gym": [1, 1]}
    eased = {str(WED): {"run": True, "gym": [1, 1]}}
    p = recovery.ease_plan(RUNS, eased, 360)
    v = today.view(p, {}, MONTH, GYM, [], None, {}, None, WED, nights(last=6, pulse=59), eased)
    assert (v["main"]["title"], v["main"]["sub"], v["main"]["timer"], v["swap"]["on"]) == ("Easy run 25 min", "Instead of 8 × 1 min fast", False, True)
    assert plan.dated(p)[2]["key"] == plan.dated(RUNS)[2]["key"] and "was" not in str(RUNS)
    assert [plan.words(i)[0] for i in plan.dated(p) if i["date"] != WED] == [plan.words(i)[0] for i in plan.dated(RUNS) if i["date"] != WED]
    assert [len(e["sets"]) for e in recovery.fewer(gym.planned(GYM, 1, 1))] == [2, 2]
    warm = [{"sets": [{"warm": True}, {"reps": "5"}]}, {"sets": [{"reps": "5"}, {"reps": "3"}, {"warm": True}]}]
    assert [len(e["sets"]) for e in recovery.fewer(warm)] == [2, 2]
    assert rec(last=6, pulse=59, going={"id": 3, "title": "Bench"})["swap"]["gym"] is None


@pytest.mark.parametrize("text,hard,easy", [("5 km easy", False, ""), ("40' easy", False, ""), ("30' run/walk 4/1", False, ""), ("8×1' hard / 2' walk", True, "25' easy"), ("12 km, last 4 km @ 5:30", True, "12 km easy"),
                                            ("30' tempo", True, "30' easy"), ("6 km easy + 6×20s strides", True, "6 km easy")])
def test_which_runs_can_be_made_easier(text, hard, easy):
    i = {"day": 1, "kind": "run", "text": text, "long": False, "race": False}
    assert recovery.hard(i) is hard and not recovery.hard({**i, "race": True})
    if hard:
        assert recovery.easy_run(i, 360)["text"] == easy and not recovery.hard(recovery.easy_run(i, 360))


def test_easing_today_and_putting_it_back(tmp_path, monkeypatch):
    s = Store(tmp_path)
    monkeypatch.setattr(main, "_store", s)
    web, now = TestClient(main.app), date.today()
    ease = lambda on: web.post("/api/today/ease", json={"on": on}).status_code  # noqa: E731
    assert ease(True) == 400 and ease("yes") == 400
    s.put("plan", {"start": str(now - timedelta(days=now.weekday())), "weeks": [[{"day": now.weekday(), "kind": "run", "text": "8×1' hard / 2' walk", "long": False, "race": False}]]})
    s.put("gym", {**GYM, "days": [{**GYM["days"][1], "day": now.weekday()}]})
    assert ease(True) == 400  # nothing is off
    s.put("feelings", {str(now): "tired"})
    old = [{"day": str(now - timedelta(days=n)), "bed": f"{now}T00:00:00", "asleep": 5 if not n else 7, "id": str(n)} for n in range(30)]
    s.save_sleep([], [], [], lambda a, b: [])
    with s._db() as db:
        db.executemany('INSERT INTO nights VALUES (?, ?, ?, ?, 52)', [(n["day"], f"{n['day']}T00:00:00", f"{n['day']}T07:00:00", n["asleep"]) for n in old])
    saved = s.get("plan")
    assert ease(True) == 200 and ease(True) == 200 and s.get("plan") == saved
    v = web.get("/api/today").json()
    assert v["main"]["title"] == "Easy run 25 min" and v["swap"]["on"]
    assert web.get("/api/plan").json()["days"][0]["items"][0]["title"] == "Easy run 25 min"
    d = web.get("/api/gym/day?day=0&week=1").json()
    assert d["eased"] and d["exercises"][0]["plan"].startswith("2")
    assert web.post("/api/plan/tick", json={"key": v["main"]["key"], "done": True}).status_code == 200
    assert web.post("/api/gym/start", json={"day": 0, "week": 1}).status_code == 200 and [len(e["sets"]) for e in s.workouts(finished=False)[0]["exercises"]] == [2, 2]
    assert ease(False) == 200 and s.get("eased") == {} and web.get("/api/plan").json()["days"][0]["items"][0]["title"] == "8 × 1 min fast"


def test_the_page_and_how_i_feel(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    web, now = TestClient(main.app), date.today()
    feel = lambda day, x: web.post("/api/feel", json={"day": str(day) if day else None, "feel": x}).status_code  # noqa: E731
    assert web.get("/api/today").json()["feel"] is None and feel(None, "tired") == 200 and web.get("/api/today").json()["feel"] == "tired"
    assert feel(now - timedelta(days=1), "great") == 200 and web.get(f"/api/today?day={now - timedelta(days=1)}").json()["feel"] == "great"
    assert feel(None, None) == 200 and web.get("/api/today").json()["feel"] is None
    assert feel(now + timedelta(days=1), "good") == 400 and feel(None, "?") == 400 and feel(None, ["x"]) == 400 and feel("x", "good") == 400
    assert web.get("/api/today?day=what").status_code == 400 and web.get("/api/today?day=9999-12-31").status_code == 400
