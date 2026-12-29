"""What the reader measures (src/readingClock.ts), without a book or a server.

It used to send a start and an end twice a minute, and the server guessed the words from
how far through the book you'd got. Putting the phone down added five minutes, and a save
without a connection lost the reading."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parents[1] / "frontend"
SRC = FRONT / "src"

SETUP = """
let t = 0;
const clock = readingClock(() => t);
const page = (n, part = 0, pages = 10) => clock.see({ part, from: n * 120, to: (n + 1) * 120, total: pages * 120 });
const line = (at, screen = 150, total = 2000) => clock.see({ part: 0, from: at, to: Math.min(total, at + screen), total });
const wait = (s) => { t += s * 1000; };
"""


def run(steps: str):
    """[words, seconds, passed, seconds before] for each stretch."""
    if not shutil.which("node") or not (FRONT / "node_modules/esbuild").exists():
        pytest.skip("needs node, and npm install in frontend/")
    js = subprocess.run(["npx", "esbuild", str(SRC / "readingClock.ts"), "--format=cjs"], cwd=FRONT,
                        capture_output=True, text=True, check=True).stdout
    out = "console.log(JSON.stringify(clock.take().map((r) => [r.words, (new Date(r.end) - new Date(r.start)) / 1000, r.passed, r.before])));"
    r = subprocess.run(["node", "-e", f"{js}\n{SETUP}\n{steps}\n{out}"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_turning_pages():
    assert run("page(0); wait(30); page(1); wait(40); page(2);") == [[120, 30, True, 0], [120, 40, True, 0]]


def test_into_the_next_chapter():
    assert run("page(9); wait(30); page(0, 1); wait(20); page(1, 1);") == [[120, 30, True, 0], [120, 20, True, 0]]


def test_a_jump_does_not_pass_the_words_between():
    assert run("page(0); wait(30); page(7); wait(20); page(8);") == [[120, 30, False, 0], [120, 20, True, 0]]
    assert run("page(2); wait(30); page(0, 3);") == [[120, 30, False, 0]]


def test_looking_back_a_page_adds_time_but_no_words():
    assert run("page(0); wait(30); page(1); wait(5); page(0); wait(5); page(1); wait(20); page(2);") == [
        [120, 30, True, 0], [120, 30, True, 0]]


def test_scrolling_a_few_lines_at_a_time():
    """Judged line by line, half of them would look like flicking."""
    assert run("line(0); wait(20); for (const at of [30, 60, 90, 120]) { line(at); wait(5); } line(150);") == [
        [120, 35, True, 0]]


def test_putting_the_book_down_and_coming_back():
    assert run("page(0); wait(30); page(1); wait(25); clock.pause(); wait(3600); clock.resume(); wait(10); page(2);") == [
        [120, 30, True, 0], [120, 25, False, 0], [120, 10, True, 25]]


def test_nothing_is_sent_twice():
    assert run("page(0); wait(30); page(1); clock.take(); wait(30); page(2);") == [[120, 30, True, 0]]


def test_closing_right_after_opening_is_nothing():
    assert run("page(0); wait(0.4); clock.pause();") == []


def test_reading_waits_on_the_phone_until_it_arrives():
    unsent = (SRC / "unsent.ts").read_text()
    assert "localStorage.setItem" in unsent
    for reader in ("ReaderEpub.ts", "ReaderPdf.ts"):
        text = (SRC / "components" / reader).read_text()
        assert "saveReading(" in text and "progressApi.update(" not in text
        assert text.count("clock.pause()") == 2, "stops when the app is hidden, and when the book is closed"
    assert 'addEventListener("online"' in (SRC / "main.ts").read_text()
