import json
import subprocess
import sys
import urllib.parse
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402
from core import csv_import, parts, plan, runs, sessions, strava, track  # noqa: E402
from core.store import Store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

MINE = sessions.EXAMPLE  # 5 min, 8 × (1 min fast, 1:30 walk), 5 min


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    return TestClient(main.app)


# ── sessions ──
def test_the_session_i_asked_for():
    v = sessions.view({"plan": MINE})
    assert (v["title"], v["length"], v["hard"]) == ("8 × 1 min fast", "30 min", "8 min hard")
    assert v["about"] == "5 min warm-up, 1 min fast and 1:30 walking, 8 times, 5 min cool-down"
    t = sessions.timeline(MINE)
    assert [(p["kind"], p["start"]) for p in t[:4]] == [("warmup", 0), ("fast", 300), ("walk", 360), ("fast", 450)]
    assert len(t) == 18 and t[-1]["start"] == 1500
    assert t[1]["next"] == "Then walk for 1:30" and t[1]["where"] == "1 of 8" and t[-1]["next"] == "Then you’re done"


@pytest.mark.parametrize("change", [
    {"repeats": 0}, {"repeats": 41}, {"repeats": True}, {"repeats": "8"}, {"steps": []}, {"steps": "x"}, {"warmup": 7},
    {"cooldown": -5}, {"steps": [{"kind": "warmup", "seconds": 60}]}, {"steps": [{"kind": "fast", "seconds": 0}]},
    {"steps": [{"kind": "fast", "seconds": 5400}], "repeats": 3}])
def test_bad_sessions_are_refused(web, change):
    r = web.post("/stride/api/sessions", json={"plan": {**MINE, **change}})
    assert r.status_code == 400 and r.json()["detail"].endswith(".")


def test_every_phrase_has_a_recording():
    for name in ["silence", "beep", "beep-go", "last", "done", *sessions.KINDS, *(f"for-{s}" for s in sessions.LENGTHS)]:
        sound = track.cue(name)
        # Whole frames of one size, or joining them would slip.
        assert len(sound) % 96 == 0 and all(sound[i:i + 3] == sound[:3] for i in range(0, len(sound), 96)), name
    assert sessions.say_length(90) == "one thirty" and sessions.say_length(45) == "forty-five seconds"


def loud(mp3, tmp_path):
    f = tmp_path / "t.mp3"
    f.write_bytes(mp3)
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-f", "s16le", "-ar", "8000", "-ac", "1", "-"],
                         stdout=subprocess.PIPE, check=True).stdout
    import array
    a = array.array("h", pcm)
    return [max(abs(x) for x in a[i:i + 160]) > 1500 for i in range(0, len(a) - 160, 160)], len(a) / 8000


def test_the_sounds_come_at_the_right_moment(tmp_path):
    """Played back through a real decoder: beeps at 3, 2, 1 and the change itself."""
    import shutil
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    data, places = track.build(MINE, True, True)
    heard, seconds = loud(data, tmp_path)
    assert abs(seconds - 1804) < 0.2
    for change in [300, 360, 450, 1500, 1800]:
        for t in (change - 3, change - 2, change - 1, change):
            near = [i * 0.02 for i in range(int((t - 0.4) * 50), int((t + 0.3) * 50)) if heard[i]]
            assert near and abs(near[0] - t) < 0.09, (t, near[:1])
    assert not any(heard[100 * 50:296 * 50])  # and nothing in between
    assert all(p["seconds"] < 5 for p in places)  # over 5 s, a phone stops the music for it


def test_beeps_and_voice_can_each_be_off():
    beeps, voice = sessions.cues(MINE, True, False), sessions.cues(MINE, False, True)
    assert all(c["play"][0].startswith("beep") for c in beeps) and not any("beep" in p for c in voice for p in c["play"])
    assert ["last", "fast", "for-60"] in [c["play"] for c in voice]
    assert track.build(MINE, False, False)[1] == []


