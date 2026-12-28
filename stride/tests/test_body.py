import io
import json
import sys
import time
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from core import body, nights, withings  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

TODAY = date.today().isoformat()


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    return TestClient(main.app, base_url="http://nas")


@pytest.fixture
def mine(web):
    return web


def put(web, weight, day=TODAY, **more):
    return web.post("/stride/api/body/weight", json={"weight": weight, "date": day, **more})


# ── typing it ──
def test_typing_a_weight(mine):
    assert put(mine, "181,4", fat="20.5%").status_code == 200
    assert put(mine, 180.6).status_code == 200  # the same day again corrects it
    got = mine.get("/stride/api/body").json()
    assert (got["big"], got["sub"][:14]) == ("180.6 lb", "Weighed today.") and [r["sub"] for r in got["months"][0]["rows"]] == ["Typed in"]
    assert mine.get("/stride/api/body?of=fat").json()["any"] is False
    mine.post("/stride/api/settings", json={"unit": "kg"})
    assert mine.get("/stride/api/body").json()["big"] == "81.9 kg"
    assert mine.delete(f"/stride/api/body/weight/typed-{TODAY}").status_code == 200
    assert mine.get("/stride/api/body").json()["any"] is False


@pytest.mark.parametrize("bad", [
    {"weight": ""}, {"weight": "nan"}, {"weight": "inf"}, {"weight": "abc"}, {"weight": 5}, {"weight": 2000}, {"weight": 180, "fat": "90"}, {"weight": 180, "fat": "x"},
    {"weight": 180, "date": "soon"}, {"weight": 180, "date": (date.today() + timedelta(days=3)).isoformat()}, {}])
def test_bad_weights_are_refused(mine, bad):
    assert mine.post("/stride/api/body/weight", json=bad).status_code == 400 and not main.store().weights()


def w(day, kg, source="withings", at="07:00:00"):
    return {"id": f"{source}-{day}-{at}", "source": source, "at": f"{day}T{at}", "kg": kg, "fat": None}


def test_the_scale_counts_over_a_typed_one():
    d = "2026-05-04"
    ws = [w(d, 90, "typed", "00:00:00"), w(d, 80), w(d, 82, at="21:00:00")]
    assert body.days(ws)[d]["kg"] == 80 and body.view(ws, [], "kg", date(2026, 5, 6))["big"] == "80.0 kg"


def view(ws, last, of="weight", nights=(), unit="kg"):
    return body.view(ws, list(nights), unit, date.fromisoformat(last), of)


def test_the_sentence_needs_two_weeks_and_goes_quiet_when_old():
    first = date(2026, 5, 1)
    ws = [w((first + timedelta(days=i)).isoformat(), 80 - i * .06) for i in range(35)]
    v = view(ws, "2026-06-04")
    assert (v["big"], v["sub"]) == ("Losing about 0.4 kg a week", "Last weigh-in 78.0 kg, today")
    assert view(ws, "2026-06-04", unit="lb")["big"] == "Losing about 0.9 lb a week"
    assert view(ws[:10], "2026-05-10")["big"] == "79.5 kg"
    assert view([{**x, "kg": 80} for x in ws], "2026-06-04")["big"] == "Holding steady"
    old = view(ws, "2026-07-20")
    assert (old["big"], old["sub"]) == ("78.0 kg", "Last weigh-in 4 June")
    p = v["points"][-1]
    assert (p["told"], p["when"], p["about"]) == ("78.1 kg", "Week to Thu 4 Jun", "78.0 kg that day")


def test_a_long_history_starts_short():
    ws = [w((date(2025, 1, 1) + timedelta(days=i)).isoformat(), 80) for i in range(100)]
    v = body.view(ws, [], "lb", date(2026, 1, 1))
    assert v["more"] == 86 and sum(len(m["rows"]) for m in v["months"]) == 14 and v["sub"] == "Last weigh-in 10 April 2025"
    assert body.view(ws, [], "lb", every=True)["more"] == 0


def test_bringing_back_a_download(mine):
    put(mine, "180")
    main.store().put("withings", {"refresh": "do-not-leak"})
    data = mine.get("/stride/api/backup").content
    z = zipfile.ZipFile(io.BytesIO(data))
    assert "do-not-leak" not in "".join(z.read(n).decode() for n in z.namelist()) and f"{TODAY},,81.65,,typed" in z.read("weight.csv").decode()
    put(mine, "190")
    assert mine.post("/stride/api/restore?sure=true", content=data).status_code == 200
    assert mine.get("/stride/api/body").json()["big"] == "180.0 lb" and withings.connected(main.store())
    old = io.BytesIO()
    with zipfile.ZipFile(old, "w") as o:
        o.writestr("stride.json", json.dumps({k: v for k, v in json.loads(z.read("stride.json")).items() if k != "weights"}))
    assert mine.post("/stride/api/restore?sure=true", content=old.getvalue()).status_code == 200
    assert mine.get("/stride/api/body").json()["big"] == "180.0 lb"  # it had none, so none are lost


