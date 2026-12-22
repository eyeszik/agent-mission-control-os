"""VNEXUS knowledge graph and creative multiverse services.

Authorization: a brand's graph and branches are governed by the brand's owner
project for brand-scope work and by the scope's project otherwise. Graph
writes are serialized per brand and checked (edge typing, lineage cycles)
inside the same transaction that writes them.

Branch promotion is never automatic: it creates a genome version from the
branch and submits it to the existing approval route; the branch becomes
PROMOTED only when that version is settled APPROVED.
"""

from __future__ import annotations

from typing import Any, Optional

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.persistence import vnexus as db
from services.langgraph.persistence.database import transaction
from services.langgraph.security.auth import Principal

from . import service
from .genome import GenomeDocument, Scope, VersionStatus
from .graph import Edge, EdgeKind, Graph, GraphError, Node, NodeKind, diff_snapshots, node_hash
from .multiverse import (
    BranchState,
    ChangeSet,
    apply_changes,
    compare_branches,
    compare_with_base,
    compose,
    merge_change_sets,
    next_branch_state,
    rebase,
)

MAX_ATTRIBUTE_BYTES = 16_384


# --------------------------------------------------------------------------- graph


def _graph(brand_id: str, *, as_of: Optional[str] = None, conn: Any = None) -> Graph:
    nodes, edges = db.load_graph(conn, brand_id) if conn is not None else db.list_graph(brand_id)
    return Graph([Node(**n) for n in nodes], [Edge(**e) for e in edges], as_of=as_of)


def require_brand_graph_access(principal: Principal, brand_id: str, *, write: bool = False) -> dict:
    """Fail closed until graph records have enforceable project-level scope.

    Graph nodes can contain data from several projects and older nodes do not
    uniformly identify their originating project. Owner-project access alone
    cannot authorize a brand-wide graph. A wildcard principal already has
    tenant-wide project access; this guard must not be bypassed by granting a
    wildcard to an otherwise restricted user.
    """
    brand = service.brand_for(principal, brand_id)
    service.authorize(principal, brand["owner_project_id"], write=write)
    if "*" not in principal.allowed_project_ids:
        raise PermissionError("brand-wide graph requires tenant-wide project access until project-scoped lineage is enforced")
    return brand


def _brand_access(principal: Principal, brand_id: str, *, write: bool = False) -> dict:
    return require_brand_graph_access(principal, brand_id, write=write)


def _attributes(attributes: dict[str, Any]) -> dict[str, Any]:
    import json

    if len(json.dumps(attributes, sort_keys=True, default=str)) > MAX_ATTRIBUTE_BYTES:
        raise ValueError(f"node attributes exceed {MAX_ATTRIBUTE_BYTES} bytes")
    return attributes


def add_node(principal: Principal, brand_id: str, *, kind: NodeKind, label: str, attributes: dict[str, Any],
             actor: Optional[str] = None) -> dict:
    _brand_access(principal, brand_id, write=True)
    attrs = _attributes(attributes)
    return db.insert_node(tenant_id=principal.tenant_id, brand_id=brand_id, kind=kind.value, label=label, attributes=attrs,
                          content_hash=node_hash(kind, label, attrs), actor=actor or principal.user_id)


def add_edge(principal: Principal, brand_id: str, *, kind: EdgeKind, src: str, dst: str, provenance: dict[str, Any]) -> dict:
    _brand_access(principal, brand_id, write=True)
    with transaction(write=True) as conn:
        graph = _graph_locked(conn, brand_id)
        graph.check_edge(kind, src, dst)
        return db.insert_edge(tenant_id=principal.tenant_id, brand_id=brand_id, kind=kind.value, src=src, dst=dst,
                              provenance=_attributes(provenance), actor=principal.user_id, db=conn)


def _graph_locked(conn: Any, brand_id: str) -> Graph:
    nodes, edges = db.load_graph(conn, brand_id, lock=True)
    return Graph([Node(**n) for n in nodes], [Edge(**e) for e in edges])


def supersede_node(principal: Principal, node_id: str, *, label: str, attributes: dict[str, Any]) -> dict:
    """Replace a decision without deleting it: close the old node, add the new one, link SUPERSEDES."""
    old = db.get_node(node_id)
    if old is None or old["tenant_id"] != principal.tenant_id:
        raise db.VnexusNotFound(f"node {node_id} not found")
    _brand_access(principal, old["brand_id"], write=True)
    kind = NodeKind(old["kind"])
    attrs = _attributes(attributes)
    with transaction(write=True) as conn:
        graph = _graph_locked(conn, old["brand_id"])
        if node_id not in graph.nodes:
            raise db.VnexusConflict(f"node {node_id} was already superseded or retired")
        new = db.insert_node(tenant_id=old["tenant_id"], brand_id=old["brand_id"], kind=kind.value, label=label, attributes=attrs,
                             content_hash=node_hash(kind, label, attrs), actor=principal.user_id, db=conn)
        db.insert_edge(tenant_id=old["tenant_id"], brand_id=old["brand_id"], kind=EdgeKind.SUPERSEDES.value, src=new["node_id"],
                       dst=node_id, provenance={"reason": "superseded"}, actor=principal.user_id, db=conn)
        db.close_node(conn, node_id=node_id, superseded_by=new["node_id"], actor=principal.user_id)
    return new


