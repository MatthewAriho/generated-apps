"""Regression: live theme switching must recolour BOOK text, not just body.

Root cause (repro'd in a real browser 2026-08-07): the reader styled only
`body` and `h1-h6`. Real epubs ship their own CSS (e.g. `p { color: #222 }`,
`.txt { color: #333 }`). A direct colour declaration on a child element ALWAYS
beats the colour *inherited* from `body`, so after switching theme the section
showed the NEW background with the BOOK's original text colour — near-invisible
on a dark theme. Users saw a page "half rendered in both themes".

Two aggravating factors, both fixed:
  1. epub.js applies its registered rules to each section as it renders, so a
     section rendered AFTER the switch (the next chapter) never received the
     app's stronger override — only `body`/heading rules.
  2. pages mode injects the book's scoped CSS via injectEpubStyles() AFTER the
     container styles, so container `color` (inherited) lost the same way.

Fix: an `!important` descendant colour rule in themeRules() (epub.js path) plus
`#bw-pages-theme` (pages path), and pushThemeColoursToContents() on every
`rendered` event.

If these assertions fail, live theme switching has regressed to background-only
recolouring — verify with a book whose CSS sets an explicit `p { color: ... }`.
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src" / "components" / "ReaderEpub.ts"


def _src() -> str:
    assert SRC.is_file(), f"missing {SRC}"
    return SRC.read_text()


def test_theme_rules_override_descendant_colours():
    """themeRules() must recolour descendants, not just body/headings."""
    text = _src()
    assert "body *:not(a):not(.bw-highlight)" in text, (
        "themeRules() no longer overrides descendant element colours. Book CSS "
        "like `p { color: #333 }` will beat the inherited body colour, leaving "
        "old text on the new background."
    )


def test_descendant_colour_rule_is_important():
    """The override must be !important — book CSS otherwise wins by specificity."""
    text = _src()
    # NB: match up to `},` — a plain `[^}]*` would stop at the `}` that closes
    # the `${t.fg}` template interpolation, not at the end of the rule.
    m = re.search(r'"body \*:not\(a\):not\(\.bw-highlight\)":\s*\{(.*?)\},', text, re.S)
    assert m, "descendant colour rule missing from themeRules()"
    assert "!important" in m.group(1), (
        "descendant colour override dropped !important; a book's own `.cls "
        "{ color: ... }` has higher specificity and would win."
    )


def test_rendered_event_pushes_theme_colours():
    """Sections rendered after a theme switch must get the override too."""
    text = _src()
    m = re.search(r'\.on\("rendered".*?\}\);', text, re.S)
    assert m, 'no rendition.on("rendered", ...) handler found'
    assert "pushThemeColoursToContents" in m.group(0), (
        'the "rendered" handler no longer pushes theme colours, so the NEXT '
        "chapter renders with the previous theme's text colour."
    )


def test_pages_mode_repaints_viewer_container():
    """Pages mode must repaint #epub-viewer on a theme switch.

    THE bug the user actually hit (confirmed live, Playwright, 2026-08-07):
    switching sepia -> dark in PAGES mode left `viewerBg` at sepia
    rgb(221,208,184) while the text area went dark rgb(11,11,13) — the visible
    "half rendered in both themes". Cause: the container background is set in
    applyRenditionTheme(), which early-returns on `if (!state.rendition)`, and
    pages mode never creates a rendition. So the container kept whatever colour
    initCustomPaginated() gave it at load time.

    applyCustomPageStyles() (called from applyPrefs on every switch) must set
    the container background itself.
    """
    text = _src()
    m = re.search(r"function applyCustomPageStyles\([^)]*\)\s*\{(.*?)\n\}", text, re.S)
    assert m, "applyCustomPageStyles() not found"
    body = m.group(1)
    assert "epub-viewer" in body and "containerBg" in body, (
        "applyCustomPageStyles() no longer repaints the #epub-viewer container "
        "with containerBg. In pages mode applyRenditionTheme() never runs "
        "(no rendition), so the container will keep the OLD theme colour while "
        "the text area switches — the two-tone reader bug."
    )


def test_pages_mode_has_theme_override():
    """Pages mode injects book CSS after container styles — needs its own override."""
    text = _src()
    assert "bw-pages-theme" in text, (
        "pages-mode colour override (#bw-pages-theme) missing; injectEpubStyles() "
        "runs after applyCustomPageStyles() and book colours would win."
    )
