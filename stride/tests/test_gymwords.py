"""Plans the way people write them, with or without RPE. Every plan here is made up."""
import io
import sys
from datetime import date, timedelta
from pathlib import Path

import openpyxl
import pytest

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from core import gym, gymread, gymsheet, gymwords, lifts  # noqa: E402

TODAY = date(2026, 3, 1)
PLAN = """This is a 4-week block. Eat well, and sleep.

Mon: Press + arms

• Paused press: 3 ascending sets of 5, then 1 × 8 lighter
• Machine row: 3 × 8–12
• Rope curl + band extension: 3 × 10–15 each
• Farmer carry (new): 2 × 40 m/side

Thu: Legs (easy run after)

• From week 3: light press, 2 × 6
• Step-up: 2 × 8–10/leg
• Rope curl: 2 sets of 12 to 15 reps
• Side plank: 2 × 1 min

Sat: walk only. Sun: rest.

Muscle\tWk 1\tWk 4
Back (rows)\t3\t4

Progression

• Week 1: stop 3 reps short of failure. Rough top sets are press 60 kg. Go lighter if it feels hard.
• Week 2: 2–3 reps short. Add a set to rows and Thursday curls.
• Week 3: 1–2 reps short, but always 2 on the big lifts. Add a set to the sled.
• Week 4: deload with half the sets and about 10% less weight.
"""


def read(text):
    return gymread.read(text, "lb", TODAY)


def plan(text):
    p = read(text)["programme"]
    return [(d["title"], [(e["name"], lifts.scheme(e["sets"])) for e in d["exercises"]]) for d in p["days"]]


@pytest.mark.parametrize("line, name, sets", [
    ("Bench press 4x8", "Bench press", "4 × 8"), ("• Leg curl: 3 sets of 10 to 15 reps", "Leg curl", "3 × 10–15"), ("Flye - 3 sets x 12 reps", "Flye", "3 × 12"),
    ("3x12 lateral raise", "Lateral raise", "3 × 12"), ("2) Leg curl, 3 sets, 10 reps", "Leg curl", "3 × 10"), ("Dips 3 x failure", "Dips", "3 × AMRAP"), ("Push-ups: 3 sets to failure", "Push-ups", "3 × AMRAP"),
    ("Single-arm, feet-up DB bench, paused: 3 × 10–12/arm", "Single-arm, feet-up DB bench, paused", "3 × 10–12 a side"), ("**Row** 10 reps x 3 sets", "Row", "3 × 10"),
    ("Plank 3 x 45 sec", "Plank", "3 × 45 s"), ("Plank 3 x 1 min", "Plank", "3 × 60 s"), ("Sled push 4 x 20 m", "Sled push", "4 × 20 m"), ("Curl 3x12, 2 reps short", "Curl", "3 × 12, 2 reps left in the tank")])
def test_ways_to_write_an_exercise(line, name, sets):
    assert plan(f"Monday\n{line}") == [("", [(name, sets)])]


def test_no_rpe_anywhere():
    p = read("Push\nBench press 4x8\nCable fly 3x15\n\nPull\nRow 4x10\nCurl 3x12")["programme"]
    assert [d["title"] for d in p["days"]] == ["Push", "Pull"] and not any("rpe" in s for d in p["days"] for e in d["exercises"] for s in e["sets"])
    assert plan("Bench press 3x10\nRow 3x10") == [("Workout", [("Bench press", "3 × 10"), ("Row", "3 × 10")])]
    assert plan("Day 1: Legs\nLeg press\nCalf raise") == [("Legs", [("Leg press", "3 sets"), ("Calf raise", "3 sets")])]


@pytest.mark.parametrize("table", [
    "Exercise\tSets\tReps\tRest\nBench press\t4\t8-10\t90s\nFly\t3\t12\t60s", "| Exercise | Reps | Sets | Notes |\n|---|---|---|---|\n| Bench press | 8-10 | 4 | slow |\n| Fly | 12 | 3 | |"])
def test_tables_with_a_column_each(table):
    assert plan(f"Monday\n{table}\nTuesday\n{table}") == [("", [("Bench press", "4 × 8–10"), ("Fly", "3 × 12")])] * 2


def test_a_table_can_say_the_day_the_weight_and_the_effort():
    p = read("Day\tExercise\tSets\tReps\tWeight (kg)\tRIR\nMonday\tRow\t3\t10\t50\t2\n\tCurl\t3\t12\t\t\nFriday\tDip\t3\tmax\t\t")["programme"]
    assert [(d["day"], [e["name"] for e in d["exercises"]]) for d in p["days"]] == [(0, ["Row", "Curl"]), (4, ["Dip"])]
    assert (p["days"][0]["exercises"][0]["sets"][0]["load"], p["days"][0]["exercises"][0]["sets"][0]["rpe"]) == (50, 8)