def retire_edge(principal: Principal, brand_id: str, edge_id: str) -> None:
    _brand_access(principal, brand_id, write=True)
    _, edges = db.list_graph(brand_id)
    if not any(e["edge_id"] == edge_id for e in edges):
        raise db.VnexusNotFound(f"edge {edge_id} not found")
    db.close_edge(edge_id, actor=principal.user_id)


def graph_view(principal: Principal, brand_id: str, *, as_of: Optional[str] = None) -> dict[str, Any]:
    _brand_access(principal, brand_id)
    g = _graph(brand_id, as_of=as_of)
    return {"as_of": as_of, "nodes": [n.model_dump(mode="json") for n in g.nodes.values()],
            "edges": [e.model_dump(mode="json") for e in g.edges], "lineage_cycles": g.find_cycles(),
            "snapshot": g.snapshot()}


def impact(principal: Principal, brand_id: str, node_ids: list[str], *, as_of: Optional[str] = None) -> dict[str, Any]:
    _brand_access(principal, brand_id)
    return _graph(brand_id, as_of=as_of).impact(node_ids)


def evidence(principal: Principal, node_id: str, *, as_of: Optional[str] = None) -> dict[str, Any]:
    node = db.get_node(node_id)
    if node is None or node["tenant_id"] != principal.tenant_id:
        raise db.VnexusNotFound(f"node {node_id} not found")
    _brand_access(principal, node["brand_id"])
    g = _graph(node["brand_id"], as_of=as_of)
    try:
        out = g.evidence_for(node_id)
    except GraphError as exc:
        raise db.VnexusConflict(str(exc)) from exc
    out["history"] = g.history(node_id)
    return out


def snapshot_diff(principal: Principal, brand_id: str, *, from_ts: str, to_ts: Optional[str]) -> dict[str, Any]:
    _brand_access(principal, brand_id)
    return diff_snapshots(_graph(brand_id, as_of=from_ts).snapshot(), _graph(brand_id, as_of=to_ts).snapshot())


def record_genome_decision(version: dict, approval: dict) -> None:
    """Link an approved genome version into the graph: GenomeVersion -APPROVED_BY-> Approval, -SUPERSEDES-> previous."""
    brand_id, tenant_id = version["brand_id"], version["tenant_id"]
    pins = _decision_pins(version)  # read before the graph lock: what this approval relied on
    with transaction(write=True) as conn:
        graph = _graph_locked(conn, brand_id)
        attrs = {"ref": version["version_id"], "scope": version["scope"], "scope_ref": version["scope_ref"],
                 "version": version["version"], "content_hash": version["content_hash"]}
        label = f"{version['scope']}:{version['scope_ref']} v{version['version']}"
        node = db.insert_node(tenant_id=tenant_id, brand_id=brand_id, kind=NodeKind.GENOME_VERSION.value, label=label,
                              attributes=attrs, content_hash=node_hash(NodeKind.GENOME_VERSION, label, attrs), actor="system", db=conn)
        a_attrs = {"ref": approval["approval_id"], "reviewer": approval.get("reviewer"), "decision": approval.get("decision"),
                   "subject_hash": approval.get("subject_hash"), "decided_at": approval.get("decided_at")}
        a_node = db.insert_node(tenant_id=tenant_id, brand_id=brand_id, kind=NodeKind.APPROVAL.value,
                                label=f"approval {approval['approval_id'][:8]}", attributes=a_attrs,
                                content_hash=node_hash(NodeKind.APPROVAL, "approval", a_attrs), actor="system", db=conn)
        db.insert_edge(tenant_id=tenant_id, brand_id=brand_id, kind=EdgeKind.APPROVED_BY.value, src=node["node_id"],
                       dst=a_node["node_id"], provenance={"approval_id": approval["approval_id"]}, actor="system", db=conn)
        previous = [n for n in graph.nodes.values() if n.kind is NodeKind.GENOME_VERSION
                    and (n.attributes.get("scope"), n.attributes.get("scope_ref")) == (version["scope"], version["scope_ref"])]
        for prev in previous:
            db.insert_edge(tenant_id=tenant_id, brand_id=brand_id, kind=EdgeKind.SUPERSEDES.value, src=node["node_id"],
                           dst=prev.node_id, provenance={"reason": "genome version approved"}, actor="system", db=conn)
            db.close_node(conn, node_id=prev.node_id, superseded_by=node["node_id"], actor="system")
        _link_research(conn, graph, version, node["node_id"], pins)
        origin_branch = version.get("origin_ref") if version.get("origin") == "BRANCH_PROMOTION" else None
        branch_node = next((n for n in graph.nodes.values() if n.kind is NodeKind.BRANCH and n.attributes.get("ref") == origin_branch),
                           None) if origin_branch else None
        if branch_node is not None:
            db.insert_edge(tenant_id=tenant_id, brand_id=brand_id, kind=EdgeKind.DERIVED_FROM.value, src=node["node_id"],
                           dst=branch_node.node_id, provenance={"reason": "promoted branch"}, actor="system", db=conn)



