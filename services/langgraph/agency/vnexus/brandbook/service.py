"""Brand book service: approved genome -> page packages -> rendered, checked, stored book. Incremental, never authority.

Authority stays where it is: the approved genome (resolved per scope by
``vnexus.service``) plus explicitly referenced approved assets. The book is a
readable projection; pages and prompts are derived artifacts stored through
``foundry.studio.store`` (Project OS artifacts, content addressed, versioned).
Approval reuses ``open_artifact_approval`` and ``/approvals/{id}/decide``; release
reuses ``artifact_release_verdict`` and adds a freshness check against the genome.

Incremental build
-----------------
Each page has a dependency hash (its declared keys' states, the style keys, the
canonical mark, template/compiler/renderer versions, mode, locale). A page whose
stored head carries the same dependency hash and renderer version is reused
without compiling, rendering or measuring it again; its checks are reused only if
they were recorded for the same dependency hash and validator version. Contents
and release pages depend on every page and are rebuilt whenever any page changes.
Writes go page by page and the build record is written last, so an interrupted
build resumes from the pages it already stored. The build record is always rebound
to the current genome version even when every page's bytes were reused.

A process-local cache of compiled page packages is keyed by
``(tenant, project, dependency hash)`` and consulted only after authorization.
It holds pure compiler output, never approvals or release decisions.
"""

from __future__ import annotations

import hashlib
import json
import re
import resource
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.kernel.roles import assert_role_may_produce
from services.langgraph.security.auth import Principal

from .. import service as genome_service
from ..genome import Scope
from . import checks as checksmod
from . import compiler, design_system, render
from .assets import AssetKind, MarkAsset, resolve_mark
from .fields import EvidenceRecord, IntakeRecord, field_state
from .manifest import DEFAULT_MANIFEST, Mode, PageManifest

APPROVAL_POLICY = "amc-vnexus-brandbook/v1"
RUN_PIPELINE = "vnexus.brandbook"
SUBJECT_TYPE = "VNEXUS_BRAND_BOOK"
CACHE_LIMIT = 2048
# Exactly what the foundry composer reads for the mark (bridge.foundry_brief + typography_hook): palette, grammar
# weights, the mark id, the wordmark and the two faces. Clear space, minimum size and the rest never touch its bytes.
MARK_PREFIXES = ("visual.color.", "visual.shape_grammar.")
MARK_EXACT = frozenset({"visual.logo.mark", "visual.logo.wordmark", "visual.typography.display", "visual.typography.body"})

# store name suffix -> (N3 role, N1 artifact type, mime)
OUTPUTS: dict[str, tuple[str, str, str]] = {
    "page": ("brand_architect", "brand_guidelines_doc", "application/json"),
    "book": ("brand_architect", "brand_guidelines_doc", "text/html"),
    "pdf": ("brand_architect", "brand_guidelines_doc", "application/pdf"),
    "package": ("brand_architect", "brand_guidelines_doc", "application/json"),
    "preview": ("creative_director", "media_asset", "image/png"),
    "build": ("brand_safety_reviewer", "qa_report", "application/json"),
    "intake": ("brand_architect", "brand_guidelines_doc", "application/json"),
    "release": ("release_manager", "release_record", "application/json"),
    "tokens": ("design_lead", "design_token_set", "application/json"),
    "tokens_css": ("design_lead", "design_token_set", "text/css"),
}

_cache: "OrderedDict[tuple[str, str, str], compiler.PagePackage]" = OrderedDict()
_cache_lock = threading.Lock()


class BrandBookBlocked(ValueError):
    def __init__(self, message: str, report: dict):
        super().__init__(message)
        self.report = report


# --------------------------------------------------------------------------- storage helpers


def _adapter():
    from services.langgraph.api.routes._project_common import storage_adapter

    return storage_adapter()


def _scope_slug(brand_id: str, scope: Scope, scope_ref: str) -> str:
    return hashlib.sha256(f"{brand_id}|{scope.value}|{scope_ref}".encode()).hexdigest()[:12]


def _base(brand_id: str, scope: Scope, scope_ref: str, mode: Mode) -> str:
    # Project OS slugs artifact keys to 64 characters, so keys are a short digest of (brand, scope, ref, mode).
    digest = hashlib.sha256(f"{brand_id}|{scope.value}|{scope_ref}|{mode.value}".encode()).hexdigest()[:16]
    return f"vbb-{digest}"


def _intake_name(brand_id: str) -> str:
    return f"vbb-{hashlib.sha256(brand_id.encode()).hexdigest()[:16]}-intake"


def _artifact_id(project_id: str, name: str) -> str:
    from services.langgraph.persistence.projects import project_artifact_id

    return project_artifact_id(project_id, f"foundry-{name}")


def _put(principal: Principal, project_id: str, name: str, data: bytes, kind: str, *, depends_on: tuple[str, ...] = (),
         expect_head_hash: Optional[str] = None) -> dict:
    from services.langgraph.agency.foundry.studio import store

    role, artifact_type, mime = OUTPUTS[kind]
    if len(f"foundry-{name}") > 64:
        raise ValueError(f"artifact key {name!r} would be truncated by Project OS and could collide")
    assert_role_may_produce(role, artifact_type)
    # refresh_stale: a build only runs from inputs that are current (production refuses stale research in
    # ``context``), so a regenerated, byte-identical output clears the invalidation the research sweep left (A13).
    entry = store(principal, project_id, name, data, mime=mime, artifact_type=artifact_type, subtype=f"vnexus_brandbook_{kind}",
                  adapter=_adapter(), depends_on=depends_on, expect_head_hash=expect_head_hash, refresh_stale=True)
    return {**entry, "sha256": hashlib.sha256(data).hexdigest()}


def _read(project_id: str, name: str) -> Optional[tuple[bytes, dict]]:
    from services.langgraph.agency.foundry.studio import observe

    try:
        return observe(_artifact_id(project_id, name), _adapter())
    except LookupError:
        return None


# --------------------------------------------------------------------------- context


