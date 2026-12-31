"""The NAS never holds anything readable, and what's locked can always be opened again.

The locking is in static/vault.js, so Node runs it here. What it makes is then opened
by a second program (Python's cryptography), so the two can't be wrong in the same way."""
import base64
import json
import re
import shutil
import subprocess
from hashlib import pbkdf2_hmac
from pathlib import Path

import pytest

from core.store import KEEP, Changed, Refused, Store, check

STATIC = Path(__file__).resolve().parents[1] / "static"
node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
PASS, CODE = "correct horse battery staple", "ABCD-EFGH-IJKL-MNOP-QRST-UV23"
DATA = {"items": [{"id": "1", "name": "Bänk </script>", "user": "me", "pass": "hunter2-é", "otp": None, "codes": [{"code": "1234 5678", "used": None}], "note": ""}]}


def js(body, *args):
    code = f"const V=require({json.dumps(str(STATIC / 'vault.js'))}),a={json.dumps(args)};(async()=>{{{body}}})().then(x=>console.log(JSON.stringify(x)))"
    r = subprocess.run(["node", "-e", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def b(n, fill=b"x"):
    return base64.b64encode(fill * n).decode()


def fake(fill=b"x"):
    part = {"salt": b(16), "iv": b(12), "text": b(48)}
    return {"v": 1, "rounds": 600000, "pass": dict(part), "recovery": dict(part), "data": {"iv": b(12), "text": b(4096 + 16, fill)}}


# ── the NAS's side ──
def test_only_a_locked_vault_is_kept(tmp_path):
    s = Store(tmp_path)
    assert s.newest() == {"version": 0, "saved": None, "vault": None}
    bad = [None, [], DATA, {**fake(), "items": []}, {**fake(), "rounds": 1000}, {**fake(), "rounds": True}, {**fake(), "v": True}, {**fake(), "pass": "hunter2"}]
    for part, piece in (("pass", {"salt": b(8), "iv": b(12), "text": b(48)}), ("data", {"iv": b(12), "text": "hunter2"}), ("data", {"iv": b(12), "text": b(100)}), ("data", {"iv": b(12), "text": b(4112), "hint": "x"})):
        bad.append({**fake(), part: piece})
    for v in bad:
        with pytest.raises(Refused):
            s.save(0, v)
    assert s.newest()["version"] == 0


def test_two_phones_cant_overwrite_each_other(tmp_path):
    s = Store(tmp_path)
    assert s.save(0, fake())["version"] == 1
    for was in (0, 2, True, None, "1"):
        with pytest.raises(Changed):
            s.save(was, fake(b"y"))
    assert s.save(1, fake(b"z"))["version"] == 2 and Store(tmp_path).newest()["vault"] == fake(b"z")


def test_earlier_copies_are_kept_and_private(tmp_path):
    s = Store(tmp_path / "in")
    for n in range(KEEP + 3):
        s.save(n, fake())
    with s.db() as db:
        assert db.execute("SELECT COUNT(*), MIN(version) FROM vaults").fetchone() == (KEEP, 4)
    kept, = (tmp_path / "in/backups").iterdir()
    assert kept.stat().st_mode & 0o77 == s.path.stat().st_mode & 0o77 == (tmp_path / "in").stat().st_mode & 0o77 == 0


@pytest.fixture
def web(tmp_path, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(main, "_store", Store(tmp_path))
    monkeypatch.setenv("LATCHKEY_KEY", "k3y")
    monkeypatch.setenv("LATCHKEY_OWNER", "me@example.com")
    return TestClient(main.app, base_url="https://nas.example:8444", headers={"Tailscale-User-Login": "me@example.com", "Sec-Fetch-Site": "same-origin"})


def test_only_you_and_only_from_here(web):
    assert web.get("/k3y/api/vault").json()["version"] == 0
    assert web.get("/api/vault").status_code == web.get("/wrong/api/vault").status_code == 403
    for headers in ({"Tailscale-User-Login": "you@example.com"}, {"Tailscale-Funnel-Request": "?1"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "https://nas.example:8443"}):
        assert web.get("/k3y/api/vault", headers=headers).status_code == 403, headers


def test_saving(web):
    assert web.put("/k3y/api/vault", json={"was": 0, "vault": fake()}).json()["version"] == 1
    assert web.put("/k3y/api/vault", json={"was": 0, "vault": fake()}).status_code == 409
    for body in ({"was": 1, "vault": DATA}, {}, [], "hunter2"):
        r = web.put("/k3y/api/vault", json=body)
        assert r.status_code == 400 and "hunter2" not in r.text
    assert web.put("/k3y/api/vault", content=b"{").status_code == 400
    assert web.get("/k3y/api/vault").json()["vault"] == fake()


def test_the_page_runs_only_its_own_files(web):
    r = web.get("/k3y/")
    rules = r.headers["content-security-policy"]
    assert "script-src 'self';" in rules and "connect-src 'self'" in rules and "default-src 'none'" in rules
    assert not re.search(r"<script(?! src)", r.text) and not re.search(r"\son\w+=", r.text)
    files = re.findall(r'/latchkey(/static/[\w-]+\.(?:js|css))\?v=\w{12}"', r.text)
    assert len(files) == 9 and all(web.get("/k3y" + f).status_code == 200 for f in files)
    # All of them are saved for when there's no NAS.
    sw = web.get("/k3y/sw.js").text
    assert all(f'"{f.split("/")[-1]}"' in sw for f in files)
    assert web.get("/k3y/api/vault").headers["cache-control"] == "no-store"


# ── locking, on the phone ──
def unseal(vault, what, secret):
    AESGCM = pytest.importorskip("cryptography.hazmat.primitives.ciphers.aead").AESGCM
    raw = {k: base64.b64decode(v) for k, v in vault[what].items()}
    key = AESGCM(pbkdf2_hmac("sha256", secret.encode(), raw["salt"], vault["rounds"], 32)).decrypt(raw["iv"], raw["text"], f"latchkey-1-{what}".encode())
    return json.loads(AESGCM(key).decrypt(base64.b64decode(vault["data"]["iv"]), base64.b64decode(vault["data"]["text"]), b"latchkey-1-data"))


@node
def test_a_vault_opens_with_either_and_nothing_else():
    v = js("return (await V.make(a[0],a[1],a[2])).vault", PASS, CODE, DATA)
    assert check(v) and v["rounds"] >= 600000 and "hunter2" not in json.dumps(v)
    assert unseal(v, "pass", PASS) == unseal(v, "recovery", CODE.replace("-", "")) == DATA
    got = js("const o=[];for(const[w,s]of a[1])o.push((await V.open(a[0],w,s))?.data??null);return o", v,
             [["pass", f" {PASS.replace(' ', '  ')} "], ["recovery", CODE.lower().replace("-", " ")], ["pass", PASS.title()], ["pass", CODE], ["recovery", PASS], ["pass", ""]])
    assert got == [DATA, DATA, None, None, None, None]


@node
def test_each_save_looks_different_and_hides_its_size():
    one, two, more = js("const m=await V.make(a[0],a[1],a[2]);const w=()=>V.write(m.vault,m.key,a[2]);const b=structuredClone(a[2]);b.items.push(b.items[0]);return [await w(),await w(),await V.write(m.vault,m.key,b)]", PASS, CODE, DATA)
    assert one["data"] != two["data"] and one["pass"] == two["pass"] and len(one["data"]["text"]) == len(more["data"]["text"])
    assert unseal(two, "pass", PASS) == DATA and len(unseal(more, "pass", PASS)["items"]) == 2


@node
def test_authenticator_codes_match_the_standard():
    """The test values in RFC 6238."""
    b32 = {"SHA-1": b"12345678901234567890", "SHA-256": b"12345678901234567890123456789012", "SHA-512": b"1234567890" * 6 + b"1234"}
    otps = [{"key": base64.b32encode(k).decode().rstrip("="), "digits": 8, "period": 30, "hash": h} for h, k in b32.items()]
    got = js("const o=[];for(const t of [59,1111111109,2000000000,20000000000])for(const k of a[0])o.push(await V.codeNow(k,t*1000));return o", otps)
    assert got == ["94287082", "46119246", "90693936", "07081804", "68084774", "25091201", "69279037", "90698825", "38618901", "65353130", "77737706", "47863826"]


@node
def test_reading_an_authenticator_key():
    got = js("return a[0].map(k=>{try{return V.readKey(k)}catch(e){return e.message}})",
             ["jbsw y3dp-ehpk 3pxp", "otpauth://totp/GitHub:me%40x.com?secret=JBSWY3DPEHPK3PXP&issuer=GitHub&algorithm=SHA256&digits=8", "otpauth://hotp/x?secret=JBSWY3DPEHPK3PXP&counter=1", "123456", "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP&digits=60"])
    assert got[0]["otp"] == {"key": "JBSWY3DPEHPK3PXP", "digits": 6, "period": 30, "hash": "SHA-1"}
    assert got[1] == {"otp": {"key": "JBSWY3DPEHPK3PXP", "digits": 8, "period": 30, "hash": "SHA-256"}, "name": "GitHub", "user": "me@x.com"}
    assert all(isinstance(g, str) for g in got[2:])


GOOGLE = """SAVE YOUR BACKUP CODES
Keep these backup codes somewhere safe but accessible.

1. 1234 5678\t\t 6. 9876 5432
2. 2345 6789\t\t 7. 8765 4321

(me@example.com)

* You can only use each backup code once.
* Need more? Visit https://g.co/2sv
* These codes were generated on: December 5, 2026."""


@node
@pytest.mark.parametrize("text, codes", [
    (GOOGLE, ["1234 5678", "9876 5432", "2345 6789", "8765 4321"]), ("abcde-12345\r\nfghij-67890\n", ["abcde-12345", "fghij-67890"]), ("12345678 87654321\n* 11112222", ["12345678", "87654321", "11112222"]),
    ("☐ 1a2b-3c4d ☐ 5e6f-7a8b", ["1a2b-3c4d", "5e6f-7a8b"]), ("- abcdef12\n10) 99887766\nabcdef12", ["abcdef12", "99887766"]), ("ABCD EFGH 2345 WXYZ", ["ABCD EFGH 2345 WXYZ"]), ("December 5", []), ("", [])])
def test_backup_codes_out_of_what_sites_give(text, codes):
    got = js("return [V.readCodes(a[0]),V.readCodes(V.readCodes(a[0]).join('\\n'))]", text)
    assert got == [codes, codes]  # and the same again when an entry is changed


@node
def test_what_it_makes_is_strong():
    codes, passes, weak = js("return [Array.from({length:50},V.newCode),Array.from({length:200},()=>V.letters(20)),a[0].map(p=>!!V.weak(p))]", ["short", "aaaaaaaaaaaaaaaaaaaa", "12345678901234567", PASS])
    assert len(set(codes)) == 50 and all(re.fullmatch(r"([A-Z2-7]{4}-){5}[A-Z2-7]{4}", c) for c in codes)
    assert len(set(passes)) == 200 and all(re.search(p, x) for x in passes for p in ("[a-z]", "[A-Z]", "[0-9]", "[^a-zA-Z0-9]"))
    assert weak == [True, True, True, False]
    words = (STATIC / "words.js").read_text().split("`")[1].split()
    assert len(words) == len(set(words)) == 1296


def test_colours_are_readable():
    css, shared = (STATIC / "style.css").read_text(), {}
    for theme in re.findall(r":root[^{]*\{(.*?)\}", css, re.S):
        shared = {**shared, **dict(re.findall(r"(--[\w-]+): (#[0-9a-f]{3,6})", theme))}
        c = {k: "#" + "".join(x * 2 for x in v[1:]) if len(v) == 4 else v for k, v in shared.items()}

        def light(h):
            p = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            return sum(w * (x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4) for w, x in zip((.2126, .7152, .0722), p))

        def contrast(one, two):
            hi, lo = sorted((light(one), light(two)), reverse=True)
            return (hi + .05) / (lo + .05)
        for x, on in (("--ink", "--bg"), ("--ink", "--surface"), ("--muted", "--bg"), ("--muted", "--surface"), ("--accent", "--bg"), ("--accent", "--surface"), ("--on-accent", "--accent"), ("--ink", "--line"), ("--snack-ink", "--snack"), ("--snack-act", "--snack")):
            assert contrast(c[x], c[on]) >= 4.5, (x, on, contrast(c[x], c[on]))
        assert contrast("#ffffff", c["--band"]) >= 4.5 and contrast(c["--brass"], c["--surface"]) >= 3