def test_short_steps_never_talk_over_the_beeps():
    plan = sessions.check({"warmup": 0, "repeats": 3, "steps": [{"kind": "fast", "seconds": 10}], "cooldown": 0})
    _, places = track.build(plan)
    for a, b in zip(places, places[1:]):
        assert a["at"] + a["seconds"] <= b["at"] + 0.001


def test_saving_using_and_deleting(web):
    first = web.get("/stride/api/sessions").json()["sessions"]
    assert [s["title"] for s in first] == ["8 × 1 min fast"]
    s = web.post("/api/sessions", json={"plan": {**MINE, "repeats": 6}, "name": " Tuesday "}).json()
    assert s["title"] == "Tuesday"
    go = web.get(f"/api/sessions/{first[0]['id']}/go").json()
    assert web.get("/api/sessions").json()["sessions"][0]["id"] == first[0]["id"]  # last used first
    r = web.get("/api/" + go["track"])
    assert len(r.content) == round(1804 / 0.024) * 96 and int(r.headers["content-length"]) < 300000
    assert web.delete(f"/api/sessions/{s['id']}").json() == {"ok": True}
    assert web.get(f"/api/sessions/{s['id']}/go").status_code == 404
    # Undo puts it back where it was.
    assert web.post("/api/sessions", json={"plan": s["plan"], "name": s["name"], "id": s["id"]}).json()["id"] == s["id"]


def test_the_track_address_changes_with_the_sound(web):
    sid = web.get("/api/sessions").json()["sessions"][0]["id"]
    one = web.get(f"/api/sessions/{sid}/go").json()["track"]
    assert web.post("/api/settings", json={"voice": False}).json()["voice"] is False
    assert web.get(f"/api/sessions/{sid}/go").json()["track"] != one
    assert web.post("/api/settings", json={"strava": True}).status_code == 400


# ── runs ──
def made(parts):
    """Second-by-second readings from [(seconds, metres per second)]."""
    d, t, dist, times = 0.0, 0, [0.0], [0]
    for secs, speed in parts:
        for _ in range(secs):
            d, t = d + speed, t + 1
            dist.append(d)
            times.append(t)
    return {"distance": dist, "time": times}


def test_splits():
    s = parts.splits(made([(400, 2.5), (250, 4)]), 1000)
    assert [round(x["seconds"]) for x in s] == [400, 250]
    s = parts.splits(made([(500, 2.5)]), 1000)
    assert (round(s[1]["metres"]), s[1]["whole"]) == (250, False)
    assert parts.splits({"distance": [], "time": []}, 1000) == []


def test_finds_the_intervals_and_leaves_steady_runs_alone():
    found = parts.intervals(made([(300, 2.2)] + [(60, 4), (90, 1.5)] * 8 + [(300, 1.8)]))
    hard = [p for p in found if p["hard"]]
    assert len(hard) == 8 and all(50 < p["seconds"] < 70 for p in hard)
    assert parts.intervals(made([(1800, 2.8)])) == []


def felt(some, wobble=.12, seed=1, every=1):
    """Like a real watch: the speed drifts from second to second."""
    import random
    r, d, t, off, dist, times = random.Random(seed), 0, 0, 0, [0], [0]
    for secs, speed in some:
        for _ in range(secs):
            off = .85 * off + r.gauss(0, wobble)
            d, t = d + (max(0, speed + off) if speed else 0), t + 1
            if t % every == 0:
                dist.append(round(d, 1))
                times.append(t)
    return {"distance": dist, "time": times}


JOG = (600, 2.7)


@pytest.mark.parametrize("some, fast, words", [
    ([JOG] + [(60, 4), (90, 1.5)] * 8 + [JOG], 8, "8 × 1:00 fast, 1:30 easy between"),  # the jogged warm-up counted as fast: 11 found
    ([JOG] + [(200, 4), (120, 2.3)] * 6 + [JOG], 6, "6 × 800 m fast, 2:00 easy between"),
    ([JOG, (60, 0)] + [(250, 4), (90, 0)] * 5 + [JOG], 5, "5 × 1 km fast, 1:30 easy between"),
    ([JOG] + [(30, 4.8), (60, 1.8)] * 10 + [JOG], 10, "10 × 0:30 fast, 1:00 easy between"),
    ([JOG, (1200, 3.6), JOG], 0, ""),  # a tempo run
    ([(300, 3.1), (200, 2.6), (300, 3.3), (250, 2.7), (300, 3.2), (300, 3)], 0, ""),
    ([(2400, 3)], 0, ""),
    ([(500, 3), (40, 0), (700, 3), (25, 0), (300, 3), (60, 0), (900, 3)], 0, ""),  # traffic lights
    ([(600, 2.7), (600, 2.9), (600, 3.1), (600, 3.3)], 0, "")])
