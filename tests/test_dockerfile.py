"""The image description is an OCI LABEL, kept verbatim in the Dockerfile.

`asome_ci.sh build` builds the Dockerfile of the repository root, so its content is part of the
project: these checks pin the OCI description and the whole set of instructions.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile"

FROM_LINE = "FROM python:3.12-slim"
LABEL_LINE = 'LABEL org.opencontainers.image.description="agent-demo test app"'
SOURCE_LINE = 'LABEL org.opencontainers.image.source="https://github.com/jochanan-ai/agent-demo"'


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


def test_dockerfile_is_from_and_label_only(instructions: list[str]) -> None:
    assert instructions == [FROM_LINE, LABEL_LINE, SOURCE_LINE]
