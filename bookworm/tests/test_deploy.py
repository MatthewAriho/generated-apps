"""Regression: deploy.sh must bump the service-worker cache version each deploy.

Why (bug hit 2026-08-07): an installed PWA keeps serving the OLD cached JS/CSS
after a redeploy unless the browser detects a NEW service worker. The app's
main.ts reloads clients on the SW `controllerchange` event, but that only fires
if sw.js actually changed. deploy.sh therefore rewrites CACHE_NAME (to epoch
seconds) before `npm run build`, so every deploy ships a fresh SW and clients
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
    # A sed that targets the CACHE_NAME declaration, and it runs before build.
    assert re.search(r"sed .*CACHE_NAME", text), (
        "deploy.sh must sed-rewrite CACHE_NAME to bump the SW version each "
        "deploy, else installed PWAs keep serving stale assets."
    )
    assert "sw.js" in text, "deploy.sh should reference the sw.js file it bumps."
    bump_idx = text.find("CACHE_NAME")
    build_idx = text.find("npm run build")
    assert 0 <= bump_idx < build_idx, (
        "the SW version bump must happen BEFORE `npm run build` so the new "
        "version is copied into nginx/dist."
    )
