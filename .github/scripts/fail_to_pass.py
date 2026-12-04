#!/usr/bin/env python3
"""fail-to-pass of an agent repository (asome-platform templates/agent-repo; navrh-automaticky-provoz-tovarny § 4).

    fail_to_pass.py select PR_DIR BASE_SHA HEAD_SHA OUT_DIR   copy the PR's added/changed test files onto the
                                                              base checkout (cwd), write OUT_DIR/files.txt
                                                              (the runnable test files)
    fail_to_pass.py verdict PR_DIR BASE_DIR BASE_SHA HEAD_SHA HEAD_REPORTS RUN_REPORTS
                                                              print exactly one
                                                              `::notice title=fail-to-pass::<word>`
    fail_to_pass.py select-old PR_DIR BASE_SHA HEAD_SHA OUT_DIR
                                                              write OUT_DIR/files.txt: the modified Python test
                                                              files whose merge-base versions restore-old brings
                                                              back (nothing is run or copied)
    fail_to_pass.py restore-old PR_DIR BASE_SHA HEAD_SHA      overwrite the PR checkout's modified or deleted test
                                                              files with their merge-base versions (exit 1: nothing
                                                              is written)
    fail_to_pass.py old-verdict PR_DIR BASE_DIR BASE_SHA HEAD_SHA RUN_REPORTS
                                                              print exactly one
                                                              `::notice title=stare-testy::<word>`
    any other command                                         exit 2

The word is one of splněno | nesplněno | nelze určit | netýká se. JUnit and file names are written by the
agent's code, so nothing from them is ever printed: runner commands are switched off first
(`::stop-commands::`), XML is size-limited and refused with a DOCTYPE or entities, and every exception ends in
`nelze určit` (only the exception type goes to stderr). Standard library only. This script always runs from the
base branch, never from the PR; the dispatcher decides what the word means. Which files changed and the
stack come from git and the base tree, never from the artifact of the run that executes the PR's code (only its
JUnit reports are read). The diff is taken from the merge base, as `ci` tests the merge commit.

Known limit: with Gradle or Maven a compile error on the base (the new code is missing) leaves no JUnit, so
the word is `nelze určit` there, not `splněno`; only pytest reports collection errors as failures.

A modified Python test file that does not even collect on the base (the PR adds an import of a new name to it) is
`nelze určit`, unless git shows that every old top-level statement is unchanged, the PR added test functions, and
all of them passed on the head (navrh-followup-tovarny § 4.2). Both come from `git show` of the merge base and of the
head in the job `fail-to-pass` only (the PR is a sparse checkout there); nothing of it is read from an artifact.

Old tests on new code (navrh-tovarna-renovate-stare-testy A, R2-9 to R2-13, R3-4 to R3-6; a measurement, no gate): the
word of `old-verdict` is projdou | selžou | nelze určit | netýká se. The tests come from the `ast` of the merge-base
version of each modified Python test file, never from JUnit; a skipped or xfailed case, a missing case, a collection
error, a missing report or anything over the limits (50 files, 1 MiB each, non-Python) is `nelze určit`. Limit: a test
that was already red on the base cannot be told apart.
"""

from __future__ import annotations

import ast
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
OLD_PASS, OLD_FAIL = "projdou", "selžou"
OLD_WORDS = (OLD_PASS, OLD_FAIL, UNKNOWN, NA)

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
MAX_SRC = 1 << 20  # one Python test file read from git for the analysis of a modified file
MAX_ANALYSED = 50  # modified test files analysed per PR; more: the rest stays undeterminable
GIT_ENV = {
    **os.environ,
    "GIT_NO_LAZY_FETCH": "1",
}  # second guard (git >= 2.44): a missing blob is never fetched; the first is `-c protocol.allow=never`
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


def git_bytes(pr_dir: str, rev: str, path: str) -> bytes:
    """A file of a commit, from git only (the working tree of a sparse checkout does not have it)."""
    spec = f"{rev}:{path}"
    size = subprocess.run(
        ["git", "-c", "protocol.allow=never", "-C", pr_dir, "cat-file", "-s", spec],
        check=True,
        capture_output=True,
        timeout=60,
        env=GIT_ENV,
    ).stdout.decode("ascii")
    if int(size.strip()) > MAX_SRC:
        raise ValueError("too big")
    data = subprocess.run(
        ["git", "-c", "protocol.allow=never", "-C", pr_dir, "show", spec],
        check=True,
        capture_output=True,
        timeout=60,
        env=GIT_ENV,
    ).stdout
    return data