def _cited_keys(version: dict) -> dict[str, list[str]]:
    from .evidence import cited_research

    keys: dict[str, list[str]] = {}
    for key, ref in cited_research(GenomeDocument.model_validate(version["document"])):
        keys.setdefault(ref, []).append(key)
    return keys


def _decision_pins(version: dict) -> dict[str, dict[str, str]]:
    """The approved decision substance each cited ``strategy.decision:`` ref resolved to when the reviewer decided.

    Read from decision history as of the version's ``decided_at``, not "now": a version may
    settle after its approval was decided, and a decision revised in between was never
    reviewed. Only a version with no decision time falls back to the current head.
    """
    from services.langgraph.persistence.project_research import decision_heads

    return decision_heads(tenant_id=version["tenant_id"], project_id=version["project_id"], refs=_cited_keys(version),
                          as_of=version.get("decided_at") or None)


def _link_research(conn: Any, graph: Graph, version: dict, gv_node_id: str, pins: dict[str, dict[str, str]]) -> None:
    """GenomeVersion -SUPPORTED_BY-> Evidence for each research ref the approved version cites.

    The Evidence node carries the ref and the version's project, so a later
    revision of that research can be resolved where it was cited. For a decision
    ref, the edge also pins the decision substance this version was approved
    against (``decision_pin``), so a revised decision is detected though its
    subject still resolves.
    """
    keys = _cited_keys(version)
    current = {(n.attributes.get("ref"), n.attributes.get("project_id")): n.node_id for n in graph.nodes.values()
               if n.kind is NodeKind.EVIDENCE}
    tenant_id, brand_id, project_id = version["tenant_id"], version["brand_id"], version["project_id"]
    for ref, cited_keys in sorted(keys.items()):
        node_id = current.get((ref, project_id))
        if node_id is None:
            attrs = {"ref": ref, "project_id": project_id, "source": "research"}
            node_id = db.insert_node(tenant_id=tenant_id, brand_id=brand_id, kind=NodeKind.EVIDENCE.value, label=ref, attributes=attrs,
                                     content_hash=node_hash(NodeKind.EVIDENCE, ref, attrs), actor="system", db=conn)["node_id"]
        provenance: dict[str, Any] = {"keys": cited_keys, "genome_version_id": version["version_id"]}
        if ref in pins:
            provenance["decision_pin"] = pins[ref]
        db.insert_edge(tenant_id=tenant_id, brand_id=brand_id, kind=EdgeKind.SUPPORTED_BY.value, src=gv_node_id, dst=node_id,
                       provenance=provenance, actor="system", db=conn)


def _research_supports(g: Graph) -> list[tuple[Edge, Node, Node]]:
    """(edge, genome version, evidence) for every current research citation in the graph."""
    out = []
    for e in sorted(g.edges, key=lambda e: e.edge_id):
        src, dst = g.nodes.get(e.src_node_id), g.nodes.get(e.dst_node_id)
        if (e.kind is EdgeKind.SUPPORTED_BY and src is not None and dst is not None and src.kind is NodeKind.GENOME_VERSION
                and dst.kind is NodeKind.EVIDENCE and dst.attributes.get("source") == "research"):
            out.append((e, src, dst))
    return out


def _refs_by_project(evidence: list[Node]) -> dict[str, set[str]]:
    refs: dict[str, set[str]] = {}
    for n in evidence:
        refs.setdefault(str(n.attributes.get("project_id")), set()).add(str(n.attributes.get("ref")))
    return refs


def _resolve_by_project(principal: Principal, evidence: list[Node]) -> dict[tuple[str, str], str]:
    from services.langgraph.persistence.project_research import resolve_research_refs

    statuses: dict[tuple[str, str], str] = {}
    for project_id, project_refs in sorted(_refs_by_project(evidence).items()):
        resolved = resolve_research_refs(tenant_id=principal.tenant_id, project_id=project_id, refs=sorted(project_refs))
        statuses.update({(project_id, r): resolved.get(r, "MISSING") for r in project_refs})
    return statuses


