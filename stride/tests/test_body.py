import io
import json
import sys
import time
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta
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


def test_reading_what_a_phone_sends():
    beats = [{"at": f"2026-05-02T0{h}:{m:02}:00-07:00", "bpm": 60 - 5 * (h == 3)} for h in range(1, 6) for m in range(0, 60, 5)] + [{"at": "2026-05-02T02:01:00-07:00", "bpm": 30}]
    sent = {"sleep": [{"start": "2026-05-01T23:30:00-07:00", "end": "2026-05-02T03:00:00-07:00", "asleep": 200}, {"start": "2026-05-02T03:40:00-07:00", "end": "2026-05-02T07:00:00-07:00"},
                      {"start": "2026-05-02T14:00:00-07:00", "end": "2026-05-02T14:40:00-07:00"}], "heart": beats}
    assert nights.read(sent) == [{"day": "2026-05-02", "start": "2026-05-01T23:30:00", "end": "2026-05-02T07:00:00", "asleep": round(400 / 60, 3), "pulse": 55.0}]
    assert nights.read({}) == [] and nights.read({"sleep": sent["sleep"][2:]}) == []
    twice = nights.read({"sleep": [sent["sleep"][0], {**sent["sleep"][0], "start": "2026-05-01T23:35:00-07:00"}]})
    assert twice[0]["asleep"] == round(200 / 60, 3)


@pytest.mark.parametrize("bad", ["x", "[]", '{"sleep": [{}]}', '{"sleep": 5}', '{"sleep": [{"start": "2026-05-02T07:00:00", "end": "2026-05-01T07:00:00"}]}', '{"sleep": [{"start": "a", "end": "b"}]}',
                                 '{"heart": [{"at": "2026-05-02T07:00:00", "bpm": "fast"}]}', '{"sleep": [{"start": "2026-05-01T23:00:00", "end": "2026-05-02T07:00:00", "asleep": NaN}]}'])
def test_anything_else_is_refused(mine, bad):
    assert mine.post("/stride/api/body/nights", content=bad).status_code == 400 and main.store().nights() == []


def test_nights_sent_again_are_corrected_and_kept_in_a_download(mine):
    s = {"start": "2026-05-01T23:00:00", "end": "2026-05-02T07:00:00"}
    beats = [{"at": f"2026-05-02T03:{m:02}:00", "bpm": 52} for m in range(0, 30, 5)]
    assert mine.post("/stride/api/body/nights", json={"sleep": [s], "heart": beats}).json() == {"nights": 1, "new": 1}
    assert mine.post("/stride/api/body/nights", json={"sleep": [{**s, "asleep": 420}]}).json() == {"nights": 1, "new": 0}
    kept = main.store().nights()
    assert (kept[0]["asleep"], kept[0]["pulse"]) == (7, 52)
    data = mine.get("/stride/api/backup").content
    main.store().save_nights([night("2026-05-03")])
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