def git_blob(pr_dir: str, rev: str, path: str) -> str:
    """A file of a commit as text."""
    return git_bytes(pr_dir, rev, path).decode("utf-8")


def _has_names(old: ast.ImportFrom, new: ast.ImportFrom) -> bool:
    """`new` imports the same module as `old` and at least its names, with the same aliases."""
    if (old.module, old.level) != (new.module, new.level):
        return False
    have = {(a.name, a.asname) for a in new.names}
    return all((a.name, a.asname) in have for a in old.names)


def old_unchanged(old_src: str, new_src: str) -> bool:
    """Every top-level statement of the old file is in the new one, identical and in the same relative order (an
    `ImportFrom` may only gain names), and the module docstring is the same (§ 4.1 point 1). Any doubt is False."""
    try:
        if len(old_src) > MAX_SRC or len(new_src) > MAX_SRC:
            return False
        old, new = ast.parse(old_src), ast.parse(new_src)
        if ast.get_docstring(old, clean=False) != ast.get_docstring(new, clean=False):
            return False
        new_dumps = [ast.dump(n, include_attributes=False) for n in new.body]  # once, not per old statement
        j = 0
        for stmt in old.body:
            dumped = ast.dump(stmt, include_attributes=False)
            while j < len(new.body):
                cand = new.body[j]
                same = dumped == new_dumps[j]
                j += 1
                grown = isinstance(stmt, ast.ImportFrom) and isinstance(cand, ast.ImportFrom) and _has_names(stmt, cand)
                if same or grown:
                    break
            else:
                return False
        return True
    except Exception:  # syntax error, too deep a tree: undeterminable is the safe answer
        return False


def collect_test_ids(src: str) -> set[tuple[str, str]]:
    """(class or "", function) of the module's `test_*` functions and the `test_*` methods of its `Test*` classes."""
    out: set[tuple[str, str]] = set()
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_"):
            out.add(("", node.name))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for sub in node.body:
                if isinstance(sub, ast.FunctionDef | ast.AsyncFunctionDef) and sub.name.startswith("test_"):
                    out.add((node.name, sub.name))
    return out


def analyze(pr_dir: str, merge_base: str, head: str, path: str) -> tuple[bool, list[str]]:
    """(old_unchanged, added tests as `func` or `Class::func`) of a modified test file; (False, []) on any doubt."""
    try:
        old_src, new_src = git_blob(pr_dir, merge_base, path), git_blob(pr_dir, head, path)
        if not old_unchanged(old_src, new_src):
            return False, []
        added = sorted(collect_test_ids(new_src) - collect_test_ids(old_src))
        return True, [f"{c}::{f}" if c else f for c, f in added]
    except Exception:  # git, decoding, parsing: the word stays `nelze určit`
        return False, []


def plan(pr_dir: str, base: str, head: str, analyse: bool = False) -> tuple[list[dict[str, object]], int, list[str]]:
    """(runnable tests with `new`, count of changed files that are neither tests nor *.md, files to overlay).
    With `analyse` (only the job `fail-to-pass`, where nothing of the PR runs) a modified Python test also gets
    `old_unchanged` and `added_tests`, read with `git show` from the merge base and the head."""
    tests: list[dict[str, object]] = []
    other = 0
    overlay: list[str] = []
    mb = ""
    analysed = 0
    for status, path in changed_files(pr_dir, base, head):
        if is_test_path(path):
            if status in ("A", "M"):
                overlay.append(path)
                if runnable(path):
                    entry: dict[str, object] = {"path": path, "new": status == "A"}
                    if analyse and status == "M" and path.endswith(".py") and analysed < MAX_ANALYSED:
                        analysed += 1
                        mb = (
                            mb
                            or subprocess.run(
                                ["git", "-C", pr_dir, "merge-base", base, head],
                                check=True,
                                capture_output=True,
                                timeout=60,
                            )
                            .stdout.decode("ascii")
                            .strip()
                        )
                        unchanged, added = analyze(pr_dir, mb, head, path)
                        entry.update(old_unchanged=unchanged, added_tests=added)
                    tests.append(entry)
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