# A13: a cited decision whose approved substance changed after the genome version was approved.
REVISED = "REVISED"


def _heads_by_project(tenant_id: str, evidence: list[Node]) -> dict[tuple[str, str], dict[str, str]]:
    from services.langgraph.persistence.project_research import decision_heads

    heads: dict[tuple[str, str], dict[str, str]] = {}
    for project_id, project_refs in sorted(_refs_by_project(evidence).items()):
        found = decision_heads(tenant_id=tenant_id, project_id=project_id, refs=sorted(project_refs))
        heads.update({(project_id, r): head for r, head in found.items()})
    return heads


def _revised(edge: Edge, head: Optional[dict[str, str]], pin: Optional[dict[str, str]] = None) -> bool:
    """True when the edge's pin (stored, or ``pin`` from ``_effective_pins``) differs from the approved decision now.

    With no pin there is nothing to compare, and guessing would invent a finding. A decision
    with no approved head at all is already non-resolving (MISSING / PROPOSED) and reported as such.
    """
    pin = pin or edge.provenance.get("decision_pin")
    return bool(pin) and head is not None and head.get("substance_hash") != pin.get("substance_hash")


def _effective_pins(tenant_id: str, supports: list[tuple[Edge, Node, Node]]) -> dict[str, dict[str, str]]:
    """Edge id -> the decision substance its genome version was approved against.

    A stored ``decision_pin`` always wins. An edge recorded before pins existed gets the pin
    rebuilt from decision history as of its version's ``decided_at``; with no version, no
    decision time or no approved decision in force then, it gets none (never a guess).
    """
    from services.langgraph.persistence.project_research import DECISION_SUBJECT_PREFIX, decision_heads

    pins: dict[str, dict[str, str]] = {}
    for edge, gv, ev in supports:
        ref, project_id = str(ev.attributes.get("ref")), str(ev.attributes.get("project_id"))
        if edge.provenance.get("decision_pin"):
            pins[edge.edge_id] = edge.provenance["decision_pin"]
        elif ref.startswith(DECISION_SUBJECT_PREFIX):
            row = db.get_version(str(gv.attributes.get("ref")))
            decided_at = row.get("decided_at") if row else None
            head = decision_heads(tenant_id=tenant_id, project_id=project_id, refs=[ref], as_of=decided_at) if decided_at else {}
            if ref in head:
                pins[edge.edge_id] = head[ref]
    return pins


def _support_status(edge: Edge, ev: Node, statuses: dict, heads: dict, pins: dict) -> str:
    from .evidence import OK_STATUSES

    key = (str(ev.attributes.get("project_id")), str(ev.attributes.get("ref")))
    status = statuses[key]
    return REVISED if status in OK_STATUSES and _revised(edge, heads.get(key), pins.get(edge.edge_id)) else status


def revision_findings(version_rows: list[dict]) -> list[dict[str, Any]]:
    """Decisions cited by these approved genome versions that were revised after approval (A13). Read-only.

    Same shape as ``evidence.EvidenceFinding`` so production and the brand book refuse on it
    exactly as they do on research that stopped resolving.
    """
    out: list[dict[str, Any]] = []
    for brand_id in sorted({row["brand_id"] for row in version_rows}):
        rows = {row["version_id"]: row for row in version_rows if row["brand_id"] == brand_id}
        tenant_id = next(iter(rows.values()))["tenant_id"]
        supports = [(e, gv, ev) for e, gv, ev in _research_supports(_graph(brand_id)) if gv.attributes.get("ref") in rows]
        pins = _effective_pins(tenant_id, supports)
        pinned = [(e, gv, ev) for e, gv, ev in supports if e.edge_id in pins]
        heads = _heads_by_project(tenant_id, [ev for _, _, ev in pinned])
        for e, gv, ev in pinned:
            ref, project_id = str(ev.attributes.get("ref")), str(ev.attributes.get("project_id"))
            if _revised(e, heads.get((project_id, ref)), pins[e.edge_id]):
                out += [{"key": key, "ref": ref, "status": REVISED,
                         "detail": f"{key} cites {ref}, which was revised after genome version {gv.attributes.get('ref')} was approved"}
                        for key in e.provenance.get("keys", [])]
    return out


