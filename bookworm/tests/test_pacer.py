"""The pacer (src/components/pacer.ts): how long it stays on a word, and where it goes on
from when the page changes under it. The rest was tried in a browser, in both ways of reading."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parents[1] / "frontend"
SRC = FRONT / "src"


@pytest.fixture(scope="module")
def run():
    if not shutil.which("node") or not (FRONT / "node_modules/esbuild").exists():
        pytest.skip("needs node, and npm install in frontend/")
    js = subprocess.run(["npx", "esbuild", str(SRC / "components/pacer.ts"), "--bundle", "--format=iife", "--global-name=P"],
                        cwd=FRONT, capture_output=True, text=True, check=True).stdout

    def go(expression):
        r = subprocess.run(["node", "-e", f"{js}\nconsole.log(JSON.stringify({expression}))"], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)
    return go


@pytest.mark.parametrize("wpm", [100, 215, 400])
def test_a_page_takes_what_the_speed_says(run, wpm):
    lengths = [3, 11, 1, 7, 4, 4, 9, 2] * 15
    for find in (0, 400):
        ends = run(f"P.plan({lengths}, {wpm}, {find})")
        assert ends == sorted(ends) and abs(ends[-1] - len(lengths) * 60000 / wpm) < 1


def test_long_words_take_longer(run):
    ends = run("P.plan([2, 12], 200)")
    assert ends[1] - ends[0] > 2 * ends[0]


def test_nothing_to_read_takes_no_time(run):
    assert run("P.plan([], 200, 400)") == []


def went(run, next_, waiting, was, part, start, end, paged):
    return run(f"P.goFrom({next_}, {json.dumps(waiting)}, {json.dumps(was)}, {{part: {part}, from: {start}, to: {end}, paged: {json.dumps(paged)}}})")


@pytest.mark.parametrize("paged", [True, False])
def test_going_on(run, paged):
    assert went(run, 0, True, None, 2, 40, 90, paged) == 40, "starts at the first word showing"
    assert went(run, 60, False, 2, 2, 40, 90, paged) == 60, "words settling doesn't lose the place"
    assert went(run, 90, True, 2, 2, 40, 90, paged) == 90, "waits at the last one, and doesn't begin again"
    assert went(run, 90, True, 2, 2, 90, 150, paged) == 90, "goes on when there's more"
    assert went(run, 60, False, 2, 2, 90, 150, paged) == 90, "turned early"
    assert went(run, 300, True, 2, 3, 0, 80, paged) == 0, "the next chapter"
    assert went(run, 90, True, 2, 2, 90, 90, paged) == 90, "a page with only a picture"


def test_going_back(run):
    assert went(run, 90, True, 2, 2, 0, 40, True) == 0, "a page back is read again"
    assert went(run, 90, True, 2, 2, 35, 85, False) == 85, "scrolling back a few lines isn't"


def test_it_never_turns_the_page_itself():
    pacer = (SRC / "components/pacer.ts").read_text()
    assert pacer.count("this.o.onward()") == 1
    assert "this.o.onward()" in pacer[pacer.index("tapped(): boolean"):pacer.index("moved(): void")]


def test_it_is_off_until_asked_for_and_not_in_pdfs():
    assert "pacer: false" in (SRC / "readerPrefs.ts").read_text()
    assert "acer" not in (SRC / "components/ReaderPdf.ts").read_text()
