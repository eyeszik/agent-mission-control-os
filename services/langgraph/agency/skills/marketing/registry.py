"""The versioned marketing-method registry: upstream metadata + AMCOS overlay.

``build_registry(source)`` derives one entry per upstream ``SKILL.md`` from its
own frontmatter and headings, then applies ``data/method_overlay.json`` (AMCOS
policy: gating N3 capability, phases, structured inputs, identity
requirement). The result is committed as ``data/method_registry.json`` so
routing works with no source configured; ``load_registry()`` re-verifies its
seal and that every ``source_sha256`` is the one the source ledger holds.

Routing text (descriptions, headings) is upstream data. It shapes ranking only;
the gating capability comes from the overlay and is enforced by the skill
dispatcher, never by anything the upstream text says.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from services.langgraph.agency.kernel.ontology import ArtifactType, Capability
from services.langgraph.agency.skills.marketing.source import (
    DATA_DIR,
    Disposition,
    canonical_hash,
    iter_source,
    load_ledger,
    load_lock,
    strict_json_loads,
)

REGISTRY_PATH = DATA_DIR / "method_registry.json"
OVERLAY_PATH = DATA_DIR / "method_overlay.json"
REGISTRY_SCHEMA = "amc-marketing-method-registry/v1"
METHOD_AUTHORITY = "ADVISORY_PROCEDURE"

# The draft artifact type each gating capability's N3 role produces. Advisory
# label for downstream persistence; ``test_marketing_skills`` checks every pair
# against N3 ``produces`` so the label can never name an artifact that role
# may not produce.
CAPABILITY_OUTPUT: dict[str, str] = {
    Capability.research_synthesis.value: ArtifactType.research_brief.value,
    Capability.positioning.value: ArtifactType.positioning_statement.value,
    Capability.product_definition.value: ArtifactType.product_spec.value,
    Capability.campaign_planning.value: ArtifactType.campaign_package.value,
    Capability.copywriting.value: ArtifactType.copy_variant.value,
    Capability.art_direction.value: ArtifactType.design_brief.value,
    Capability.measurement.value: ArtifactType.measurement_plan.value,
    Capability.media_planning.value: ArtifactType.media_plan.value,
    Capability.implementation.value: ArtifactType.implementation_plan.value,
}

_SEE_RX = re.compile(r"For ([^.]+?), see ([a-z0-9-]+(?: or [a-z0-9-]+)?)\.")
_HEADING_RX = re.compile(r"^#{2,3}\s+(.+?)\s*$", re.MULTILINE)
MAX_ROUTING_HEADINGS = 40


class RegistryIntegrityError(RuntimeError):
    pass


@dataclass(frozen=True)
class MarketingMethod:
    id: str
    category: str
    capability: Capability
    allowed_phases: tuple[str, ...]
    required_inputs: tuple[str, ...]
    identity_required: bool
    description: str
    routing_headings: tuple[str, ...]
    routing_examples: tuple[str, ...]
    exclusions: tuple[tuple[str, str], ...]
    source_path: str
    source_sha256: str
    references: tuple[str, ...]


# --------------------------------------------------------------------------- parsing upstream


def parse_frontmatter(text: str) -> dict[str, str]:
    """The three keys every upstream SKILL.md declares: name, description,
    metadata.version. A deliberately tiny parser: anything else is ignored."""
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not match:
        raise RegistryIntegrityError("SKILL.md has no frontmatter")
    block = match.group(1)
    name = re.search(r"^name:\s*(\S+)\s*$", block, re.MULTILINE)
    desc = re.search(r"^description:\s*(.+)$", block, re.MULTILINE)
    version = re.search(r"^\s+version:\s*(\S+)\s*$", block, re.MULTILINE)
    if not (name and desc and version):
        raise RegistryIntegrityError("SKILL.md frontmatter lacks name/description/metadata.version")
    raw = desc.group(1).strip()
    description = json.loads(raw) if raw.startswith('"') else raw
    return {"name": name.group(1), "description": description, "version": version.group(1)}


def split_handoffs(description: str) -> tuple[str, list[dict[str, str]]]:
    """Separate a description's own scope from its "For X, see Y." handoffs.

    The handoff names *another* method's scope; leaving it in this method's
    routing text would make "For emails, see emails" pull email prompts here.
    """
    handoffs = [{"topic": t.strip(), "use": u.split(" or ")[0]} for t, u in _SEE_RX.findall(description)]
    return _SEE_RX.sub(" ", description).strip(), handoffs


def headings(text: str) -> list[str]:
    body = text.split("\n---\n", 1)[-1]
    return [h.strip("*` ") for h in _HEADING_RX.findall(body)][:MAX_ROUTING_HEADINGS]


# --------------------------------------------------------------------------- building


def _references(skill_id: str, ledger: Mapping[str, Any]) -> list[dict[str, str]]:
    prefix = f"skills/{skill_id}/"
    return [
        {"path": r["path"], "sha256": r["sha256"], "load_policy": r["load_policy"]}
        for r in ledger["records"]
        if r["path"].startswith(prefix) and r["disposition"] == Disposition.ON_DEMAND_REFERENCE.value
    ]


def _entry(skill_id: str, text: str, sha: str, overlay: Mapping[str, Any], ledger: Mapping[str, Any],
           eval_ids: list[str], examples: list[str]) -> dict[str, Any]:
    meta = parse_frontmatter(text)
    if meta["name"] != skill_id:
        raise RegistryIntegrityError(f"{skill_id}: frontmatter name {meta['name']!r} differs from its directory")
    policy = overlay["methods"][skill_id]
    scope, handoffs = split_handoffs(meta["description"])
    known = set(overlay["methods"])
    required = list(policy["required_inputs"])
    return {
        "id": skill_id, "upstream_version": meta["version"], "source_path": f"skills/{skill_id}/SKILL.md",
        "source_sha256": sha, "license": "MIT", "category": policy["category"],
        "purpose": scope, "activation": [scope],
        "exclusions": [h for h in handoffs if h["use"] in known and h["use"] != skill_id],
        "allowed_phases": list(policy.get("phases") or overlay["categories"][policy["category"]]),
        "required_inputs": required,
        "optional_inputs": sorted(set(overlay["inputs"]) - set(required)),
        # Upstream declares no prerequisites. Its "For X, see Y" handoffs are exclusions, not dependencies.
        "dependencies": [],
        "references": _references(skill_id, ledger),
        "capabilities": [policy["capability"]], "authority": METHOD_AUTHORITY,
        "identity_required": bool(policy.get("identity_required", False)),
        "outputs": [CAPABILITY_OUTPUT[policy["capability"]]],
        "routing_headings": headings(text), "routing_examples": examples, "acceptance_tests": eval_ids,
    }


def _eval_ids(cases_by_skill: Mapping[str, list[str]], skill_id: str) -> list[str]:
    return sorted(cases_by_skill.get(skill_id, []))


def build_registry(source: Path | str, overlay: Mapping[str, Any] | None = None,
                   cases_by_skill: Mapping[str, list[str]] | None = None) -> dict[str, Any]:
    overlay = overlay or load_overlay()
    ledger, lock = load_ledger(), load_lock()
    trusted = {r["path"]: r["sha256"] for r in ledger["records"]}
    skills: dict[str, tuple[str, str]] = {}
    examples: dict[str, list[str]] = {}
    for item in iter_source(source):
        parts = PurePosixPath(item.path).parts
        if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
            skills[parts[1]] = (item.content.decode("utf-8"), _verified_sha(item.path, item.content, trusted))
        elif len(parts) == 4 and parts[0] == "skills" and parts[2:] == ("evals", "evals.json"):
            _verified_sha(item.path, item.content, trusted)
            examples[parts[1]] = _indexable(strict_json_loads(item.content)["evals"])
    methods = [_entry(sid, text, sha, overlay, ledger, _eval_ids(cases_by_skill or {}, sid), examples.get(sid, []))
               for sid, (text, sha) in sorted(skills.items())]
    return _seal(methods, overlay, lock, ledger)


def _indexable(evals: list[Mapping[str, Any]]) -> list[str]:
    """Upstream example prompts the router may index: all but the held-out evaluation draw."""
    from services.langgraph.agency.skills.marketing.blind import load_blind
    from services.langgraph.agency.skills.marketing.source import sha256_bytes

    held = {case["prompt_sha256"] for case in load_blind()["positive"]}
    return [e["prompt"] for e in evals if sha256_bytes(e["prompt"].encode("utf-8")) not in held]


def _verified_sha(path: str, content: bytes, trusted: Mapping[str, str]) -> str:
    from services.langgraph.agency.skills.marketing.source import sha256_bytes

    sha = sha256_bytes(content)
    if trusted.get(path) != sha:
        raise RegistryIntegrityError(f"{path}: bytes differ from the source ledger")
    return sha


def _seal(methods: list[dict[str, Any]], overlay: Mapping[str, Any], lock: Mapping[str, Any],
          ledger: Mapping[str, Any]) -> dict[str, Any]:
    if set(overlay["methods"]) != {m["id"] for m in methods}:
        missing = sorted(set(overlay["methods"]) ^ {m["id"] for m in methods})
        raise RegistryIntegrityError(f"overlay and upstream methods differ: {missing}")
    registry = {
        "schema": REGISTRY_SCHEMA, "upstream_commit": lock["upstream"]["commit"],
        "upstream_release": lock["upstream"]["release"], "ledger_hash": ledger["ledger_hash"],
        "overlay_hash": canonical_hash(overlay), "method_count": len(methods),
        "methods": sorted(methods, key=lambda m: m["id"]),
    }
    registry["registry_hash"] = canonical_hash({k: v for k, v in registry.items() if k != "registry_hash"})
    return registry


def render_registry(registry: Mapping[str, Any]) -> str:
    return json.dumps(registry, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- loading


def load_overlay(path: Path | str = OVERLAY_PATH) -> dict[str, Any]:
    overlay = strict_json_loads(Path(path).read_text(encoding="utf-8"))
    valid = {c.value for c in Capability}
    for method_id, policy in overlay["methods"].items():
        if policy["capability"] not in valid:
            raise RegistryIntegrityError(f"{method_id}: unknown capability {policy['capability']!r}")
        if not set(policy["required_inputs"]) <= set(overlay["inputs"]):
            raise RegistryIntegrityError(f"{method_id}: undeclared input in required_inputs")
    return overlay


def load_registry(path: Path | str = REGISTRY_PATH) -> dict[str, Any]:
    registry = strict_json_loads(Path(path).read_text(encoding="utf-8"))
    body = {k: v for k, v in registry.items() if k != "registry_hash"}
    if registry.get("schema") != REGISTRY_SCHEMA or registry.get("registry_hash") != canonical_hash(body):
        raise RegistryIntegrityError("marketing method registry seal mismatch")
    ledger = load_ledger()
    if registry["ledger_hash"] != ledger["ledger_hash"]:
        raise RegistryIntegrityError("registry was built against a different source ledger")
    if registry["overlay_hash"] != canonical_hash(load_overlay()):
        raise RegistryIntegrityError("registry was built against a different overlay")
    trusted = {r["path"]: r["sha256"] for r in ledger["records"]}
    for method in registry["methods"]:
        if trusted.get(method["source_path"]) != method["source_sha256"]:
            raise RegistryIntegrityError(f"{method['id']}: source hash not in the ledger")
    return registry


def _reference_terms(references: list[Mapping[str, Any]]) -> list[str]:
    return [PurePosixPath(r["path"]).stem.replace("-", " ").replace("_", " ") for r in references]


def _method(entry: Mapping[str, Any]) -> MarketingMethod:
    return MarketingMethod(
        id=entry["id"], category=entry["category"], capability=Capability(entry["capabilities"][0]),
        allowed_phases=tuple(entry["allowed_phases"]), required_inputs=tuple(entry["required_inputs"]),
        identity_required=entry["identity_required"], description=entry["purpose"],
        routing_headings=tuple(entry["routing_headings"]) + tuple(_reference_terms(entry["references"])),
        routing_examples=tuple(entry["routing_examples"]),
        exclusions=tuple((e["topic"], e["use"]) for e in entry["exclusions"]),
        source_path=entry["source_path"], source_sha256=entry["source_sha256"],
        references=tuple(r["path"] for r in entry["references"]),
    )


@lru_cache(maxsize=1)
def method_registry() -> dict[str, MarketingMethod]:
    """Verified, immutable view of the committed registry, keyed by method id."""
    return {entry["id"]: _method(entry) for entry in load_registry()["methods"]}
