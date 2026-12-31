"""The home screen icon is the one in icons/, whole, and phones notice a new one.

CineQueue's was a film reel that nearly filled the round part a phone shows, so
it looked like a close-up of something else."""
import json
import re
import struct
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
APPS = {"cinequeue": ("cinequeue-pwa/manifest.json", "cinequeue-pwa/static", ["cinequeue-pwa/static/index.html", "cinequeue-pwa/sw.js"]),
        "bookworm": ("bookworm/frontend/public/manifest.json", "bookworm/frontend/public", ["bookworm/frontend/index.html"]),
        "tally": ("tally-pwa/static/manifest.json", "tally-pwa/static", ["tally-pwa/static/index.html", "tally-pwa/static/sw.js"]),
        "stride": ("stride/static/manifest.json", "stride/static", ["stride/static/index.html", "stride/static/sw.js"]),
        "attic": ("attic/static/manifest.json", "attic/static", ["attic/static/index.html", "attic/static/sw.js"]),
        "acorn": ("acorn/static/manifest.json", "acorn/static", ["acorn/static/index.html", "acorn/static/sw.js"]),
        "latchkey": ("latchkey/static/manifest.json", "latchkey/static", ["latchkey/static/index.html", "latchkey/static/sw.js"])}


@pytest.mark.parametrize("app", APPS)
def test_icons(app):
    manifest, folder, others = APPS[app]
    icons = json.loads((REPO / manifest).read_text())["icons"]
    assert sorted((i["purpose"], i["sizes"]) for i in icons) == [
        ("any", "192x192"), ("any", "512x512"), ("maskable", "192x192"), ("maskable", "512x512")]
    seen = set()
    for i in icons:
        name, version = re.search(r"([^/]+\.png)\?v=(\d+)$", i["src"]).groups()
        seen.add(version)
        png = (REPO / folder / name).read_bytes()
        assert "%dx%d" % struct.unpack(">II", png[16:24]) == i["sizes"]
        # Colour type 2 has no transparency: a phone would show the gap as white.
        assert i["purpose"] == "any" or png[25] == 2
    text = "".join((REPO / f).read_text() for f in others)
    seen |= set(re.findall(r"(?:icon-[\w-]+\.png|favicon\.svg)\?v=(\d+)", text))
    assert len(seen) == 1 and not re.search(r'(?:icon-[\w-]+\.png|favicon\.svg)"', text), "raise every ?v= together"
