"""Screen and apply one untrusted unified diff to an in-memory snapshot.

Only text edits of existing, explicitly allowed files are accepted. Creation, deletion, rename, mode, symlink,
submodule and binary operations have no accepted syntax, so they are refused rather than filtered. ``git apply``
runs in an empty scratch directory with a scrubbed environment; the repository is never touched.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

from .contracts import safe_repo_path

_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
_INDEX = re.compile(r"^index [0-9a-f]{4,64}\.\.[0-9a-f]{4,64}(?: 100644)?$")
GIT_ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1"}


class PatchRejected(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def _skip_hunk(lines: list[str], index: int, header: re.Match) -> int:
    old, new = (int(n) if n is not None else 1 for n in header.groups())
    while old > 0 or new > 0:
        if index >= len(lines):
            raise PatchRejected("TRUNCATED_HUNK")
        mark = lines[index][:1]
        if mark not in {" ", "-", "+", "\\", ""}:
            raise PatchRejected("MALFORMED_HUNK")
        old -= mark in {" ", "-", ""}
        new -= mark in {" ", "+", ""}
        index += 1
    return index


def _file_header(lines: list[str], index: int) -> str:
    target = lines[index + 1] if index + 1 < len(lines) else ""
    old, new = lines[index][4:].split("\t")[0], target[4:].split("\t")[0]
    if not target.startswith("+++ ") or not old.startswith("a/") or not new.startswith("b/") or old[2:] != new[2:]:
        raise PatchRejected("UNSUPPORTED_PATCH_OPERATION", "only in-place edits of one path are accepted")
    try:
        return safe_repo_path(new[2:])
    except ValueError as exc:
        raise PatchRejected("PATH_REJECTED", str(exc)[:200]) from None


def patched_paths(patch: str) -> tuple[str, ...]:
    """Every path the diff edits. Raises ``PatchRejected`` for anything that is not a plain text edit."""
    if "\x00" in patch or "\r" in patch:
        raise PatchRejected("BINARY_OR_CONTROL_CONTENT")
    lines, index, paths = patch.split("\n"), 0, []
    while index < len(lines):
        line, hunk = lines[index], _HUNK.match(lines[index])
        if hunk and paths:
            index = _skip_hunk(lines, index + 1, hunk)
        elif line.startswith("--- "):
            paths.append(_file_header(lines, index))
            index += 2
        elif not line or line.startswith(("diff --git a/", "\\ No newline")) or _INDEX.match(line):
            index += 1
        else:
            raise PatchRejected("UNSUPPORTED_PATCH_OPERATION", line[:80])
    if not paths or len(paths) != len(set(paths)):
        raise PatchRejected("EMPTY_OR_DUPLICATE_PATCH")
    return tuple(sorted(paths))


def _git_apply(root: Path, patch: str) -> None:
    env = {**GIT_ENV, "GIT_CEILING_DIRECTORIES": str(root.parent)}
    text = patch if patch.endswith("\n") else patch + "\n"
    try:
        done = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], cwd=root, env=env, input=text.encode(),
                              capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PatchRejected("APPLY_UNAVAILABLE", type(exc).__name__) from None
    if done.returncode != 0:
        raise PatchRejected("DOES_NOT_APPLY", done.stderr.decode("utf-8", "replace")[:200])


def _read_tree(root: Path) -> dict[str, str]:
    tree = {}
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise PatchRejected("UNSAFE_RESULT_TREE", path.name)
        if path.is_file():
            tree[path.relative_to(root).as_posix()] = path.read_bytes().decode("utf-8")
    return tree


def apply_patch(base: Mapping[str, str], patch: str, allowed: tuple[str, ...]) -> dict[str, str]:
    """Return the full patched snapshot, or raise. The resulting tree is checked, not only the patch text."""
    paths = patched_paths(patch)
    outside = [p for p in paths if p not in allowed or p not in base]
    if outside:
        raise PatchRejected("PATH_OUT_OF_SCOPE", ",".join(outside)[:200])
    with tempfile.TemporaryDirectory(prefix="amc-repair-apply-") as tmp:
        root = Path(tmp) / "tree"
        for name, text in base.items():
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))
        _git_apply(root, patch)
        result = _read_tree(root)
    changed = tuple(sorted(p for p in set(base) | set(result) if base.get(p) != result.get(p)))
    if changed != paths:
        raise PatchRejected("RESULT_TREE_MISMATCH", ",".join(changed)[:200])
    return result


__all__ = ["GIT_ENV", "PatchRejected", "apply_patch", "patched_paths"]
