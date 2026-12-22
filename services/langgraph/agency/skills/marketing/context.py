"""Progressive, hash-verified context assembly and capability-gated dispatch.

Loading order for one routed request, smallest first:

1. registry metadata (always; committed, no source needed);
2. the selected methods' ``SKILL.md`` (only those, re-hashed against the ledger);
3. references explicitly requested *and* belonging to a selected method;
4. the approved brand identity from the server grant (recorded by hash, as data);
5. the output contract (artifact type, required inputs).

Nothing outside that set is read, so the whole collection is never loaded into
one call. Every read re-hashes the bytes against the committed ledger and
re-scans them for injection markers; a mismatch or a hit is a status, never
silently passed through. Procedure text grants no authority.

``dispatch_marketing_method`` runs this through ``dispatch_skill`` with a
marketing-only registry, so the N3 capability check is the dispatcher's own.
"""

from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Iterable, Mapping

from services.langgraph.agency.compiled.role_sources import scan_for_injection
from services.langgraph.agency.skills.dispatcher import Skill, SkillOutcome, SkillDispatchError, dispatch_skill
from services.langgraph.agency.skills.marketing.identity import ServerGrant
from services.langgraph.agency.skills.marketing.registry import CAPABILITY_OUTPUT, method_registry
from services.langgraph.agency.skills.marketing.source import (
    PACI_UPSTREAM_PREFIX,
    LoadPolicy,
    canonical_hash,
    load_ledger,
    load_lock,
    sha256_bytes,
)

SOURCE_ENV = "AMC_MARKETING_SKILLS_SOURCE"
SKILL_PREFIX = "marketing."
CONTEXT_SCHEMA = "amc-marketing-method-context/v1"
_LOADABLE = {LoadPolicy.JIT_ON_SELECTION.value, LoadPolicy.JIT_ON_REQUEST.value}


@dataclass(frozen=True)
class LoadedText:
    path: str
    status: str  # LOADED | SOURCE_UNAVAILABLE | NOT_INDEXED | NOT_LOADABLE | HASH_MISMATCH | QUARANTINED
    sha256: str | None = None
    content: str | None = None
    injection_flags: tuple[str, ...] = ()

    def summary(self) -> dict[str, Any]:
        return {"path": self.path, "status": self.status, "sha256": self.sha256,
                "bytes": len(self.content.encode("utf-8")) if self.content else 0,
                "injection_flags": list(self.injection_flags)}


def configured_source() -> Path | None:
    raw = os.environ.get(SOURCE_ENV, "").strip()
    return Path(raw) if raw else None


class MarketingSourceLoader:
    """Reads single upstream files on demand from the pinned ZIP or a tree."""

    def __init__(self, source: Path | str | None):
        self.source = Path(source) if source else None
        self.records = {r["path"]: r for r in load_ledger()["records"]}

    def _read(self, path: str) -> bytes | None:
        if self.source is None:
            return None
        if self.source.is_file() and zipfile.is_zipfile(self.source):
            with zipfile.ZipFile(self.source) as archive:
                try:
                    return archive.read(PACI_UPSTREAM_PREFIX + path)
                except KeyError:
                    return None
        root = self.source.resolve()
        candidate = (root / path).resolve()
        if root not in candidate.parents or not candidate.is_file():
            return None
        return candidate.read_bytes()

    def load(self, path: str) -> LoadedText:
        record = self.records.get(path)
        if record is None:
            return LoadedText(path, "NOT_INDEXED")
        if record["load_policy"] not in _LOADABLE:
            return LoadedText(path, "NOT_LOADABLE", record["sha256"])
        raw = self._read(path)
        if raw is None:
            return LoadedText(path, "SOURCE_UNAVAILABLE", record["sha256"])
        if sha256_bytes(raw) != record["sha256"]:
            return LoadedText(path, "HASH_MISMATCH", record["sha256"])
        text = raw.decode("utf-8")
        flags = scan_for_injection(text)
        if flags:
            return LoadedText(path, "QUARANTINED", record["sha256"], None, flags)
        return LoadedText(path, "LOADED", record["sha256"], text)


# --------------------------------------------------------------------------- assembly


def _metadata(method_id: str) -> dict[str, Any]:
    method = method_registry()[method_id]
    return {"id": method.id, "category": method.category, "capability": method.capability.value,
            "allowed_phases": list(method.allowed_phases), "required_inputs": list(method.required_inputs),
            "identity_required": method.identity_required, "source_sha256": method.source_sha256}