def test_finds_the_fast_parts_in_a_real_looking_run(some, fast, words):
    for every in (1, 3):
        found = parts.intervals(felt(some, every=every))
        assert sum(p["hard"] for p in found) == fast
        assert not found or parts.in_words(found).startswith(words) or every == 3
        assert abs(sum(p["metres"] for p in found) - (felt(some)["distance"][-1] if found else 0)) < 30


def test_only_an_interval_run_shows_intervals_unless_i_say_so(web):
    main.store().save_runs([run("2026-12-01"), run("2026-12-02"), run("2026-12-03")])
    for day, some in (("01", [JOG, (300, 3.4), (200, 2.9), (300, 3.4), JOG]), ("02", [JOG] + [(60, 4), (90, 1.5)] * 8 + [JOG]), ("03", [(1500, 3)])):
        main.store().save_streams(f"strava-2026-12-{day}", {**felt(some, .05), "route": []})
    see = lambda d, by="": web.get(f"/api/runs/strava-2026-12-{d}?by={by}").json()  # noqa: E731
    say = lambda d, on: web.post(f"/api/runs/strava-2026-12-{d}/intervals", json={"on": on}).status_code  # noqa: E731
    plain = see("01", "intervals")
    assert plain["by"] == "1000" and not plain["intervals"] and not plain["summary"] and "intervals" not in dict(plain["choices"])
    assert say("01", True) == 200 and see("01")["by"] == "intervals" and see("01")["summary"][0]["name"] == "Fast, 2"
    assert see("02")["by"] == "intervals" and say("02", False) == 200 and see("02")["by"] == "1000" and not see("02")["intervals"]
    assert say("03", True) == 400 and say("03", "yes") == 400 and say("09", True) == 400 and not see("03")["intervals"]


def test_standing_still_isnt_in_the_splits():
    s = made([(200, 2.5), (120, 0), (200, 2.5)])
    assert [round(p["seconds"]) for p in parts.splits(s, 500)] == pytest.approx([200, 200], abs=1)


def test_a_run_taken_apart(web):
    s = felt([JOG] + [(60, 4), (90, 1.5)] * 8 + [JOG])
    n = len(s["time"])
    s.update(heartrate=[140 + i % 20 for i in range(n)], altitude=[10 + i / 100 for i in range(n)], route=[])
    main.store().save_runs([run("2026-12-01")])
    main.store().save_streams("strava-2026-12-01", s)
    r = web.get("/api/runs/strava-2026-12-01").json()
    assert r["by"] == "intervals" and [x["name"] for x in r["summary"]] == ["Fast, 8", "Easy between, 7"]
    assert r["bars"][0]["name"] == "Warm-up" and r["bars"][-1]["name"] == "Cool-down" and r["bars"][-1]["to"] == 1
    c = r["chart"]
    assert [x["key"] for x in c["lines"]] == ["pace", "heart", "height"] and len(c["say"]) == 240 == len(c["lines"][0]["y"])
    assert all(0 <= y <= 1 for x in c["lines"] for y in x["y"]) and c["say"][0][0] == "0.00 km" and c["say"][120][2].endswith("per km")
    for by in runs.SPLITS:
        for show in ("pace", "speed"):
            r = web.get(f"/api/runs/strava-2026-12-01?by={by}&show={show}").json()
            assert r["by"] == by and r["chart"]["show"] == show and r["bars"][0]["from"] == 0
            assert all(a["to"] == pytest.approx(b["from"], abs=.001) for a, b in zip(r["bars"], r["bars"][1:]))
    assert dict(r["bars"][0]["facts"])["heart rate"]