def research_regeneration(principal: Principal, brand_id: str) -> dict[str, Any]:
    """Selective regeneration plan: research cited by an approved genome that no longer resolves, and what derives from it.

    "No longer resolves" includes a cited decision revised since approval (``REVISED``). Read-only. It names the genome versions to revise and the outputs that
    would need regenerating; it changes no approval and regenerates nothing.
    """
    from .evidence import OK_STATUSES

    _brand_access(principal, brand_id)
    g = _graph(brand_id)
    supports = _research_supports(g)
    evidence = [ev for _, _, ev in supports]
    statuses, heads = _resolve_by_project(principal, evidence), _heads_by_project(principal.tenant_id, evidence)
    pins = _effective_pins(principal.tenant_id, supports)
    stale = []
    for edge, gv, ev in supports:
        status = _support_status(edge, ev, statuses, heads, pins)
        if status not in OK_STATUSES:
            stale.append({"evidence_node_id": ev.node_id, "ref": ev.attributes.get("ref"), "project_id": ev.attributes.get("project_id"),
                          "status": status, "genome_version_node_id": gv.node_id, "genome_version_id": gv.attributes.get("ref"),
                          "keys": list(edge.provenance.get("keys", []))})
    changed = sorted({s["genome_version_node_id"] for s in stale})
    return {"brand_id": brand_id, "status": "REGENERATION_REQUIRED" if stale else "CURRENT",
            "checked": len({ev.node_id for _, _, ev in supports}), "stale_evidence": stale, "impact": g.impact(changed)}

def _plan_artifacts(principal: Principal, brand_id: str, plan: dict[str, Any]) -> dict[str, list[str]]:
    """Project OS artifacts named by the plan's impacted graph nodes, grouped by project, write-authorized.

    Only nodes whose ``ref`` is an artifact of this tenant count; any other ref (a job, a node of
    another kind) is not an artifact and is skipped, never guessed at. Every project touched must
    allow this principal to write, or nothing is written at all.
    """
    from services.langgraph.persistence.agency_kernel import get_artifact

    g = _graph(brand_id)
    by_project: dict[str, list[str]] = {}
    for item in plan["impact"]["affected"]:
        node = g.nodes.get(item["node_id"])
        head = get_artifact(str(node.attributes.get("ref"))) if node is not None and node.attributes.get("ref") else None
        if head is not None and head["tenant_id"] == principal.tenant_id:
            by_project.setdefault(head["project_id"], []).append(head["artifact_id"])
    for project_id in by_project:
        service.authorize(principal, project_id, write=True)
    return {project_id: sorted(set(ids)) for project_id, ids in sorted(by_project.items())}


def apply_research_invalidation(principal: Principal, brand_id: str) -> dict[str, Any]:
    """Act on the regeneration plan: invalidate the stored outputs derived from a genome whose research went stale.

    Uses the existing Project OS dependency invalidation (``invalidate_project_artifacts``): each
    output and its hard descendants become ``invalidated`` with one edit request each, so release
    refuses them until they are regenerated. It approves, revokes and regenerates nothing, and a
    repeat call changes nothing. A CURRENT plan writes nothing.
    """
    from services.langgraph.persistence.projects import invalidate_project_artifacts

    _brand_access(principal, brand_id, write=True)
    plan = research_regeneration(principal, brand_id)
    targets = _plan_artifacts(principal, brand_id, plan) if plan["status"] == "REGENERATION_REQUIRED" else {}
    refs = sorted({s["ref"] for s in plan["stale_evidence"]})
    results = [invalidate_project_artifacts(project_id=project_id, artifact_ids=ids, actor=principal.user_id,
                                            reason_ref=f"vnexus-research:{brand_id}",
                                            reason=f"cited research no longer resolves: {', '.join(refs)}"[:500])
               for project_id, ids in targets.items()]
    return {"brand_id": brand_id, "status": plan["status"], "stale_refs": refs,
            "invalidated": sorted(a["artifact_id"] for r in results for a in r["affected"] if a["status"] == "invalidated"),
            "review_required": sorted(a["artifact_id"] for r in results for a in r["affected"] if a["status"] == "review_required"),
            "remediation_requests": sorted(rid for r in results for rid in r["remediation_requests"])}


# Brands the sweep skips and reports, as a fixed code: exception text is never returned in a bulk response.
# The per-brand route (POST /brands/{id}/research/invalidate) gives the full, mapped error for one brand.
SWEEP_SKIP_REASONS: tuple[tuple[type[Exception], str], ...] = (
    (PermissionError, "FORBIDDEN"), (db.VnexusNotFound, "NOT_FOUND"), (service.GenomeBlocked, "BLOCKED"))
SWEEP_SKIPPABLE = tuple(error_type for error_type, _ in SWEEP_SKIP_REASONS)


def _skip_reason(exc: Exception) -> str:
    return next(code for error_type, code in SWEEP_SKIP_REASONS if isinstance(exc, error_type))


