"""The image of the test app: the root Dockerfile is exactly the two expected instructions.

`asome_ci.sh build` and `.github/workflows/release.yml` build the repository root, so these two
lines are what the published image is made of; `renovate.json` moves `python:3.12-slim` only by
patch, never to another tag, which is what the literal here pins.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile"

BASE_IMAGE = "FROM python:3.12-slim"
DESCRIPTION = 'LABEL org.opencontainers.image.description="agent-demo test app"'


def dockerfile_bytes() -> bytes:
    # bytes, not text: a universal-newline read would hide a CRLF from the checks below
    return DOCKERFILE.read_bytes()


def dockerfile_text() -> str:
    return dockerfile_bytes().decode("utf-8")


def test_dockerfile_is_at_the_repository_root() -> None:
    assert DOCKERFILE.is_file(), "the repository root has no Dockerfile to build"


def test_dockerfile_is_exactly_the_two_instructions() -> None:
    assert dockerfile_text().splitlines() == [BASE_IMAGE, DESCRIPTION]


def test_dockerfile_has_no_stray_lines() -> None:
    data = dockerfile_bytes()
    assert data.endswith(b"\n") and not data.endswith(b"\n\n"), "one newline after the last instruction"
    assert b"\r" not in data and b"\t" not in data