@pytest.mark.parametrize("s", [{}, {"time": [], "distance": []}, {"time": [0], "distance": [0]}, {"time": [0, 5], "distance": [0, 0]}, {"distance": [1, 2]},
                               {"time": list(range(400)), "distance": [0] * 400}, {"time": [0, 0, 1] * 20, "distance": [0, None, 5] * 20, "heartrate": [None] * 60, "altitude": [3]}])
def test_odd_records_dont_break_a_run(s):
    r = {**run("2026-12-01"), "streams": {**s, "route": []}}
    for by in ("", "intervals", "100", "1609", "what"):
        for show in ("pace", "speed"):
            json.dumps(runs.detail(r, by, show))


def test_runs_in_another_order(web):
    main.store().save_runs([run("2026-12-01", 5000, 1500), run("2026-12-02", 9000, 3600), run("2026-12-03", 3000, 1200)])
    order = lambda s: [r["id"][-1] for m in web.get(f"/api/runs?sort={s}").json()["months"] for r in m["runs"]]  # noqa: E731
    assert (order("new"), order("fast"), order("long")) == (["3", "2", "1"], ["1", "3", "2"], ["2", "1", "3"])


def test_the_route_is_shaded_by_pace():
    s = felt([(600, 2.5), (600, 4), (600, 2.5)], .05)
    n = len(s["time"])
    s["route"] = [[round(d / 5), i % 3] for i, d in enumerate(s["distance"])]
    for show in ("pace", "speed"):
        m = parts.chart(s, show)["map"]
        assert [m["pieces"][0]["shade"], m["pieces"][len(m["pieces"]) // 2]["shade"], m["pieces"][-1]["shade"]] == [0, 4, 0]
        assert len(m["at"]) == 240 and all(0 <= x <= m["wide"] and 0 <= y <= m["high"] for x, y in m["at"] + [p for q in m["pieces"] for p in q["line"]])
        assert all(a["line"][-1] == b["line"][0] for a, b in zip(m["pieces"], m["pieces"][1:]))
        assert [x["km"] for x in m["signs"]] == [1, 2, 3, 4, 5]
    calm = {**felt([(1800, 3)], .01), "route": s["route"]}
    assert {p["shade"] for p in parts.chart(calm)["map"]["pieces"]} <= {1, 2, 3}  # hardly changes, so hardly any colours
    for odd in ([], [[0, 0]] * n, s["route"][:9], s["route"][:-1]):  # a treadmill, or a broken record
        assert parts.chart({**s, "route": odd})["map"] is None


def test_the_route_never_says_where_it_was():
    got = strava.shape([[51.5, -0.12], [51.501, -0.12], [51.501, -0.118]])
    assert got == [[0, 0], [0, 111], [139, 111]] and strava.shape([]) == []


def run(day, metres=5000, seconds=1800, heart=150, rid=None, source="strava"):
    return {"id": rid or f"strava-{day}", "source": source, "name": "Run", "start": f"{day}T07:00:00", "metres": metres,
            "seconds": seconds, "heart": heart, "heart_max": None, "climb": 10}


def test_progress():
    today = date(2027, 1, 27)
    some = [run(str(today - timedelta(weeks=w)), seconds=1800 + 20 * w) for w in range(8)]
    p = runs.progress(some, today)
    assert [w["km"] for w in p["weeks"]] == [5.0] * 8 and p["weeks"][-1]["now"] and p["usual"] == "5"
    assert p["speed"]["title"] == "You’re getting faster" and p["speed"]["points"][-1]["pace"] == "6:00"
    # Slower only because of a slower heart: that isn't getting slower.
    calm = [run(str(today - timedelta(weeks=w)), seconds=1800 if w > 3 else 2000, heart=150 if w > 3 else 135) for w in range(8)]
    assert runs.progress(calm, today)["speed"]["title"] == "Holding steady"
    assert runs.progress([], today)["speed"] is None and runs.progress([], today)["most"] == 0


def test_names_of_days():
    t = date(2027, 1, 2)
    assert [runs.day_name(d + "T07:00:00", t) for d in ("2027-01-02", "2027-01-01", "2026-12-30")] == ["Today", "Yesterday", "Wed 30 Dec 2026"]


# ── files ──
def test_strava_file_reads_kilometres_not_the_second_distance():
    text = ('Activity ID,Activity Date,Activity Name,Activity Type,Elapsed Time,Distance,Elapsed Time,Moving Time,Distance\n'
            '1,"Jan 5, 2027, 7:01:02 AM",Morning,Run,1900,5.02,1900,1800,5020\n2,"Jan 6, 2027, 7:01:02 AM",Ride,Ride,1,20,1,1,2\n')
    r, = csv_import.read(text.encode())
    assert (r["start"], round(r["metres"]), r["seconds"], r["name"]) == ("2027-01-05T07:01:02", 5020, 1800, "Morning")


def test_samsung_file():
    p = "com.samsung.health.exercise."
    text = (f"com.samsung.shealth.exercise,6300000,1\n{p}start_time,{p}exercise_type,{p}distance,{p}duration,{p}mean_heart_rate\n"
            "2027-01-05 07:01:02.000,1002,5020.5,1800000,151.0\n2027-01-06 07:01:02.000,1001,900,600000,90\n")
    r, = csv_import.read(text.encode())
    assert (round(r["metres"]), r["seconds"], r["heart"]) == (5020, 1800, 151)


def test_importing_twice_or_over_strava_adds_nothing(web):
    main.store().save_runs([run("2027-01-05")])
    f = b"date,distance,time\n2027-01-05 07:03:00,5.1,30:00\n2027-01-07,8,48:00\n"
    assert web.post("/api/import", content=f).json() == {"added": 1, "found": 2}
    assert web.post("/api/import", content=f).json()["added"] == 0
    assert web.post("/api/import", content=b"a,b\n1,2\n").status_code == 400


# ── Strava, pretending ──
@pytest.fixture
def pretend(web, monkeypatch):
    class Pretend:
        activities, asked, expires = [], [], 9e9

    def call(path, token=None, form=None):
        Pretend.asked.append((path, form))
        if form:
            return {"access_token": "a", "refresh_token": "r", "expires_at": Pretend.expires}
        if "/streams" in path:
            s = made([(400, 2.5), (250, 4)])
            return {**{k: {"data": v} for k, v in s.items()}, "latlng": {"data": [[1, 2]]}}
        q = urllib.parse.parse_qs(path.split("?")[1])
        after = datetime.utcfromtimestamp(int(q["after"][0])).isoformat() if "after" in q else ""
        page, size = int(q["page"][0]), int(q["per_page"][0])
        return [a for a in Pretend.activities if a["start_date_local"] > after][(page - 1) * size:page * size]
    monkeypatch.setattr(strava, "_call", call)
    monkeypatch.setattr(strava, "refused", lambda url: "")
    Pretend.activities, Pretend.asked = [], []
    Pretend.web = web
    return Pretend


def act(n, day, kind="Run"):
    return {"id": n, "name": f"Run {n}", "sport_type": kind, "start_date_local": f"{day}T07:00:00Z", "distance": 2000.0,
            "moving_time": 650, "average_heartrate": 150.0, "total_elevation_gain": 5}


def test_connecting_when_strava_refuses_the_domain(pretend, monkeypatch):
    """Strava answered {"field":"redirect_uri","code":"invalid"} as raw code, even with the domain changed."""
    codes = {"client_id": "123", "client_secret": "ab" * 20, "page": "https://nas.example"}
    monkeypatch.setattr(strava, "refused", lambda url: "No." if "nas.example" in url else "")
    assert pretend.web.post("/api/strava/connect", json=codes).json()["detail"] == "No."
    go = pretend.web.post("/api/strava/connect", json={"client_id": "", "client_secret": "", "page": "https://nas.example", "anywhere": True}).json()["go"]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(go).query)
    assert q["client_id"] == ["123"] and q["redirect_uri"] == ["http://localhost/stride"]
    for bad in ("", "http://localhost/stride", "http://localhost/stride?code=c&state=guess", "http://[x"):
        assert pretend.web.post("/api/strava/paste", json={"address": bad}).status_code == 400
    assert pretend.web.post("/api/strava/paste", json={"address": f" http://localhost/stride?state={q['state'][0]}&code=c&scope=read "}).json() == {"ok": True}
    assert pretend.web.get("/api/settings").json()["strava"] is True


def test_starting_again_keeps_the_first_try(pretend, monkeypatch):
    """The phone closed Stride while Strava was open. Opening the sheet again made the address from Strava useless."""
    def begin(**codes):
        go = pretend.web.post("/api/strava/connect", json={"page": "https://nas.example", "anywhere": True, **codes}).json()["go"]
        return urllib.parse.parse_qs(urllib.parse.urlsplit(go).query)["state"][0]
    paste = lambda state: pretend.web.post("/api/strava/paste", json={"address": f"http://localhost/stride?state={state}&code=c"})  # noqa: E731
    first = begin(client_id="123", client_secret="ab" * 20)
    assert begin() != first
    works = strava._call
    for wrong in (strava.StravaError("Couldn’t reach Strava."), strava.Refused("No.")):
        def fail(*a, **k):
            raise wrong
        monkeypatch.setattr(strava, "_call", fail)
        assert paste(first).status_code == 400
    monkeypatch.setattr(strava, "_call", works)
    assert paste("é").status_code == 400
    assert paste(first).status_code == 200 and pretend.web.get("/api/settings").json()["strava"]


@pytest.mark.parametrize("said, has", [
    ('{"message":"Forbidden","errors":[{"resource":"Application","field":"Status","code":"Inactive"}]}', "paid Strava subscription"),
    ('{"message":"Authorization Error","errors":[{"resource":"AccessToken","field":"activity:read_permission","code":"missing"}]}', "every box ticked"),
    ('{"message":"Forbidden","errors":[{"resource":"Something","field":"new","code":"odd"}]}', "Strava said: Forbidden Something new odd."),
    ("<html>", "Connect it again in Settings."), ('["x"]', "Connect it again in Settings.")])
def test_why_strava_wont_give_the_runs(web, monkeypatch, said, has):
    """Connected, but every sync said to connect again, which would never have helped."""
    import io
    import urllib.error

    def answer(request, timeout=0):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(said.encode()))
    monkeypatch.setattr(strava.urllib.request, "urlopen", answer)
    main.store().put("strava", {"id": "1", "secret": "s", "access": "a", "refresh": "r", "until": 9e12})
    r = web.post("/api/strava/sync")
    assert r.status_code == 502 and has in r.json()["detail"]
    assert web.get("/api/runs").json()["problem"] == r.json()["detail"] == web.get("/api/settings").json()["problem"]