def added_tests_pass(head: Results, path: str, added: list[str]) -> bool:
    """Every added test has a case in the head report and no case of it failed or was skipped."""
    index: dict[tuple[str, str], list[str]] = {}  # (classname, name without [params]) -> states, built once
    for (cls, name), state in head.items():
        index.setdefault((cls, name.split("[", 1)[0]), []).append(state)
    for test in added:
        klass, _, func = test.rpartition("::")
        dotted = path.removesuffix(".py").replace("/", ".")
        states = list(index.get((f"{dotted}.{klass}" if klass else dotted, func), []))
        for cls in ("", dotted):  # a runner that names a case by its node id
            states += index.get((cls, "::".join([path, *([klass] if klass else []), func])), [])
        if not states or any(s != "pass" for s in states):
            return False
    return True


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
    # a modified file counts only when git showed its old part unchanged and the PR added tests (§ 4.2)
    changed_modules = {
        m: t
        for t in tests
        if not t["new"] and t.get("old_unchanged") is True and t.get("added_tests")
        for m in module_names(str(t["path"]))
    }
    done = False
    for cls, name in base_failed:
        if cls == "":  # a collection error
            if name in changed_modules:
                t = changed_modules[name]
                added = [a for a in t["added_tests"] if isinstance(a, str)]
                if len(added) != len(t["added_tests"]) or not added_tests_pass(head, str(t["path"]), added):
                    return UNKNOWN
                done = True
                continue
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
    tests, other, _overlay = plan(pr_dir, base, head, analyse=True)
    manifest = {"version": 1, "tests": tests, "other_changed": other}
    base_res = read_junit(run_dir) if os.path.isdir(run_dir) else {}
    head_res = read_junit(head_dir) if os.path.isdir(head_dir) else {}
    return decide(manifest, detect_stack(base_dir), base_res, head_res)


# ------------------------------------------------------------------ old tests on new code
REGULAR_MODES = ("100644", "100755")  # not 120000 (a symlink) and not 160000 (a submodule)


def merge_base_of(pr_dir: str, base: str, head: str) -> str:
    out = subprocess.run(
        ["git", "-C", pr_dir, "merge-base", base, head], check=True, capture_output=True, timeout=60
    ).stdout.decode("ascii")
    return out.strip()


def blob_mode(pr_dir: str, rev: str, path: str) -> str:
    """The git mode of a path in a commit (a regular blob has 100644 or 100755), read from the tree object."""
    out = subprocess.run(
        ["git", "-c", "protocol.allow=never", "-C", pr_dir, "ls-tree", "-z", rev, "--", path],
        check=True,
        capture_output=True,
        timeout=60,
        env=GIT_ENV,
    ).stdout.decode("utf-8")
    meta, _, name = out.rstrip("\0").partition("\t")
    fields = meta.split(" ")
    if len(fields) != 3 or name != path or fields[1] != "blob":
        raise ValueError("not a blob")
    return fields[0]


