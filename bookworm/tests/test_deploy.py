"""Regression: deploy.sh must bump the service-worker cache version each deploy.

Why (bug hit 2026-08-07): an installed PWA keeps serving the OLD cached JS/CSS
after a redeploy unless the browser detects a NEW service worker. The app's
main.ts reloads clients on the SW `controllerchange` event, but that only fires
if sw.js actually changed. deploy.sh therefore rewrites CACHE_NAME (to epoch
seconds) in the built sw.js, so every deploy ships a fresh SW and clients
auto-update. If this bump is removed, on-device deploys silently go stale again.

This test fails if deploy.sh no longer rewrites CACHE_NAME in the SW file.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy.sh"
SW = ROOT / "frontend" / "public" / "sw.js"


def test_deploy_script_exists():
    assert DEPLOY.is_file(), f"missing deploy.sh at {DEPLOY}"


def test_sw_declares_cache_name():
    assert SW.is_file(), f"missing sw.js at {SW}"
    assert re.search(r'^const CACHE_NAME = ".*";', SW.read_text(), re.M), (
        "sw.js must declare `const CACHE_NAME = \"...\";` on its own line — "
        "deploy.sh rewrites exactly that line."
    )


def test_deploy_bumps_sw_cache_version():
    text = DEPLOY.read_text()
    # A sed that targets the CACHE_NAME declaration.
    assert re.search(r"sed .*CACHE_NAME", text), (
        "deploy.sh must sed-rewrite CACHE_NAME to bump the SW version each "
        "deploy, else installed PWAs keep serving stale assets."
    )
    assert "sw.js" in text, "deploy.sh should reference the sw.js file it bumps."
    assert text.index("npm run build") < text.index("sed -i \"s/^const CACHE_NAME"), (
        "the bump goes into the built nginx/dist/sw.js: changing the file in git "
        "stops the next `git pull` on the NAS."
    )
    assert "frontend/public/sw.js" not in text


def test_phones_ask_again_for_what_keeps_its_name():
    """Hit 2026-12-28: nginx didn't say how long to keep files, so a phone kept the old
    manifest for days, and the old icon came back with every reinstall."""
    conf = (ROOT / "nginx" / "nginx.conf").read_text()
    pages = conf[conf.index("location / {"):]
    assert 'add_header Cache-Control "no-cache";' in pages
    assert "immutable" in conf[conf.index("location /assets/"):conf.index("location / {")]
    sw = SW.read_text()
    assert 'cache: "no-cache"' in sw and '!url.pathname.startsWith("/bookworm/assets/")' in sw
    # A new address each time the icon changes gets past copies that phones already have.
    page = (ROOT / "frontend" / "index.html").read_text()
    icons = set(re.findall(r"png\?v=(\d+)", (ROOT / "frontend/public/manifest.json").read_text()))
    assert icons == set(re.findall(r"manifest\.json\?v=(\d+)", page)) and len(icons) == 1