@pytest.mark.parametrize("code, said, starts", [(400, '{"errors":[{"field":"redirect_uri","code":"invalid"}]}', "Strava has a different"),
                                                (400, '{"errors":[{"field":"client_id"}]}', "Strava doesn’t know"), (302, "", ""), (500, "redirect_uri", "")])
def test_strava_is_asked_before_going_there(monkeypatch, code, said, starts):
    import http.server
    import threading

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(code)
            self.send_header("Location", "/login")
            self.end_headers()
            self.wfile.write(said.encode())

        def log_message(self, *a):
            pass
    site = http.server.HTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    why = strava.refused(f"http://127.0.0.1:{site.server_port}/oauth/authorize?redirect_uri=https%3A%2F%2Fnas.example")
    site.shutdown()
    assert why.startswith(starts) and bool(why) == bool(starts)


def connect(p):
    r = p.web.post("/api/strava/connect", json={"client_id": "123", "client_secret": "ab" * 20, "page": "https://nas.example/stride/"})
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(r.json()["go"]).query)
    assert q["redirect_uri"] == ["https://nas.example/stride/api/strava/callback"]
    return p.web.get("/api/strava/callback", params={"code": "c", "state": q["state"][0]}, follow_redirects=False)


def test_connecting_syncing_and_one_run(pretend):
    assert connect(pretend).headers["location"] == "/stride/?strava=yes"
    pretend.activities = [act(n, "2027-01-05") for n in range(1, 251)] + [act(900, "2027-01-06", "Ride")]
    assert pretend.web.post("/api/strava/sync").json()["new"] == 250  # more than one page, and no ride
    d = pretend.web.get("/api/runs/strava-1").json()
    assert d["bars"][0]["pace"] == "6:40" and d["bars"][1]["best"] and d["title"] == "Fastest 1 km ended at 2 km, 4:10"
    assert "latlng" not in json.dumps(main.store().run("strava-1"))
    text = json.dumps([pretend.web.get("/api/" + p).json() for p in ("settings", "runs", "progress")])
    assert "abab" not in text and '"r"' not in text  # keys never leave the NAS


