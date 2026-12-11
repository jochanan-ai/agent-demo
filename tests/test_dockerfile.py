"""The image description is an OCI LABEL, kept verbatim in the Dockerfile.

`asome_ci.sh build` builds the Dockerfile of the repository root, so its content is part of the
project: these checks pin the OCI description and the whole set of instructions.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile"

FROM_LINE = "FROM python:3.12-slim"
LABEL_LINE = 'LABEL org.opencontainers.image.description="agent-demo test app"'
SOURCE_LINE = 'LABEL org.opencontainers.image.source="https://github.com/jochanan-ai/agent-demo"'

# Renovate pins the base image by digest, so the tag may be followed by @sha256:<digest>; an OCI
# digest is exactly 64 hexadecimal characters.
DIGEST_PATTERN = r"@sha256:[0-9a-f]{64}"
FROM_LINE_PATTERN = re.compile(rf"{re.escape(FROM_LINE)}(?:{DIGEST_PATTERN})?")


def is_from_line(line: str) -> bool:
    """True for the pinned base image line, with or without a digest."""
    return FROM_LINE_PATTERN.fullmatch(line) is not None


@pytest.fixture(scope="module")
def instructions() -> list[str]:
    """The non-empty lines of the Dockerfile, in order."""
    assert DOCKERFILE.is_file(), f"chybí Dockerfile v kořeni repozitáře: {DOCKERFILE}"
    return [line for line in DOCKERFILE.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_dockerfile_describes_the_image_with_an_oci_label(instructions: list[str]) -> None:
    assert LABEL_LINE in instructions, "chybí LABEL řádek v přesném znění"


def test_dockerfile_names_the_source_repository_once(instructions: list[str]) -> None:
    assert instructions.count(SOURCE_LINE) == 1, "řádek se zdrojem musí být přesně jeden"


def test_dockerfile_source_label_follows_the_description_label(instructions: list[str]) -> None:
    assert instructions.index(SOURCE_LINE) == instructions.index(LABEL_LINE) + 1


@pytest.mark.parametrize(
    ("line", "accepted"),
    [
        (FROM_LINE, True),
        (f"{FROM_LINE}@sha256:{'a' * 64}", True),
        (f"FROM python@sha256:{'b' * 64}", False),
        (f"{FROM_LINE}@sha256:{'c' * 63}", False),
        (f"{FROM_LINE}@sha256:{'d' * 63}g", False),
    ],
    ids=["bez digestu", "s digestem", "obraz bez tagu", "digest 63 znaků", "digest s nehex znakem"],
)
def test_from_line_condition_accepts_the_pinned_image_with_an_optional_digest(
    line: str, accepted: bool
) -> None:
    assert is_from_line(line) is accepted, f"neočekávaný výsledek podmínky pro {line!r}"


def test_dockerfile_is_from_and_label_only(instructions: list[str]) -> None:
    assert len(instructions) == 3, "Dockerfile musí obsahovat právě tři instrukce"
    assert is_from_line(instructions[0]), f"neplatný FROM řádek: {instructions[0]!r}"
    assert instructions[1:] == [LABEL_LINE, SOURCE_LINE]
