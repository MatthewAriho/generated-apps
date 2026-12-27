"""Progress in the gym: lifts, blocks, muscles and the formula. Every number is made up."""
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import main  # noqa: E402
from core import gymstats, lifts, muscles  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

TODAY = date(2025, 3, 30)


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    yield TestClient(main._app)
    muscles.NAMES, lifts.FORMULA[0] = {}, "rpe"


def done(day, source="", slot="", **exercises):
    sets = lambda ss: [{"w": w, "aw": w, "au": "lb", "ar": r, "ae": e, "reps": str(r), "rpe": e, "unit": "lb", "done": True} for w, r, e in ss]
    return {"id": int(day.replace("-", "")), "date": day, "title": "", "slot": slot, "source": source, "done": True,
            "exercises": [{"name": n.replace("_", " "), "note": "", "sets": sets(ss)} for n, ss in exercises.items()]}


# Two blocks of a sheet, two weeks each.
HISTORY = [
    done("2025-02-03", "1|Base", Competition_Squat=[(200, 1, 8)] * 4, Bench=[(100, 5, None)], Deadlift=[(250, 1, 10)]),
    done("2025-02-10", "1|Base", Competition_Squat=[(210, 1, 8)] * 4),
    done("2025-03-03", "1|2025.03.03 Peak", Competition_Squat=[(220, 1, 8)] * 4, Bench=[(100, 1, 10)], Deadlift=[(260, 1, 10)]),
    done("2025-03-10", "1|2025.03.03 Peak", Competition_Squat=[(215, 1, 8)] * 4, Pull_up=[(0, 8, 8)]),
]


def record(history=HISTORY, unit="lb", **k):
    return gymstats.Record(history, unit, **k)


def test_total_is_the_sum_of_the_three_shown():
    p = gymstats.lifts_page(record(), TODAY)
    assert [m["short"] for m in p["main"]] == ["Squat", "Bench", "Deadlift"]
    assert p["big"] == f"{sum(int(m['now']) for m in p['main'])} lb" and "last four weeks" in p["sub"]
    assert [len(x["points"]) for x in p["chart"]["lines"]] == [2, 2, 2]
    assert "as of 10 Mar 2025" in gymstats.lifts_page(record(), date(2025, 8, 1))["sub"]
    assert [x["name"] for x in p["lifts"]] == ["Pull up"] and p["lifts"][0]["best"] == ""


def test_no_total_without_all_three():
    p = gymstats.lifts_page(record([done("2025-03-03", Bench=[(100, 5, None)])]), TODAY)
    assert "total" not in p["sub"] and p["chart"] is None and p["any"]
    assert gymstats.lifts_page(record([]), TODAY)["any"] is False
    for page in (gymstats.blocks_page, gymstats.muscles_page):
        assert page(record([]))["any"] is False


def test_records_are_what_was_lifted():
    l = gymstats.lift_page(record(), "competition squat", TODAY)
    assert l["records"][0]["weight"] == "220 lb" and l["records"][0]["when"].endswith("Peak") and l["records"][4]["weight"] == ""
    assert len(l["weeks"]) == 4 and l["moved"][0]["name"] == "Peak"
    kg = gymstats.lift_page(record(unit="kg"), "competition squat", TODAY)
    assert kg["records"][0]["weight"] == "100 kg"


def test_a_lift_without_weights_still_has_its_page():
    l = gymstats.lift_page(record(), "pull up", TODAY)
    assert l["now"] == "" and l["weeks"] == [] and len(l["times"]) == 1
    assert gymstats.lift_page(record(), "never done", TODAY)["times"] == []


def test_blocks():
    r = record()
    b = gymstats.blocks_page(r)
    assert [x["name"] for x in b["blocks"]] == ["Peak", "Base"] and b["blocks"][0]["best"] == "Best squat and deadlift yet" and b["blocks"][1]["best"] == ""
    one = gymstats.block_page(r, "1|2025.03.03 Peak")
    assert one["before"] == "Base" and one["best"][2] == {"name": "Deadlift", "max": "260", "by": "+10"}
    assert one["moved"][0]["by"].startswith("−")
    assert gymstats.block_page(r, "1|Base")["before"] == ""