def test_a_run_deleted_on_strava_goes_here_and_old_ones_stay(pretend):
    connect(pretend)
    pretend.activities = [act(1, "2026-11-01"), act(2, "2027-01-04"), act(3, "2027-01-05")]
    pretend.web.post("/api/strava/sync")
    pretend.activities = [act(3, "2027-01-05"), act(4, "2027-01-06")]
    assert pretend.web.post("/api/strava/sync").json()["new"] == 1
    assert [r["id"] for r in main.store().runs()] == ["strava-4", "strava-3", "strava-1"]
    n = len(pretend.asked)
    assert pretend.web.post("/api/strava/sync?auto=true").json()["asked"] is False and len(pretend.asked) == n


def test_someone_elses_answer_is_refused(pretend):
    r = pretend.web.get("/api/strava/callback", params={"code": "c", "state": "guess"}, follow_redirects=False)
    assert r.headers["location"] == "/stride/?strava=no" and not pretend.asked


def test_the_connection_is_renewed(pretend):
    pretend.expires = 1
    connect(pretend)
    pretend.web.post("/api/strava/sync")
    assert any(f and f["grant_type"] == "refresh_token" for _, f in pretend.asked)


# ── the page ──
def test_page_names_its_code_by_contents(web, monkeypatch):
    page = web.get("/stride/").text
    assert page.count(".js?v=") >= 3 and page.count(".css?v=") == 2
    monkeypatch.setenv("STRIDE_BUILD", "42")
    assert 'BUILD_ID = "42"' in web.get("/sw.js").text
    assert web.get("/api/health").json() == {"status": "ok", "app": "stride", "build": "42"}


