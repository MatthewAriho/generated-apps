"""Timed-release, likes and favourites.

The leak tests are the important ones here: the whole feature is pointless if
a locked letter's text is reachable.
"""
import json
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402

HOUR = 3600.0

# Ten numbered, obviously-distinct bodies so a leak is unmistakable.
LETTERS = ["SECRET-BODY-%02d unique marker text" % i for i in range(10)]


@pytest.fixture
def drip(tmp_path, monkeypatch):
    """Viewer gate open, admin unlocked, 10 dictated letters, drip on."""
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(main, "STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setattr(main, "VIEW_KEY", "")
    monkeypatch.setattr(main, "ADMIN_KEY", "adminpass")
    main._attempts.clear()
    c = TestClient(main.app)
    c.post("/api/unlock", json={"role": "admin", "passphrase": "adminpass"})
    c.put("/api/config", json={
        "theme": "love", "num_letters": 10, "distribution": "dictated",
        "letters": LETTERS, "drip_enabled": True, "unlock_hours": 24.0,
        "per_period": 1,
    })
    # One reader request so the visitor cookie exists: /api/config and
    # /api/unlock are admin routes and never mint one.
    c.get("/api/letters")
    if os.path.exists(main.EVENTS_PATH):
        os.remove(main.EVENTS_PATH)
    return c


def set_anchor(vid, when):
    """Backdate a visitor's anchor to simulate days passing."""
    assert vid, "no visitor cookie — update_visitor would silently no-op"
    main.update_visitor(vid, lambda e: e.update({"anchor": when}))


def vid_of(client):
    vid = client.cookies.get(main.VISITOR_COOKIE)
    assert vid, "no visitor cookie on this client"
    return vid


# ---- the leak tests -----------------------------------------------------
def test_locked_letter_text_is_never_sent(drip):
    """A locked letter's body must not appear anywhere in the payload.

    Root cause this guards: /api/letters used to return every letter in full,
    and the drip was added on top. If the gate lived in the client, all ten
    bodies would sit in the JSON on day one and `curl` or devtools would read
    the ending immediately. present_reader nulls locked bodies server-side.
    """
    out = drip.get("/api/letters").json()
    assert out["total"] == 10
    assert out["unlocked"] == 1

    raw = json.dumps(out)
    assert "SECRET-BODY-00" in raw                 # today's letter is present
    for i in range(1, 10):
        assert "SECRET-BODY-%02d" % i not in raw, i

    assert out["letters"][0]["text"] == LETTERS[0]
    for i in range(1, 10):
        assert out["letters"][i]["text"] is None, i
        assert out["letters"][i]["locked"] is True, i


def test_no_endpoint_leaks_locked_text_to_a_viewer(drip, tmp_path, monkeypatch):
    """Sweep every viewer-reachable route for the locked bodies."""
    monkeypatch.setattr(main, "VIEW_KEY", "openthedoor")
    viewer = TestClient(main.app)
    viewer.post("/api/unlock",
                json={"role": "view", "passphrase": "openthedoor"})

    leaked = []
    for path in ("/api/letters", "/api/auth", "/api/health", "/", "/sw.js",
                 "/manifest.json", "/admin"):
        body = viewer.get(path).text
        for i in range(1, 10):
            if "SECRET-BODY-%02d" % i in body:
                leaked.append((path, i))
    assert leaked == []


def test_admin_routes_still_show_everything(drip):
    """The operator must keep seeing the whole thing, drip or not."""
    cfg = drip.get("/api/config").json()
    assert cfg["letters"] == LETTERS
    prev = drip.post("/api/preview", json={
        "theme": "love", "num_letters": 10, "distribution": "dictated",
        "letters": LETTERS}).json()
    assert prev["letters"] == LETTERS


# ---- unlock progression -------------------------------------------------
def test_letters_unlock_one_per_period(drip):
    vid = vid_of(drip)
    for days, expected in [(0, 1), (1, 2), (2, 3), (5, 6), (9, 10), (40, 10)]:
        set_anchor(vid, time.time() - days * 24 * HOUR)
        out = drip.get("/api/letters").json()
        assert out["unlocked"] == expected, days
        texts = [l["text"] for l in out["letters"] if l["text"] is not None]
        assert len(texts) == expected
        assert texts == LETTERS[:expected]


def test_countdown_is_served_and_stops_at_the_end(drip):
    vid = vid_of(drip)
    out = drip.get("/api/letters").json()
    assert out["next_unlock_at"] is not None
    assert out["next_unlock_at"] > out["server_now"]
    assert out["all_unlocked"] is False

    set_anchor(vid, time.time() - 9 * 24 * HOUR)
    out = drip.get("/api/letters").json()
    assert out["all_unlocked"] is True
    assert out["next_unlock_at"] is None


def test_moving_the_device_clock_unlocks_nothing(drip):
    """The gate is server-side, so a client's idea of 'now' is irrelevant.

    Root cause: a countdown rendered from Date.now() is trivially bypassed by
    changing the phone clock. Only the server decides what is unlocked, and it
    never reads a client-supplied timestamp.
    """
    future = int(time.time() + 60 * 24 * HOUR)
    out = drip.get("/api/letters", headers={
        "X-Client-Now": str(future),
        "Date": "Mon, 01 Jan 2040 00:00:00 GMT",
    }).json()
    assert out["unlocked"] == 1
    assert "SECRET-BODY-05" not in json.dumps(out)


def test_drip_disabled_opens_everything(drip):
    drip.put("/api/config", json={
        "theme": "love", "num_letters": 10, "distribution": "dictated",
        "letters": LETTERS, "drip_enabled": False})
    out = drip.get("/api/letters").json()
    assert out["unlocked"] == 10
    assert out["drip"] is False
    assert out["next_unlock_at"] is None
    assert [l["text"] for l in out["letters"]] == LETTERS


def test_opened_letters_stay_unlocked_on_reopen(drip):
    """"When a letter is open and the page is reopened, all available letters
    stay unlocked." Unlocking is a function of elapsed time, never of what she
    did last visit, so re-fetching can only ever reveal more.
    """
    vid = vid_of(drip)
    set_anchor(vid, time.time() - 3 * 24 * HOUR)
    first = drip.get("/api/letters").json()["unlocked"]
    for _ in range(3):
        again = drip.get("/api/letters").json()["unlocked"]
        assert again == first == 4


# ---- unlock animation ---------------------------------------------------
def test_newly_unlocked_fires_once_then_stops(drip):
    """The unlock animation must not replay on every page load.

    Root cause: "which letters are new to her" cannot be derived from which
    she has opened — she may never open one. It needs its own acknowledged
    set, which /api/seen maintains.
    """
    vid = vid_of(drip)
    out = drip.get("/api/letters").json()
    assert out["newly_unlocked"] == [0]

    # Still pending until acknowledged.
    assert drip.get("/api/letters").json()["newly_unlocked"] == [0]

    drip.post("/api/seen", json={"seen": [0]})
    assert drip.get("/api/letters").json()["newly_unlocked"] == []

    # A day later, exactly the new one is announced.
    set_anchor(vid, time.time() - 1 * 24 * HOUR)
    assert drip.get("/api/letters").json()["newly_unlocked"] == [1]
    drip.post("/api/seen", json={"seen": [1]})
    assert drip.get("/api/letters").json()["newly_unlocked"] == []


def test_cannot_acknowledge_a_locked_letter(drip):
    """Otherwise a client could pre-ack every index and kill the animation."""
    drip.post("/api/seen", json={"seen": list(range(10))})
    out = drip.get("/api/letters").json()
    assert out["newly_unlocked"] == []          # index 0 was legitimately acked
    vid = vid_of(drip)
    set_anchor(vid, time.time() - 24 * HOUR)
    # Index 1 was locked when acked, so it must still animate now.
    assert drip.get("/api/letters").json()["newly_unlocked"] == [1]


# ---- reactions ----------------------------------------------------------
def test_like_and_favorite_are_separate(drip):
    r = drip.post("/api/react", json={"i": 0, "kind": "like", "on": True})
    assert r.status_code == 200
    assert r.json()["likes"] == [0]
    assert r.json()["favorites"] == []

    r = drip.post("/api/react", json={"i": 0, "kind": "favorite", "on": True})
    assert r.json()["likes"] == [0]
    assert r.json()["favorites"] == [0]

    out = drip.get("/api/letters").json()
    assert out["letters"][0]["liked"] is True
    assert out["letters"][0]["favorite"] is True


def test_reactions_toggle_off(drip):
    drip.post("/api/react", json={"i": 0, "kind": "favorite", "on": True})
    r = drip.post("/api/react", json={"i": 0, "kind": "favorite", "on": False})
    assert r.json()["favorites"] == []
    assert drip.get("/api/letters").json()["letters"][0]["favorite"] is False


def test_cannot_react_to_a_locked_letter(drip):
    """Hearting letter 9 on day 1 would confirm it exists and is reachable."""
    r = drip.post("/api/react", json={"i": 9, "kind": "favorite", "on": True})
    assert r.status_code == 403
    assert drip.get("/api/letters").json()["letters"][9]["favorite"] is False


def test_reaction_validation(drip):
    assert drip.post("/api/react",
                     json={"i": 0, "kind": "shrug"}).status_code == 422
    assert drip.post("/api/react",
                     json={"i": -1, "kind": "like"}).status_code == 422
    assert drip.post("/api/react",
                     json={"i": 99, "kind": "like"}).status_code == 422
    assert drip.post("/api/react", json={"i": 0, "kind": "like",
                                         "x": 1}).status_code == 422


def test_favorites_survive_a_new_client_with_the_same_cookie(drip):
    """Favourites are tied to the cookie, not the connection or the IP."""
    drip.post("/api/react", json={"i": 0, "kind": "favorite", "on": True})
    vid = vid_of(drip)

    fresh = TestClient(main.app)
    fresh.cookies.set(main.VISITOR_COOKIE, vid)
    out = fresh.get("/api/letters").json()
    assert out["letters"][0]["favorite"] is True


def test_reactions_are_per_visitor(drip):
    drip.post("/api/react", json={"i": 0, "kind": "like", "on": True})
    other = TestClient(main.app)
    out = other.get("/api/letters").json()
    assert out["letters"][0]["liked"] is False


# ---- state store --------------------------------------------------------
def test_anchor_is_set_once_and_persists(drip):
    vid = vid_of(drip)
    a1 = main.visitor_state(vid)["anchor"]
    time.sleep(0.01)
    drip.get("/api/letters")
    assert main.visitor_state(vid)["anchor"] == a1


def test_corrupt_state_file_does_not_break_the_app(drip):
    """Same contract as load_config: a damaged file degrades, never 500s."""
    with open(main.STATE_PATH, "w") as fh:
        fh.write("{ this is not json")
    assert drip.get("/api/letters").status_code == 200
    assert drip.get("/").status_code == 200
    assert drip.post("/api/react",
                     json={"i": 0, "kind": "like"}).status_code == 200


def test_state_file_is_written_atomically(drip):
    drip.post("/api/react", json={"i": 0, "kind": "like", "on": True})
    assert not os.path.exists(main.STATE_PATH + ".tmp")
    assert json.load(open(main.STATE_PATH))


def test_visitors_are_evicted_past_the_cap(drip, monkeypatch):
    """A public Funnel URL must not grow this file without bound."""
    monkeypatch.setattr(main, "MAX_VISITORS", 5)
    now = time.time()
    state = {"v%03d" % i: {"anchor": now, "seen": [], "read": [], "likes": [],
                           "favs": [], "last": now + i} for i in range(20)}
    main._write_state(state)
    kept = main._read_state()
    assert len(kept) == 5
    # With nothing to distinguish them, the most recently seen survive.
    assert set(kept) == {"v%03d" % i for i in range(15, 20)}


def test_a_real_reader_is_not_evicted_by_drive_by_traffic(drip, monkeypatch):
    """Bot traffic must not be able to wipe her place in the letters.

    Root cause: every cookie-less request mints a state entry, so anything
    crawling the public Funnel URL manufactures them in bulk. Evicting purely
    by recency meant a burst of such hits could push out the one reader who
    matters — resetting her drip to day one and dropping her favourites.
    Entries with progress are now retained ahead of empty ones.
    """
    monkeypatch.setattr(main, "MAX_VISITORS", 5)
    now = time.time()
    state = {
        # Her: real progress, but she last visited a while ago.
        "hers": {"anchor": now - 5 * 24 * HOUR, "seen": [0, 1], "read": [0, 1],
                 "likes": [0], "favs": [1], "last": now - 3 * 24 * HOUR},
    }
    # 40 fresh, empty drive-by entries, all more recent than her visit.
    for i in range(40):
        state["bot%03d" % i] = {"anchor": now, "seen": [], "read": [],
                                "likes": [], "favs": [], "last": now + i}
    main._write_state(state)

    kept = main._read_state()
    assert len(kept) == 5
    assert "hers" in kept, "the real reader was evicted by bot traffic"
    assert kept["hers"]["favs"] == [1]
    assert kept["hers"]["read"] == [0, 1]


def test_gitignore_covers_the_state_file():
    """Her progress and favourites must never be committed.

    Root cause: docker-compose bind-mounts ./:/app, so letters_state.json is
    written into the repo directory next to .env, same as the event log.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    ignore = open(os.path.join(os.path.dirname(here), ".gitignore")).read()
    assert "letters_state.json" in ignore
    assert "letters_state.json.tmp" in ignore


def test_old_config_without_drip_fields_still_loads(drip, tmp_path):
    """A config saved before this feature must pick up the defaults.

    Root cause: the live letters_config.json predates drip_enabled entirely.
    If load_config choked on the missing keys, or defaulted drip to off, the
    feature would silently not apply to the one config that matters.
    """
    legacy = {"num_letters": 10, "theme": "sorry", "distribution": "even",
              "message": "One. Two. Three. Four. Five. Six. Seven. Eight."}
    with open(main.CONFIG_PATH, "w") as fh:
        json.dump(legacy, fh)

    cfg = main.load_config()
    assert cfg.drip_enabled is True
    assert cfg.unlock_hours == 24.0
    assert cfg.per_period == 1

    out = drip.get("/api/letters").json()
    assert out["total"] == 10
    assert out["unlocked"] == 1
    assert out["drip"] is True


def test_state_rejects_out_of_range_indices(drip):
    main.update_visitor(vid_of(drip),
                        lambda e: e["likes"].extend([-5, 0, 999, 3]))
    assert main.visitor_state(vid_of(drip))["likes"] == [0, 3]


# ---- gating -------------------------------------------------------------
def test_drip_endpoints_require_view(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(main, "STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setattr(main, "VIEW_KEY", "openthedoor")
    monkeypatch.setattr(main, "ADMIN_KEY", "adminpass")
    main._attempts.clear()
    c = TestClient(main.app)
    assert c.post("/api/react",
                  json={"i": 0, "kind": "like"}).status_code == 401
    assert c.post("/api/seen", json={"seen": [0]}).status_code == 401


def test_config_accepts_and_persists_drip_settings(drip):
    drip.put("/api/config", json={
        "theme": "love", "num_letters": 10, "distribution": "dictated",
        "letters": LETTERS, "drip_enabled": True, "unlock_hours": 0.001,
        "per_period": 2})
    cfg = drip.get("/api/config").json()
    assert cfg["unlock_hours"] == 0.001
    assert cfg["per_period"] == 2
    assert cfg["drip_enabled"] is True


# ---- resume position ----------------------------------------------------
def test_resume_skips_what_she_already_read(drip):
    """Reopening on day 4 must not march her back through letters 1-3.

    Root cause: `current` lives in the browser and resets to 0 on reload. With
    everything available at once that was harmless — she was mid-sitting. With
    a drip spanning days, every visit started her at letter 1 and forced her
    to re-walk the deck. The server now tracks which letters were opened and
    returns where to resume.
    """
    vid = vid_of(drip)
    set_anchor(vid, time.time() - 3 * 24 * HOUR)
    assert drip.get("/api/letters").json()["unlocked"] == 4

    for i in range(3):
        assert drip.post("/api/read", json={"i": i}).status_code == 200

    out = drip.get("/api/letters").json()
    assert out["resume"] == 3
    assert out["read_count"] == 3
    assert [l["read"] for l in out["letters"][:5]] == \
        [True, True, True, False, False]


def test_resume_points_past_the_end_when_caught_up(drip):
    """Caught up but not finished: nothing openable, countdown instead."""
    drip.post("/api/read", json={"i": 0})
    out = drip.get("/api/letters").json()
    assert out["resume"] == 1
    assert out["unlocked"] == 1
    assert out["all_unlocked"] is False
    assert out["next_unlock_at"] is not None


def test_cannot_mark_a_locked_letter_read(drip):
    assert drip.post("/api/read", json={"i": 5}).status_code == 403
    assert drip.get("/api/letters").json()["read_count"] == 0


def test_read_is_idempotent(drip):
    for _ in range(3):
        drip.post("/api/read", json={"i": 0})
    assert main.visitor_state(vid_of(drip))["read"] == [0]


def test_archive_after_the_finale(drip):
    """Once everything is released and read, all of it stays readable."""
    vid = vid_of(drip)
    set_anchor(vid, time.time() - 9 * 24 * HOUR)
    for i in range(10):
        drip.post("/api/read", json={"i": i})
    out = drip.get("/api/letters").json()
    assert out["all_unlocked"] is True
    assert out["read_count"] == 10
    assert out["resume"] == 10
    assert all(l["text"] for l in out["letters"])


# ---- favourites payload -------------------------------------------------
def test_favorites_list_is_served(drip):
    vid = vid_of(drip)
    set_anchor(vid, time.time() - 3 * 24 * HOUR)
    drip.post("/api/react", json={"i": 0, "kind": "favorite", "on": True})
    drip.post("/api/react", json={"i": 2, "kind": "favorite", "on": True})
    assert drip.get("/api/letters").json()["favorites"] == [0, 2]


# ---- admin readers view -------------------------------------------------
def test_readers_endpoint_reports_progress(drip):
    vid = vid_of(drip)
    set_anchor(vid, time.time() - 2 * 24 * HOUR)
    drip.post("/api/read", json={"i": 0})
    drip.post("/api/react", json={"i": 0, "kind": "like", "on": True})
    drip.post("/api/react", json={"i": 1, "kind": "favorite", "on": True})

    out = drip.get("/api/analytics/readers").json()
    assert out["total"] == 10
    assert out["drip"] is True
    me = [r for r in out["readers"] if r["visitor"] == vid][0]
    assert me["unlocked"] == 3
    assert me["read"] == [0]
    assert me["likes"] == [0]
    assert me["favs"] == [1]

    per = {p["i"]: p for p in out["per_letter"]}
    assert per[0]["likes"] == 1
    assert per[1]["favorites"] == 1
    assert per[5]["likes"] == 0


def test_readers_endpoint_is_admin_gated(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(main, "STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setattr(main, "VIEW_KEY", "openthedoor")
    monkeypatch.setattr(main, "ADMIN_KEY", "adminpass")
    main._attempts.clear()
    c = TestClient(main.app)
    assert c.get("/api/analytics/readers").status_code == 401
    assert c.post("/api/analytics/readers/reset",
                  json={"confirm": "delete"}).status_code == 401


def test_restarting_a_reader_resets_her_to_day_one(drip):
    """The practical escape hatch after testing with a short interval."""
    vid = vid_of(drip)
    set_anchor(vid, time.time() - 5 * 24 * HOUR)
    drip.post("/api/read", json={"i": 0})
    assert drip.get("/api/letters").json()["unlocked"] == 6

    r = drip.post("/api/analytics/readers/reset",
                  json={"visitor": vid, "confirm": "delete"})
    assert r.status_code == 200
    out = drip.get("/api/letters").json()
    assert out["unlocked"] == 1
    assert out["read_count"] == 0


def test_reader_reset_requires_confirm(drip):
    assert drip.post("/api/analytics/readers/reset",
                     json={"visitor": "x"}).status_code == 422
    assert drip.post("/api/analytics/readers/reset",
                     json={"visitor": "x", "confirm": "yes"}).status_code == 422


# ---- client event names -------------------------------------------------
def test_new_client_events_are_accepted(drip):
    """The drip UI emits these; an unregistered name would 422 silently."""
    for name in ("day_done", "unlock_shown", "favs_shown", "react_tap"):
        r = drip.post("/api/track",
                      json={"run": "dripevents1", "events": [{"name": name}]})
        assert r.status_code == 200, name
        assert r.json()["stored"] == 1, name

    r = drip.post("/api/track", json={
        "run": "dripevents2",
        "events": [{"name": "card_tap", "i": 4, "outcome": "sealed"}]})
    assert r.status_code == 200
    assert r.json()["stored"] == 1


def test_client_still_cannot_forge_the_react_record(drip):
    """`react` is the server-side name; a client claiming it must be refused."""
    r = drip.post("/api/track",
                  json={"run": "dripevents3", "events": [{"name": "react"}]})
    assert r.status_code == 422


def test_unlock_hours_bounds(drip):
    base = {"theme": "love", "num_letters": 10, "distribution": "dictated",
            "letters": LETTERS}
    assert drip.put("/api/config",
                    json={**base, "unlock_hours": 0}).status_code == 422
    assert drip.put("/api/config",
                    json={**base, "unlock_hours": -5}).status_code == 422
    assert drip.put("/api/config",
                    json={**base, "unlock_hours": 99999}).status_code == 422
    assert drip.put("/api/config",
                    json={**base, "per_period": 0}).status_code == 422
