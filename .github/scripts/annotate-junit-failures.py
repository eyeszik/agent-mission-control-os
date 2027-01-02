#!/usr/bin/env python3
"""Publish failing test cases as GitHub annotations.

Logs and uploaded artifacts are served from a blob host. A reviewer without
access to that host sees only "Process completed with exit code 1" and cannot
tell which test failed. Annotations come from the API instead, so they name the
failing test and its message where such a reviewer can read them.

Usage: annotate-junit-failures.py <junit.xml> [<junit.xml> ...]

Missing or unparsable reports are reported, not fatal: this runs in a failure()
step and must never mask the real failure with a parse error of its own.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_MESSAGE = 300


def first_line(text: str) -> str:
    stripped = (text or "").strip()
    if not stripped:
        return "no message"
    return stripped.splitlines()[0][:MAX_MESSAGE]


def explain(case: ET.Element, problem: ET.Element) -> str:
    """The message, plus pytest's own explanation of the assertion when there is one.

    pytest puts the terse summary in the attribute and the useful part -- the diff
    or the operator-facing reason -- in the element text, marked with ``E ``. Prefer
    those lines; fall back to the last non-empty line, then to the attribute alone.
    """
    message = first_line(problem.get("message") or "")
    lines = (problem.text or "").splitlines()
    marked = [line[2:].strip() for line in lines if line.startswith("E ")]
    candidates = marked or [line.strip() for line in lines if line.strip()]
    if candidates:
        # The last marked line is usually the concrete assertion; earlier ones may
        # be the reason it failed. Keep both when they differ.
        detail = first_line(candidates[-1])
        if len(candidates) > 1 and candidates[-2].startswith(("AssertionError", "Error")):
            detail = first_line(candidates[-2])
        if detail and detail not in message:
            message = f"{message} | {detail}"
    # Keep the failing frame. Without it an annotation reading "assert (404 ==
    # 200)" cannot be acted on: in this codebase a 404 is the domain's own
    # LookupError mapping, and which of three consecutive requests produced it is
    # only answerable from the line. The path is repo-relative, so it is also the
    # annotation's file, which puts it on the diff.
    for frame in reversed((problem.text or "").splitlines()):
        stripped = frame.strip()
        if stripped.startswith(">") or "test_" in stripped and ".py:" in stripped:
            return f"{message} @ {stripped.lstrip('> ')[:180]}"
    return message


def named(classname: str, name: str) -> str:
    """``test_file::test``, so the file is always what GitHub shows as the title.

    pytest puts a test's class after its file, and reports a file it could not import
    as a test with no class whose name is the whole dotted path.
    """
    parts = classname.split(".") if classname else name.split(".")
    at = next((i for i, part in enumerate(parts) if re.fullmatch(r"test_\w+", part)), None)
    if at is None:
        return f"{parts[-1] or '(unknown class)'}::{name}"
    return f"{parts[at]}::{'.'.join([*parts[at + 1:], name]) if classname else 'whole file'}"


def cases(path: Path) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as exc:
        print(f"::warning title=JUnit unreadable::{path}: {exc}")
        return found
    for case in root.iter("testcase"):
        # <error> is an exception, <failure> an assertion; both fail the run.
        problem = case.find("failure")
        if problem is None:
            problem = case.find("error")
        if problem is None:
            continue
        found.append((
            case.get("classname") or "",
            case.get("name") or "(unnamed test)",
            explain(case, problem),
        ))
    return found


def tail_of(path: Path, lines: int = 40) -> str:
    """The end of a log, as an annotation.

    A step that times out writes no junit at all: the process is killed before
    pytest can finish, so "no report" is the only thing the report can say. The
    pytest output that does exist is on stdout, and stdout is unreachable from a
    reviewer without blob access -- so the last lines of it are raised here,
    where they are readable. This is deliberately a warning, not an error: the
    failure itself already has one.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    tail = [line for line in text if line.strip()][-lines:]
    return " | ".join(tail)[:MAX_MESSAGE]


def main(argv: list[str]) -> int:
    paths = [Path(a) for a in argv[1:]]
    if not paths:
        print("::warning title=JUnit::no report paths were given")
        return 0

    offending: list[tuple[str, str, str]] = []
    read_any = False
    for path in paths:
        if not path.is_file():
            print(f"::warning title=JUnit missing::no report at {path}")
            continue
        read_any = True
        offending.extend(cases(path))

    if not read_any:
        print("No JUnit report was written, so the failing tests are unknown from here.")
        # A timed-out step writes no report and leaves its only evidence on
        # stdout, which a reviewer here cannot open. AMC_FAILURE_LOG names it.
        log = Path(__import__("os").environ.get("AMC_FAILURE_LOG") or "")
        if str(log) not in ("", ".") and log.is_file():
            print(f"::warning title=JUnit absent; log tail::{tail_of(log)}")
        return 0

    summary = Path(__import__("os").environ.get("GITHUB_STEP_SUMMARY") or "/dev/null")
    lines = [f"### {len(offending)} failing test(s)", ""]
    if offending:
        lines += ["```"] + [f"{named(c, n)} :: {m}" for c, n, m in offending] + ["```"]
    else:
        lines.append("The report contains no failing or erroring test cases.")
    try:
        with summary.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError:
        pass

    for classname, name, message in offending:
        # Annotation titles must be single-line and reasonably short.
        title = named(classname, name)[:200]
        print(f"::error title={title}::{message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
