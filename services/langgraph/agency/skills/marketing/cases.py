"""Frozen routing cases, built from the pinned upstream trigger evaluation.

Labels are upstream's (``evals/triggers/*.json``), never AMCOS's. AMCOS adds
only structural cases whose expected outcome follows from policy rather than
judgment: one MISSING_INPUT case per method (its direct prompt with every input
explicitly withheld). ``prompts.json`` is the tuning set; every ``heldout*``
file is a holdout and is never read while tuning.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from services.langgraph.agency.skills.marketing.source import (
    DATA_DIR,
    canonical_hash,
    iter_source,
    load_ledger,
    sha256_bytes,
    strict_json_loads,
)

CASES_PATH = DATA_DIR / "routing_cases.json"
CASES_SCHEMA = "amc-marketing-routing-cases/v1"
TUNING_FILES = ("prompts.json",)
HOLDOUT_FILES = ("heldout.json", "heldout2.json", "heldout3.json", "heldout4.json")
TRIGGER_DIR = "evals/triggers/"


class CasesIntegrityError(RuntimeError):
    pass


def _case(file_name: str, raw: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": raw["id"], "file": file_name, "kind": raw["kind"], "expect": list(raw["expect"]),
        "prompt": raw["prompt"], "prompt_sha256": sha256_bytes(raw["prompt"].encode("utf-8")),
    }


def _missing_input_case(direct: Mapping[str, Any]) -> dict[str, Any]:
    method = direct["expect"][0]
    return {
        "id": f"{method}-missing", "file": "amcos-structural", "kind": "missing-input", "expect": [],
        "expect_status": "MISSING_INPUT", "expect_excluded": method, "available_inputs": [],
        "prompt": direct["prompt"], "prompt_sha256": direct["prompt_sha256"],
    }


def _read_trigger_files(source: Path | str) -> dict[str, dict[str, Any]]:
    trusted = {r["path"]: r["sha256"] for r in load_ledger()["records"]}
    wanted = {TRIGGER_DIR + name for name in TUNING_FILES + HOLDOUT_FILES}
    found: dict[str, dict[str, Any]] = {}
    for item in iter_source(source):
        if item.path in wanted:
            if trusted.get(item.path) != sha256_bytes(item.content):
                raise CasesIntegrityError(f"{item.path}: bytes differ from the source ledger")
            found[PurePosixPath(item.path).name] = strict_json_loads(item.content)
    if set(found) != {PurePosixPath(w).name for w in wanted}:
        raise CasesIntegrityError(f"trigger files missing: {sorted(wanted)}")
    return found


def build_cases(source: Path | str) -> dict[str, Any]:
    files = _read_trigger_files(source)
    tuning = [_case(n, c) for n in TUNING_FILES for c in files[n]["prompts"]]
    holdout = [_case(n, c) for n in HOLDOUT_FILES for c in files[n]["prompts"]]
    structural = [_missing_input_case(c) for c in tuning if c["kind"] == "direct"]
    cases = {
        "schema": CASES_SCHEMA, "license": "MIT (upstream prompts, Copyright (c) 2025 Corey Haines)",
        "source_files": [TRIGGER_DIR + n for n in TUNING_FILES + HOLDOUT_FILES],
        "tuning": tuning, "holdout": holdout, "structural": structural,
        "counts": {"tuning": len(tuning), "holdout": len(holdout), "structural": len(structural)},
    }
    cases["cases_hash"] = canonical_hash({k: v for k, v in cases.items() if k != "cases_hash"})
    return cases


def load_cases(path: Path | str = CASES_PATH) -> dict[str, Any]:
    cases = strict_json_loads(Path(path).read_text(encoding="utf-8"))
    body = {k: v for k, v in cases.items() if k != "cases_hash"}
    if cases.get("schema") != CASES_SCHEMA or cases.get("cases_hash") != canonical_hash(body):
        raise CasesIntegrityError("routing cases seal mismatch")
    return cases


def cases_by_method(cases: Mapping[str, Any]) -> dict[str, list[str]]:
    """Case ids that exercise each method (as the expected or the excluded one)."""
    out: dict[str, list[str]] = {}
    for case in cases["tuning"] + cases["holdout"] + cases["structural"]:
        for method in case["expect"] or [case.get("expect_excluded")]:
            if method:
                out.setdefault(method, []).append(case["id"])
    return out


def render_cases(cases: Mapping[str, Any]) -> str:
    head = {k: v for k, v in cases.items() if k not in {"tuning", "holdout", "structural"}}
    parts = [json.dumps(head, indent=1, sort_keys=True)[:-2]]
    for key in ("holdout", "structural", "tuning"):
        lines = [json.dumps(c, sort_keys=True, ensure_ascii=False) for c in cases[key]]
        parts.append(f' "{key}": [\n' + ",\n".join(lines) + "\n ]")
    return ",\n".join(parts) + "\n}\n"