def _requested_references(method_ids: Iterable[str], requested: Iterable[str]) -> tuple[list[str], list[str]]:
    owned = {ref for m in method_ids for ref in method_registry()[m].references}
    wanted = sorted(set(requested))
    return [r for r in wanted if r in owned], [r for r in wanted if r not in owned]


def _budget(loaded: list[LoadedText]) -> dict[str, int]:
    lock = load_lock()
    all_methods = sum(r["bytes"] for r in load_ledger()["records"] if r["disposition"] == "RUNTIME_METHOD")
    return {"bytes_loaded": sum(len(t.content.encode("utf-8")) for t in loaded if t.content),
            "baseline_all_methods_bytes": all_methods, "baseline_full_collection_bytes": lock["upstream"]["tracked_bytes"]}


def assemble_method_context(method_ids: Iterable[str], *, references: Iterable[str] = (),
                            approved_context: Mapping[str, Any] | None = None,
                            source: Path | str | None = None) -> dict[str, Any]:
    selected = sorted(set(method_ids))
    unknown = [m for m in selected if m not in method_registry()]
    if unknown:
        raise SkillDispatchError(f"unknown marketing method(s): {', '.join(unknown)}")
    loader = MarketingSourceLoader(source if source is not None else configured_source())
    procedures = [loader.load(method_registry()[m].source_path) for m in selected]
    allowed_refs, refused_refs = _requested_references(selected, references)
    loaded_refs = [loader.load(r) for r in allowed_refs]
    return {
        "schema": CONTEXT_SCHEMA, "methods": [_metadata(m) for m in selected],
        "procedures": [dict(t.summary(), content=t.content) for t in procedures],
        "references": [dict(t.summary(), content=t.content) for t in loaded_refs],
        "refused_references": refused_refs,
        "approved_context": _approved(approved_context),
        "output_contract": [{"method_id": m, "artifact_type": CAPABILITY_OUTPUT[method_registry()[m].capability.value],
                             "required_inputs": list(method_registry()[m].required_inputs)} for m in selected],
        "budget": _budget(procedures + loaded_refs), "authority": "PROCEDURAL_NON_AUTHORITATIVE",
    }


def _approved(context: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if context is None:
        return None
    return {"snapshot_hash": canonical_hash(dict(context)), "content": dict(context), "treated_as": "DATA"}


# --------------------------------------------------------------------------- dispatch


def _require_grant(payload: Mapping[str, Any]) -> ServerGrant:
    grant = payload.get("grant")
    if not isinstance(grant, ServerGrant):
        raise ValueError("payload['grant'] must be a ServerGrant from identity.server_grant")
    return grant


def _method_handler(method_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    grant = _require_grant(payload)
    method = method_registry()[method_id]
    if method.identity_required and grant.identity is None:
        return {"status": "BLOCKED", "reason": "IDENTITY_NOT_APPROVED", "method_id": method_id,
                "detail": grant.identity_gap or "no approved identity was resolved"}
    context = assemble_method_context([method_id], references=payload.get("references", ()),
                                      approved_context=grant.identity.as_context() if grant.identity else None,
                                      source=payload.get("source"))
    loaded = all(p["status"] == "LOADED" for p in context["procedures"])
    return {"status": "CONTEXT_READY" if loaded else "SOURCE_UNAVAILABLE_OR_REFUSED", "method_id": method_id,
            "tenant_id": grant.tenant_id, "project_id": grant.project_id, "context": context}


def _build_skills() -> dict[str, Skill]:
    return {
        SKILL_PREFIX + m.id: Skill(
            skill_id=SKILL_PREFIX + m.id, capability=m.capability,
            description=f"Assemble the {m.id} marketing method context (procedure only; no generation).",
            handler=partial(_method_handler, m.id), side_effect_class="PURE", timeout_class="FAST",
        )
        for m in method_registry().values()
    }


MARKETING_SKILL_REGISTRY: Mapping[str, Skill] = _build_skills()


def dispatch_marketing_method(role_id: str, method_id: str, payload: dict[str, Any] | None = None) -> SkillOutcome:
    """Capability-gated: raises before the handler if ``role_id``'s N3 contract
    does not hold the method's capability (or the role/method is unknown)."""
    return dispatch_skill(role_id, SKILL_PREFIX + method_id, payload, registry=MARKETING_SKILL_REGISTRY)
