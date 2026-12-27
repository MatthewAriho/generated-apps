"""API + distribution tests for the Letters PWA."""
import os
import time
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    # isolate config persistence per test
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    # most tests predate auth: no viewer key (open), admin key present+unlocked
    monkeypatch.setattr(main, "VIEW_KEY", "")
    monkeypatch.setattr(main, "ADMIN_KEY", "adminpass")
    main._attempts.clear()
    c = TestClient(main.app)
    c.post("/api/unlock", json={"role": "admin", "passphrase": "adminpass"})
    return c


@pytest.fixture
def locked(tmp_path, monkeypatch):
    """A client facing both gates, nothing unlocked."""
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(main, "VIEW_KEY", "openthedoor")
    monkeypatch.setattr(main, "ADMIN_KEY", "adminpass")
    monkeypatch.setattr(main, "VIEW_HINT", "a hint")
    main._attempts.clear()
    return TestClient(main.app)


def resolved(client):
    """The resolved letter bodies, ungated, as plain strings.

    /api/letters is the RECIPIENT's view: since the timed release landed it
    withholds the text of locked letters and returns per-letter objects rather
    than strings. The tests below are about distribution, not about gating, so
    they read the operator's ungated view instead.
    """
    cfg = client.get("/api/config").json()
    return client.post("/api/preview", json=cfg).json()["letters"]


# ---- health -------------------------------------------------------------
def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/healthz").json()["status"] == "ok"


# ---- defaults -----------------------------------------------------------
def test_default_letters(client):
    """Default config yields exactly 5 letters on the love theme."""
    r = client.get("/api/letters").json()
    assert r["title"] == "With Love"
    assert len(r["letters"]) == 5
    assert all(r["letters"]), "no letter should be empty"
    assert r["dodger_index"] == 3
    # The dodge count is a range the client rolls from; 1 would make the gag
    # invisible and an inverted range would make it never fire.
    assert 1 < r["dodge_min"] <= r["dodge_max"]


# ---- even split ---------------------------------------------------------
def test_split_even_count():
    """split_even must always return exactly n chunks, even for odd input."""
    for n in range(1, 13):
        chunks = main.split_even("One. Two. Three. Four.", n)
        assert len(chunks) == n


def test_split_even_empty():
    assert main.split_even("", 3) == ["", "", ""]


def test_split_even_covers_all_words():
    """No word may be dropped when distributing a short message."""
    text = "alpha bravo charlie delta echo foxtrot"
    joined = " ".join(main.split_even(text, 4))
    for w in text.split():
        assert w in joined


# ---- operator control ---------------------------------------------------
def test_change_count(client):
    client.put("/api/config", json={"theme": "love", "num_letters": 8,
                                     "distribution": "even"})
    assert len(client.get("/api/letters").json()["letters"]) == 8


def test_dictated(client):
    body = {
        "theme": "sorry",
        "num_letters": 3,
        "distribution": "dictated",
        "letters": ["first bit", "second bit", "third bit"],
    }
    client.put("/api/config", json=body)
    assert resolved(client) == ["first bit", "second bit", "third bit"]
    assert client.get("/api/letters").json()["title"] == "I'm Sorry"


def test_dictated_shortfall_is_padded(client):
    """Fewer dictated texts than letters: remainder filled, never empty."""
    body = {
        "theme": "love",
        "num_letters": 4,
        "distribution": "dictated",
        "letters": ["only one"],
    }
    client.put("/api/config", json=body)
    letters = resolved(client)
    assert len(letters) == 4
    assert letters[0] == "only one"
    assert all(letters), "padded letters must not be empty"


def test_even_splits_operator_message(client):
    """'even' must split the operator's own text, not the theme's."""
    msg = "Alpha one. Bravo two. Charlie three. Delta four."
    client.put("/api/config", json={"theme": "love", "num_letters": 4,
                                    "distribution": "even", "message": msg})
    letters = resolved(client)
    assert len(letters) == 4
    assert "Alpha one." in letters[0]
    assert "Delta four." in letters[3]
    # the theme's built-in copy must not leak through
    assert "My dearest" not in " ".join(letters)