def _require_tenant_writer(principal: Principal) -> None:
    """The sweep reads every brand graph, so it needs what each brand-wide graph needs: tenant-wide write access."""
    if "*" not in principal.allowed_project_ids:
        raise PermissionError("the research sweep requires tenant-wide project access")
    if principal.role.strip().lower() in service.READ_ONLY_ROLES:
        raise PermissionError(f"role {principal.role!r} is read-only")


def research_sweep(principal: Principal) -> dict[str, Any]:
    """Run the A13 research invalidation across every brand of the tenant, after research changed anywhere.

    One call instead of one ``POST /research/invalidate`` per brand: each brand goes through
    ``apply_research_invalidation`` unchanged (same authorization, same idempotent Project OS
    invalidation), so a repeat sweep writes nothing new. A brand that cannot be processed (access
    revoked, deleted, blocked) is reported in ``skipped`` with a fixed reason code (``FORBIDDEN``,
    ``NOT_FOUND``, ``BLOCKED``; never exception text) and the others still run;
    any other error stops the sweep. It approves, revokes and regenerates nothing. Status:
    ``CURRENT`` (no brand cites stale research), ``REGENERATION_REQUIRED`` (some do, all processed),
    ``PARTIAL`` (some brand was skipped).
    """
    _require_tenant_writer(principal)
    brands = sorted(b["brand_id"] for b in service.list_brands(principal))
    results, skipped = [], []
    for brand_id in brands:
        try:
            outcome = apply_research_invalidation(principal, brand_id)
        except SWEEP_SKIPPABLE as exc:
            skipped.append({"brand_id": brand_id, "reason": _skip_reason(exc)})
            continue
        if outcome["status"] == "REGENERATION_REQUIRED":
            results.append(outcome)
    status = "PARTIAL" if skipped else ("REGENERATION_REQUIRED" if results else "CURRENT")
    return {"status": status, "checked_brands": len(brands), "results": results, "skipped": skipped}

# --------------------------------------------------------------------------- branches


def _base(principal: Principal, version_id: str) -> tuple[dict, GenomeDocument]:
    row = service.get_version(principal, version_id, settle=False)
    return row, GenomeDocument.model_validate(row["document"])


def _branch(principal: Principal, branch_id: str) -> dict:
    row = db.get_branch(branch_id)
    if row is None or row["tenant_id"] != principal.tenant_id:
        raise db.VnexusNotFound(f"branch {branch_id} not found")
    service.authorize(principal, row["project_id"])
    return row


def _ancestors(principal: Principal, row: dict) -> list:
    """Approved layers strictly above the branch's scope, subject to source access."""
    brand = service.brand_for(principal, row["brand_id"])
    service.authorize(principal, brand["owner_project_id"])
    service.authorize(principal, row["project_id"])
    layers = service.layers_for(row["brand_id"], Scope(row["scope"]), row["scope_ref"])
    return [layer for layer in layers if layer.scope_ref != row["scope_ref"] or layer.scope.value != row["scope"]]


def fork(principal: Principal, brand_id: str, *, base_version_id: str, name: str, hypothesis: str, changes: ChangeSet,
         parent_branch_id: Optional[str] = None) -> dict:
    base_row, base_doc = _base(principal, base_version_id)
    if base_row["brand_id"] != brand_id:
        raise ValueError("base version belongs to a different brand")
    if base_row["status"] != VersionStatus.APPROVED.value:
        raise db.VnexusConflict("a branch forks from the current approved version of its scope")
    service.authorize(principal, base_row["project_id"], write=True)
    effective = changes
    if parent_branch_id:
        parent = _branch(principal, parent_branch_id)
        if parent["base_version_id"] != base_version_id:
            raise ValueError("a sub-branch must share its parent's base version")
        effective = compose(ChangeSet.model_validate(parent["changes"]), changes)
    apply_changes(base_doc, effective)  # validates the change set against the base
    row = db.create_branch(tenant_id=principal.tenant_id, brand_id=brand_id, scope=base_row["scope"], scope_ref=base_row["scope_ref"],
                           project_id=base_row["project_id"], base_version_id=base_version_id, parent_branch_id=parent_branch_id,
                           name=name, hypothesis=hypothesis, changes=effective.model_dump(mode="json"),
                           changes_hash=effective.changes_hash, actor=principal.user_id)
    _link_branch_node(principal, row)
    return row


