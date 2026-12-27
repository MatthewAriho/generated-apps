"""Analytics tests for the Letters PWA.

EVENTS_PATH is redirected to a temp file for every test by the autouse
fixture in conftest.py.
"""
import json
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


# ---- fixtures -----------------------------------------------------------
@pytest.fixture
def adb(tmp_path, monkeypatch):
    """Viewer gate open, admin unlocked. Mirrors the `client` fixture."""
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(main, "VIEW_KEY", "")
    monkeypatch.setattr(main, "ADMIN_KEY", "adminpass")
    main._attempts.clear()
    c = TestClient(main.app)
    c.post("/api/unlock", json={"role": "admin", "passphrase": "adminpass"})
    # That unlock logged an auth_ok. Drop it: fixture setup must not show up
    # in tests that assert on absolute event counts.
    if os.path.exists(main.EVENTS_PATH):
        os.remove(main.EVENTS_PATH)
    return c


@pytest.fixture
def locked_adb(tmp_path, monkeypatch):
    """Both gates up, nothing unlocked. Mirrors the `locked` fixture."""
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(main, "VIEW_KEY", "openthedoor")
    monkeypatch.setattr(main, "ADMIN_KEY", "adminpass")
    main._attempts.clear()
    return TestClient(main.app)


def rows(name=None):
    """Every recorded event, optionally filtered by name."""
    out = main._read_events()
    return [r for r in out if name is None or r.get("name") == name]


def batch(events, run="testrun0001"):
    return {"run": run, "events": events}


# ---- ingest bounds ------------------------------------------------------
def test_unknown_event_name_rejected(adb):
    r = adb.post("/api/track", json=batch([{"name": "exfiltrate"}]))
    assert r.status_code == 422
    assert rows() == []


def test_server_only_event_cannot_be_forged(adb):
    """A client must not be able to write an auth record.

    Root cause this guards: CLIENT_EVENTS and SERVER_EVENTS are separate sets
    and /api/track accepts only the former. Merging them would let anyone POST
    name="auth_ok" and fabricate an unlock that never happened — the one part
    of this log worth lying about.
    """
    for forged in ("auth_ok", "auth_fail", "auth_wall", "page_open",
                   "letters_delivered", "lock"):
        r = adb.post("/api/track", json=batch([{"name": forged}]))
        assert r.status_code == 422, forged
    assert rows() == []


def test_batch_size_bounded(adb):
    evs = [{"name": "leave"}] * (main.MAX_TRACK_EVENTS + 1)
    assert adb.post("/api/track", json=batch(evs)).status_code == 422
    assert rows() == []