def test_workouts_without_a_sheet_go_by_plan_or_month():
    h = [done("2025-01-06", Bench=[(100, 5, None)]), done("2025-02-05", slot="3:2025-02-03:0", Bench=[(100, 5, None)])]
    b = gymstats.blocks_page(record(h, plans={"3": {"name": "Spring", "start": "2025-02-03", "weeks": 6}}))["blocks"]
    assert [x["name"] for x in b] == ["Spring", "January 2025"]


def test_muscles_compare_the_last_two_blocks():
    r = record()
    p = {m["key"]: m for m in gymstats.muscles_page(r)["muscles"]}
    assert p["quads"]["sets"] == "4 a week" and p["quads"]["text"] == "Same sets, stronger"
    m = gymstats.muscle_page(r, "quads")
    assert m["lift"] == "Competition Squat" and [b["sets"] for b in m["blocks"]] == [4, 4]
    assert gymstats.muscle_page(r, "quads", "not a lift")["lift"] == "Competition Squat"


def test_formulas():
    say = {}
    for k in lifts.FORMULAE:
        lifts.FORMULA[0] = k
        say[k] = round(lifts.estimate(200, 5))
        assert lifts.estimate(200, 1) == 200 or k == "rpe"
        assert lifts.estimate(200, 20) is None and lifts.estimate(None, 5) is None
    lifts.FORMULA[0] = "rpe"
    assert say == {"rpe": 233, "epley": 233, "brzycki": 225, "lombardi": 235, "oconner": 225, "wathan": 233, "mayhew": 238}


def test_an_rpe_between_two_on_the_chart_is_between_them():
    low, mid, high = (lifts.one_rep_max(200, 2, x) for x in (8.5, 8.25, 8))
    assert low < mid < high


def test_formula_is_one_setting_for_every_lift(web, tmp_path):
    main.store().add_workout(done("2025-03-03", Bench=[(100, 5, 7)], Squat=[(200, 5, 7)]))
    now = lambda n: web.get("/api/gym/lift", params={"name": n}).json()["now"]
    was = now("bench"), now("squat")
    assert web.get("/api/settings").json()["formula"]["key"] == "rpe"
    f = web.get("/api/formulas").json()
    assert len(f["formulas"]) == 7 and [x["key"] for x in f["formulas"] if x["on"]] == ["rpe"]
    assert web.post("/api/settings", json={"formula": "brzycki"}).json()["formula"]["name"] == "Brzycki"
    assert now("bench") != was[0] and now("squat") != was[1]
    for bad in ("nope", None, ["epley"]):
        assert web.post("/api/settings", json={"formula": bad}).status_code == 400
    lifts.FORMULA[0] = "rpe"
    Store(tmp_path)  # as after a restart
    assert lifts.FORMULA[0] == "brzycki"


def test_formula_doesnt_change_the_weights_suggested():
    s = lifts.one_rep_max(100, 5, 8)
    lifts.FORMULA[0] = "lombardi"
    try:
        assert lifts.one_rep_max(100, 5, 8) == s
    finally:
        lifts.FORMULA[0] = "rpe"


def test_blocks_can_be_renamed(web):
    main.store().add_workout(done("2025-03-03", Bench=[(100, 5, 7)]))
    assert web.get("/api/gym/blocks").json()["blocks"][0]["name"] == "March 2025"
    assert web.post("/api/gym/block", json={"id": "2025-03", "name": " Spring  base "}).json()["name"] == "Spring base"
    assert web.post("/api/gym/block", json={"id": "2025-03", "name": ""}).json()["name"] == "March 2025"
    assert web.post("/api/gym/block", json={"id": "x", "name": "a"}).status_code == 404 and web.get("/api/gym/block?id=x").status_code == 404
    assert web.post("/api/gym/block", json={"id": 3, "name": None}).status_code == 400
    assert web.get("/api/gym/muscle?name=chest").status_code == 200 and web.get("/api/gym/muscle?name=ears").status_code == 404


def test_an_empty_app(web):
    for page in ("progress", "blocks", "muscles"):
        assert web.get(f"/api/gym/{page}").json()["any"] is False
    assert web.get("/api/formulas").json()["lift"] == ""
