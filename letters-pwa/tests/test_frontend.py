"""Run the Node frontend harnesses as part of the normal pytest suite.

app.js has no build step and no browser in CI, so its logic is exercised by
small Node harnesses under tests/frontend/. They are wired in here so they run
with `pytest tests/` rather than rotting as scratch files nobody executes.

The harnesses deliberately stub BROWSER semantics rather than Node's. That
distinction is not academic: browsers return a number from setTimeout while
Node returns an object, and app.js is strict mode — so code that hangs a
property off a timer handle works under Node and throws TypeError in a real
browser. That exact bug shipped and was invisible to a Node-native harness.
"""
import os
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
FRONTEND = os.path.join(HERE, "frontend")

HARNESSES = sorted(
    f for f in os.listdir(FRONTEND) if f.endswith(".js")
) if os.path.isdir(FRONTEND) else []

node = shutil.which("node") or shutil.which("nodejs")


@pytest.mark.skipif(not node, reason="node is not installed")
@pytest.mark.parametrize("harness", HARNESSES)
def test_frontend_harness(harness):
    path = os.path.join(FRONTEND, harness)
    proc = subprocess.run([node, path], capture_output=True, text=True,
                          timeout=120)
    if proc.returncode != 0:
        pytest.fail("%s failed:\n%s\n%s"
                    % (harness, proc.stdout[-4000:], proc.stderr[-2000:]))


@pytest.mark.skipif(not node, reason="node is not installed")
def test_static_js_parses():
    """A syntax error in app.js is a blank screen for the recipient."""
    root = os.path.dirname(HERE)
    for rel in ("static/app.js", "sw.js"):
        target = os.path.join(root, rel)
        proc = subprocess.run([node, "--check", target],
                              capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, "%s: %s" % (rel, proc.stderr)


def test_harnesses_are_discovered():
    """Guard against the directory being emptied or renamed silently."""
    assert HARNESSES, "no frontend harnesses found in tests/frontend/"