def _authorized_master_loader(principal: Principal, allowed_projects: set[str]) -> Callable[[str], Optional[bytes]]:
    def load(ref: str) -> Optional[bytes]:
        from services.langgraph.agency.foundry.studio import observe
        from services.langgraph.persistence.agency_kernel import get_artifact

        head = get_artifact(ref)
        if head is None or head.get("project_id") not in allowed_projects:
            return None
        try:
            genome_service.authorize(principal, head["project_id"])
        except PermissionError:
            return None
        return observe(ref, _adapter())[0]
    return load


def _composer(values: dict[str, Any], brand_name: str, genome_ref: str, resolution_hash: str, project_id: str):
    from services.langgraph.agency.foundry import compose
    from services.langgraph.agency.foundry.genome import MARKS

    from ..bridge import GenomeProjection, creative_genome
    from ..identity import transparent_svg

    def compose_mark(mark_id: str) -> Optional[str]:
        if mark_id not in MARKS:
            return None
        # The mark reads only visual keys. Projecting just those (and hashing just those) keeps its bytes, and so every
        # logo page's dependency hash, stable when unrelated keys such as voice or strategy change.
        visual = {k: v for k, v in values.items() if k.startswith(MARK_PREFIXES) or k in MARK_EXACT}
        visual["visual.logo.mark"] = mark_id
        p = GenomeProjection.__new__(GenomeProjection)
        p.values, p.brand_name, p.genome_ref, p.resolution_hash, p.used, p.missing = (
            visual, brand_name, "brandbook-mark", canonical_hash(visual), {}, [])
        genome = creative_genome(p, project_id=project_id)
        ir = compose.mark(genome, size=512)
        return transparent_svg(compose.to_svg(ir, genome), ir, genome)
    return compose_mark


def load_intake(principal: Principal, brand_id: str) -> tuple[IntakeRecord, Optional[str]]:
    brand = genome_service.brand_for(principal, brand_id)
    genome_service.authorize(principal, brand["owner_project_id"])
    stored = _read(brand["owner_project_id"], _intake_name(brand_id))
    if stored is None:
        return IntakeRecord(), None
    return IntakeRecord.model_validate(json.loads(stored[0])), hashlib.sha256(stored[0]).hexdigest()