def _link_branch_node(principal: Principal, row: dict) -> None:
    attrs = {"ref": row["branch_id"], "name": row["name"], "hypothesis": row["hypothesis"], "base_version_id": row["base_version_id"]}
    with transaction(write=True) as conn:
        graph = _graph_locked(conn, row["brand_id"])
        node = db.insert_node(tenant_id=row["tenant_id"], brand_id=row["brand_id"], kind=NodeKind.BRANCH.value, label=row["name"],
                              attributes=attrs, content_hash=node_hash(NodeKind.BRANCH, row["name"], attrs), actor=principal.user_id,
                              db=conn)
        parent_ref = row.get("parent_branch_id") or row["base_version_id"]
        parent_kind = NodeKind.BRANCH if row.get("parent_branch_id") else NodeKind.GENOME_VERSION
        parent = next((n for n in graph.nodes.values() if n.kind is parent_kind and n.attributes.get("ref") == parent_ref), None)
        if parent is not None:
            db.insert_edge(tenant_id=row["tenant_id"], brand_id=row["brand_id"], kind=EdgeKind.DERIVED_FROM.value, src=node["node_id"],
                           dst=parent.node_id, provenance={"reason": "fork"}, actor=principal.user_id, db=conn)


def list_branches(principal: Principal, brand_id: str) -> list[dict]:
    service.brand_for(principal, brand_id)
    return [b for b in db.list_branches(brand_id) if principal.can_access_project(b["project_id"])]


def get_branch(principal: Principal, branch_id: str) -> dict:
    row = _branch(principal, branch_id)
    if row["state"] == BranchState.IN_REVIEW.value:
        row = settle(principal, branch_id)
    return {**row, "evaluations": db.list_branch_evaluations(branch_id)}


def edit(principal: Principal, branch_id: str, *, expected_revision: int, changes: ChangeSet) -> dict:
    row = _branch(principal, branch_id)
    service.authorize(principal, row["project_id"], write=True)
    _, base_doc = _base(principal, row["base_version_id"])
    apply_changes(base_doc, changes)
    return db.update_branch(branch_id, expected_revision=expected_revision, actor=principal.user_id, action="edit",
                            changes=changes.model_dump(mode="json"), changes_hash=changes.changes_hash)


def compare(principal: Principal, branch_id: str) -> dict[str, Any]:
    row = _branch(principal, branch_id)
    _, base_doc = _base(principal, row["base_version_id"])
    report = compare_with_base(base_doc, ChangeSet.model_validate(row["changes"]), _ancestors(principal, row), scope_ref=row["scope_ref"],
                               scope=row["scope"])
    current = db.approved_version(row["brand_id"], row["scope"], row["scope_ref"])
    report["base_is_current"] = bool(current and current["version_id"] == row["base_version_id"])
    report["changes_hash"] = row["changes_hash"]
    return report


def evaluate(principal: Principal, branch_id: str) -> dict:
    """Record the deterministic comparison, bound to the change set it evaluated."""
    row = _branch(principal, branch_id)
    service.authorize(principal, row["project_id"], write=True)
    report = compare(principal, branch_id)
    payload = {"kind": "DETERMINISTIC", "report": report, "note": "constraint and invariant checks only; not a quality judgement"}
    return db.add_branch_evaluation(tenant_id=row["tenant_id"], branch_id=branch_id, kind="DETERMINISTIC", evaluator="vnexus.multiverse",
                                    changes_hash=row["changes_hash"], payload=payload, payload_hash=canonical_hash(payload))


def record_feedback(principal: Principal, branch_id: str, *, text: str, decision: Optional[str] = None) -> dict:
    """What a named person actually said, verbatim. There is no synthetic counterpart."""
    row = _branch(principal, branch_id)
    service.authorize(principal, row["project_id"], write=True)
    if not text.strip():
        raise ValueError("feedback needs the reviewer's own words")
    if decision not in (None, "prefer", "reject", "revise"):
        raise ValueError("decision is prefer, reject or revise")
    payload = {"kind": "HUMAN", "text": text.strip()[:4000], "decision": decision}
    return db.add_branch_evaluation(tenant_id=row["tenant_id"], branch_id=branch_id, kind="HUMAN", evaluator=principal.user_id,
                                    changes_hash=row["changes_hash"], payload=payload, payload_hash=canonical_hash(payload))


def compare_two(principal: Principal, a_id: str, b_id: str) -> dict[str, Any]:
    a, b = _branch(principal, a_id), _branch(principal, b_id)
    if a["base_version_id"] != b["base_version_id"]:
        return {"comparable": False, "reason": "branches have different base versions; rebase one first",
                "a_base": a["base_version_id"], "b_base": b["base_version_id"]}
    return {"comparable": True, **compare_branches(ChangeSet.model_validate(a["changes"]), ChangeSet.model_validate(b["changes"]))}


