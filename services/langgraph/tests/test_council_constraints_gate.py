"""scripts/verify_council_constraints.py: the offline council-pin coherence gate.

Synthetic constraints/snapshot/pyproject triples exercise each edge case
without any council package installed; the last test runs the gate on the
repository's real files, which is what the Backend CI job relies on.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("vcc", ROOT / "scripts/verify_council_constraints.py")
vcc = importlib.util.module_from_spec(_spec)
sys.modules["vcc"] = vcc  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(vcc)

ENV = {"python_version": "3.11", "python_full_version": "3.11.9", "sys_platform": "linux",
       "platform_system": "Linux", "platform_machine": "x86_64", "implementation_name": "cpython",
       "platform_python_implementation": "CPython", "os_name": "posix", "platform_release": "",
       "platform_version": "", "implementation_version": "3.11.9"}

PYPROJECT = """
[project]
name = "amc-langgraph"
dependencies = ["fastapi>=0.1"]
[project.optional-dependencies]
dev = ["pytest>=8"]
council = ["crewai>=1.15,<2"]
"""


def _snapshot(packages: dict, unresolved: dict | None = None) -> dict:
    return {"schema": vcc.SCHEMA, "environment": ENV, "unresolved": unresolved or {},
            "packages": {k: {"version": v, "requires": r} for k, (v, r) in packages.items()}}


BASE = {
    "fastapi": ("0.168.1", []),
    "pytest": ("9.2.0", []),
    "crewai": ("1.15.52", ["json5~=0.10.0", "openai<3,>=2.30.0", "litellm[proxy]>=1"]),
    "json5": ("0.10.0", []),
    "openai": ("2.54.0", []),
    "litellm": ("1.80.0", ["uvicorn>=0.30; extra == 'proxy'", "legacy<1; python_version < '3.0'"]),
    "uvicorn": ("0.58.0", []),
    "legacy": ("5.0", []),
    "tomli-w": ("1.1.0", []),
}


def _write(tmp_path: Path, pins: dict[str, str], packages=BASE, unresolved=None) -> list[str]:
    (tmp_path / "c.txt").write_text("# header comment\n" + "".join(f"{k}=={v}\n" for k, v in pins.items()))
    (tmp_path / "s.json").write_text(json.dumps(_snapshot(packages, unresolved)))
    (tmp_path / "p.toml").write_text(PYPROJECT)
    return ["--constraints", str(tmp_path / "c.txt"), "--snapshot", str(tmp_path / "s.json"),
            "--pyproject", str(tmp_path / "p.toml"), "--no-blame"]


def _pins(**over: str) -> dict[str, str]:
    pins = {k: v for k, (v, _) in BASE.items()}
    pins.update({k.replace("_", "-"): v for k, v in over.items()})
    return pins


def _json(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


def test_coherent_pins_pass(tmp_path, capsys):
    assert vcc.main(_write(tmp_path, _pins()) + ["--json"]) == 0
    report = _json(capsys)
    assert report["result"] == "PASS" and report["conflicts"] == []
    assert report["edges_checked"] >= 6


def test_leaf_bump_names_edge_and_known_good(tmp_path, capsys):
    """The #426 shape: a pinned parent constrains the bumped leaf."""
    assert vcc.main(_write(tmp_path, _pins(json5="0.17.3")) + ["--json"]) == 1
    (conflict,) = _json(capsys)["conflicts"]
    assert (conflict["source"], conflict["target"], conflict["pinned"]) == ("crewai", "json5", "0.17.3")
    assert conflict["specifier"] == "~=0.10.0" and conflict["known_good"] == "0.10.0"


def test_stale_entry_is_a_note_unless_strict(tmp_path, capsys):
    """A compatible bump passes; its own requirements are flagged as unverified."""
    args = _write(tmp_path, _pins(openai="2.60.0"))
    assert vcc.main(args + ["--json"]) == 0
    assert _json(capsys)["stale"] == {"openai": {"recorded": "2.54.0", "pinned": "2.60.0"}}
    assert vcc.main(args + ["--strict"]) == 1