def test_oversized_body_rejected(adb):
    """A public write endpoint must not accept an unbounded body.

    Same reasoning as MAX_MESSAGE_CHARS in main.py: this route is reachable
    from the Funnel URL, so every dimension it can grow in is capped.

    Root cause this pins: the cap was first written as a route dependency
    (Depends(_bound_body)), which silently did nothing. FastAPI reads and
    validates the request body BEFORE it solves dependencies, so a huge body
    was already consumed — and answered 422 for malformed JSON — before the
    guard ran. If this starts returning 422 again, the check has been moved
    back into the dependency chain; it has to stay in `cap_track_body`
    middleware to run early enough to matter.
    """
    r = adb.post(
        "/api/track",
        content=b"x" * (main.MAX_TRACK_BYTES + 100),
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413

    # A body under the cap still reaches validation normally.
    r = adb.post("/api/track", content=b"not json",
                 headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_props_bounded(adb):
    too_many = {"k%d" % i: i for i in range(main.MAX_PROP_KEYS + 1)}
    assert adb.post("/api/track", json=batch(
        [{"name": "boot", "props": too_many}])).status_code == 422

    long_val = {"ua": "x" * (main.MAX_PROP_STR + 1)}
    assert adb.post("/api/track", json=batch(
        [{"name": "boot", "props": long_val}])).status_code == 422

    nested = {"nested": {"a": 1}}
    assert adb.post("/api/track", json=batch(
        [{"name": "boot", "props": nested}])).status_code == 422
    assert rows() == []


def test_extra_fields_rejected(adb):
    assert adb.post("/api/track", json=batch(
        [{"name": "boot", "evil": 1}])).status_code == 422
    assert adb.post(
        "/api/track",
        json={"run": "testrun0001", "events": [{"name": "boot"}], "x": 1},
    ).status_code == 422


def test_bad_run_id_rejected(adb):
    for bad in ("short", "has spaces!!", "../../etc/passwd", "x" * 200):
        r = adb.post("/api/track", json=batch([{"name": "boot"}], run=bad))
        assert r.status_code == 422, bad


def test_bad_outcome_rejected(adb):
    r = adb.post("/api/track", json=batch(
        [{"name": "card_tap", "outcome": "teleported"}]))
    assert r.status_code == 422


def test_per_run_cap(adb, monkeypatch):
    monkeypatch.setattr(main, "MAX_EVENTS_PER_RUN", 30)
    stored = 0
    for _ in range(4):
        r = adb.post("/api/track", json=batch([{"name": "leave"}] * 10))
        # Always 200: a full run must never look like an error the client
        # would sit there retrying.
        assert r.status_code == 200
        stored += r.json()["stored"]
    assert stored == 30
    assert len(rows()) == 30


def test_file_rotation_keeps_the_newest(adb, monkeypatch):
    monkeypatch.setattr(main, "MAX_EVENTS_BYTES", 2000)
    for i in range(300):
        main._append([{"ts": float(i), "name": "leave", "seq": i}])
    recs = main._read_events()
    assert len(recs) < 300
    # The tail is what matters; rotation must not keep the stale half.
    assert recs[-1]["seq"] == 299


def test_ingest_rate_limited(adb, monkeypatch):
    monkeypatch.setattr(main, "TRACK_RATE_MAX", 3)
    for _ in range(3):
        assert adb.post("/api/track",
                        json=batch([{"name": "leave"}])).status_code == 200
    assert adb.post("/api/track",
                    json=batch([{"name": "leave"}])).status_code == 429


# ---- regressions --------------------------------------------------------
def test_ingest_does_not_consume_unlock_attempts(locked_adb, monkeypatch):
    """Analytics traffic must not burn the passphrase budget.

    Root cause: _attempts is the unlock allowance (8 per 15 min per IP). If
    /api/track shared that dict instead of its own _ingest, a crawler or a
    chatty client could exhaust it and lock the recipient out of her own
    letters. They are deliberately separate dicts with separate constants.
    """
    monkeypatch.setattr(main, "TRACK_RATE_MAX", 1000)
    for _ in range(50):
        locked_adb.post("/api/track", json=batch([{"name": "leave"}]))
    r = locked_adb.post("/api/unlock",
                        json={"role": "view", "passphrase": "openthedoor"})
    assert r.status_code == 200


def test_rate_limit_wall_is_a_distinct_event(locked_adb):
    """A 429 wall is not a failed guess and must not be logged as one.

    Root cause: the rate-limit check in api_unlock short-circuits BEFORE
    _key_for and before hmac.compare_digest. So a walled request never looks
    at the passphrase and carries no signal about whether it was right —
    counting it as auth_fail would inflate the failure count with requests
    that were never even evaluated.
    """
    for _ in range(main.MAX_ATTEMPTS):
        assert locked_adb.post(
            "/api/unlock",
            json={"role": "view", "passphrase": "nope"}).status_code == 401

    r = locked_adb.post("/api/unlock",
                        json={"role": "view", "passphrase": "nope"})
    assert r.status_code == 429

    assert len(rows("auth_fail")) == main.MAX_ATTEMPTS
    assert len(rows("auth_wall")) == 1

    # Even the CORRECT passphrase is walled, and that is also not a failure.
    r = locked_adb.post("/api/unlock",
                        json={"role": "view", "passphrase": "openthedoor"})
    assert r.status_code == 429
    assert len(rows("auth_fail")) == main.MAX_ATTEMPTS
    assert len(rows("auth_wall")) == 2


def test_lockout_behaviour_unchanged(locked_adb):
    """Adding analytics must not change who gets in.

    Root cause: the brief was explicitly "log it, do not change it". This pins
    the allowance at MAX_ATTEMPTS and pins the clear-on-success behaviour, so
    a future tweak to the logging cannot quietly alter the gate.
    """
    for i in range(main.MAX_ATTEMPTS):
        assert locked_adb.post(
            "/api/unlock",
            json={"role": "view", "passphrase": "x"}).status_code == 401, i
    assert locked_adb.post(
        "/api/unlock",
        json={"role": "view", "passphrase": "x"}).status_code == 429

    # The wall is a sliding window over an in-memory dict, so it is temporary
    # by construction. Nobody is ever blocked permanently.
    main._attempts.clear()
    assert locked_adb.post(
        "/api/unlock",
        json={"role": "view", "passphrase": "openthedoor"}).status_code == 200
    assert main._attempts.get("testclient", []) == []


def test_lock_does_not_clear_visitor_cookie(adb):
    """Locking must not reset who the visitor is.

    Root cause: /api/lock iterates COOKIE.values() and deletes every name in
    it. If VISITOR_COOKIE were added to that dict for tidiness, every lock
    would mint a new identity and "she came back a third time" would become
    unknowable. It is kept as a separate constant for exactly this reason.
    """
    adb.get("/api/auth")
    vis = adb.cookies.get(main.VISITOR_COOKIE)
    assert vis

    adb.post("/api/lock")
    assert adb.cookies.get(main.VISITOR_COOKIE) == vis
    assert main.VISITOR_COOKIE not in main.COOKIE.values()


def test_corrupt_log_does_not_take_the_app_down(adb):
    """A damaged event log must never break the letters.

    Root cause mirrors load_config()'s fallback: analytics is observation. A
    container killed mid-write leaves a truncated final line, and a reader
    that raised on it would turn a cosmetic problem into an outage on the one
    page that actually matters.
    """
    with open(main.EVENTS_PATH, "w") as fh:
        fh.write("not json\n")
        fh.write('{"name": "boot", "ts": 1.0}\n')
        fh.write('{"name": "truncated", "i":')      # killed mid-write

    assert adb.get("/").status_code == 200
    assert adb.get("/api/auth").status_code == 200
    assert adb.get("/api/letters").status_code == 200
    r = adb.post("/api/track", json=batch([{"name": "boot"}]))
    assert r.status_code == 200
    s = adb.get("/api/analytics/summary")
    assert s.status_code == 200
    assert s.json()["enabled"] is True


def test_unwritable_log_does_not_take_the_app_down(adb, monkeypatch):
    """A log path that cannot be written must degrade, not 500.

    Root cause: same contract as above, from the write side. _append swallows
    its errors and reports zero stored rather than propagating an OSError up
    through a request handler.
    """
    monkeypatch.setattr(main, "EVENTS_PATH", "/nonexistent-dir/events.jsonl")
    assert adb.get("/api/auth").status_code == 200
    assert adb.get("/api/letters").status_code == 200
    r = adb.post("/api/track", json=batch([{"name": "boot"}]))
    assert r.status_code == 200
    assert r.json()["stored"] == 0
    assert adb.get("/api/analytics/summary").status_code == 200


def test_admin_probe_not_counted_as_a_visit(adb):
    """Operator page loads must not drown out the real reader.

    Root cause: admin.html polls the same /api/auth route the reader app does.
    Without the ?s= discriminator, every dashboard refresh would land in the
    visit count and the operator would quickly be most of the dataset.
    """
    adb.get("/api/auth?s=admin")
    adb.get("/api/auth?s=admin")
    adb.get("/api/auth?s=app")

    s = adb.get("/api/analytics/summary").json()
    assert s["totals"]["page_opens"] == 1
    assert s["totals"]["admin_opens"] == 2


def test_unknown_surface_falls_back_to_app(adb):
    adb.get("/api/auth?s=../../evil")
    s = adb.get("/api/analytics/summary").json()
    assert s["totals"]["page_opens"] == 1
    assert s["totals"]["admin_opens"] == 0


def test_user_agent_is_escaped_in_admin_page():
    """UA is attacker-controlled and stored raw, then rendered in the admin page.

    Root cause: the privacy decision was to keep the full User-Agent, which
    means an arbitrary string reaches the dashboard. Every analytics field must
    go through esc() on the way into innerHTML; a bare concatenation here is
    stored XSS against the operator's own session.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    page = open(os.path.join(os.path.dirname(here),
                             "static", "admin.html")).read()
    assert "const esc = (s)" in page
    # The three places a UA can reach the DOM.
    assert 'class="ua">\' + esc(v.ua)' in page
    assert 'class="ua">\' + esc(r.ua)' in page
    assert "esc(bits.join" in page
    # Quotes too, since run ids land in a data- attribute.
    assert "'\"': \"&quot;\"" in page or '\'"\': "&quot;"' in page


def test_gitignore_covers_the_event_log():
    """The log must never be committed.

    Root cause: docker-compose bind-mounts ./:/app, so letters_events.jsonl is
    written straight into the repo directory alongside .env. The .gitignore
    entry is the only thing between full IP addresses and a public commit.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    ignore = open(os.path.join(os.path.dirname(here), ".gitignore")).read()
    assert "letters_events.jsonl" in ignore
    assert "letters_events.jsonl.tmp" in ignore


def test_absurd_reading_time_excluded_from_medians(adb):
    """A phone locking mid-letter must not define the median.

    Root cause: reading time is wall-clock between open and close. A tab left
    open overnight reports hours, and a single such sample would drag the
    median far past anything a human did. Values over SANE_READ_MS are kept in
    the run total but excluded from the statistic.
    """
    for i, ms in enumerate([9000, 11000, 5 * 60 * 60 * 1000]):
        adb.post("/api/track", json=batch(
            [{"name": "letter_close", "i": 0, "ms": ms}],
            run="run%08d" % i))
    s = adb.get("/api/analytics/summary").json()
    assert s["per_letter"]["0"]["median"] == 10000
    assert s["per_letter"]["0"]["n"] == 2
    assert s["excluded_reads"] == 1

    # Past the hard ceiling it is rejected outright instead.
    r = adb.post("/api/track", json=batch(
        [{"name": "letter_close", "i": 0, "ms": main.MAX_READ_MS + 1}]))
    assert r.status_code == 422


def test_hostile_props_never_reach_the_dashboard_as_strings(adb):
    """props are validated as scalars, not as numbers.

    Root cause: TrackEvent.props accepts any scalar, so a client can send
    {"dodge_target": "<img src=x onerror=...>"}. _as_int coerces everything
    derived from props, so a string can never land in a numeric dashboard
    field — belt to the admin page's esc() braces.
    """
    xss = '<img src=x onerror="alert(1)">'
    adb.post("/api/track", json=batch([
        {"name": "deck_built", "props": {"n": xss, "dodge_target": xss}},
        {"name": "card_tap", "i": 2, "outcome": "dodge",
         "props": {"dodges_done": xss, "dodge_target": xss, "via": xss}},
    ]))
    run = adb.get("/api/analytics/runs").json()["runs"][0]
    assert run["letters_total"] is None
    assert run["dodge_target"] is None
    assert run["dodges_done"] == 0
    s = adb.get("/api/analytics/summary").json()
    assert s["dodge_via"] == {"?": 1}


# ---- capture ------------------------------------------------------------
def test_locked_visit_still_records_the_arrival(locked_adb):
    """The whole point of instrumenting the unauthenticated boot probe."""
    locked_adb.get("/api/auth?s=app")
    recs = rows("page_open")
    assert len(recs) == 1
    assert recs[0]["src"] == "server"
    assert recs[0]["props"]["view_unlocked"] is False
    assert recs[0]["ip"]
    assert recs[0]["vis"]


def test_letters_delivered_recorded(adb):
    adb.get("/api/letters")
    recs = rows("letters_delivered")
    assert len(recs) == 1
    assert recs[0]["props"]["n"] == 5
    assert recs[0]["props"]["theme"] == "love"


def test_auth_ok_recorded(locked_adb):
    locked_adb.post("/api/unlock",
                    json={"role": "view", "passphrase": "openthedoor"})
    assert len(rows("auth_ok")) == 1
    assert rows("auth_ok")[0]["props"]["role"] == "view"


def test_visitor_cookie_is_stable(adb):
    adb.get("/")
    first = adb.cookies.get(main.VISITOR_COOKIE)
    assert first and main._VISITOR_RE.match(first)
    adb.get("/")
    adb.get("/api/auth")
    assert adb.cookies.get(main.VISITOR_COOKIE) == first


def test_two_runs_one_visitor(adb):
    adb.get("/api/auth")
    for i in range(2):
        adb.post("/api/track", json=batch([
            {"name": "deck_built", "props": {"n": 5, "dodge_target": 3}},
        ], run="run%08d" % i))
    s = adb.get("/api/analytics/summary").json()
    assert s["totals"]["runs"] == 2
    assert s["totals"]["visitors"] == 1
    assert s["visitors"][0]["run_count"] == 2


def test_forged_visitor_cookie_replaced(adb):
    # Read Set-Cookie off the response rather than the jar: the forged value
    # is still in the jar too, and httpx raises CookieConflict on a dupe name.
    r = adb.get("/api/auth",
                headers={"Cookie": "%s=%s" % (main.VISITOR_COOKIE, "x" * 4000)})
    assert main.VISITOR_COOKIE in r.headers.get("set-cookie", "")
    fresh = r.cookies.get(main.VISITOR_COOKIE)
    assert fresh and fresh != "x" * 4000
    assert main._VISITOR_RE.match(fresh)
    for rec in rows():
        assert rec["vis"] is None or main._VISITOR_RE.match(rec["vis"])


def test_reading_time_from_paired_events(adb):
    adb.post("/api/track", json=batch([
        {"name": "letter_open", "i": 0},
        {"name": "letter_close", "i": 0, "ms": 9000},
    ], run="runaaaa0001"))
    s = adb.get("/api/analytics/summary").json()
    assert s["per_letter"]["0"]["median"] == 9000

    adb.post("/api/track", json=batch([
        {"name": "letter_open", "i": 0},
        {"name": "letter_close", "i": 0, "ms": 11000},
    ], run="runbbbb0002"))
    s = adb.get("/api/analytics/summary").json()
    assert s["per_letter"]["0"]["median"] == 10000


def test_stop_point_derived_without_a_leave_event(adb):
    """iOS Safari drops pagehide, so the stop point cannot depend on `leave`."""
    adb.post("/api/track", json=batch([
        {"name": "deck_built", "props": {"n": 5, "dodge_target": 3}},
        {"name": "letter_open", "i": 0},
        {"name": "letter_close", "i": 0, "ms": 5000},
        {"name": "letter_open", "i": 1},
    ], run="runcccc0003"))
    s = adb.get("/api/analytics/summary").json()
    assert s["stop_points"] == {"after_2": 1}
    assert s["recent_runs"][0]["stopped_on"] == 2
    assert s["recent_runs"][0]["finished"] is False


def test_finished_run_counts_as_finished(adb):
    adb.post("/api/track", json=batch([
        {"name": "deck_built", "props": {"n": 2, "dodge_target": 3}},
        {"name": "letter_open", "i": 1},
        {"name": "finished", "props": {"total": 2}},
    ], run="runddd00004"))
    s = adb.get("/api/analytics/summary").json()
    assert s["stop_points"] == {"finished": 1}
    assert s["totals"]["finish_rate"] == 1.0


def test_hover_dodges_are_counted(adb):
    """A desktop dodge never passes through onCardTap, so `via` must survive."""
    adb.post("/api/track", json=batch([
        {"name": "card_tap", "i": 2, "outcome": "dodge",
         "props": {"dodges_done": 1, "dodge_target": 4, "via": "hover"}},
        {"name": "card_tap", "i": 2, "outcome": "dodge",
         "props": {"dodges_done": 2, "dodge_target": 4, "via": "tap"}},
    ], run="runeee00005"))
    s = adb.get("/api/analytics/summary").json()
    assert s["dodge_via"] == {"hover": 1, "tap": 1}
    assert s["tap_outcomes"]["dodge"] == 2
    assert s["recent_runs"][0]["dodges_done"] == 2
    assert s["recent_runs"][0]["dodge_target"] == 4


def test_replay_stays_one_run(adb):
    adb.post("/api/track", json=batch([
        {"name": "deck_built", "props": {"n": 2}},
        {"name": "finished"},
        {"name": "replay", "props": {"at": 2}},
        {"name": "letter_open", "i": 0},
    ], run="runfff00006"))
    s = adb.get("/api/analytics/summary").json()
    assert s["totals"]["runs"] == 1
    assert s["recent_runs"][0]["replays"] == 1


def test_run_timeline(adb):
    adb.post("/api/track", json=batch([
        {"name": "boot", "props": {"locked": False}},
        {"name": "letter_open", "i": 0},
    ], run="runggg00007"))
    r = adb.get("/api/analytics/run/runggg00007")
    assert r.status_code == 200
    out = r.json()
    assert [e["name"] for e in out["events"]] == ["boot", "letter_open"]
    assert out["run"]["run_id"] == "runggg00007"

    assert adb.get("/api/analytics/run/runzzz99999").status_code == 404
    assert adb.get("/api/analytics/run/bad id!").status_code == 404


# ---- gating -------------------------------------------------------------
def test_track_requires_view(locked_adb):
    r = locked_adb.post("/api/track", json=batch([{"name": "boot"}]))
    assert r.status_code == 401


def test_analytics_endpoints_are_admin_gated(locked_adb):
    for path in ("/api/analytics/summary", "/api/analytics/runs",
                 "/api/analytics/run/runggg00007"):
        assert locked_adb.get(path).status_code == 401, path
    assert locked_adb.post("/api/analytics/reset",
                           json={"confirm": "delete"}).status_code == 401


def test_analytics_disabled_when_admin_key_unset(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(main, "ADMIN_KEY", "")
    c = TestClient(main.app)
    assert c.get("/api/analytics/summary").status_code == 503


def test_kill_switch_disables_all_writes(adb, monkeypatch, tmp_path):
    path = str(tmp_path / "off.jsonl")
    monkeypatch.setattr(main, "EVENTS_PATH", path)
    monkeypatch.setattr(main, "ANALYTICS_ENABLED", False)

    adb.get("/api/auth")
    adb.get("/api/letters")
    r = adb.post("/api/track", json=batch([{"name": "boot"}]))
    assert r.status_code == 200
    assert r.json()["stored"] == 0
    # No file at all: "off" must mean nothing is written, not written-and-hidden.
    assert not os.path.exists(path)
    assert adb.get("/api/analytics/summary").json() == {"enabled": False}


def test_reset_requires_confirm(adb):
    adb.post("/api/track", json=batch([{"name": "boot"}]))
    assert len(rows()) == 1

    assert adb.post("/api/analytics/reset", json={}).status_code == 422
    assert adb.post("/api/analytics/reset",
                    json={"confirm": "yes"}).status_code == 422
    assert len(rows()) == 1

    assert adb.post("/api/analytics/reset",
                    json={"confirm": "delete"}).status_code == 200
    assert rows() == []
    assert not os.path.exists(main.EVENTS_PATH)


def test_runs_pagination_is_bounded(adb):
    for i in range(5):
        adb.post("/api/track", json=batch(
            [{"name": "deck_built", "props": {"n": 5}}], run="run%08d" % i))
    out = adb.get("/api/analytics/runs?limit=2&offset=1").json()
    assert out["total"] == 5
    assert len(out["runs"]) == 2
    # A hostile limit must be clamped, not honoured.
    assert len(adb.get("/api/analytics/runs?limit=99999").json()["runs"]) == 5
    assert adb.get("/api/analytics/runs?limit=-5").json()["runs"]


# ---- the existing suite must still pass alongside this ------------------
def test_letters_still_work_with_analytics_on(adb):
    """Smoke test: instrumentation must not change the payload."""
    out = adb.get("/api/letters").json()
    assert len(out["letters"]) == 5
    assert out["title"] == "With Love"
    assert out["dodger_index"] == 3
