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

Nav: the bottom bar once also held the avatar, username and Logout, and on a
Pixel 8 Pro Logout was clipped by the Android system bar (user screenshot,
2026-08-07). It holds five tabs now, clear of the system bar, and Logout is in
Settings.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "src"
HIGHLIGHTS = FRONTEND / "pages" / "Highlights.ts"
READER = FRONTEND / "components" / "ReaderEpub.ts"
MAIN = FRONTEND / "main.ts"
CSS = FRONTEND / "styles" / "family.css"
ROUTER = FRONTEND / "router.ts"
SETTINGS = FRONTEND / "pages" / "Settings.ts"


def test_highlights_page_exists_and_is_routed():
    assert HIGHLIGHTS.is_file(), "pages/Highlights.ts missing"
    router = ROUTER.read_text()
    assert '"highlights"' in router, "highlights route not registered in router.ts"
    assert "highlights" in MAIN.read_text(), "Highlights tab missing"


def test_highlights_reads_the_readers_storage_key():
    """Must match ReaderEpub's saveAnnotations key, or the page shows nothing."""
    reader = READER.read_text()
    assert 'export const ANN_PREFIX = "bookworm_ann_";' in reader, "changing the prefix loses everyone's highlights"
    assert "localStorage.setItem(`${ANN_PREFIX}${state.bookId}`" in reader
    assert re.search(r"import \{[^}]*ANN_PREFIX[^}]*\} from", HIGHLIGHTS.read_text())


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

def test_nav_and_header_respect_safe_area():
    css = CSS.read_text()
    assert "env(safe-area-inset-bottom)" in re.search(r"\.nav \{[^}]*\}", css).group(0)
    assert "env(safe-area-inset-top)" in css


def test_logout_reachable_from_settings_on_mobile():
    """Hiding .nav-user removes the only logout affordance on phones."""
    settings = SETTINGS.read_text()
    assert "settings-logout-btn" in settings, (
        "no Logout in Settings; with .nav-user hidden on mobile there would be "
        "no way to log out on a phone."
    )
    assert "clearToken" in settings, "Settings logout must actually clear the token"