def test_blank_message_falls_back_to_theme(client):
    """Empty/whitespace message is not content — fall back to the theme."""
    for blank in ("", "   ", None):
        client.put("/api/config", json={"theme": "love", "num_letters": 5,
                                        "distribution": "even",
                                        "message": blank})
        letters = resolved(client)
        assert "My dearest" in " ".join(letters)


def test_operator_message_survives_count_change(client):
    msg = "One. Two. Three. Four. Five. Six."
    client.put("/api/config", json={"num_letters": 2, "distribution": "even",
                                    "message": msg})
    assert len(resolved(client)) == 2
    cfg = client.get("/api/config").json()
    cfg["num_letters"] = 6
    client.put("/api/config", json=cfg)
    out = resolved(client)
    assert len(out) == 6
    assert "One." in out[0]


def test_preview_does_not_persist(client):
    """Preview is a dry run; it must not mutate the saved config."""
    client.put("/api/config", json={"theme": "love", "num_letters": 5,
                                    "distribution": "even"})
    pv = client.post("/api/preview", json={"theme": "thanks", "num_letters": 2,
                                           "distribution": "even",
                                           "message": "Zed one. Zed two."})
    assert pv.status_code == 200
    assert len(pv.json()["letters"]) == 2
    assert "Zed one." in pv.json()["letters"][0]
    # saved config untouched
    cfg = client.get("/api/config").json()
    assert cfg["theme"] == "love" and cfg["num_letters"] == 5


def test_themes_expose_default_message(client):
    """Admin uses this for the placeholder."""
    themes = client.get("/api/themes").json()
    assert "My dearest" in themes["love"]["message"]


def test_invalid_theme_rejected(client):
    r = client.put("/api/config", json={"theme": "nope", "num_letters": 5,
                                        "distribution": "even"})
    assert r.status_code == 422


def test_num_letters_bounds(client):
    assert client.put("/api/config", json={"num_letters": 0}).status_code == 422
    assert client.put("/api/config",
                      json={"num_letters": 99}).status_code == 422


def test_reset(client):
    client.put("/api/config", json={"theme": "thanks", "num_letters": 2,
                                    "distribution": "even"})
    client.post("/api/config/reset")
    cfg = client.get("/api/config").json()
    assert cfg["theme"] == "love" and cfg["num_letters"] == 5


# ---- config persistence -------------------------------------------------
def test_config_survives_a_crash_mid_write(client):
    """A half-written config must not silently become the stock letters.

    Root cause: save_config used open(CONFIG_PATH, "w"), which truncates
    before it writes. A container killed mid-write — OOM against the 256M
    limit, power loss, an ill-timed `compose down` — left a truncated file.
    load_config catches the JSON error and falls back to DEFAULT_CONFIG, so
    the operator's letters were replaced by 5 stock "love" ones with nothing
    logged and no visible error.

    save_config now writes a temp file and os.replace()s it into place, which
    is atomic on one filesystem: a crash leaves either the old config or the
    new one, never a partial.
    """
    client.put("/api/config", json={"theme": "sorry", "num_letters": 10,
                                    "distribution": "even",
                                    "message": "a real message to split"})
    good = open(main.CONFIG_PATH).read()

    # Kill the write partway through, the way an OOM or a power cut does:
    # some bytes land, then the process goes away.
    real_dump = main.json.dump

    def dump_then_die(obj, fh, **kw):
        fh.write('{"theme": "congrats", "num_let')
        raise OSError("killed mid-write")

    main.json.dump = dump_then_die
    try:
        with pytest.raises(OSError):
            main.save_config(main.Config(theme="congrats", num_letters=2))
    finally:
        main.json.dump = real_dump

    # The live config must be untouched — the partial bytes went to the temp
    # file, which os.replace never got to promote.
    assert open(main.CONFIG_PATH).read() == good
    cfg = client.get("/api/config").json()
    assert cfg["theme"] == "sorry"
    assert cfg["num_letters"] == 10


