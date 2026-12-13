"""C01 semantic references: a pure projection over the ``ContentItem`` join.

Claims are owned by versioned ``content_atoms``; artifacts by N4
``agency_artifacts``. ``ContentItem`` already records ``atom_id`` (pinned to
``atom_version``), ``artifact_id`` and ``claim_refs``, so it is the one
claim↔artifact join. This module adds no store, table, migration or
``metadata.v2`` key; it only reads that join and reports what it cannot
resolve as typed issues instead of guessing.

Nothing produced here approves, verifies or releases anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence

from services.langgraph.agency.execution.canonical import canonical_hash

from .models import (
    AssetRights,
    ContentAtom,
    ContentItem,
    SemanticArtifactRef,
    SemanticClaimRef,
    SemanticRefIssue,
    SemanticRefs,
)


@dataclass(frozen=True)
class ItemLink:
    """A content item plus the atom version it was derived from.

    ``atom_version`` is stored on the ``content_items`` row but is not part of
    the public ``ContentItem`` contract, so it travels alongside it here.
    """

    item: ContentItem
    atom_version: Optional[int]


def _issue(code: str, subject: str, detail: str) -> SemanticRefIssue:
    return SemanticRefIssue(code=code, subject=subject, detail=detail)


def _artifact_ref(artifact: Mapping[str, Any]) -> SemanticArtifactRef:
    return SemanticArtifactRef(
        artifact_id=artifact["artifact_id"],
        version=int(artifact["version"]),
        content_hash=artifact.get("content_hash") or None,
    )


def _v2(artifact: Mapping[str, Any]) -> Mapping[str, Any]:
    return (artifact.get("metadata") or {}).get("v2") or {}


def _resolve_atom(
    link: ItemLink, atoms: Mapping[tuple[str, int], ContentAtom], heads: Mapping[str, int], issues: list
) -> Optional[ContentAtom]:
    item = link.item
    version = link.atom_version or heads.get(item.atom_id or "")
    atom = atoms.get((item.atom_id, version)) if item.atom_id and version else None
    if atom is None:
        issues.append(_issue("ATOM_MISSING", item.content_item_id, f"atom {item.atom_id} v{version} not found"))
        return None
    if atom.project_id != item.project_id:
        issues.append(_issue("CROSS_PROJECT_REF", item.content_item_id, "atom belongs to another project"))
        return None
    head = heads.get(atom.atom_id, atom.version)
    if head > atom.version:
        issues.append(_issue("ATOM_SUPERSEDED", item.content_item_id, f"derived from {atom.atom_id} v{atom.version}; head is v{head}"))
    return atom


def _claims_for(link: ItemLink, atom: ContentAtom, issues: list) -> list[SemanticClaimRef]:
    by_id = {claim.claim_id: claim for claim in atom.claims}
    out = []
    for claim_id in link.item.claim_refs:
        claim = by_id.get(claim_id)
        if claim is None:
            issues.append(_issue("UNKNOWN_CLAIM_REF", claim_id, f"not a claim of {atom.atom_id} v{atom.version}"))
            continue
        if claim.verification != "VERIFIED":
            issues.append(_issue("UNRESOLVED_EVIDENCE", claim_id, f"claim verification is {claim.verification}"))
        out.append(SemanticClaimRef(
            claim_id=claim.claim_id, text=claim.text, evidence_refs=tuple(sorted(claim.evidence_refs)),
            verification=claim.verification, atom_id=atom.atom_id, atom_version=atom.version,
            content_item_id=link.item.content_item_id,
        ))
    return out


def _rights_refs(artifact: Mapping[str, Any], links: Sequence[ItemLink], rights: Iterable[AssetRights], issues: list) -> tuple[str, ...]:
    artifact_id = artifact["artifact_id"]
    known = {record.rights_id: record for record in rights}
    recorded = {link.item.rights_ref for link in links if link.item.rights_ref}
    if _v2(artifact).get("rights_ref"):
        recorded.add(_v2(artifact)["rights_ref"])
    for ref in sorted(recorded):
        record = known.get(ref)
        if record is None or record.artifact_id != artifact_id:
            issues.append(_issue("UNKNOWN_RIGHTS_REF", ref, "no rights record for this artifact in this project"))
    own = {rid for rid, record in known.items() if record.artifact_id == artifact_id}
    return tuple(sorted(recorded | own))


def _sources(artifact: Mapping[str, Any], atoms: Iterable[ContentAtom]) -> tuple[str, ...]:
    refs = set(_v2(artifact).get("source_refs") or ())
    for atom in atoms:
        refs.update(atom.source_refs)
    return tuple(sorted(refs))


def _sorted_issues(issues: Iterable[SemanticRefIssue]) -> tuple[SemanticRefIssue, ...]:
    unique = {(i.code, i.subject, i.detail): i for i in issues}
    return tuple(unique[key] for key in sorted(unique))


def compile_semantic_refs(
    *,
    artifact: Mapping[str, Any],
    links: Sequence[ItemLink],
    atoms: Mapping[tuple[str, int], ContentAtom],
    atom_heads: Mapping[str, int],
    rights: Iterable[AssetRights],
) -> SemanticRefs:
    """Project the claims, rights and sources an artifact head expresses.

    ``links`` must already be scoped to the artifact's project. Deterministic:
    the same rows give the same ``refs_hash`` regardless of input order.
    """
    issues: list[SemanticRefIssue] = []
    claims: dict[tuple[str, int, str], SemanticClaimRef] = {}
    used_atoms: list[ContentAtom] = []
    for link in sorted(links, key=lambda link: link.item.content_item_id):
        atom = _resolve_atom(link, atoms, atom_heads, issues) if link.item.atom_id else None
        if atom is None:
            continue
        used_atoms.append(atom)
        for claim in _claims_for(link, atom, issues):
            claims.setdefault((claim.atom_id, claim.atom_version, claim.claim_id), claim)
    body = {
        "tenant_id": artifact["tenant_id"], "project_id": artifact["project_id"],
        "artifact_ref": _artifact_ref(artifact),
        "claims": tuple(claims[key] for key in sorted(claims)),
        "rights_refs": _rights_refs(artifact, links, rights, issues),
        "source_refs": _sources(artifact, used_atoms),
        "content_item_ids": tuple(sorted(link.item.content_item_id for link in links)),
    }
    body["issues"] = _sorted_issues(issues)
    return SemanticRefs(**body, refs_hash=canonical_hash(body))


def claim_seed_artifacts(links: Iterable[ItemLink], *, claim_id: str, atom_id: Optional[str] = None) -> tuple[str, ...]:
    """Artifacts whose content items express ``claim_id``: C02's preview seeds.

    Only the explicit join counts. An artifact that expresses a claim without a
    content item is invisible here; C02 must report it as an unknown edge, so
    coverage built on these seeds can never read COMPLETE by omission.
    """
    seeds = {
        link.item.artifact_id
        for link in links
        if link.item.artifact_id and claim_id in link.item.claim_refs and (atom_id is None or link.item.atom_id == atom_id)
    }
    return tuple(sorted(seeds))