def test_a_spreadsheet_without_rpe():
    wb = openpyxl.Workbook()
    for r in (["Monday"], ["Exercise", "Sets", "Reps"], ["Bench press", 3, 10], ["Curl", 3, "12-15"]):
        wb.active.append(r)
    out = io.BytesIO()
    wb.save(out)
    days = gymsheet.read_book(out.getvalue())["tabs"][0]["programme"]["days"]
    assert [(e["name"], lifts.scheme(e["sets"])) for d in days for e in d["weekly"][1]] == [("Bench press", "3 × 10"), ("Curl", "3 × 12–15")]


def test_a_spreadsheet_laid_out_another_way():
    wb = openpyxl.Workbook()
    for r in (["Push day"], ["Bench press", "4x8"], ["Fly", "3 sets of 12"], ["Pull day"], ["Row", "4x10"]):
        wb.active.append(r)
    out = io.BytesIO()
    wb.save(out)
    days = gymsheet.read_book(out.getvalue())["tabs"][0]["programme"]["days"]
    assert [(d["title"], [e["name"] for e in d["exercises"]]) for d in days] == [("Push day", ["Bench press", "Fly"]), ("Pull day", ["Row"])]


def test_a_plan_in_plain_words():
    got = read(PLAN)
    p = got["programme"]
    assert (p["unit"], p["weeks"], [d["title"] for d in p["days"]]) == ("kg", 4, ["Press + arms", "Legs"])
    assert got["skipped"] == ["Week 3: a set more of sled"]
    wk = lambda i, w: {e["name"]: lifts.scheme(e["sets"]) for e in gym.planned(p, i, w)}  # noqa: E731
    assert wk(0, 1) == {"Paused press": "3 × 5 building up, then 1 × 8 at 10% less, 3 reps left in the tank", "Machine row": "3 × 8–12, 3 reps left in the tank",
                        "Rope curl": "3 × 10–15, 3 reps left in the tank", "Band extension": "3 × 10–15, 3 reps left in the tank", "Farmer carry": "2 × 40 m a side"}
    assert list(wk(1, 1)) == ["Step-up", "Rope curl", "Side plank"] and "Light press" in wk(1, 3)
    assert [len(gym.planned(p, 0, w)[1]["sets"]) for w in (1, 2, 3, 4)] == [3, 4, 4, 2] and len(gym.planned(p, 0, 3)[2]["sets"]) == 3
    assert wk(1, 2)["Rope curl"].startswith("3 ×") and wk(1, 3)["Light press"] == "2 × 6"
    assert wk(0, 3)["Paused press"].endswith("less, 2 reps left in the tank") and wk(0, 3)["Machine row"].endswith("1–2 reps left in the tank")
    assert [s["up"] for s in gym.planned(p, 0, 4)[0]["sets"]] == [1, 0]
    assert [x["week"] for x in gymwords.week_words(p)] == [1, 2, 3, 4] and "Machine row" in gymwords.week_words(p)[1]["say"]


def follow(effort):
    """The top set each week, lifting what it says at the effort given."""
    p = {**read(PLAN)["programme"], "id": 1, "start": "2026-03-02"}
    history, out = [], []
    for w in range(1, 5):
        day = date(2026, 3, 2) + timedelta(days=7 * (w - 1))
        e = gym.planned(p, 0, w)[0]
        ideas = gym.suggest(e, history, "kg", day)
        out.append([x["w"] for x in ideas])
        history.insert(0, {"id": w, "date": day.isoformat(), "exercises": [{**e, "sets": [
            {**s, "aw": x["w"], "au": "kg", "ar": s["hi"], "ae": effort or s.get("rpe"), "done": True} for s, x in zip(e["sets"], ideas)]}]})
    return out


def test_weights_climb_only_when_the_target_was_hit():
    assert follow(None) == [[52.5, 55, 60, 55], [55, 57.5, 62.5, 55], [57.5, 60, 65, 57.5], [55, 57.5]]
    assert [x[2] for x in follow(9)[:3]] == [60, 60, 60]


def test_prose_isnt_an_exercise():
    for text in ("Monday\nI did 3 x 10 minutes of cycling. It was fine.", "Add 2.5 kg a week if you can"):
        with pytest.raises(ValueError):
            read(text)
