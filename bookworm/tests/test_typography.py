"""B3: reading typography — font, line spacing, alignment, margins.

The reader and the Settings page both edit the same preferences, so the shape,
defaults and storage key live in ONE module (readerPrefs.ts). Before this the
reader inlined its defaults in three places, which is how the earlier
theme/margin drift happened.

Verified in a real browser: changing font/size/line-height/alignment updates the
preview's computed style AND persists to localStorage; reset restores defaults.
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"
PREFS = SRC / "readerPrefs.ts"
READER = SRC / "components" / "ReaderEpub.ts"
SETTINGS = SRC / "pages" / "Settings.ts"
CONTROLS = SRC / "components" / "TypeControls.ts"


def test_shared_prefs_module_is_the_single_source():
    assert PREFS.is_file(), "readerPrefs.ts missing"
    text = PREFS.read_text()
    for field in ("fontFamily", "lineHeight", "textAlign", "paragraphSpacing"):
        assert field in text, f"{field} missing from ReaderPrefs"
    assert "DEFAULT_PREFS" in text and "STORAGE_KEY" in text


def test_reader_uses_shared_module_not_its_own_defaults():
    """Duplicated defaults are what let the reader and settings drift apart."""
    text = READER.read_text()
    assert "readerPrefs" in text, "reader no longer imports the shared prefs"
    assert not re.search(r'interface ReaderPrefs \{', text), (
        "reader redeclared ReaderPrefs — it must use the shared type"
    )
    assert not re.search(r'const DEFAULT_MARGINS\s*:', text), (
        "reader redeclared DEFAULT_MARGINS instead of importing it"
    )


def test_settings_page_has_controls_and_live_preview():
    controls = CONTROLS.read_text()
    for control in ('"type-font"', '"size"', '"type-lh"', '"para"', '"type-align"', '"top"', '"bottom"', '"left"', '"right"'):
        assert control in controls, f"missing control {control}"
    # One set of rows, drawn both in Settings and inside a book.
    text = SETTINGS.read_text()
    assert "typeRows(" in text and "typeRows(" in READER.read_text()
    assert "type-preview" in text, "no preview element"
    assert "type-reset" in text, "no reset control"


def test_reader_applies_typography_in_both_render_paths():
    """Scroll mode (epub.js themes) and pages mode are separate code paths."""
    text = READER.read_text()
    assert "state.prefs.lineHeight" in text, "line height not applied"
    assert "state.prefs.textAlign" in text, "alignment not applied"
    assert "typographyCss(state.prefs)" in text, (
        "pages mode should reuse the shared typography CSS so the two paths "
        "cannot disagree"
    )


def test_open_reader_picks_up_settings_changes():
    """Editing on the Settings page must not require reopening the book."""
    assert 'reader-prefs:changed' in READER.read_text(), (
        "reader doesn't listen for preference changes"
    )
    assert 'reader-prefs:changed' in PREFS.read_text(), (
        "savePrefs should notify listeners"
    )


def test_justified_text_enables_hyphenation():
    """Justified text on a phone column opens 'rivers' without hyphenation."""
    text = PREFS.read_text()
    m = re.search(r'justify.*?hyphens', text, re.S)
    assert m, "justify should turn on hyphens to avoid large word gaps"


def test_applying_prefs_does_not_save_them():
    """Saving announces a change, and applying listens for one: with a save in
    applyPrefs() opening a book went round until the stack overflowed."""
    body = re.search(r"function applyPrefs\(\) \{(.*?)\n\}", READER.read_text(), re.S).group(1)
    assert "savePrefs" not in body
