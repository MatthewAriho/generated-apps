"""The look, as far as a test can see it. See ../design.md at the top of the repo."""
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
SRC = APP / "frontend" / "src"
THEMES = {
    name: dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-f]{6})", body))
    for name, body in re.findall(r'\[data-theme="(\w+)"\]\s*\{(.*?)\}', (SRC / "styles/themes.css").read_text(), re.S)
}


def contrast(a: str, b: str) -> float:
    def light(c):
        v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b_ = (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_all_eight_themes_are_still_here():
    names = {"midnight", "dark", "ocean", "forest", "ember", "lavender", "light", "cream"}
    assert set(THEMES) == names
    assert set(re.findall(r'id: "(\w+)"', (SRC / "theme.ts").read_text())) == names


@pytest.mark.parametrize("theme", sorted(THEMES))
def test_theme_is_readable(theme):
    t = THEMES[theme]
    pairs = [("--ink", "--bg"), ("--ink", "--surface"), ("--muted", "--bg"), ("--muted", "--surface"),
             ("--accent", "--bg"), ("--accent", "--surface"), ("--on-accent", "--accent"), ("--ink", "--line"),
             ("--snack-ink", "--snack"), ("--snack-act", "--snack")]
    poor = {f"{a} on {b}": round(contrast(t[a], t[b]), 2) for a, b in pairs if contrast(t[a], t[b]) < 4.5}
    white = contrast("#ffffff", t["--band"])
    assert not poor and white >= 4.5, (poor, white)


def test_paper_is_readable():
    text = (SRC / "components/readerChrome.ts").read_text()
    for paper in ("light", "sepia", "dark"):
        c = dict(re.findall(r'"(--[\w-]+)": "(#[0-9a-f]{6})"', re.search(rf"\b{paper}:\s*\{{(.*?)\}}", text, re.S).group(1)))
        for a, b in (("--ink", "--bg"), ("--ink", "--surface"), ("--muted", "--bg"), ("--muted", "--surface"),
                     ("--accent", "--bg"), ("--accent", "--surface"), ("--on-accent", "--accent"), ("--ink", "--line")):
            assert contrast(c[a], c[b]) >= 4.5, (paper, a, b, contrast(c[a], c[b]))


def test_family_css_is_the_same_in_every_app():
    mine = (SRC / "styles/family.css").read_text()
    for other in ("stride", "attic", "acorn", "latchkey", "tally-pwa", "cinequeue-pwa"):
        assert (APP.parent / other / "static/family.css").read_text() == mine, f"{other} has a different family.css"


def test_no_emoji_or_native_popups():
    for f in [*SRC.rglob("*.ts"), APP / "frontend/index.html"]:
        text = f.read_text()
        assert not re.search("[\U0001F300-\U0001FAFF\u2600-\u27BF]", text), f"{f.name} has an emoji"
        assert not re.search(r"(?<![\w.])(alert|confirm|prompt)\(", text), f"{f.name} opens a browser popup"


def test_service_worker_leaves_the_neighbours_alone():
    """Tally, CineQueue and the rest live at the same address and share its caches."""
    for f in (APP / "frontend/public/sw.js", APP / "nginx/nuke-sw.js", SRC / "pages/Settings.ts"):
        text = f.read_text()
        assert "caches.delete" in text
        assert text.count('startsWith("bookworm-")') >= text.count("caches.delete"), f"{f.name} deletes every cache"


def test_two_highlights_in_a_chapter_get_their_own_ids():
    """Page mode called both of them "first match in chapter 3", so the second replaced the first."""
    assert "`pages:${chapter}:0:${p.start}`" in (SRC / "components/ReaderEpub.ts").read_text()


def test_nothing_is_loaded_from_another_site():
    for f in [*SRC.rglob("*.ts"), *SRC.rglob("*.css"), APP / "frontend/index.html"]:
        assert not re.search(r"cdnjs|jsdelivr|unpkg|fonts\.googleapis", f.read_text()), f.name