def test_extra_requested_by_a_parent_is_enforced(tmp_path, capsys):
    """crewai pulls litellm[proxy]; uvicorn's bound only applies under that extra."""
    assert vcc.main(_write(tmp_path, _pins(uvicorn="0.1.0")) + ["--json"]) == 1
    assert [c["target"] for c in _json(capsys)["conflicts"]] == ["uvicorn"]
    packages = dict(BASE, crewai=("1.15.52", ["json5~=0.10.0", "openai<3,>=2.30.0", "litellm>=1"]))
    assert vcc.main(_write(tmp_path, _pins(uvicorn="0.1.0"), packages)) == 0


def test_marker_for_another_python_is_ignored(tmp_path):
    """legacy<1 applies only below Python 3.0, so legacy==5.0 is fine on the 3.11 target."""
    assert vcc.main(_write(tmp_path, _pins())) == 0


def test_names_are_normalized(tmp_path):
    pins = _pins()
    pins["Tomli_W"] = pins.pop("tomli-w")
    packages = dict(BASE, pytest=("9.2.0", ["tomli-w>=1.2"]))
    assert vcc.main(_write(tmp_path, pins, packages)) == 1


@pytest.mark.parametrize("line", ["json5>=0.10\n", "json5==not-a-version\n", "json5==0.10.0\njson5==0.10.0\n"])
def test_non_exact_or_duplicate_pins_fail_closed(tmp_path, line):
    args = _write(tmp_path, _pins())
    (tmp_path / "c.txt").write_text((tmp_path / "c.txt").read_text() + line)
    assert vcc.main(args) == 2


def test_missing_or_mismatched_snapshot_fails_closed(tmp_path):
    args = _write(tmp_path, _pins())
    (tmp_path / "s.json").unlink()
    assert vcc.main(args) == 2
    args = _write(tmp_path, dict(_pins(), newpkg="1.0"))
    assert vcc.main(args) == 2


def test_unresolved_pins_are_covered_but_unchecked(tmp_path, capsys):
    args = _write(tmp_path, dict(_pins(), chromadb="1.5.9"), unresolved={"chromadb": "1.5.9"})
    assert vcc.main(args + ["--json"]) == 0
    assert _json(capsys)["unresolved_pins"] == {"chromadb": "1.5.9"}


def test_apply_restores_only_conflicting_pins(tmp_path, capsys):
    args = _write(tmp_path, _pins(json5="0.17.3", openai="3.68.0"))
    before = (tmp_path / "c.txt").read_text()
    assert vcc.main(args + ["--apply"]) == 1
    after = (tmp_path / "c.txt").read_text()
    assert after == before.replace("json5==0.17.3", "json5==0.10.0").replace("openai==3.68.0", "openai==2.54.0")
    capsys.readouterr()
    assert vcc.main(args) == 0


def test_regenerate_to_a_path_outside_the_repository_succeeds(tmp_path, capsys):
    """A scratch snapshot must not end in a traceback after the file is already written."""
    args = _write(tmp_path, {"not-installed-pkg": "1.0"})
    assert vcc.main(args + ["--regenerate"]) == 0
    assert str(tmp_path / "s.json") in capsys.readouterr().out
    assert json.loads((tmp_path / "s.json").read_text())["unresolved"] == {"not-installed-pkg": "1.0"}


def test_regenerate_refuses_when_a_required_package_is_not_installed(tmp_path, monkeypatch, capsys):
    """Without the council install, required pins must not be recorded as unresolved."""
    def not_installed(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "distribution", not_installed)
    args = _write(tmp_path, _pins())
    before = (tmp_path / "s.json").read_text()
    assert vcc.main(args + ["--regenerate"]) == 2, "an incomplete install replaced the snapshot"
    assert "crewai: not installed, required by amc-langgraph" in capsys.readouterr().out
    assert (tmp_path / "s.json").read_text() == before


def test_unresolved_pin_fails_strict(tmp_path, capsys):
    args = _write(tmp_path, dict(_pins(), chromadb="1.5.9"), unresolved={"chromadb": "1.5.9"})
    assert vcc.main(args + ["--strict", "--json"]) == 1, "strict accepted an unresolved pin"
    assert _json(capsys)["result"] == "FAIL"


def test_repository_constraints_are_coherent():
    """The real gate: what CI runs. Regenerate the snapshot when this fails on a crewai bump."""
    assert vcc.main(["--no-blame"]) == 0
