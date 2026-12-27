"""Regression: reader chrome theming (B9) + Chrome selection-popup fix (B5).

--- B9: reader bars must follow the READING theme, not the app theme ---
Bookworm has two independent theme systems: the app shell (midnight/ocean/
dark/light/...) and the reading surface (light/sepia/dark). The reader's top
toolbar and bottom controls read `var(--surface-rgb)` / `var(--text)` /
`var(--card)`, which resolve against the APP theme — so a dark reading theme
under the default midnight app theme produced blue bars framing a black page
(verified in a real browser, Pixel 5 emulation, 2026-08-07). The bottom bar was
worse: its buttons use `var(--card)` and stayed navy on a sepia bar.

Fix: applyReaderChrome() in readerChrome.ts sets those custom properties (plus `color`, since
elements that don't declare `color` inherit it from <body>, which was already
resolved against the app theme) on #reader-page — the common ancestor of every
bar element.

--- B5: killing Chrome's "Web search" selection bar ---
Android Chrome's selection action bar is browser UI. It cannot be filtered, and
it is NOT driven by the `contextmenu` event, so preventDefault() does not remove
it (the earlier fix attempt). It IS tied to the live selection, so the working
approach is capture-then-clear: once epub.js reports the selection, capture the
range, paint our own overlay, then drop the native selection — the bar dismisses
and highlighting still works off the captured CFI.

If these fail, the reader has regressed to app-themed bars or to a native
selection that leaves Chrome's popup on screen.
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src" / "components" / "ReaderEpub.ts"


CHROME = SRC.parent / "readerChrome.ts"


def _src() -> str:
    assert SRC.is_file(), f"missing {SRC}"
    return SRC.read_text()


# ── B9 ──────────────────────────────────────────────────────────────────────

def test_reader_chrome_sets_every_colour_for_every_paper():
    """Any colour left out falls back to the app theme and clashes with the page."""
    text = CHROME.read_text()
    body = re.search(r"const READER_CHROME[^=]*= \{(.*?)\n\};", text, re.S).group(1)
    for paper in ("light", "sepia", "dark"):
        colours = re.search(rf"\b{paper}:\s*\{{(.*?)\}}", body, re.S).group(1)
        for name in ("--bg", "--surface", "--ink", "--muted", "--line", "--accent", "--on-accent"):
            assert f'"{name}"' in colours, f"{paper} paper doesn't set {name}"
    assert "page.style.color =" in text, (
        "text that declares no colour inherits <body>'s, already resolved against the app theme"
    )


def test_reader_chrome_applied_on_pref_change():
    text = _src()
    m = re.search(r"function applyPrefs\(\)\s*\{(.*?)\n\}", text, re.S)
    assert m, "applyPrefs() not found"
    assert "applyReaderChromeTheme" in m.group(1), (
        "applyPrefs() no longer rethemes the reader chrome, so switching the "
        "reading theme leaves the bars on the previous colours."
    )


# ── B5 ──────────────────────────────────────────────────────────────────────

def test_capture_and_clear_helper_exists():
    text = _src()
    m = re.search(r"function captureAndClearSelection\([^)]*\)\s*\{(.*?)\n\}", text, re.S)
    assert m, "captureAndClearSelection() missing — Chrome's selection bar will stay"
    body = m.group(1)
    assert "drawPendingSelection" in body, (
        "must paint our own overlay BEFORE clearing, else the user loses all "
        "visual feedback about what they selected."
    )
    assert "removeAllRanges" in body, (
        "must clear the native selection — that is what dismisses Chrome's "
        "'Copy | Web search | Share' bar."
    )


def test_both_selection_paths_capture_and_clear():
    """Scroll mode (epub.js iframe) and pages mode (main document) both need it."""
    text = _src()
    assert len(re.findall(r"captureAndClearSelection\(", text)) >= 3, (
        "expected captureAndClearSelection to be defined and called from BOTH "
        "the epub.js 'selected' handler and pagesCheckSelection()."
    )
    m = re.search(r'\.on\("selected".*?\}\);', text, re.S)
    assert m and "captureAndClearSelection" in m.group(0), (
        "scroll-mode 'selected' handler no longer clears the native selection."
    )
    m2 = re.search(r"function pagesCheckSelection\(\).*?\n\}", text, re.S)
    assert m2 and "captureAndClearSelection" in m2.group(0), (
        "pages-mode selection no longer clears the native selection."
    )


def test_pending_overlay_is_cleaned_up():
    text = _src()
    m = re.search(r"function hideAnnotationPicker\(\)\s*\{(.*?)\n\}", text, re.S)
    assert m, "hideAnnotationPicker() not found"
    assert "clearPendingSelection" in m.group(1), (
        "dismissing the picker must clear the painted selection overlay, "
        "otherwise it lingers on the page after the user cancels."
    )