# ── sleep and heart rate ──
def night(day, start="23:00", hours=7.0, pulse=54):
    end = datetime.fromisoformat(f"{day}T06:00:00")
    begin = datetime.fromisoformat(f"{day}T{start}:00") - timedelta(days=start > "12")
    return {"day": day, "start": begin.isoformat(), "end": end.isoformat(), "asleep": hours, "pulse": pulse}


SEND = "/stride/api/body/nights"


def slept(up, hours, uuid, stages=(), **more):
    return {"session_end_time": up, "duration_seconds": int(hours * 3600), "stages": [{"stage": k, "start_time": up, "end_time": up, "duration_seconds": int(h * 3600)} for k, h in stages],
            "uuid": uuid, "source": "com.sec.android.app.shealth", "metadata": {"last_modified": up, "recording_method": "automatic", "start_zone_offset": "-07:00", "end_zone_offset": "-07:00"}, **more}


def hearts(start, minutes, bpm, every=5):
    first = datetime.fromisoformat(start)
    return [{"bpm": bpm, "time": (first + timedelta(minutes=m)).isoformat() + ".123456789Z", "uuid": f"h#{m}"} for m in range(0, minutes, every)]


def test_a_night_is_put_together_from_its_pieces(mine):
    """Life Dashboard sends 1000 records at a time: the heart rates can come before the sleep, and half a night on its own."""
    def send(**x):
        r = mine.post(SEND, json={"timestamp": "2026-05-02T16:00:00Z", "source": "health_connect", "sequence": 1, "steps": [{"count": 5}], **x})
        assert r.status_code == 200
        return main.store().nights()
    assert send(heart_rate=hearts("2026-05-02T07:00:00", 120, 60)) == []
    first = send(sleep=[slept("2026-05-02T10:00:00.5Z", 3.5, "a", [("deep", 1), ("light", 2), ("awake", .5)])])
    assert first == [{"day": "2026-05-02", "start": "2026-05-01T23:30:00", "end": "2026-05-02T03:00:00", "asleep": 3, "pulse": 60}]
    whole = send(sleep=[slept("2026-05-02T14:00:00Z", 3.25, "b"), slept("2026-05-02T21:40:00Z", .7, "nap")], heart_rate=hearts("2026-05-02T12:00:00", 40, 51) + hearts("2026-05-02T09:30:00", 1, 30))
    assert whole == [{"day": "2026-05-02", "start": "2026-05-01T23:30:00", "end": "2026-05-02T07:00:00", "asleep": 6.25, "pulse": 51}]
    assert send(sleep=[slept("2026-05-02T14:00:00Z", 3, "b")])[0]["asleep"] == 6
    assert send(sleep=[slept("2026-05-02T14:00:00Z", 2.9, "copy")])[0]["asleep"] == 6
    assert send(deleted_records=[{"type": "sleep", "uuid": "b"}, {"type": "sleep", "uuid": "copy"}, {"type": "steps", "uuid": "a"}])[0]["asleep"] == 3
    assert send(deleted_records=[{"type": "sleep", "uuid": "a"}]) == []