def test_family_js_is_tallys():
    here = Path(main.__file__).parent
    assert (here / "static/family.js").read_text() == (here.parent / "tally-pwa/static/family.js").read_text()


# ── the plan ──
TABLE = """My plan, with some words first. Week by week it gets longer.
Day\tWeeks 1–2 (Jan)\tWeeks 3–3 (Jan)
Mon\tGym: squat + core\tGym: squat
Tue\tEasy run + Gym: Pull\tRun workout + Gym: Pull
Sun\tOff (mobility 10 min)\tOff
Wk\tWeek of\tSquat
1\tJan 4\t3×5 @ RPE 5
Then the runs:
Wk\tWeek of\tTue\tThu\tSat (long)
1\tJan 4\t20' run/walk 1/2\t—\t35' (5/1 if needed)
2\tJan 11\t10' easy, 6×1' hard / 2' easy, 10' easy\t30'\t9–10 km, last 5 km @ half pace
3\tJan 18\t5×1 km @ 5:30 / 2' jog\t20' + strides\tSat 15' shakeout. Sun: Sun Run 10K
After that, rest.
"""


def test_reads_a_plan_out_of_a_longer_document():
    p = plan.read(TABLE, today=date(2026, 12, 27))
    assert p["start"] == "2027-01-04"
    assert [[(plan.DAYS[i["day"]], plan.words(i)[0]) for i in w] for w in p["weeks"]] == [
        [("Mon", "Squat, core"), ("Tue", "Run and walk 20 min"), ("Tue", "Pull"), ("Sat", "Long run 35 min")],
        [("Mon", "Squat, core"), ("Tue", "6 × 1 min fast"), ("Tue", "Pull"), ("Thu", "Easy run 30 min"), ("Sat", "Long run 9–10 km")],
        [("Mon", "Squat"), ("Tue", "5 × 1 km @ 5:30 / 2 min jog"), ("Tue", "Pull"), ("Thu", "Easy run 20 min"), ("Sat", "15 min shakeout"), ("Sun", "Sun Run 10K")]]
    assert [i["text"] for i in p["weeks"][2] if i["race"]] == ["Sun Run 10K"]


