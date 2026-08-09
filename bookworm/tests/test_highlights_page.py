"""Regression: Highlights page (B2) + mobile nav crowding.

The Highlights page lists every marked passage grouped by book, so they can be
read without opening each book. Highlights are written by the reader into
localStorage under `bookworm_ann_<bookId>` — there is NO server store for
private annotations (models.SharedHighlight is only for the social feed), so
the page must read that same key format. If the reader's storage key or shape
changes, this page silently shows nothing.

Jump-to-passage: tapping a highlight stashes its CFI in sessionStorage under
JUMP_CFI_KEY and the reader consumes it once. A stale CFI (book re-uploaded,
different edition) makes epub.js display() reject — which used to return early
and leave a BLANK reader. The fallback path is therefore load-bearing.

Nav: the mobile bottom bar is a fixed 56px element. Adding Highlights made six
destinations, and the avatar/username/Logout block inside the bar was already
overflowing — on a Pixel 8 Pro the Logout button was clipped by the Android
system nav bar (user screenshot, 2026-08-07). Fixed with safe-area padding,
icons + smaller labels, and moving Logout to Settings > Account.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "src"
HIGHLIGHTS = FRONTEND / "pages" / "Highlights.ts"
READER = FRONTEND / "components" / "ReaderEpub.ts"
NAV = FRONTEND / "components" / "Nav.ts"
CSS = FRONTEND / "styles" / "main.css"
ROUTER = FRONTEND / "router.ts"
SETTINGS = FRONTEND / "pages" / "Settings.ts"


def test_highlights_page_exists_and_is_routed():
    assert HIGHLIGHTS.is_file(), "pages/Highlights.ts missing"
    router = ROUTER.read_text()
    assert '"highlights"' in router, "highlights route not registered in router.ts"
    assert "highlights" in NAV.read_text(), "Highlights link missing from Nav"


def test_highlights_reads_the_readers_storage_key():
    """Must match ReaderEpub's saveAnnotations key, or the page shows nothing."""
    reader = READER.read_text()
    m = re.search(r"localStorage\.setItem\(`(bookworm_ann_)\$\{", reader)
    assert m, "reader no longer writes annotations to a `bookworm_ann_<id>` key"
    assert m.group(1) in HIGHLIGHTS.read_text(), (
        "Highlights page prefix does not match the reader's storage key — "
        "the page would render empty even with highlights present."
    )


def test_jump_key_is_shared_not_duplicated():
    """Both sides must use the exported constant, not separate literals."""
    assert "JUMP_CFI_KEY" in READER.read_text(), "reader must export JUMP_CFI_KEY"
    assert "JUMP_CFI_KEY" in HIGHLIGHTS.read_text(), (
        "Highlights page should import JUMP_CFI_KEY rather than hardcoding the "
        "string, so the two cannot drift apart."
    )


def test_stale_jump_cfi_falls_back_instead_of_blank_reader():
    reader = READER.read_text()
    assert "SUCCESS (fallback)" in reader or "falling back" in reader, (
        "no fallback when the jump CFI fails to display. A stale highlight "
        "would leave the reader blank instead of opening the book."
    )


# ── mobile nav ──────────────────────────────────────────────────────────────

def test_mobile_nav_respects_safe_area():
    css = CSS.read_text()
    assert "safe-area-inset-bottom" in css, (
        "mobile bottom nav lost its safe-area padding; on gesture-nav Android "
        "the system bar overlaps it and clips the last row."
    )


def test_nav_user_block_hidden_on_mobile():
    """The avatar + Logout block does not fit the 56px bar."""
    css = CSS.read_text()
    m = re.search(r"@media \(max-width: 768px\)\s*\{(.*)$", css, re.S)
    assert m, "mobile media query not found"
    assert re.search(r"\.nav-user\s*\{\s*display:\s*none", m.group(1)), (
        ".nav-user must stay hidden on mobile — it overflowed the bottom bar "
        "and pushed Logout off-screen."
    )


def test_logout_reachable_from_settings_on_mobile():
    """Hiding .nav-user removes the only logout affordance on phones."""
    settings = SETTINGS.read_text()
    assert "settings-logout-btn" in settings, (
        "no Logout in Settings; with .nav-user hidden on mobile there would be "
        "no way to log out on a phone."
    )
    assert "clearToken" in settings, "Settings logout must actually clear the token"
