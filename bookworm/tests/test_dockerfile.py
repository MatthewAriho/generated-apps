"""Regression: Bookworm Docker build must not depend on apt / network.

Root cause of a deploy failure (2026-08-07): the backend Dockerfile ran
`apt-get update && apt-get install -y libgl1 libglib2.0-0`. Those libs were
vestigial OpenCV runtime deps — nothing in the backend imports cv2. On the NAS
the build could not resolve deb.debian.org ("Temporary failure resolving
'deb.debian.org'"), so the apt step failed with exit code 100 and the whole
`docker compose up --build` deploy died.

Fix: PyMuPDF and Pillow ship self-contained manylinux wheels, so no system libs
are needed. The apt step was removed. This test fails if any apt step is
reintroduced — that would re-couple the image build to package-mirror network
access and can break the deploy again. If you truly need a system package,
prefer a base image that already includes it over an in-build apt-get.
"""
from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parents[1] / "backend" / "Dockerfile"


def test_dockerfile_exists():
    assert DOCKERFILE.is_file(), f"missing Dockerfile at {DOCKERFILE}"


def test_no_apt_get_in_dockerfile():
    # Ignore comment lines so this file's own explanatory NOTE doesn't trip it;
    # only real build instructions matter.
    instructions = [
        ln for ln in DOCKERFILE.read_text().splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    offending = [ln for ln in instructions if "apt-get" in ln or "apt " in ln]
    assert not offending, (
        "backend/Dockerfile reintroduced apt: "
        f"{offending}. The build now needs deb.debian.org network access, "
        "which failed the NAS deploy. PyMuPDF/Pillow wheels need no system "
        "libs — drop the apt step."
    )