def test_save_config_leaves_no_temp_file(client):
    client.put("/api/config", json={"theme": "thanks", "num_letters": 3,
                                    "distribution": "even"})
    assert not os.path.exists(main.CONFIG_PATH + ".tmp")


def test_config_persists_across_app_restarts(client, tmp_path):
    """The bind mount is what makes this durable; prove the read path agrees."""
    client.put("/api/config", json={"theme": "congrats", "num_letters": 7,
                                    "distribution": "even"})
    # A fresh client re-reads from disk on every request — no cached state.
    fresh = TestClient(main.app)
    fresh.post("/api/unlock", json={"role": "admin", "passphrase": "adminpass"})
    cfg = fresh.get("/api/config").json()
    assert cfg["theme"] == "congrats" and cfg["num_letters"] == 7


def test_truncated_config_still_falls_back(client):
    """The old fallback must stay: a genuinely corrupt file cannot 500."""
    client.put("/api/config", json={"theme": "sorry", "num_letters": 10,
                                    "distribution": "even"})
    with open(main.CONFIG_PATH, "w") as fh:
        fh.write('{"theme": "sorry", "num_let')
    assert client.get("/api/letters").status_code == 200
    assert client.get("/api/config").json()["num_letters"] == 5


# ---- static shell -------------------------------------------------------
def test_shell_routes(client):
    assert client.get("/").status_code == 200
    assert client.get("/admin").status_code == 200
    m = client.get("/manifest.json")
    assert m.status_code == 200
    assert m.json()["scope"] == "./"
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "letters-v" in sw.text


# ---- auth ---------------------------------------------------------------
def test_letters_api_is_gated_not_just_the_page(locked):
    """The content endpoint must be gated, or the lock screen is theatre.

    Gating only index.html would leave the entire text of every letter one
    curl away at /api/letters.
    """
    assert locked.get("/api/letters").status_code == 401


def test_unlock_then_read(locked):
    assert locked.post("/api/unlock",
                       json={"role": "view",
                             "passphrase": "openthedoor"}).status_code == 200
    r = locked.get("/api/letters")
    assert r.status_code == 200
    assert len(r.json()["letters"]) == 5


def test_wrong_passphrase_rejected(locked):
    assert locked.post("/api/unlock",
                       json={"role": "view", "passphrase": "nope"}).status_code == 401
    assert locked.get("/api/letters").status_code == 401


def test_view_key_does_not_unlock_admin(locked):
    """Viewer passphrase must not grant write access."""
    locked.post("/api/unlock", json={"role": "view", "passphrase": "openthedoor"})
    assert locked.get("/api/config").status_code == 401
    assert locked.put("/api/config", json={"num_letters": 3}).status_code == 401
    assert locked.post("/api/config/reset").status_code == 401


def test_admin_key_does_not_unlock_viewer(locked):
    locked.post("/api/unlock", json={"role": "admin", "passphrase": "adminpass"})
    assert locked.get("/api/letters").status_code == 401


def test_all_write_endpoints_are_gated(locked):
    """Every mutating route, not just the obvious one."""
    assert locked.put("/api/config", json={"num_letters": 3}).status_code == 401
    assert locked.post("/api/config/reset").status_code == 401
    assert locked.post("/api/preview", json={"num_letters": 3}).status_code == 401
    assert locked.get("/api/config").status_code == 401
    assert locked.get("/api/themes").status_code == 401