def test_a_table_copied_with_every_cell_on_its_own_line():
    assert plan.read(TABLE.replace("\t", "\n"), today=date(2026, 12, 27)) == plan.read(TABLE, today=date(2026, 12, 27))


def test_a_plan_as_lines_and_with_no_dates():
    p = plan.read("Week 1\nTue: 30 min easy\nSaturday - long 8 km\nWeek 2:\nTue: rest\nThu: 5 km")
    assert p["start"] is None and [len(w) for w in p["weeks"]] == [2, 1]
    assert plan.read("Week 1\nTue: 5 km", start=date(2027, 1, 6))["start"] == "2027-01-04"
    for bad in ("hello", "Week 1", "a\tb\n1\t2"):
        with pytest.raises(ValueError):
            plan.read(bad)


def test_about_how_far():
    far = [plan.distance(t, 360) for t in ("30'", "9–10 km, last 5 km @ half pace", "5×1 km @ 5:30 / 2' jog", "60' (~9 km)", "Sun Run 10K", "City half", "4×2 km @ 10K pace")]
    assert far == [5, 9.5, 5, 10, 10, 21.1, 8]


def test_ticks_come_from_runs_and_yours_wins():
    p = plan.read(TABLE, today=date(2026, 12, 27))
    done = [run("2027-01-05"), run("2027-01-10")]  # the Tuesday, and Saturday's a day late
    items = plan.ticked(p, {}, done)[:4]
    assert [i["done"] for i in items] == [False, True, False, True]
    assert plan.ticked(p, {items[1]["key"]: False, items[0]["key"]: True}, done)[0]["done"] is True
    assert plan.ticked(p, {items[1]["key"]: False}, done)[1]["done"] is False
    v = plan.view(p, {}, done, today=date(2027, 1, 10))
    assert (v["title"], v["sub"], v["dates"], v["at"]) == ("Week 1 of 3", "Sun Run 10K in 2 weeks", "4 to 10 January", 0.5)
    assert v["days"][1]["items"][0]["sub"] == "5.0 km, ticked from Strava"
    assert plan.view(p, {}, [], today=date(2026, 12, 27))["sub"] == "Starts in 8 days"
    assert plan.view(p, {}, [], today=date(2027, 2, 27))["title"] == "Plan finished"
    assert plan.progress(p, {}, done, today=date(2027, 1, 10))["done"] == 2


def test_the_plan_in_the_app(web):
    assert web.get("/api/plan").json() == {"none": True}
    assert web.post("/api/plan/check", json={"text": TABLE}).json()["runs"] == 9
    assert web.post("/api/plan", json={"text": "Week 1\nTue: 5 km"}).status_code == 400  # no start
    web.post("/api/plan", json={"text": TABLE + "\n", "start": None})
    item = web.get("/api/plan?week=1").json()["days"][1]["items"][0]
    assert item["timer"] and not item["done"]
    sid = web.post("/api/plan/timer", json={"key": item["key"]}).json()["id"]
    assert web.post("/api/plan/timer", json={"key": item["key"]}).json()["id"] == sid  # not a new one each time
    assert web.get(f"/api/sessions/{sid}/go").json()["seconds"] == 38 * 60
    web.post("/api/plan/tick", json={"key": item["key"], "done": True})
    web.post("/api/plan", json={"text": TABLE})  # ticks survive putting the plan in again
    assert web.get("/api/plan?week=1").json()["days"][1]["items"][0]["done"]
    assert web.post("/api/plan/tick", json={"key": "nope", "done": True}).status_code == 400
    assert web.get("/api/progress").json()["plan"]
