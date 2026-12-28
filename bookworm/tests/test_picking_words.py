"""Highlights on a phone. Hit 2026-12-28.

Holding a word and moving the handles highlighted only the first word: Chrome tells
a page nothing while its handles move, and puts Google's search panel over the app
whenever it selects text. So on a touch screen the text can't be selected, and
components/picker.ts does the picking. Passages with a paragraph break, or words a
book shows in capitals, were saved and then never drawn again.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parents[1] / "frontend"
READER = (FRONT / "src/components/ReaderEpub.ts").read_text(encoding="utf-8")


def test_the_phone_does_not_select_in_either_way_of_reading():
    css = (FRONT / "src/styles/reader.css").read_text(encoding="utf-8")
    assert re.search(r"@media \(pointer: coarse\) \{ \.pages-wrapper \{ user-select: none", css)
    assert "@media (pointer: coarse) { * { -webkit-user-select: none !important" in READER
    assert READER.count("new Picker({") == 2


def test_a_colour_saves_at_once():
    """It waited for the note, and closing the note lost the highlight."""
    tap = READER[READER.index('querySelectorAll(".ann-color-btn")'):READER.index('getElementById("ann-copy")')]
    assert "commitAnnotation(" in tap and "openCommentSheet" not in tap


def test_touching_a_highlight_to_scroll_opens_nothing():
    assert '"markClicked"' not in READER


def test_the_whole_screen_is_used():
    """Asked for full screen, Android left an empty strip beside the camera."""
    m = json.loads((FRONT / "public/manifest.json").read_text())
    assert m["display"] == "standalone" and "display_override" not in m


def find(tmp_path, *cases):
    node = shutil.which("node")
    tsc = FRONT / "node_modules/.bin/tsc"
    if not node or not tsc.exists():
        pytest.skip("needs node and `npm install` in frontend/")
    subprocess.run([str(tsc), "--target", "es2022", "--module", "es2022", "--skipLibCheck", "--outDir", str(tmp_path),
                    str(FRONT / "src/components/passage.ts")], check=True, timeout=60)
    (tmp_path / "package.json").write_text('{"type": "module"}')
    (tmp_path / "run.js").write_text("import { findPassage } from './passage.js';\n"
                                    f"console.log(JSON.stringify({json.dumps(cases)}.map(([f, ...a]) => findPassage({{ full: f }}, ...a))));")
    out = subprocess.run([node, str(tmp_path / "run.js")], check=True, stdout=subprocess.PIPE, timeout=30)
    return json.loads(out.stdout)


def test_saved_passages_are_found_again(tmp_path):
    book = "The harbour, is a promise.\nHe asked\n  nobody. The harbour slept."
    assert find(tmp_path,
                [book, "HARBOUR, IS"],                   # as the book shows it
                [book, "promise.\n\nHe asked nobody"],   # paragraphs apart
                [book, "The harbour", 1],                # older: which one it was
                [book, "The harbour", 0, 40],            # newer: where it was
                [book, "The harbour", 5],                # better the wrong one than none
                [book, "elsewhere"]) == [[4, 15], [18, 44], [46, 57], [46, 57], [0, 11], None]


def test_words_stay_clear_of_the_camera():
    """Full screen sometimes included the part around the camera, and the text went under it."""
    css = (FRONT / "src/styles/reader.css").read_text(encoding="utf-8")
    assert re.search(r"\.reader-epub-shell \{ position: absolute; inset: env\(safe-area-inset-top\)", css)
    assert 'container.style.cssText' not in READER  # it put the page back over the whole screen
    assert "watchPageSize(wrapper);" in READER