def test_admin_disabled_when_key_unset(tmp_path, monkeypatch):
    """Fail closed: no admin passphrase means no admin, not open admin."""
    monkeypatch.setattr(main, "CONFIG_PATH", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(main, "VIEW_KEY", "")
    monkeypatch.setattr(main, "ADMIN_KEY", "")
    c = TestClient(main.app)
    assert c.put("/api/config", json={"num_letters": 3}).status_code == 503
    assert c.get("/api/config").status_code == 503
    assert c.post("/api/unlock",
                  json={"role": "admin", "passphrase": "x"}).status_code == 503


def test_forged_cookie_rejected(locked):
    """Signature must actually be checked."""
    import base64
    body = base64.urlsafe_b64encode(
        b"view:99999999999").decode().rstrip("=")
    locked.cookies.set("letters_view", body + ".deadbeef")
    assert locked.get("/api/letters").status_code == 401


def test_expired_cookie_rejected(locked):
    token = main._sign("view", int(time.time()) - 10)
    locked.cookies.set("letters_view", token)
    assert locked.get("/api/letters").status_code == 401


def test_role_cannot_be_swapped_in_signed_token(locked):
    """A validly signed VIEW token must not satisfy the admin gate."""
    token = main._sign("view", int(time.time()) + 600)
    locked.cookies.set("letters_admin", token)
    assert locked.get("/api/config").status_code == 401


def test_bruteforce_is_rate_limited(locked):
    for _ in range(main.MAX_ATTEMPTS):
        locked.post("/api/unlock", json={"role": "view", "passphrase": "bad"})
    r = locked.post("/api/unlock",
                    json={"role": "view", "passphrase": "openthedoor"})
    assert r.status_code == 429, "correct passphrase accepted past the limit"


def test_auth_endpoint_leaks_no_secrets(locked):
    body = locked.get("/api/auth").text
    assert "openthedoor" not in body
    assert "adminpass" not in body
    assert locked.get("/api/auth").json()["view_required"] is True


def test_lock_clears_session(locked):
    locked.post("/api/unlock", json={"role": "view", "passphrase": "openthedoor"})
    assert locked.get("/api/letters").status_code == 200
    locked.post("/api/lock")
    assert locked.get("/api/letters").status_code == 401


def test_session_cookie_is_httponly(locked):
    r = locked.post("/api/unlock",
                    json={"role": "view", "passphrase": "openthedoor"})
    assert "httponly" in r.headers["set-cookie"].lower()


def test_shell_stays_public(locked):
    """The shell holds no content; gating it would break the lock screen."""
    assert locked.get("/").status_code == 200
    assert locked.get("/static/app.js").status_code == 200
    # but it must not embed any letter text
    assert "dearest" not in locked.get("/").text.lower()


# ---- large content ------------------------------------------------------
def _long_message(words):
    sent = "Lorem ipsum dolor sit amet consectetur adipiscing elit sed do."
    per = len(sent.split())
    return " ".join([sent] * (words // per + 1))


def test_two_thousand_word_message_splits_evenly(client):
    """A full-length letter set must stay balanced, not dump it all in one."""
    msg = _long_message(2000)
    client.put("/api/config", json={"theme": "love", "num_letters": 5,
                                    "distribution": "even", "message": msg})
    letters = resolved(client)
    assert len(letters) == 5
    counts = [len(t.split()) for t in letters]
    assert all(c > 0 for c in counts)
    # no letter may be more than ~2x the smallest, or the split is lopsided
    assert max(counts) <= 2 * min(counts), counts
    # nothing may be silently dropped
    assert sum(counts) == len(msg.split())


def test_lumpy_text_still_splits_evenly():
    """One run-on sentence must not swallow a whole letter.

    Root cause: the splitter bucketed by sentence COUNT, so a 1900-word
    sentence weighed the same as a 1-word one and landed entirely in one
    letter while its neighbours got a word each. Sentences longer than a
    letter's share are now broken on word boundaries before packing.
    """
    lumpy = ". ".join(["a"] * 20) + ". " + " ".join(["word"] * 1900) + "."
    for n in (5, 12):
        counts = [len(t.split()) for t in main.split_even(lumpy, n)]
        assert sum(counts) == len(lumpy.split())
        assert max(counts) <= 2 * min(counts), (n, counts)


def test_runon_without_punctuation_splits_evenly():
    """No sentence terminators at all is the degenerate case."""
    msg = " ".join(["word"] * 2000)
    counts = [len(t.split()) for t in main.split_even(msg, 5)]
    assert sum(counts) == 2000
    assert max(counts) - min(counts) <= 1


def test_message_shorter_than_letter_count(client):
    """More letters than words must still yield no blank pages."""
    client.put("/api/config", json={"num_letters": 8, "distribution": "even",
                                    "message": "one two three"})
    letters = resolved(client)
    assert len(letters) == 8
    assert all(t.strip() for t in letters)


def test_large_message_round_trips_through_disk(client):
    """Big payloads must survive save/load, not get truncated."""
    msg = _long_message(2000)
    client.put("/api/config", json={"num_letters": 5, "distribution": "even",
                                    "message": msg})
    assert client.get("/api/config").json()["message"] == msg


def test_oversized_message_rejected(client):
    """Public Funnel URL means unbounded writes must not reach disk."""
    huge = "x" * (main.MAX_MESSAGE_CHARS + 1)
    r = client.put("/api/config", json={"num_letters": 5,
                                        "distribution": "even",
                                        "message": huge})
    assert r.status_code == 422


def test_oversized_dictated_letters_rejected(client):
    big = "y" * main.MAX_MESSAGE_CHARS
    r = client.put("/api/config", json={"num_letters": 2,
                                        "distribution": "dictated",
                                        "letters": [big, big]})
    assert r.status_code == 422


def test_reader_handles_long_text_without_flex_centering(client):
    """Regression: centring an overflowing flex child hides its top.

    `.paper-body` used display:flex + align-items:center + overflow-y:auto.
    Overflowing content then spills both ways and scrollTop cannot go
    negative, so the first lines of a long letter were unreachable.
    """
    css = client.get("/static/style.css").text
    body = css.split(".paper-body {")[1].split("}")[0]
    assert "display: grid" in body
    assert "safe center" in body
    assert "display: flex" not in body


# ---- prefix / trailing-slash routing ------------------------------------
def _asset_refs(html):
    import re
    return re.findall(r'(?:href|src)="([^"]+)"', html)


def test_assets_are_relative_not_hardcoded_prefix(client):
    """Assets must not hardcode /letters/.

    Funnel strips --set-path, so the server never sees the prefix, but the
    browser does. Hardcoding it breaks direct access on :8400; omitting it
    entirely (absolute /static/...) breaks the prefixed Funnel URL. Relative
    paths are the only form that works in both.
    """
    html = client.get("/").text
    for ref in _asset_refs(html):
        assert not ref.startswith("/letters"), "hardcoded prefix: %s" % ref
        assert not ref.startswith("/"), "absolute path breaks Funnel: %s" % ref


def test_assets_resolve_inside_prefix_when_funneled(client):
    """Every asset must stay under the prefix once the trailing slash is there.

    Root cause this guards: at ".../letters" (no slash) relative refs resolve
    one level up to "/static/...", outside the --set-path prefix, so Funnel
    404s them and the app renders unstyled.
    """
    from urllib.parse import urljoin

    html = client.get("/").text
    base = "https://host.ts.net/letters/"
    for ref in _asset_refs(html):
        resolved = urljoin(base, ref)
        assert resolved.startswith(base), "%s escaped the prefix -> %s" % (ref, resolved)
        # strip the prefix the way Funnel does, then confirm it's a real route
        stripped = resolved[len("https://host.ts.net/letters"):]
        assert client.get(stripped).status_code == 200, stripped


def test_index_enforces_trailing_slash(client):
    """Without this guard the no-slash Funnel URL loads a bare, unstyled page."""
    html = client.get("/").text
    assert 'location.pathname.endsWith("/")' in html
    assert "location.replace" in html
    # the guard has to precede the first stylesheet or the CSS 404s first
    assert html.index("location.replace") < html.index('rel="stylesheet"')


def test_admin_is_not_slash_redirected(client):
    """/admin is an exact route; appending a slash would 404 it."""
    assert client.get("/admin").status_code == 200
    assert "location.replace" not in client.get("/admin").text


def test_themes_list(client):
    themes = client.get("/api/themes").json()
    assert "love" in themes and "sorry" in themes
    assert themes["love"]["title"] == "With Love"
