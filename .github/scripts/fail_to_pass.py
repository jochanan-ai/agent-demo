#!/usr/bin/env python3
"""fail-to-pass of an agent repository (asome-platform templates/agent-repo; navrh-automaticky-provoz-tovarny § 4).

    fail_to_pass.py select PR_DIR BASE_SHA HEAD_SHA OUT_DIR   copy the PR's added/changed test files onto the
                                                              base checkout (cwd), write OUT_DIR/files.txt
                                                              (the runnable test files)
    fail_to_pass.py verdict PR_DIR BASE_DIR BASE_SHA HEAD_SHA HEAD_REPORTS RUN_REPORTS
                                                              print exactly one
                                                              `::notice title=fail-to-pass::<word>`

The word is one of splněno | nesplněno | nelze určit | netýká se. JUnit and file names are written by the
agent's code, so nothing from them is ever printed: runner commands are switched off first
(`::stop-commands::`), XML is size-limited and refused with a DOCTYPE or entities, and every exception ends in
`nelze určit` (only the exception type goes to stderr). Standard library only. This script always runs from the
base branch, never from the PR; the dispatcher decides what the word means. Which files changed and the
stack come from git and the base tree, never from the artifact of the run that executes the PR's code (only its
JUnit reports are read). The diff is taken from the merge base, as `ci` tests the merge commit.

Known limit: with Gradle or Maven a compile error on the base (the new code is missing) leaves no JUnit, so
the word is `nelze určit` there, not `splněno`; only pytest reports collection errors as failures.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

DONE, NOT_DONE, UNKNOWN, NA = "splněno", "nesplněno", "nelze určit", "netýká se"
WORDS = (DONE, NOT_DONE, UNKNOWN, NA)

# Copy of `tiers.tests` of policies/dev.yaml (`make check` compares both lists).
TEST_PATTERNS = (
    "tests/**",
    "test/**",
    "**/tests/**",
    "**/test_*.py",
    "**/*_test.py",
    "**/*_test.go",
    "**/testdata/**",
    "**/fixtures/**",
    "**/__tests__/**",
    "**/*.test.*",
    "**/*.spec.*",
    "**/src/test/**",
    "**/src/jmh/**",
)

MAX_XML = 5 * 1024 * 1024  # one JUnit file
MAX_XML_TOTAL = 64 * 1024 * 1024
MAX_XML_FILES = 500
MAX_TEST_FILES = 500
DOCTYPE_RE = re.compile(r"<!\s*(doctype|entity)", re.I)
SHA_RE = re.compile(r"[0-9a-f]{7,64}")
JAVA_TEST_RE = re.compile(r"(?:^|/)src/test/(?:java|kotlin|groovy)/(.+)\.(?:java|kt|groovy)$")
STACKS = ("python", "gradle", "maven")


def glob_regex(pattern: str) -> re.Pattern[str]:
    """Anchored glob as the dispatcher reads it: `*` within a segment, `**` across ("**/x" also matches "x")."""
    out = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("/**", i) and i + 3 == len(pattern):
            out += "(?:/.*)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out)


_TEST_RES = [glob_regex(p) for p in TEST_PATTERNS]


def is_test_path(path: str) -> bool:
    return any(rx.fullmatch(path) for rx in _TEST_RES)


def runnable(path: str) -> bool:
    """A test file the template's stacks can run by name (pytest, Gradle, Maven)."""
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".py"):
        return name.startswith("test_") or name.endswith("_test.py")
    return bool(JAVA_TEST_RE.search(path))


def clean_path(name: str) -> str:
    if not name or name.startswith("/") or "\\" in name or any(ord(c) < 32 for c in name):
        raise ValueError("bad path")
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise ValueError("bad path")
    return name


# ------------------------------------------------------------------ select
def changed_files(pr_dir: str, base: str, head: str) -> list[tuple[str, str]]:
    if not (SHA_RE.fullmatch(base) and SHA_RE.fullmatch(head)):
        raise ValueError("bad sha")
    out = subprocess.run(
        ["git", "-C", pr_dir, "diff", "--merge-base", "--name-status", "--no-renames", "-z", base, head],
        check=True,
        capture_output=True,
        timeout=120,
    ).stdout.decode("utf-8")
    parts = out.split("\0")
    if parts and parts[-1] == "":
        parts.pop()
    if len(parts) % 2:
        raise ValueError("odd diff output")
    return [(parts[i][:1], clean_path(parts[i + 1])) for i in range(0, len(parts), 2)]


def plan(pr_dir: str, base: str, head: str) -> tuple[list[dict[str, object]], int, list[str]]:
    """(runnable tests with `new`, count of changed files that are neither tests nor *.md, files to overlay)."""
    tests: list[dict[str, object]] = []
    other = 0
    overlay: list[str] = []
    for status, path in changed_files(pr_dir, base, head):
        if is_test_path(path):
            if status in ("A", "M"):
                overlay.append(path)
                if runnable(path):
                    tests.append({"path": path, "new": status == "A"})
        elif not path.endswith(".md"):
            other += 1
    if len(overlay) > MAX_TEST_FILES:
        raise ValueError("too many test files")
    return tests, other, overlay


def select(pr_dir: str, base: str, head: str, out_dir: str, base_dir: str = ".") -> str | None:
    root = Path(base_dir).resolve()
    pr_root = Path(pr_dir).resolve()
    tests, _other, overlay = plan(pr_dir, base, head)
    for path in overlay:
        src, dst = pr_root / path, (root / path)
        if src.is_symlink() or not src.is_file() or not src.resolve().is_relative_to(pr_root):
            raise ValueError("not a regular file")
        if not dst.resolve().is_relative_to(root):
            raise ValueError("outside the checkout")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "files.txt").write_text("".join(f"{t['path']}\n" for t in tests))
    return None


