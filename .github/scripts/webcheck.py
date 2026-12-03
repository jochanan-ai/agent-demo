#!/usr/bin/env python3
"""CI for a plain web repository (HTML, PHP, JS, CSS): syntax checks, nothing installed, nothing fetched.

    webcheck.py PROJECT_DIR JUNIT_XML

Always three tests, one per kind of check (php -l, node --check, an HTML structure check), so the
test count does not change when the last file of a kind goes away (test_guard compares counts); a kind
without files passes. A kind WITH files but without its tool on the runner fails: a check that did not run
must not look like a pass. CSS has no check here (no parser in the image); that is said in the output.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

SKIP = {".git", "node_modules", "vendor"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
STRUCTURAL = {"div", "span", "section", "article", "nav", "main", "form", "table", "ul", "ol",
              "script", "style", "a", "header", "footer"}  # fmt: skip


def files(root: Path, *suffixes: str) -> list[Path]:
    found = (p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in suffixes)
    return sorted(p for p in found if not SKIP & set(p.parts))


def run_each(root: Path, paths: list[Path], cmd: list[str], tool: str) -> list[str]:
    if not paths:
        return []
    try:
        subprocess.run([tool, "--version"], capture_output=True, check=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return [f"{tool} není na runneru, a repozitář má {len(paths)} souborů, které by se jím kontrolovaly"]
    problems = []
    for p in paths:
        r = subprocess.run([*cmd, str(p)], capture_output=True, text=True, timeout=120, check=False)
        if r.returncode != 0 and p.suffix == ".js" and tool == "node" and es_module_ok(p):
            continue  # import/export: a module for <script type="module">
        if r.returncode != 0:
            problems.append(f"{p.relative_to(root)}: {(r.stdout + r.stderr).strip()[:300]}")
    return problems


def es_module_ok(path: Path) -> bool:
    """The same file as an ES module (node reads .js as CommonJS unless a package.json says otherwise)."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "m.mjs"
        shutil.copyfile(path, copy)
        return (
            subprocess.run(["node", "--check", str(copy)], capture_output=True, timeout=120, check=False).returncode
            == 0
        )


class Structure(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, int]] = []
        self.problems: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in STRUCTURAL and tag not in VOID:
            self.stack.append((tag, self.getpos()[0]))

    def handle_endtag(self, tag: str) -> None:
        if tag not in STRUCTURAL:
            return
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
        else:
            self.problems.append(f"řádek {self.getpos()[0]}: </{tag}> bez odpovídajícího <{tag}>")

    def close(self) -> None:
        super().close()
        self.problems += [f"řádek {line}: <{tag}> není uzavřen" for tag, line in self.stack]


def html_problems(root: Path, paths: list[Path]) -> list[str]:
    out = []
    for p in paths:
        parser = Structure()
        try:
            parser.feed(p.read_text(errors="replace"))
            parser.close()
        except Exception as e:
            parser.problems.append(str(e)[:200])
        out += [f"{p.relative_to(root)}: {m}" for m in parser.problems[:5]]
    return out


def main(argv: list[str]) -> int:
    root, out = Path(argv[1]).resolve(), Path(argv[2])
    php = [p for p in files(root, ".php", ".phtml") if "<?" in p.read_text(errors="replace")]
    results = {
        "php-lint": run_each(root, php, ["php", "-l"], "php"),
        "js-syntax": run_each(root, files(root, ".js", ".mjs", ".cjs"), ["node", "--check"], "node"),
        "html-structure": html_problems(root, files(root, ".html", ".htm")),
    }
    cases = []
    for name, problems in results.items():
        body = ""
        if problems:
            body = f"<failure message={quoteattr(problems[0][:200])}>{escape(chr(10).join(problems))}</failure>"
        cases.append(f'<testcase classname="web" name="{name}">{body}</testcase>')
        print(f"{name}: {'selhalo' if problems else 'v pořádku'}")
        for line in problems:
            print(f"  {line}")
    print("CSS: bez kontroly (v image není parser)")
    failed = sum(1 for p in results.values() if p)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<testsuite name="web" tests="{len(cases)}" failures="{failed}">'
        + "".join(cases)
        + "</testsuite>\n"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