def merge(principal: Principal, a_id: str, b_id: str, *, name: str) -> dict:
    """Combine two branches into a new candidate branch. Conflicts are reported, never resolved by picking a side."""
    a, b = _branch(principal, a_id), _branch(principal, b_id)
    if a["base_version_id"] != b["base_version_id"]:
        raise db.VnexusConflict("branches have different base versions; rebase one first")
    merged, report = merge_change_sets(ChangeSet.model_validate(a["changes"]), ChangeSet.model_validate(b["changes"]))
    if merged is None:
        raise MergeConflict(report)
    row = fork(principal, a["brand_id"], base_version_id=a["base_version_id"], name=name,
               hypothesis=f"merge of {a['name']} and {b['name']}", changes=merged)
    return {"branch": row, "report": report}


class MergeConflict(ValueError):
    def __init__(self, report: dict):
        super().__init__("branches conflict; resolve the listed keys in one branch first")
        self.report = report


def rebase_branch(principal: Principal, branch_id: str) -> dict:
    row = _branch(principal, branch_id)
    service.authorize(principal, row["project_id"], write=True)
    current = db.approved_version(row["brand_id"], row["scope"], row["scope_ref"])
    if current is None or current["version_id"] == row["base_version_id"]:
        return {"branch": row, "report": {"rebased": False, "reason": "already on the current approved version"}}
    _, old_doc = _base(principal, row["base_version_id"])
    new_doc = GenomeDocument.model_validate(current["document"])
    carried, report = rebase(old_doc, new_doc, ChangeSet.model_validate(row["changes"]))
    if carried is None:
        raise MergeConflict({**report, "rebased": False})
    updated = db.update_branch(branch_id, expected_revision=row["revision"], actor=principal.user_id, action="rebase",
                               base_version_id=current["version_id"], detail={"from": row["base_version_id"], "to": current["version_id"]})
    return {"branch": updated, "report": {**report, "rebased": True}}


def submit(principal: Principal, branch_id: str) -> dict:
    row = _branch(principal, branch_id)
    service.authorize(principal, row["project_id"], write=True)
    next_branch_state(BranchState(row["state"]), "submit")
    report = compare(principal, branch_id)
    if not report["base_is_current"]:
        raise db.VnexusConflict("the base version is no longer the approved version; rebase the branch first")
    if not report["promotable"]:
        raise service.GenomeBlocked("branch breaks approved invariants or blocking constraints", report)
    _, base_doc = _base(principal, row["base_version_id"])
    doc = apply_changes(base_doc, ChangeSet.model_validate(row["changes"]))
    version = db.create_version(tenant_id=row["tenant_id"], brand_id=row["brand_id"], scope=row["scope"], scope_ref=row["scope_ref"],
                                project_id=row["project_id"], document=doc.model_dump(mode="json"), content_hash=doc.content_hash,
                                actor=principal.user_id, origin="BRANCH_PROMOTION", origin_ref=branch_id,
                                parent_version_id=row["base_version_id"])
    submitted = service.submit_version(principal, version["version_id"])
    branch = db.update_branch(branch_id, expected_revision=row["revision"], actor=principal.user_id, action="submit",
                              state=BranchState.IN_REVIEW.value, from_state=BranchState.OPEN.value,
                              proposal_version_id=version["version_id"], detail={"approval_id": submitted["approval_id"]})
    return {"branch": branch, "proposal": submitted}


def settle(principal: Principal, branch_id: str) -> dict:
    row = _branch(principal, branch_id)
    if row["state"] != BranchState.IN_REVIEW.value or not row.get("proposal_version_id"):
        return row
    version = service.settle_version(principal, row["proposal_version_id"])
    mapping = {"APPROVED": ("promote", BranchState.PROMOTED), "REJECTED": ("reject", BranchState.REJECTED),
               "DRAFT": ("withdraw", BranchState.OPEN)}
    if version["status"] not in mapping:
        return row
    action, target = mapping[version["status"]]
    return db.update_branch(branch_id, expected_revision=row["revision"], actor=version.get("decided_by") or "system", action=action,
                            state=target.value, from_state=BranchState.IN_REVIEW.value,
                            decision_note=f"proposal {version['version_id']} {version['status']}")


def archive(principal: Principal, branch_id: str) -> dict:
    row = _branch(principal, branch_id)
    service.authorize(principal, row["project_id"], write=True)
    next_branch_state(BranchState(row["state"]), "archive")
    return db.update_branch(branch_id, expected_revision=row["revision"], actor=principal.user_id, action="archive",
                            state=BranchState.ARCHIVED.value, from_state=BranchState.OPEN.value)


__all__ = ["MergeConflict", "add_edge", "add_node", "archive", "compare", "compare_two", "edit", "evaluate", "evidence", "fork",
           "apply_research_invalidation", "get_branch", "graph_view", "impact", "research_regeneration", "research_sweep", "revision_findings", "list_branches", "merge", "rebase_branch", "record_feedback", "record_genome_decision",
           "retire_edge", "settle", "snapshot_diff", "submit", "supersede_node"]