def detect_stack(base_dir: str) -> str | None:
    """The stack of the base tree, as asome_ci.sh sees it (web and none: no verdict)."""
    d = Path(base_dir)
    if any((d / n).exists() for n in ("gradlew", "build.gradle", "build.gradle.kts")):
        return "gradle"
    if (d / "pom.xml").exists():
        return "maven"
    if any((d / n).exists() for n in ("pyproject.toml", "requirements-dev.lock", "requirements.lock")):
        return "python"
    return None


# ------------------------------------------------------------------ JUnit
Results = dict[tuple[str, str], str]  # (classname, name) -> pass | fail | skip


def read_junit(directory: str) -> Results:
    results: Results = {}
    files = total = 0
    for dirpath, _dirs, names in os.walk(directory, followlinks=False):
        for name in sorted(names):
            path = os.path.join(dirpath, name)
            # JaCoCo reports carry a DOCTYPE and are no tests
            if not name.endswith(".xml") or "jacoco" in name.lower() or os.path.islink(path):
                continue
            files += 1
            size = os.stat(path).st_size
            total += size
            if files > MAX_XML_FILES or size > MAX_XML or total > MAX_XML_TOTAL:
                raise ValueError("JUnit too large")
            with open(path, "rb") as fh:
                data = fh.read(MAX_XML + 1)
            text = data.decode("utf-8")
            if DOCTYPE_RE.search(text):
                raise ValueError("DOCTYPE or entity")
            root = ET.fromstring(text)  # noqa: S314 (no DOCTYPE, so no entities; size limited)
            if root.tag not in ("testsuite", "testsuites"):
                continue
            for case in root.iter("testcase"):
                key = (case.get("classname") or "", case.get("name") or "")
                if case.find("failure") is not None or case.find("error") is not None:
                    state = "fail"
                elif case.find("skipped") is not None:
                    state = "skip"
                else:
                    state = "pass"
                if results.get(key) != "fail":
                    results[key] = state
    return results


def module_names(path: str) -> set[str]:
    """How a collection error of a new test file is named in JUnit (pytest: the dotted or the plain path)."""
    return {path, path.removesuffix(".py").replace("/", "."), path.removesuffix(".py")}


def module_passes(head: Results, module: str) -> bool:
    return any(
        state == "pass" and (cls == module or cls.startswith(module + ".")) for (cls, _name), state in head.items()
    )


def decide(manifest: dict, stack: str | None, base: Results, head: Results) -> str:
    if manifest.get("version") != 1 or not isinstance(manifest.get("tests"), list):
        return UNKNOWN
    if manifest["other_changed"] == 0:
        return NA  # only tests or *.md changed
    tests = manifest["tests"]
    if not tests or stack not in STACKS or not base or not head:
        return UNKNOWN
    base_failed = {k for k, v in base.items() if v == "fail"}
    head_failed = {k for k, v in head.items() if v == "fail"}
    if base_failed & head_failed:
        return UNKNOWN  # the suite is red whatever the PR does
    new_modules = {m for t in tests if t["new"] for m in module_names(str(t["path"]))}
    done = False
    for cls, name in base_failed:
        if cls == "":  # a collection error
            if name not in new_modules:
                return UNKNOWN  # an old test file does not even collect: the suite does not run
            mod = name.replace("/", ".").removesuffix(".py")
            if not module_passes(head, mod):
                return UNKNOWN
            done = True
        elif head.get((cls, name)) == "pass":
            done = True
    return DONE if done else NOT_DONE


def verdict(pr_dir: str, base_dir: str, base: str, head: str, head_dir: str, run_dir: str) -> str:
    tests, other, _overlay = plan(pr_dir, base, head)
    manifest = {"version": 1, "tests": tests, "other_changed": other}
    base_res = read_junit(run_dir) if os.path.isdir(run_dir) else {}
    head_res = read_junit(head_dir) if os.path.isdir(head_dir) else {}
    return decide(manifest, detect_stack(base_dir), base_res, head_res)


# ------------------------------------------------------------------ main
def guarded(func: Callable[[], str | None], notice: bool) -> int:
    """Run `func` with runner commands off; print the one annotation (when `notice`) after they are back on."""
    token = secrets.token_hex(16)
    word: str | None = UNKNOWN
    print(f"::stop-commands::{token}", flush=True)
    try:
        word = func()
    except (Exception, SystemExit) as exc:
        print(f"fail_to_pass: {type(exc).__name__}", file=sys.stderr)
        word = UNKNOWN
    finally:
        sys.stderr.flush()
        print(f"::{token}::", flush=True)
    if notice:
        print(f"::notice title=fail-to-pass::{word if word in WORDS else UNKNOWN}", flush=True)
    return 0


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[1] if len(argv) > 1 else ""

    def run_select() -> str | None:
        _, _, pr_dir, base, head, out_dir = argv
        return select(pr_dir, base, head, out_dir)

    def run_verdict() -> str | None:
        _, _, pr_dir, base_dir, base, head, head_dir, run_dir = argv
        return verdict(pr_dir, base_dir, base, head, head_dir, run_dir)

    if cmd == "select":
        return guarded(run_select, notice=False)
    return guarded(run_verdict, notice=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