def test_minutes_averaged_by_the_phone_count_too():
    got = nights.read({"heart_rate": [{"bucket_start": "2026-05-02T10:05:00Z", "bucket_end": "2026-05-02T10:10:00Z", "sample_count": 5, "avg": 55.5, "min": 50.0, "max": 60.0}]})
    assert got["beats"] == [(int(datetime(2026, 5, 2, 10, 5, tzinfo=timezone.utc).timestamp()) // 60, 55.5)]


def test_without_an_offset_a_night_is_on_the_nas_clock():
    s = slept("2026-05-02T14:00:00Z", 7, "a")
    del s["metadata"]
    assert nights.read({"sleep": [s]})["naps"][0]["up"] == datetime(2026, 5, 2, 14, tzinfo=timezone.utc).astimezone().replace(tzinfo=None).isoformat()


def test_one_bad_record_does_not_lose_the_rest(mine):
    """A refused payload is only offered for a week, then dropped."""
    bad = [None, 5, {}, slept("a", 7, "x"), slept("2026-05-02T14:00:00Z", -1, "x"), slept("2026-05-02T14:00:00Z", 30, "x"), {**slept("2026-05-02T14:00:00Z", 7, "x"), "stages": [{}]}]
    sent = {"sleep": bad + [slept("2026-05-02T14:00:00Z", 7, "ok")], "heart_rate": [{"bpm": "fast", "time": "x"}, {"bpm": 900, "time": "2026-05-02T10:00:00Z"}, {}], "deleted_records": [{}, None]}
    assert mine.post(SEND, json=sent).json() == {"new": 1} and mine.post(SEND, json=sent).json() == {"new": 0}
    assert mine.post(SEND, json={"sleep": 5, "heart_rate": None}).status_code == 200


@pytest.mark.parametrize("bad", ["x", "[]", "5", "", "[" * 200000])
def test_anything_else_is_refused(mine, bad):
    assert mine.post(SEND, content=bad).status_code == 400 and main.store().get("health_heard") is None


def test_the_apps_own_test_shows_it_got_through(mine):
    assert mine.get("/stride/api/settings").json()["heard"] is None
    assert mine.post(SEND, json={"test": True, "message": "Test ping from Life Dashboard", "source": "health_connect", "writeback": {"answer": "body"}}).status_code == 200
    assert mine.get("/stride/api/settings").json()["heard"] and mine.get("/stride/api/body?of=sleep").json()["heard"]


def test_old_heart_rates_go_and_the_resting_one_stays(mine):
    mine.post(SEND, json={"sleep": [slept("2026-05-02T14:00:00Z", 7, "a")], "heart_rate": hearts("2026-05-02T09:00:00", 60, 52)})
    with main.store()._db() as db:
        db.execute("UPDATE beats SET kept = '2026-01-01'")
    mine.post(SEND, json={"sleep": [slept("2026-05-02T14:00:00Z", 6.5, "a")]})
    with main.store()._db() as db:
        assert db.execute("SELECT COUNT(*) FROM beats").fetchone()[0] == 0
    kept = main.store().nights()
    assert (kept[0]["asleep"], kept[0]["pulse"]) == (6.5, 52)
    data = mine.get("/stride/api/backup").content
    mine.post(SEND, json={"sleep": [slept("2026-05-03T14:00:00Z", 7, "b")]})
    assert mine.post("/stride/api/restore?sure=true", content=data).status_code == 200 and main.store().nights() == kept


def test_sleep_against_your_usual():
    first = date(2026, 3, 1)
    ns = [night((first + timedelta(days=i)).isoformat()) for i in range(40)] + [night((first + timedelta(days=40 + i)).isoformat(), "00:10", 6, 60) for i in range(7)]
    v = view([], "2026-04-16", "sleep", ns)
    assert (v["big"], v["sub"]) == ("6 h a night", "About an hour less than usual this week. You’ve gone to bed about 1 h 15 min later.")
    assert v["usual"] == [11, 18] and (v["points"][-1]["from"], v["points"][-1]["told"]) == (pytest.approx(12 + 1 / 6), "00:10 to 06:00")
    assert v["others"] == [{"key": "pulse", "name": "Resting heart rate", "sub": "Higher than usual", "value": "60 bpm"}]
    assert view([], "2026-04-16", "pulse", ns)["sub"] == "Higher than your usual 54 to 54"
    assert "usual" not in view([], "2026-03-10", "sleep", ns[:10])


def test_nothing_yet_is_not_an_error(mine):
    for of in body.NAMES:
        v = mine.get(f"/stride/api/body?of={of}").json()
        assert v["any"] is False and v["points"] == [] and len(v["tabs"]) == 4
    assert mine.get("/stride/api/body?of=mood").status_code == 404


# ── Withings ──
def group(n, days_ago, kg=80.0, fat=None, **more):
    return {"grpid": n, "attrib": 0, "category": 1, "date": int(time.time()) - days_ago * 86400,
            "measures": [{"type": 1, "value": round(kg * 1000), "unit": -3}] + ([{"type": 6, "value": round(fat * 100), "unit": -2}] if fat else []), **more}


class Pretend:
    def __init__(self):
        self.groups, self.asked, self.keys, self.stale, self.fail = [], [], 0, False, None

    def __call__(self, path, form, token=None):
        self.asked.append((path, dict(form), token))
        if self.fail:
            raise self.fail
        if path == "/v2/oauth2":
            self.keys, self.stale = self.keys + 1, False
            return {"access_token": f"a{self.keys}", "refresh_token": f"r{self.keys}", "expires_in": 10800}
        if self.stale:
            raise withings.Refused("old")
        at = [g for g in self.groups if form["startdate"] <= g["date"] <= form["enddate"]]
        n = form.get("offset", 0)
        return {"measuregrps": at[n:n + 2], "more": int(len(at) > n + 2), "offset": n + 2}


@pytest.fixture
def scale(mine, monkeypatch):
    p = Pretend()
    monkeypatch.setattr(withings, "_call", p)
    p.web = mine
    return p


def join(p):
    go = p.web.post("/stride/api/body/withings", json={"client_id": "a" * 64, "client_secret": "b" * 64, "page": "https://nas.example"}).json()["go"]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(go).query)
    assert q["redirect_uri"] == ["https://nas.example/stride/api/withings/callback"] and q["scope"] == ["user.metrics"]
    return p.web.get(f"/stride/api/withings/callback?code=c&state={q['state'][0]}", follow_redirects=False).headers["location"]


def test_connecting_and_reading_every_page(scale):
    scale.groups = [group(i, i, 80 + i, 20) for i in range(5)] + [group(8, 1, attrib=1), group(9, 1, category=2), {**group(10, 1), "measures": [{"type": 6, "value": 20, "unit": 0}]}]
    assert join(scale) == "/stride/?withings=yes"
    assert scale.asked[0][1]["redirect_uri"].endswith("/callback") and scale.asked[0][1]["grant_type"] == "authorization_code"
    assert scale.web.post("/stride/api/body/sync").json() == {"new": 5, "asked": True}
    got = scale.web.get("/stride/api/body").json()
    assert got["withings"] is True and got["big"] == "176.4 lb" and got["months"][0]["rows"][0]["sub"] == "20.0% body fat"
    assert scale.web.post("/stride/api/body/sync?auto=true").json()["asked"] is False
    assert scale.web.delete("/stride/api/body/withings").status_code == 200 and len(main.store().weights()) == 5


def test_deleted_there_goes_here_but_a_failure_loses_nothing(scale):
    scale.groups = [group(1, 1), group(2, 2), group(3, 200)]
    join(scale)
    put(scale.web, "180")
    scale.web.post("/stride/api/body/sync")
    scale.fail = withings.WithingsError("Couldn’t reach Withings.")
    assert scale.web.post("/stride/api/body/sync").status_code == 502 and len(main.store().weights()) == 4
    scale.fail, scale.groups = None, [group(1, 1)]
    assert withings.sync(main.store(), every=False) == 0
    assert {x["id"] for x in main.store().weights()} == {f"typed-{TODAY}", "withings-1", "withings-3"}  # older than a month: only "Check now" looks
    withings.sync(main.store())
    assert {x["id"] for x in main.store().weights()} == {f"typed-{TODAY}", "withings-1"}


def test_the_key_is_renewed_and_the_new_one_kept(scale):
    join(scale)
    scale.stale = True
    scale.web.post("/stride/api/body/sync")
    assert main.store().get("withings")["refresh"] == "r2" and scale.asked[-1][2] == "a2"
    scale.fail = withings.Refused("Connect it again.")
    assert scale.web.post("/stride/api/body/sync").status_code == 502
    assert scale.web.get("/stride/api/body").json()["problem"] == "Connect it again."


def test_a_made_up_return_connects_nothing(scale):
    assert scale.web.get("/stride/api/withings/callback?code=c&state=made-up", follow_redirects=False).headers["location"].endswith("withings=no")
    assert not withings.connected(main.store()) and scale.asked == []
    assert scale.web.head("/stride/api/withings/callback").status_code == 200  # Withings looks before it accepts the address


@pytest.mark.parametrize("status,error,token,kind", [(401, "", "t", withings.Refused), (503, "Invalid Params: invalid refresh_token", None, withings.Refused),
                                                     (601, "", "t", withings.WithingsError), (503, "Invalid Params", "t", withings.WithingsError), (2555, "", None, withings.WithingsError)])
def test_a_200_can_still_be_a_no(monkeypatch, status, error, token, kind):
    monkeypatch.setattr(withings.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps({"status": status, "error": error}).encode()))
    with pytest.raises(withings.WithingsError) as e:
        withings._call("/measure", {}, token)
    assert type(e.value) is kind


def test_only_https_can_connect(mine):
    r = mine.post("/stride/api/body/withings", json={"client_id": "a" * 64, "client_secret": "b" * 64, "page": "http://nas:8320"})
    assert r.status_code == 400 and "https" in r.json()["detail"]
