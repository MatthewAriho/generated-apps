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
import set_code  # noqa: E402
from core import body, lock, withings  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

CODE = "blue-82"
TODAY = date.today().isoformat()


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    return TestClient(main.app, base_url="http://nas")


@pytest.fixture
def mine(web):
    assert web.post("/stride/api/body/code", json={"code": CODE}).status_code == 200
    return web


def stranger():
    return TestClient(main.app, base_url="http://nas")


def put(web, weight, day=TODAY, **more):
    return web.post("/stride/api/body/weight", json={"weight": weight, "date": day, **more})


# ── the lock ──
def test_nothing_about_weight_leaves_without_the_code(mine):
    assert put(mine, "181.4", fat="20").status_code == 200
    out = stranger()
    assert out.get("/stride/api/body").json() == {"lock": "locked"}
    for method, path in [("post", "body/weight"), ("post", "body/withings"), ("post", "body/sync"), ("delete", "body/withings"), ("delete", f"body/weight/typed-{TODAY}")]:
        assert getattr(out, method)(f"/stride/api/{path}").status_code == 401, path
    assert out.post("/stride/api/body/code", json={"code": "another-1"}).status_code == 400
    z = zipfile.ZipFile(io.BytesIO(out.get("/stride/api/backup").content))
    everything = "".join(z.read(n).decode() for n in z.namelist())
    assert "weights" not in everything and "health" not in everything and "weight.csv" not in z.namelist()
    assert "82.2" not in everything
    assert "weight.csv" in zipfile.ZipFile(io.BytesIO(mine.get("/stride/api/backup").content)).namelist()
    for path in ("settings", "today", "progress"):
        assert "withings" not in out.get(f"/stride/api/{path}").text and "82.2" not in out.get(f"/stride/api/{path}").text


def test_every_body_address_is_behind_the_code():
    free = {"/api/body/code", "/api/body/unlock", "/api/body/lock"}
    for r in main._app.routes:
        if r.path.startswith("/api/body") and r.path not in free:
            import inspect
            assert "_must_unlock(request)" in inspect.getsource(r.endpoint) or "if not _unlocked(request)" in inspect.getsource(r.endpoint), r.path


def test_the_key_is_kept_from_scripts(web):
    c = web.post("/stride/api/body/code", json={"code": CODE}, headers={"origin": "https://nas"}).headers["set-cookie"].lower()
    assert "httponly" in c and "samesite=strict" in c and "secure" in c and "path=/stride" in c
    assert main.store().get("health_devices")[0] not in c and CODE not in json.dumps(main.store().get("health_code"))
    assert web.get("/stride/api/body").headers["cache-control"] == "no-store"


def test_guessing_is_slow_and_open_phones_stay_open(mine, monkeypatch):
    out, now = stranger(), time.time()
    say = lambda c: out.post("/stride/api/body/unlock", json={"code": c})  # noqa: E731
    assert [say(f"wrong-{i}").json()["detail"] for i in range(4)] == ["That isn’t the code."] * 4
    assert "Wait 15 min" in say("wrong-5").json()["detail"]
    assert "Too many tries" in say(CODE).json()["detail"]
    assert "top" in mine.get("/stride/api/body").json()
    monkeypatch.setattr(lock.time, "time", lambda: now + 16 * 60)
    assert "Wait 15 min" in say("wrong-6").json()["detail"]
    monkeypatch.setattr(lock.time, "time", lambda: now + 40 * 60)
    assert say(CODE).status_code == 200 and "top" in out.get("/stride/api/body").json()


@pytest.mark.parametrize("bad", ["", "12345", "111111", "123456", "654321", "stride", "ababab"])
def test_easy_codes_are_refused(web, bad):
    assert web.post("/stride/api/body/code", json={"code": bad}).status_code == 400 and not lock.exists(main.store())


def test_changing_or_locking(mine):
    other = stranger()
    other.post("/stride/api/body/unlock", json={"code": CODE})
    assert mine.post("/stride/api/body/code", json={"code": "green-91"}).status_code == 200
    assert "top" in mine.get("/stride/api/body").json() and other.get("/stride/api/body").json() == {"lock": "locked"}
    mine.post("/stride/api/body/lock")
    assert mine.get("/stride/api/body").json() == {"lock": "locked"}


def test_a_forgotten_code_on_the_nas(mine):
    put(mine, "180")
    lock.replace(main.store(), "green-91")
    assert set_code.lock is lock and mine.get("/stride/api/body").json() == {"lock": "locked"}
    mine.post("/stride/api/body/unlock", json={"code": "green-91"})
    assert mine.get("/stride/api/body").json()["top"]["weight"] == "180.0 lb"


# ── typing it ──
def test_typing_a_weight(mine):
    assert put(mine, "181,4", fat="20.5%").status_code == 200
    assert put(mine, 180.6).status_code == 200  # the same day again corrects it
    got = mine.get("/stride/api/body").json()
    assert (got["top"]["when"], got["top"]["weight"], got["top"]["fat"]) == ("Today", "180.6 lb", "") and len(got["months"][0]["rows"]) == 1
    mine.post("/stride/api/settings", json={"unit": "kg"})
    assert mine.get("/stride/api/body").json()["top"]["weight"] == "81.9 kg"
    assert mine.delete(f"/stride/api/body/weight/typed-{TODAY}").status_code == 200
    assert mine.get("/stride/api/body").json()["top"] is None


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
    assert body.days(ws)[d]["kg"] == 80 and body.view(ws, "kg", date(2026, 5, 6))["top"]["weight"] == "80.0 kg"


def test_the_trend_needs_two_weeks_to_compare():
    first = date(2026, 5, 1)
    ws = [w((first + timedelta(days=i)).isoformat(), 80 - i * .05) for i in range(35)]
    assert body.trend(ws, "kg") == "Averaged 78.5 kg over the week, 1.4 kg less than four weeks before"
    assert body.trend(ws[:20], "kg") == "" == body.trend([], "kg")
    assert "about the same as" in body.trend([{**x, "kg": 80} for x in ws], "lb")


def test_a_long_history_starts_short():
    ws = [w((date(2025, 1, 1) + timedelta(days=i)).isoformat(), 80) for i in range(100)]
    v = body.view(ws, "lb", date(2026, 1, 1))
    assert v["more"] == 86 and sum(len(m["rows"]) for m in v["months"]) == 14 and v["top"]["when"] == "10 April 2025"
    assert body.view(ws, "lb", every=True)["more"] == 0


def test_bringing_back_a_download(mine):
    put(mine, "180")
    data = mine.get("/stride/api/backup").content
    put(mine, "190")
    assert stranger().post("/stride/api/restore?sure=true", content=data).status_code == 200
    assert mine.get("/stride/api/body").json()["top"]["weight"] == "190.0 lb"  # locked: left alone, and still unlocked here
    assert mine.post("/stride/api/restore?sure=true", content=data).status_code == 200
    assert mine.get("/stride/api/body").json()["top"]["weight"] == "180.0 lb"
    public = stranger().get("/stride/api/backup").content
    mine.post("/stride/api/restore?sure=true", content=public)
    assert mine.get("/stride/api/body").json()["top"]["weight"] == "180.0 lb"  # it had none, so none are lost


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
    assert got["withings"] is True and got["top"]["weight"] == "176.4 lb" and got["top"]["fat"] == "20.0% body fat"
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