def old_plan(pr_dir: str, base: str, head: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(files to restore as (status, path), modified runnable test files). Restored: every modified or deleted
    path of TEST_PATTERNS, helpers and conftests too; counted as tests: only modified runnable test files. An
    added test file stays as the PR has it; a type change (a symlink swapped in) is refused."""
    restore: list[tuple[str, str]] = []
    tests: list[str] = []
    for status, path in changed_files(pr_dir, base, head):
        if not is_test_path(path):
            continue
        if ".git" in path.split("/") or status not in ("A", "M", "D"):
            raise ValueError("refused path or status")
        if status in ("M", "D"):
            restore.append((status, path))
        if status == "M" and runnable(path):
            tests.append(path)
    if len(restore) > MAX_ANALYSED or len(tests) > MAX_ANALYSED:
        raise ValueError("too many test files")
    return restore, tests


def old_versions(pr_dir: str, base: str, head: str) -> tuple[list[tuple[str, bytes]], list[str]]:
    """The merge-base content of every file to restore and the modified tests; both blobs must be regular files."""
    restore, tests = old_plan(pr_dir, base, head)
    mb = merge_base_of(pr_dir, base, head)
    files: list[tuple[str, bytes]] = []
    for status, path in restore:
        if blob_mode(pr_dir, mb, path) not in REGULAR_MODES:
            raise ValueError("not a regular blob")
        if status == "M" and blob_mode(pr_dir, head, path) not in REGULAR_MODES:
            raise ValueError("not a regular blob")
        files.append((path, git_bytes(pr_dir, mb, path)))
    return files, tests


def select_old(pr_dir: str, base: str, head: str, out_dir: str) -> str | None:
    """files.txt: the modified Python test files to run. Written only when restore-old would succeed on every file."""
    _files, tests = old_versions(pr_dir, base, head)
    py = [t for t in tests if t.endswith(".py")]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "files.txt").write_text("".join(f"{t}\n" for t in py))
    return None


def restore_old(pr_dir: str, base: str, head: str) -> str | None:
    """Overwrite the PR checkout with the merge-base versions. Every check comes before the first write."""
    root = Path(pr_dir).resolve()
    files, _tests = old_versions(pr_dir, base, head)
    targets: list[tuple[Path, bytes]] = []
    for path, data in files:
        cur = root
        for part in path.split("/"):
            cur = cur / part
            if cur.is_symlink():
                raise ValueError("symlink in the path")
        if not cur.resolve().is_relative_to(root) or (cur.exists() and not cur.is_file()):
            raise ValueError("outside the checkout")
        targets.append((cur, data))
    for dst, data in targets:
        dst.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
    return None


def old_verdict(pr_dir: str, base_dir: str, base: str, head: str, run_dir: str) -> str:
    """The word for the old versions of the modified tests run on the new code (git decides what was expected)."""
    _restore, tests = old_plan(pr_dir, base, head)
    if not tests:
        return NA
    if any(not t.endswith(".py") for t in tests) or detect_stack(base_dir) != "python":
        return UNKNOWN
    mb = merge_base_of(pr_dir, base, head)
    expected = [(t, c, f) for t in tests for c, f in sorted(collect_test_ids(git_blob(pr_dir, mb, t)))]
    if not expected or not os.path.isdir(run_dir):
        return UNKNOWN
    res = read_junit(run_dir)
    if not res:
        return UNKNOWN
    index: dict[tuple[str, str], list[str]] = {}
    for (cls, name), state in res.items():
        index.setdefault((cls, name.split("[", 1)[0]), []).append(state)
    unknown = any(cls == "" and state == "fail" for (cls, _n), state in res.items())  # a collection error
    for path, klass, func in expected:
        dotted = path.removesuffix(".py").replace("/", ".")
        states = index.get((f"{dotted}.{klass}" if klass else dotted, func), [])
        if "fail" in states:
            return OLD_FAIL
        if not states or "skip" in states:  # missing, skipped and xfailed cases prove nothing
            unknown = True
    return UNKNOWN if unknown else OLD_PASS


# ------------------------------------------------------------------ main
def guarded(
    func: Callable[[], str | None], notice: str | None, words: tuple[str, ...] = WORDS, strict: bool = False
) -> int:
    """Run `func` with runner commands off; print the one annotation (titled `notice`, when given) after they are
    back on. `strict`: an exception is exit 1 (restore-old must stop the job), otherwise the word is `nelze určit`."""
    token = secrets.token_hex(16)
    word: str | None = UNKNOWN
    code = 0
    print(f"::stop-commands::{token}", flush=True)
    try:
        word = func()
    except (Exception, SystemExit) as exc:
        print(f"fail_to_pass: {type(exc).__name__}", file=sys.stderr)
        word = UNKNOWN
        code = 1 if strict else 0
    finally:
        sys.stderr.flush()
        print(f"::{token}::", flush=True)
    if notice:
        print(f"::notice title={notice}::{word if word in words else UNKNOWN}", flush=True)
    return code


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

    def run_select_old() -> str | None:
        _, _, pr_dir, base, head, out_dir = argv
        return select_old(pr_dir, base, head, out_dir)

    def run_restore_old() -> str | None:
        _, _, pr_dir, base, head = argv
        return restore_old(pr_dir, base, head)

    def run_old_verdict() -> str | None:
        _, _, pr_dir, base_dir, base, head, run_dir = argv
        return old_verdict(pr_dir, base_dir, base, head, run_dir)

    if cmd == "select":
        return guarded(run_select, notice=None)
    if cmd == "verdict":
        return guarded(run_verdict, notice="fail-to-pass")
    if cmd == "select-old":
        return guarded(run_select_old, notice=None)
    if cmd == "restore-old":
        return guarded(run_restore_old, notice=None, strict=True)
    if cmd == "old-verdict":
        return guarded(run_old_verdict, notice="stare-testy", words=OLD_WORDS)
    print("fail_to_pass: unknown command", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