def save_intake(principal: Principal, brand_id: str, intake: IntakeRecord, *, expected_sha256: Optional[str]) -> dict:
    """Store intake evidence and proposals (CAS on the head the caller read). Never authority."""
    brand = genome_service.brand_for(principal, brand_id)
    genome_service.authorize(principal, brand["owner_project_id"], write=True)
    data = (json.dumps(intake.model_dump(mode="json"), sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
    entry = _put(principal, brand["owner_project_id"], _intake_name(brand_id), data, "intake",
                 expect_head_hash=expected_sha256)
    return {"artifact_id": entry["artifact_id"], "version": entry["version"], "sha256": entry["sha256"], "action": entry["action"]}


def propose_draft(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str) -> dict:
    """Turn intake proposals into a genome DRAFT at a scope (existing review and approval apply). Nothing is approved here."""
    from services.langgraph.persistence import vnexus as db

    from ..genome import GenomeDocument, document_from_flat

    intake, _ = load_intake(principal, brand_id)
    if not intake.proposals:
        raise ValueError("the intake has no proposals")
    approved = db.approved_version(brand_id, scope.value, scope_ref)
    base = GenomeDocument.model_validate(approved["document"]) if approved else GenomeDocument()
    doc = document_from_flat({**base.flatten(), **intake.proposals}, constraints=base.constraints, provenance=base.provenance)
    return genome_service.create_draft(principal, brand_id, scope=scope, scope_ref=scope_ref, document=doc)


def _require_current_research(layers: list) -> None:
    """A production book is not built from a genome whose cited research went stale (A13).

    The same rule every other production path applies (``production._require_current_research``). It also keeps a
    rebuild from clearing the invalidation the research sweep left on the stored book, which ``_put`` would otherwise
    refresh. Preview builds are not deliverables and stay available for revising the genome.
    """
    from ..production import research_findings

    findings = research_findings(layers)
    if findings:
        raise BrandBookBlocked("the approved genome cites research that no longer resolves; revise it before producing",
                               {"evidence_findings": findings})


def context(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str, mode: Mode,
            preview_version_id: Optional[str] = None, manifest: PageManifest = DEFAULT_MANIFEST) -> compiler.BookContext:
    brand = genome_service.brand_for(principal, brand_id)
    genome_service.authorize(principal, project_id)
    resolution, layers = genome_service.resolve_scope(principal, brand_id, scope=scope, scope_ref=scope_ref)
    if mode is Mode.PRODUCTION:
        if preview_version_id:
            raise ValueError("production builds use approved genome versions only; drafts are previewed in PREVIEW mode")
        if not layers:
            raise BrandBookBlocked("no approved genome applies to this scope", {"scope": scope.value, "scope_ref": scope_ref})
        if resolution.blocking:
            raise BrandBookBlocked("the approved genome has blocking findings",
                                   {"blocking": [f.model_dump(mode="json") for f in resolution.blocking]})
        _require_current_research(layers)
    approved = dict(resolution.values) if layers else {}
    proposed: dict[str, Any] = {}
    proposal_ref = None
    intake, intake_sha = load_intake(principal, brand_id)
    if mode is not Mode.PRODUCTION:
        proposed.update({k: v for k, v in intake.proposals.items() if approved.get(k) != v})
        if intake.proposals:
            proposal_ref = f"intake:{intake_sha}"
        if preview_version_id:
            preview, _ = genome_service.resolve_scope(principal, brand_id, scope=scope, scope_ref=scope_ref,
                                                      preview_version_id=preview_version_id)
            proposed.update({k: v for k, v in preview.values.items() if approved.get(k) != v})
            proposal_ref = f"version:{preview_version_id}" + (f"+{proposal_ref}" if proposal_ref else "")
    genome_ref = layers[-1].version_id if layers else "no-approved-genome"
    resolution_hash = resolution.resolution_hash
    merged = {**approved, **proposed}
    states = {k: field_state(k, approved, proposed) for k in ("visual.logo.mark", "visual.logo.master_artifact", "visual.logo.master_sha256")}
    mark = resolve_mark(states, compose_mark=_composer(merged, brand["display_name"], genome_ref, resolution_hash, project_id),
                        load_master=_authorized_master_loader(principal, {project_id, brand["owner_project_id"]}))
    return compiler.BookContext(brand_id=brand_id, brand_name=brand["display_name"], genome_ref=genome_ref,
                                resolution_hash=resolution_hash, approved=approved, sources=dict(resolution.sources),
                                proposed=proposed, proposal_ref=proposal_ref, evidence=intake.evidence, mode=mode, mark=mark,
                                manifest=manifest)


# --------------------------------------------------------------------------- compile (no side effects)


def compile_package(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str, mode: Mode,
                    preview_version_id: Optional[str] = None) -> dict[str, Any]:
    """Compile the book package and readable prompts. Nothing is rendered, stored or sent."""
    ctx = context(principal, brand_id, scope=scope, scope_ref=scope_ref, project_id=project_id, mode=mode,
                  preview_version_id=preview_version_id)
    book = compiler.compile_book(ctx, reuse=_cached(principal, project_id))
    _remember(principal, project_id, book.pages)
    return {"package": book.model_dump(mode="json"),
            "prompts": {pg.page_id: compiler.standalone_prompt(pg) for pg in book.pages if pg.status != "NOT_IN_MODE"}}


def _cached(principal: Principal, project_id: str) -> dict[str, compiler.PagePackage]:
    with _cache_lock:
        return {dep: pkg for (tenant, project, dep), pkg in _cache.items() if tenant == principal.tenant_id and project == project_id}


def _remember(principal: Principal, project_id: str, pages: tuple[compiler.PagePackage, ...]) -> None:
    with _cache_lock:
        for pg in pages:
            _cache[(principal.tenant_id, project_id, pg.dependency_hash)] = pg
            _cache.move_to_end((principal.tenant_id, project_id, pg.dependency_hash))
        while len(_cache) > CACHE_LIMIT:
            _cache.popitem(last=False)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


# --------------------------------------------------------------------------- build


def _stored_page(project_id: str, base: str, page: compiler.PagePackage, *, measured: bool
                 ) -> tuple[Optional[list[tuple[str, str]]], Optional[list[dict[str, Any]]]]:
    """(sections, checks) of the stored page record. Sections count only if rendered from the same dependencies by this
    renderer version; checks only if also recorded by this validator version and measured whenever measuring is possible."""
    stored = _read(project_id, f"{base}-{page.page_id}")
    if stored is None:
        return None, None
    doc = json.loads(stored[0])
    if (doc.get("dependency_hash"), doc.get("renderer_version")) != (page.dependency_hash, render.RENDERER_VERSION):
        return None, None
    sections = [(k, html) for k, html in doc["sections"]]
    checks_ok = doc.get("validator_version") == checksmod.VALIDATOR_VERSION and (doc.get("measured") or not measured)
    return sections, (doc["checks"] if checks_ok else None)


def _page_record(page: compiler.PagePackage, sections: list[tuple[str, str]], checks: list[dict[str, Any]], measured: bool) -> bytes:
    """One versioned record per page: its rendered sections and the checks measured on exactly those sections."""
    doc = {"schema_version": "amc-vnexus-brandbook-page/v1", "page_id": page.page_id, "dependency_hash": page.dependency_hash,
           "package_hash": page.package_hash, "renderer_version": render.RENDERER_VERSION,
           "validator_version": checksmod.VALIDATOR_VERSION, "measured": measured,
           "sections": [[k, html] for k, html in sections], "sections_sha256": _sections_sha(sections), "checks": checks}
    return (json.dumps(doc, sort_keys=True, indent=1, ensure_ascii=False) + "\n").encode()


class _Measured(NamedTuple):
    run: dict[str, Any]          # the run whose measurements are used
    runs: int                    # browser runs spent
    captures: dict[str, Path]    # section key -> capture file, from every attempt
    findings: list[str]          # findings of every attempt, in order


def _measure_with_one_retry(measure_layout: Any, html: str, out_dir: Path, **kwargs: Any) -> _Measured:
    """Measure, repeating once after a failed run. A layout run only reads the given HTML, so the repeat has no side
    effect, and both attempts saw the same HTML: a capture the first run made stays valid when the retry misses it,
    and the first run's measurements stand when the retry measured nothing. A second failure is returned as is."""
    first = measure_layout(html, out_dir=out_dir, **kwargs)
    captures = {key: out_dir / name for key, name in (first.get("captures") or {}).items()}
    if first.get("status") == "PASSED":
        return _Measured(first, 1, captures, [])
    retry_dir = out_dir.with_name(out_dir.name + "-retry")
    retry = measure_layout(html, out_dir=retry_dir, **kwargs)
    captures.update({key: retry_dir / name for key, name in (retry.get("captures") or {}).items()})
    chosen = retry if retry.get("pages") or not first.get("pages") else first
    return _Measured(chosen, 2, captures, list(first.get("findings") or []) + list(retry.get("findings") or []))


_LOCAL_PATH = re.compile(r"(?:[A-Za-z]:)?(?:/[^\s/'\"()<>]+){2,}/?")


def _public_reason(finding: str) -> str:
    """A browser finding fit for an API response: one line, no local filesystem paths, bounded length."""
    return _LOCAL_PATH.sub("<path>", finding.splitlines()[0] if finding else "")[:200]


def _capture_reasons(page_id: str, findings: list[str]) -> list[str]:
    """Why ``page_id`` has no preview: its own CAPTURE_FAILED entries, else the run-level findings."""
    own = [f for f in findings if f.startswith(f"CAPTURE_FAILED:{page_id}:")]
    general = [f for f in findings if not f.startswith("CAPTURE_FAILED:")]
    return [_public_reason(f) for f in (own or general or ["NO_CAPTURE_RECORDED"])[:6]]


def _capture_file(previews: dict[str, str], page_id: str) -> Optional[Path]:
    """The page's capture file if the browser actually wrote it; a name alone proves nothing."""
    path = previews.get(page_id)
    return Path(path) if path and Path(path).is_file() else None


def _forget_previews(previews: dict[str, str], pages: list[compiler.PagePackage]) -> None:
    """Drop captures of pages about to be re-rendered, including their continued parts (``p04-2``)."""
    ids = {pg.page_id for pg in pages}
    for key in [k for k in previews if k.split("-")[0] in ids]:
        del previews[key]


def _preview_stored_if_needed(project_id: str, base: str, page: compiler.PagePackage, capturing: bool) -> bool:
    """A capturing build may reuse a page only if its preview is stored. A record measured without one (written before
    measured meant "measured and captured", or by a ``capture=False`` build) would otherwise 404 on every later build."""
    return not capturing or _read(project_id, f"{base}-{page.page_id}-preview") is not None


def _sections_sha(sections: list[tuple[str, str]]) -> str:
    return canonical_hash([[k, html] for k, html in sections])


def _stale_head(artifact_id: str) -> Optional[str]:
    """The Project OS status of an artifact that dependency invalidation marked stale, else None."""
    from services.langgraph.agency.foundry.studio import STALE_STATUSES
    from services.langgraph.persistence.agency_kernel import get_artifact

    head = get_artifact(artifact_id)
    return head["status"] if head is not None and head.get("status") in STALE_STATUSES else None


def _link_book(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, book_artifact_id: str) -> list[str]:
    """Book -DERIVED_FROM-> every approved genome version it was built from, so research invalidation reaches it (A13).

    Reuses ``production.link_output`` (the link every production output gets), so ``research/regeneration`` names the
    book through ``Graph.impact`` and ``research/invalidate`` / the sweep invalidate it and its ``depends_on``
    descendants (package, PDF, build record, release). Every layer is linked, not only the narrowest, because research
    cited by a broader layer reaches the book too. Idempotent: a version already linked to this book adds nothing.
    """
    from ..creative_service import _graph
    from ..graph import EdgeKind, NodeKind
    from ..production import link_output

    _, layers = genome_service.resolve_scope(principal, brand_id, scope=scope, scope_ref=scope_ref)
    g = _graph(brand_id)
    linked = {e.dst_node_id for e in g.edges if e.kind is EdgeKind.DERIVED_FROM and e.src_node_id in g.nodes
              and g.nodes[e.src_node_id].kind is NodeKind.ASSET and g.nodes[e.src_node_id].attributes.get("ref") == book_artifact_id}
    versions = {n.attributes.get("ref"): n.node_id for n in g.nodes.values() if n.kind is NodeKind.GENOME_VERSION}
    created = []
    for layer in layers:
        node_id = versions.get(layer.version_id)
        if node_id is None or node_id in linked:
            continue
        created.append(link_output(principal, brand_id, label=f"brand book {scope.value}:{scope_ref}", kind=NodeKind.ASSET,
                                   ref=book_artifact_id, attributes={"output": "vnexus_brandbook"},
                                   genome_version_id=layer.version_id, job_id=None))
    return created


def _store_design_system(principal: Principal, ctx: compiler.BookContext, project_id: str, base: str,
                         book_artifact_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A06: DTCG tokens (and their CSS) from the approved genome this book was built from, stored beside it.

    Both depend on the book, so research invalidation and any hard upstream revision reach them with it (A13). The
    stored bytes are read back before they are recorded; a mismatch is a failed check, never a silent pass.
    """
    ds = design_system.compile_for(ctx.approved, brand_name=ctx.brand_name, genome_ref=ctx.genome_ref,
                                   resolution_hash=ctx.resolution_hash, project_id=project_id)
    checks = design_system.agreement(ds, ctx.approved)
    if ds.status != "PRODUCED":
        return {"status": ds.status, "reason": ds.reason, "tokens": None, "css": None, "source_hash": None}, checks
    refs = {kind: _put_read_back(principal, project_id, f"{base}-{suffix}", data, kind, book_artifact_id, checks)
            for kind, suffix, data in (("tokens", "tokens", ds.tokens_bytes()), ("tokens_css", "tokens-css", ds.css.encode()))}
    return {"status": ds.status, "reason": None, "tokens": refs["tokens"], "css": refs["tokens_css"],
            "source_hash": ds.source_hash}, checks


def _put_read_back(principal: Principal, project_id: str, name: str, data: bytes, kind: str, book_artifact_id: str,
                   checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Store one design-system output beside the book, re-read it, and record whether the bytes came back."""
    entry = _put(principal, project_id, name, data, kind, depends_on=(book_artifact_id,))
    stored = _read(project_id, name)
    read_back = stored is not None and hashlib.sha256(stored[0]).hexdigest() == entry["sha256"]
    checks.append({"page_id": design_system.PAGE_ID, "check": f"design_system_{kind}_read_back",
                   "status": "PASSED" if read_back else "FAILED", "severity": "ERROR",
                   "detail": "stored bytes re-read and hash-matched" if read_back else "stored bytes did not read back"})
    return {"artifact_id": entry["artifact_id"], "version": entry["version"], "sha256": entry["sha256"]}


def build(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str, mode: Mode,
          preview_version_id: Optional[str] = None, measure: bool = True, capture: Optional[bool] = None,
          interrupt_after: Optional[int] = None) -> dict[str, Any]:
    """Render, check and store the book. ``interrupt_after`` (tests) raises after that many page writes."""
    if mode in (Mode.SYSTEM_SPEC_ONLY, Mode.PROMPTS_ONLY):
        raise ValueError(f"{mode.value} compiles without rendering; use compile")
    genome_service.authorize(principal, project_id, write=True)
    t0 = time.perf_counter()
    stats: dict[str, Any] = {"browser_runs": 0, "pages_compiled": 0, "pages_reused": 0, "pages_rendered": 0, "pages_measured": 0,
                             "checks_reused": 0, "cache_hits": 0, "model_calls": 0, "stage_ms": {}}

    def lap(stage: str, since: float) -> float:
        now = time.perf_counter()
        stats["stage_ms"][stage] = round(stats["stage_ms"].get(stage, 0) + (now - since) * 1000, 1)
        return now

    ctx = context(principal, brand_id, scope=scope, scope_ref=scope_ref, project_id=project_id, mode=mode,
                  preview_version_id=preview_version_id)
    t = lap("context", t0)
    cached = _cached(principal, project_id)
    book = compiler.compile_book(ctx, reuse=cached)
    stats["cache_hits"] = sum(1 for pg in book.pages if pg.dependency_hash in cached)
    stats["pages_compiled"] = len(book.pages) - stats["cache_hits"]
    t = lap("compile", t)
    fields = render.style_values(book)
    fmt, width, height, provisional = render.page_format(fields)
    style = render.css(fields, width, height)
    palette, neutral = render.palette_for(fields)
    base = _base(brand_id, scope, scope_ref, mode)
    total = len(book.pages)
    capture = (mode is Mode.PREVIEW) if capture is None else capture
    from services.langgraph.agency.visual.browser import measure_layout, probe_browser

    can_measure = measure and probe_browser().get("available", False)
    writes = {"n": 0}

    def count_write() -> None:
        writes["n"] += 1
        if interrupt_after is not None and writes["n"] > interrupt_after:
            raise RuntimeError(f"interrupted after {interrupt_after} page writes")

    sections: dict[str, list[tuple[str, str]]] = {}
    page_checks: dict[str, list[dict[str, Any]]] = {}
    previews: dict[str, str] = {}
    measured_ok: dict[str, bool] = {}
    capture_findings: dict[str, list[str]] = {}   # page -> findings of the capturing run(s)
    capture_failures: dict[str, list[str]] = {}   # page -> why its requested preview is missing

    def render_pages(pages: list[compiler.PagePackage], work: Path) -> None:
        """Render (or reuse) and check the given pages, running the overflow ladder on failures."""
        nonlocal t
        todo = []
        for pg in pages:
            stored, prior = _stored_page(project_id, base, pg, measured=can_measure)
            if stored is not None and prior is not None and _preview_stored_if_needed(project_id, base, pg, can_measure and capture):
                sections[pg.page_id] = stored
                page_checks[pg.page_id] = prior
                stats["pages_reused"] += 1
                stats["checks_reused"] += 1
                continue
            todo.append(pg)
        t = lap("reuse_lookup", t)
        steps = {pg.page_id: 0 for pg in todo}
        pending = list(todo)
        for attempt in range(4):
            if not pending:
                break
            for pg in pending:
                step = steps[pg.page_id]
                sections[pg.page_id] = render.page_html(pg, mark=ctx.mark, brand_name=ctx.brand_name, fields=fields, width=width,
                                                        height=height, total=total, step=min(step, 2),
                                                        capacity=0.72 if step >= 3 else 1.0)
            stats["pages_rendered"] += len(pending)
            t = lap("render", t)
            measured: dict[str, list[dict[str, Any]]] = {pg.page_id: [] for pg in pending}
            if can_measure:
                # Every attempt re-renders its pending pages, so a capture from an earlier attempt shows HTML that is no
                # longer the page; drop it and capture this attempt's render instead.
                _forget_previews(previews, pending)
                html = render.book_html([s for pg in pending for _, s in sections[pg.page_id]], title="measure", style=style)
                done = _measure_with_one_retry(
                    measure_layout, html, work / f"m{attempt}-{pending[0].page_id}", width=width, height=height,
                    capture=capture, min_font_px=render.MIN_FONT_PX)
                stats["browser_runs"] += done.runs
                stats["pages_measured"] += len(pending)
                measured = checksmod.measurement_for([pg.page_id for pg in pending], done.run["pages"])
                for key, path in done.captures.items():
                    previews[key] = str(path)
                if capture:
                    capture_findings.update({pg.page_id: done.findings for pg in pending})
                for pg in pending:
                    measured_ok[pg.page_id] = bool(measured[pg.page_id])
            t = lap("measure", t)
            still = []
            for pg in pending:
                result = checksmod.static_checks(pg, sections[pg.page_id], mode=mode, palette=palette, neutral=neutral)
                result += checksmod.measured_checks(pg, measured[pg.page_id], mark=ctx.mark, total=total)
                if steps[pg.page_id]:
                    result.append({"page_id": pg.page_id, "check": "overflow_ladder", "status": "PASSED", "severity": "WARNING",
                                   "detail": ["", "decoration hidden", "decoration and optional annotations hidden",
                                              "decoration and optional annotations hidden; content continued on more pages"][steps[pg.page_id]]})
                page_checks[pg.page_id] = result
                failed = any(c["check"] == "no_overflow" and c["status"] == "FAILED" for c in result)
                if failed and steps[pg.page_id] < 3:
                    steps[pg.page_id] += 1
                    still.append(pg)
            pending = still
        for pg in todo:
            # A page counts as measured only if the browser actually measured it (and captured it when asked to);
            # otherwise the next build must measure it again instead of reusing NOT_RUN checks as measured.
            # A capture the browser named but never wrote is not a preview: test the file, not the name.
            has_preview = _capture_file(previews, pg.page_id) is not None
            complete = measured_ok.get(pg.page_id, False) and (not capture or has_preview)
            if can_measure and capture and not has_preview:
                capture_failures[pg.page_id] = _capture_reasons(pg.page_id, capture_findings.get(pg.page_id, []))
            page_entry = _put(principal, project_id, f"{base}-{pg.page_id}",
                              _page_record(pg, sections[pg.page_id], page_checks[pg.page_id], can_measure and complete),
                              "page")
            count_write()
            if has_preview:
                _put(principal, project_id, f"{base}-{pg.page_id}-preview", _capture_file(previews, pg.page_id).read_bytes(), "preview",
                     depends_on=(page_entry["artifact_id"],))
        t = lap("store", t)

    with tempfile.TemporaryDirectory(prefix="amc-brandbook-") as work_dir:
        work = Path(work_dir)
        body = [pg for pg in book.pages if not ctx.manifest.page(pg.page_id).reads_all_pages
                and pg.status not in ("NOT_IN_MODE",)]
        render_pages(body, work)
        body_checks = [c for pg in body for c in page_checks[pg.page_id]]
        book = compiler.compile_book(ctx, checks=body_checks, reuse={pg.dependency_hash: pg for pg in book.pages})
        summary = [pg for pg in book.pages if ctx.manifest.page(pg.page_id).reads_all_pages]
        render_pages(summary, work)
        _remember(principal, project_id, book.pages)
        ordered = [s for pg in book.pages for _, s in sections.get(pg.page_id, [])]
        book_html = render.book_html(ordered, title=f"{ctx.brand_name} brand guidelines", style=style)
        book_entry = _put(principal, project_id, f"{base}-book-html", book_html.encode(), "book")
        if mode is Mode.PRODUCTION:
            _link_book(principal, brand_id, scope=scope, scope_ref=scope_ref, book_artifact_id=book_entry["artifact_id"])
        package_bytes = (json.dumps(book.model_dump(mode="json"), sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
        package_entry = _put(principal, project_id, f"{base}-package", package_bytes, "package",
                             depends_on=(book_entry["artifact_id"],))
        design, design_checks = (_store_design_system(principal, ctx, project_id, base, book_entry["artifact_id"])
                                 if mode is Mode.PRODUCTION else (None, []))
        pdf = None
        pdf_failure: list[str] = []
        if mode is Mode.PRODUCTION and can_measure:
            prior = _read(project_id, f"{base}-build")
            prior_doc = json.loads(prior[0]) if prior else {}
            if prior_doc.get("book", {}).get("sha256") == book_entry["sha256"] and prior_doc.get("pdf") \
                    and not _stale_head(prior_doc["pdf"]["artifact_id"]):
                pdf = prior_doc["pdf"]
            else:
                from services.langgraph.agency.visual.browser import render_pdf

                run = render_pdf(book_html, width_px=width, height_px=height, out_dir=work / "pdf")
                stats["browser_runs"] += 1
                if run["status"] == "PASSED":
                    entry = _put(principal, project_id, f"{base}-book-pdf", Path(run["capture"]).read_bytes(), "pdf",
                                 depends_on=(book_entry["artifact_id"],))
                    pdf = {"artifact_id": entry["artifact_id"], "version": entry["version"], "sha256": entry["sha256"]}
                else:
                    # A missing PDF is part of the record, never a silent None.
                    # Otherwise the build reports READY_FOR_APPROVAL with no way
                    # to tell why the document is absent, and the failure only
                    # appears as an assertion in a caller.
                    pdf_failure = [_public_reason(f) for f in run.get("findings") or ["PDF_UNKNOWN_FAILURE"]]
        t = lap("assemble", t)
    # Book-level design-system checks first, so the capped blocking list never hides them behind page checks.
    all_checks = design_checks + [c for pg in book.pages for c in page_checks.get(pg.page_id, [])]
    blocking_checks = checksmod.blocking(all_checks)
    if book.status == "BLOCKED" or (mode is Mode.PRODUCTION and blocking_checks):
        status = "BLOCKED"
    elif mode is Mode.PRODUCTION and book.status == "READY":
        status = "READY_FOR_APPROVAL"
    else:
        status = "PREVIEW_ONLY" if mode is Mode.PREVIEW else "DRAFT"
    record = {
        "schema_version": "amc-vnexus-brandbook-build/v1", "brand_id": brand_id, "scope": scope.value, "scope_ref": scope_ref,
        "project_id": project_id, "mode": mode.value, "locale": ctx.locale, "genome_ref": ctx.genome_ref,
        "resolution_hash": ctx.resolution_hash, "proposal_ref": ctx.proposal_ref, "template_id": ctx.manifest.template_id,
        "template_version": ctx.manifest.template_version, "manifest_hash": ctx.manifest.manifest_hash,
        "compiler_version": compiler.COMPILER_VERSION, "renderer_version": render.RENDERER_VERSION,
        "validator_version": checksmod.VALIDATOR_VERSION, "context_hash": ctx.context_hash,
        "page_format": {"name": fmt, "width": width, "height": height, "provisional": provisional},
        "palette": {"neutral": neutral}, "mark": ctx.mark.public(),
        "pages": [{"page_id": pg.page_id, "order": pg.order, "title": pg.title, "status": pg.status,
                   "dependency_hash": pg.dependency_hash, "package_hash": pg.package_hash,
                   "parts": [k for k, _ in sections.get(pg.page_id, [])],
                   "sections_sha256": _sections_sha(sections[pg.page_id]) if pg.page_id in sections else None,
                   "artifact_id": _artifact_id(project_id, f"{base}-{pg.page_id}") if pg.page_id in sections else None,
                   "gaps": [g.model_dump(mode="json") for g in pg.gaps],
                   "checks": checksmod.summarize(page_checks.get(pg.page_id, []))} for pg in book.pages],
        "gaps": [g.model_dump(mode="json") for g in book.gaps],
        "checks": {"summary": checksmod.summarize(all_checks), "measured": can_measure,
                   "blocking": blocking_checks[:50]},
        "book": {"artifact_id": book_entry["artifact_id"], "version": book_entry["version"], "sha256": book_entry["sha256"]},
        "package": {"artifact_id": package_entry["artifact_id"], "sha256": package_entry["sha256"], "package_hash": book.package_hash},
        "pdf": pdf, "design_system": design, "status": status,
        "states": {"prompt": "READY", "rendered": "PASSED" if sections else "NOT_RUN",
                   "validated": ("NOT_RUN" if not can_measure else ("FAILED" if blocking_checks else "PASSED")),
                   "released": "NOT_RELEASED"},
    }
    if pdf_failure:
        # Only present when printing actually failed. Adding it unconditionally
        # would change the response shape of every successful build and break
        # the recorded contract fixture, which is exactly what a stale fixture
        # is supposed to catch.
        record["pdf_failure"] = pdf_failure
    if capture_failures:
        # Same rule as pdf_failure: present only when a requested page preview is missing, so a caller sees which
        # page and why instead of a later 404. Those pages are stored as unmeasured and re-measured next build.
        record["capture_failures"] = dict(sorted(capture_failures.items()))
    record["build_hash"] = canonical_hash(record)
    build_entry = _put(principal, project_id, f"{base}-build", (json.dumps(record, sort_keys=True, indent=2) + "\n").encode(),
                       "build", depends_on=(book_entry["artifact_id"],))
    lap("record", t)
    stats["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    stats["peak_rss_kb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {**record, "build_artifact": {"artifact_id": build_entry["artifact_id"], "version": build_entry["version"],
                                         "action": build_entry["action"]}, "telemetry": stats}


def get_build(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str, mode: Mode) -> dict[str, Any]:
    genome_service.brand_for(principal, brand_id)
    genome_service.authorize(principal, project_id)
    stored = _read(project_id, f"{_base(brand_id, scope, scope_ref, mode)}-build")
    if stored is None:
        raise LookupError("no brand book build for this scope and mode")
    record = json.loads(stored[0])
    record["freshness"] = freshness(principal, record)
    return record


def read_output(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str, mode: Mode,
                kind: str, page_id: Optional[str] = None) -> tuple[bytes, str]:
    """Stored bytes of the book, a page preview or the PDF, after authorization."""
    genome_service.brand_for(principal, brand_id)
    genome_service.authorize(principal, project_id)
    base = _base(brand_id, scope, scope_ref, mode)
    name = {"book": f"{base}-book-html", "pdf": f"{base}-book-pdf",
            "preview": f"{base}-{page_id}-preview" if page_id else None}.get(kind)
    if name is None:
        raise LookupError(kind)
    stored = _read(project_id, name)
    if stored is None:
        raise LookupError(name)
    return stored[0], OUTPUTS["preview" if kind == "preview" else kind][2]


# Download kind -> (key in the build record's design_system, stored-name suffix, OUTPUTS kind).
DESIGN_SYSTEM_FILES = {"json": ("tokens", "tokens", "tokens"), "css": ("css", "tokens-css", "tokens_css")}


def read_design_system(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str,
                       fmt: str) -> tuple[bytes, str, str]:
    """(bytes, mime, sha256) of the design system the *current* production build recorded (A06).

    Read through the build record, not by name alone: a later build that produced no tokens leaves the
    superseded file in storage, and serving it would present tokens the current book does not have.
    """
    from services.langgraph.persistence.vnexus import VnexusConflict

    key, suffix, kind = DESIGN_SYSTEM_FILES[fmt]
    record = get_build(principal, brand_id, scope=scope, scope_ref=scope_ref, project_id=project_id, mode=Mode.PRODUCTION)
    ref = (record.get("design_system") or {}).get(key)
    if not ref:
        raise LookupError("the current production build has no design system")
    stored = _read(project_id, f"{_base(brand_id, scope, scope_ref, Mode.PRODUCTION)}-{suffix}")
    if stored is None or hashlib.sha256(stored[0]).hexdigest() != ref["sha256"]:
        raise VnexusConflict("stored design tokens do not match the current build; rebuild the production book")
    return stored[0], OUTPUTS[kind][2], ref["sha256"]


def freshness(principal: Principal, record: dict[str, Any]) -> dict[str, Any]:
    """Is the build still bound to the current approved genome, the research it cites, and its stored bytes?

    Hashes prove identity, not approval. Research is re-resolved on every read (A13): a cited
    ``knowledge:`` item or ``strategy.decision:`` that stopped resolving makes the book stale even
    though the genome itself did not change, so approval and release refuse it until the genome is revised.
    A book artifact that Project OS dependency invalidation marked stale (``research/invalidate``, the sweep,
    or a hard upstream revision) adds ``BOOK_INVALIDATED`` / ``BOOK_REVIEW_REQUIRED``.
    """
    from ..production import research_findings

    reasons = []
    try:
        resolution, layers = genome_service.resolve_scope(principal, record["brand_id"], scope=Scope(record["scope"]),
                                                          scope_ref=record["scope_ref"])
        current_ref = layers[-1].version_id if layers else "no-approved-genome"
        if resolution.resolution_hash != record["resolution_hash"] or current_ref != record["genome_ref"]:
            reasons.append("GENOME_CHANGED")
        stale = sorted({f"RESEARCH_STALE:{f['ref']}" for f in research_findings(layers)})
        reasons += ["RESEARCH_STALE", *stale] if stale else []
    except genome_service.GenomeBlocked:
        reasons.append("GENOME_BLOCKED")
    stored = _read(record["project_id"], f"{_base(record['brand_id'], Scope(record['scope']), record['scope_ref'], Mode(record['mode']))}-book-html")
    if stored is None or hashlib.sha256(stored[0]).hexdigest() != record["book"]["sha256"]:
        reasons.append("BOOK_BYTES_CHANGED")
    status = _stale_head(record["book"]["artifact_id"])
    if status:
        reasons.append(f"BOOK_{status.upper()}")  # invalidated through Project OS (e.g. the research sweep)
    reasons += _design_system_drift(record)
    return {"fresh": not reasons, "reasons": reasons}


def _design_system_drift(record: dict[str, Any]) -> list[str]:
    """A06: the design system recorded with a production book must still be the stored, current bytes."""
    design = record.get("design_system") or {}
    reasons = []
    for kind, suffix in (("tokens", "tokens"), ("css", "tokens-css")):
        ref = design.get(kind)
        if not ref:
            continue
        base = _base(record["brand_id"], Scope(record["scope"]), record["scope_ref"], Mode(record["mode"]))
        stored = _read(record["project_id"], f"{base}-{suffix}")
        if stored is None or hashlib.sha256(stored[0]).hexdigest() != ref["sha256"]:
            reasons.append("DESIGN_SYSTEM_BYTES_CHANGED")
        status = _stale_head(ref["artifact_id"])
        if status:
            reasons.append(f"DESIGN_SYSTEM_{status.upper()}")
    return sorted(set(reasons))


def request_approval(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str) -> dict[str, Any]:
    """Open (or reuse) the approval bound to the production book's exact bytes. Decided only on /approvals/{id}/decide."""
    from services.langgraph.agency.intake.release import open_artifact_approval
    from services.langgraph.persistence.agency_kernel import get_artifact

    genome_service.authorize(principal, project_id, write=True)
    record = get_build(principal, brand_id, scope=scope, scope_ref=scope_ref, project_id=project_id, mode=Mode.PRODUCTION)
    reasons = list(record["freshness"]["reasons"])
    if record["status"] != "READY_FOR_APPROVAL":
        reasons.append(f"BUILD_{record['status']}")
    if reasons:
        return {"status": "BLOCKED", "reasons": reasons}
    head = get_artifact(record["book"]["artifact_id"])
    opened = open_artifact_approval(
        principal, tenant_id=principal.tenant_id, project_id=project_id,
        mission_id=f"{project_id}:vnexus-brandbook:{brand_id}:{_scope_slug(brand_id, scope, scope_ref)}",
        contract_hash=canonical_hash({"policy": APPROVAL_POLICY, "build_hash": record["build_hash"]}),
        artifact_id=head["artifact_id"], version=int(head["version"]), content_hash=head["content_hash"], run_pipeline=RUN_PIPELINE,
        policy_version=APPROVAL_POLICY, subject_type=SUBJECT_TYPE,
        reason=f"Approve brand book for {brand_id} ({scope.value}:{scope_ref}) built from genome {record['genome_ref']}",
        metadata={"brand_id": brand_id, "genome_ref": record["genome_ref"], "build_hash": record["build_hash"]})
    return {**opened, "status": "PENDING", "approval_status": opened.get("status")}


def release(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str,
            approval_id: Optional[str]) -> dict[str, Any]:
    """A local release record for an approved, still-fresh production book. No external effect."""
    from services.langgraph.agency.intake.release import artifact_release_verdict
    from services.langgraph.persistence.agency_kernel import get_artifact

    genome_service.authorize(principal, project_id, write=True)
    record = get_build(principal, brand_id, scope=scope, scope_ref=scope_ref, project_id=project_id, mode=Mode.PRODUCTION)
    head = get_artifact(record["book"]["artifact_id"])
    verdict = artifact_release_verdict(simulated=False, verification_passed=record["status"] == "READY_FOR_APPROVAL",
                                       artifact_id=record["book"]["artifact_id"], verified_version=int(head["version"]) if head else None,
                                       verified_hash=record["book"]["sha256"], approval_id=approval_id, tenant_id=principal.tenant_id,
                                       project_id=project_id)
    reasons = list(verdict.reasons) + list(record["freshness"]["reasons"])
    allowed = bool(verdict.allowed) and not record["freshness"]["reasons"]
    doc = {"brand_id": brand_id, "scope": scope.value, "scope_ref": scope_ref, "build_hash": record["build_hash"],
           "genome_ref": record["genome_ref"], "book_sha256": record["book"]["sha256"], "approval_id": approval_id,
           "release_allowed": allowed, "reasons": reasons, "external_effects": "none"}
    entry = _put(principal, project_id, f"{_base(brand_id, scope, scope_ref, Mode.PRODUCTION)}-release",
                 (json.dumps(doc, sort_keys=True, indent=2) + "\n").encode(), "release", depends_on=(record["book"]["artifact_id"],))
    return {"status": "RELEASED_LOCAL" if allowed else "BLOCKED", "reasons": reasons, "release": doc,
            "artifact": {"artifact_id": entry["artifact_id"], "version": entry["version"]}}


def gaps_report(principal: Principal, brand_id: str, *, scope: Scope, scope_ref: str, project_id: str,
                mode: Mode = Mode.PRODUCTION) -> dict[str, Any]:
    """Field-level gaps grouped into decisions: what to answer, why it matters, which pages it unblocks."""
    ctx = context(principal, brand_id, scope=scope, scope_ref=scope_ref, project_id=project_id,
                  mode=Mode.PREVIEW if mode is Mode.PRODUCTION else mode)
    spec = compiler.compile_book(ctx.model_copy(update={"mode": mode}) if mode is not Mode.PRODUCTION else
                                 ctx.model_copy(update={"mode": Mode.PRODUCTION, "proposed": {}}))
    by_path: dict[str, dict[str, Any]] = {}
    for g in spec.gaps:
        entry = by_path.setdefault(g.path, {"path": g.path, "status": g.status.value, "severity": g.severity, "pages": [],
                                            "consequence": g.consequence, "next_action": g.next_action})
        entry["pages"].append(g.page_id)
        if g.severity == "BLOCKING":
            entry["severity"] = "BLOCKING"
    decisions = sorted(by_path.values(), key=lambda d: (d["severity"] != "BLOCKING", -len(d["pages"]), d["path"]))
    return {"mode": mode.value, "genome_ref": ctx.genome_ref, "decisions": decisions,
            "mark": ctx.mark.public(), "evidence_records": len(ctx.evidence)}


def guidelines_for_identity(values: dict[str, Any], *, brand_name: str, brand_id: str, genome_ref: str, resolution_hash: str,
                            mark_svg: Optional[str]) -> tuple[str, int, int, str]:
    """The identity system's guidelines deliverable, rendered from the same compiler (approved values only).

    Returns (html, width, height, status). Replaces the old fixed five-section renderer: no hardcoded clear space or
    minimum size, the page format comes from the genome, and nothing is clipped.
    """
    mark = MarkAsset(kind=AssetKind.VECTOR, sha256=hashlib.sha256(mark_svg.encode()).hexdigest(), svg=mark_svg, approved=True,
                     source="identity production master") if mark_svg else MarkAsset(kind=AssetKind.MISSING, source="no master")
    ctx = compiler.BookContext(brand_id=brand_id, brand_name=brand_name, genome_ref=genome_ref, resolution_hash=resolution_hash,
                               approved=values, mode=Mode.PREVIEW, mark=mark)
    book = compiler.compile_book(ctx)
    fields = render.style_values(book)
    _, width, height, _ = render.page_format(fields)
    sections = [s for pg in book.pages for _, s in render.page_html(pg, mark=mark, brand_name=brand_name, fields=fields, width=width,
                                                                    height=height, total=len(book.pages))]
    return render.book_html(sections, title=f"{brand_name} brand guidelines", style=render.css(fields, width, height)), width, height, \
        book.status


__all__ = ["APPROVAL_POLICY", "BrandBookBlocked", "EvidenceRecord", "IntakeRecord", "OUTPUTS", "build", "clear_cache",
           "compile_package", "context", "freshness", "gaps_report", "get_build", "guidelines_for_identity", "load_intake",
           "propose_draft", "read_output", "release", "request_approval", "save_intake"]

