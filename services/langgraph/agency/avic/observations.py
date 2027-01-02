"""Pinned visual notes: one criterion on one exact proof, checked on a genuine later version of the same artwork.

A note, a review and an AI verdict are Project OS artifacts whose key is the digest of their own content. Only the first
version counts and it must hash to its key, so a later revision of the record cannot change what was said. Versions,
digests, succession and the marked element are always resolved here from stored records; a caller only names them.

A verdict needs the size at which the artwork will be seen in its placement (``placement``). The placement comes from the
brief of the noted proof, the size from a person. Without a size a note is an observation and cannot be reviewed.

A review is one note on one candidate version. It is decided once, through ``/approvals/{id}/decide``, and depends on the
candidate's SVG and its picture, so a change to either makes a waiting review stale. Another
mark opens no second one. A verdict closes that note for that version only. It is not an approval of the artwork: its
subject is the review record, which the release gate does not accept.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from contextlib import contextmanager
from functools import cached_property
from typing import Any, Iterator, Literal, Optional
from xml.etree import ElementTree as ET

from pydantic import Field, model_validator

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.foundry.studio import store
from services.langgraph.agency.kernel.roles import assert_role_may_produce
from services.langgraph.agency.project_os.storage import StorageAdapter, scoped_bytes
from services.langgraph.persistence.agency_kernel import get_artifact
from services.langgraph.persistence.approvals import mark_approval_stale
from services.langgraph.persistence.database import atomic_transaction, is_postgres
from services.langgraph.security.auth import Principal

from . import intent as intentmod
from . import observer, service
from . import placement as placements
from .construct import letter_id, paths
from .contracts import Hash, Refused, Strict
from .placement import Placement, Viewing
from .recipe import ConstructionRecipe

SCALE = 10_000               # regions are in ten-thousandths of the artwork, so no screen size or border can enter
MOVED_PADDING_PX = 20        # an element that changed shape shifts details by up to 14.5 px against its bounds
SUBJECT_TYPE = "VISUAL_OBSERVATION"
POLICY = "amc-avic-observation/v1"
ROLE, ARTIFACT_TYPE = "brand_safety_reviewer", "qa_report"
KINDS = {"note": "avicobs", "review": "avicrev", "verdict": "avicver"}
MOVED_ON = "STALE_BASE: this is no longer the latest version; reload and check the new one"
ALREADY_ASKED = "ALREADY_ASKED: this version is already being checked, or was, at another marked place; reload to see it"


class Region(Strict):
    x: int = Field(ge=0, le=SCALE)
    y: int = Field(ge=0, le=SCALE)
    width: int = Field(ge=100, le=SCALE)
    height: int = Field(ge=100, le=SCALE)

    @model_validator(mode="after")
    def inside(self):
        if self.x + self.width > SCALE or self.y + self.height > SCALE:
            raise ValueError("the region must lie inside the artwork")
        return self


class Target(Strict):
    element_id: Optional[str] = Field(default=None, max_length=64)
    letterform: Optional[str] = Field(default=None, max_length=200)
    region: Region


class ProofRef(Strict):
    asset_id: str
    svg_version: int
    svg_sha256: Hash
    preview_version: int
    preview_sha256: Hash


class Note(Strict):
    schema_version: Literal["amc-avic-note/1"] = "amc-avic-note/1"
    observed: ProofRef
    target: Target
    criterion: str = Field(min_length=1, max_length=300)
    placement: Placement
    viewing: Optional[Viewing] = None
    author: str


class Review(Strict):
    schema_version: Literal["amc-avic-note-review/1"] = "amc-avic-note-review/1"
    note_id: Hash
    candidate: ProofRef
    target: Target
    anchor: Literal["RESOLVED", "REANCHORED"]
    viewing: Viewing


class Verdict(Strict):
    schema_version: Literal["amc-avic-note-verdict/1"] = "amc-avic-note-verdict/1"
    review_id: Hash
    judgement: dict[str, Any]


Box = tuple[float, float, float, float]      # x0, y0, x1, y1 in SVG units


class Proof(Strict):
    ref: ProofRef
    created_at: str
    recipe: Optional[tuple[int, str]] = None     # version and digest of the recipe it was built from
    brief: Optional[tuple[int, str]] = None      # and of the brief


class Drawing:
    """One SVG, parsed when a part of it is first asked for."""

    def __init__(self, svg_text: str) -> None:
        self._text = svg_text

    @cached_property
    def _root(self) -> ET.Element:
        return ET.fromstring(self._text)

    @cached_property
    def canvas(self) -> tuple[float, float]:
        _, _, w, h = (float(v) for v in self._root.attrib["viewBox"].split())
        return w, h

    @cached_property
    def ids(self) -> Counter[Optional[str]]:
        return Counter(el.attrib.get("id") for el in self._root.iter())

    @cached_property
    def paths(self) -> dict[str, list[list[tuple[float, float]]]]:
        return paths(self._text)


class Reader:
    """Stored records of one project, read once per request."""

    def __init__(self, principal: Principal, project_id: str, adapter: StorageAdapter) -> None:
        service._authorize(principal, project_id)
        self.principal, self.project_id, self.adapter = principal, project_id, adapter
        self._history: dict[str, dict[int, Any]] = {}
        self._proofs: dict[str, list[Proof]] = {}
        self._drawings: dict[str, Drawing] = {}

    def history(self, artifact_id: str) -> dict[int, Any]:
        from services.langgraph.persistence.projects import artifact_history

        if artifact_id not in self._history:
            if get_artifact(artifact_id) is None:
                raise LookupError(artifact_id)
            self._history[artifact_id] = {v.version: v for v in artifact_history(self.project_id, artifact_id)}
        return self._history[artifact_id]

    def read(self, artifact_id: str, version: int, sha256: Optional[str] = None) -> bytes:
        """The bytes of one exact version. They must match the version record and, when given, the stored reference."""
        from services.langgraph.agency.project_os.storage import StorageIntegrityError

        record = self.history(artifact_id).get(version)
        if record is None:
            raise LookupError(f"{artifact_id}:v{version}")
        data = scoped_bytes(self.adapter, record.content_location, tenant_id=self.principal.tenant_id, project_id=self.project_id)
        digest = hashlib.sha256(data).hexdigest()
        if digest != record.content_hash or (sha256 is not None and digest != sha256):
            raise StorageIntegrityError("the stored bytes are not the ones this record names")
        return data

    def stage(self, asset_id: str, stage: str) -> str:
        return service._artifact_id(self.project_id, asset_id, stage)

    def proofs(self, asset_id: str) -> list[Proof]:
        """Every recorded pair of SVG and preview, oldest first, from the provenance written with each version."""
        if asset_id not in self._proofs:
            prov_id = self.stage(asset_id, "provenance")
            found: dict[tuple[int, int], Proof] = {}
            for version in sorted(self.history(prov_id)):
                proof = self._proof(asset_id, json.loads(self.read(prov_id, version)).get("files", {}))
                if proof is not None:
                    found.setdefault((proof.ref.svg_version, proof.ref.preview_version), proof)
            self._proofs[asset_id] = list(found.values())
        return self._proofs[asset_id]

    def _proof(self, asset_id: str, files: dict) -> Optional[Proof]:
        svg, preview, recipe, brief = (files.get(k) for k in ("svg", "preview", "recipe", "intent"))
        if not svg or not preview:
            return None
        record = self.history(self.stage(asset_id, "svg")).get(int(svg["version"]))
        if record is None or record.content_hash != svg["sha256"]:
            return None
        ref = ProofRef(asset_id=asset_id, svg_version=svg["version"], svg_sha256=svg["sha256"],
                       preview_version=preview["version"], preview_sha256=preview["sha256"])
        return Proof(ref=ref, created_at=record.created_at, recipe=(recipe["version"], recipe["sha256"]) if recipe else None,
                     brief=(brief["version"], brief["sha256"]) if brief else None)

    def proof(self, asset_id: str, svg_version: int, preview_version: Optional[int] = None) -> Proof:
        for p in reversed(self.proofs(asset_id)):
            if p.ref.svg_version == svg_version and preview_version in (None, p.ref.preview_version):
                return p
        raise LookupError(f"{asset_id}: no recorded proof {svg_version}/{preview_version}")

    def recipe(self, proof: Proof) -> Optional[ConstructionRecipe]:
        if proof.recipe is None:
            return None
        return ConstructionRecipe.model_validate_json(self.read(self.stage(proof.ref.asset_id, "recipe"), *proof.recipe))

    def placement(self, proof: Proof) -> Optional[Placement]:
        """The use named in the brief this proof was made from."""
        if proof.brief is None:
            return None
        brief = json.loads(self.read(self.stage(proof.ref.asset_id, "intent"), *proof.brief))["requirement"]
        return Placement(name=brief["destination"], medium="print" if brief["family"] == "PRINT" else "screen")

    def svg(self, ref: ProofRef) -> str:
        return self.read(self.stage(ref.asset_id, "svg"), ref.svg_version, ref.svg_sha256).decode()

    def drawing(self, ref: ProofRef) -> Drawing:
        """The SVG of one exact version: read and checked every time, parsed once per request."""
        text = self.svg(ref)
        if text not in self._drawings:
            self._drawings[text] = Drawing(text)
        return self._drawings[text]

    def preview(self, ref: ProofRef) -> bytes:
        return self.read(self.stage(ref.asset_id, "preview"), ref.preview_version, ref.preview_sha256)

    def is_head(self, ref: ProofRef) -> bool:
        """Read now, never cached: is this still the latest version of its asset, with this preview?"""
        for stage, version, sha in (("svg", ref.svg_version, ref.svg_sha256), ("preview", ref.preview_version, ref.preview_sha256)):
            head = get_artifact(self.stage(ref.asset_id, stage))
            if head is None or (int(head["version"]), head.get("content_hash")) != (version, sha):
                return False
        return True

    # ---- content-addressed records

    def records(self, kind: str) -> list[str]:
        from services.langgraph.persistence.projects import project_artifact_heads

        prefix = f"foundry-{KINDS[kind]}-"
        return [a["artifact_key"][len(prefix):] for a in project_artifact_heads(self.project_id, prefix)]

    def record_id(self, kind: str, digest: str) -> str:
        from services.langgraph.persistence.projects import project_artifact_id

        return project_artifact_id(self.project_id, f"foundry-{KINDS[kind]}-{digest[:32]}")

    def load(self, kind: str, digest: str, model: type[Strict]) -> tuple[Any, Any]:
        """The first version of a record and who stored it; ``LookupError`` unless its content is what its key says."""
        artifact_id = self.record_id(kind, digest)
        first = self.history(artifact_id).get(1)
        try:
            doc = model.model_validate_json(self.read(artifact_id, 1))
        except ValueError as exc:
            raise LookupError(artifact_id) from exc
        if first is None or not key_of(doc).startswith(digest):
            raise LookupError(artifact_id)
        return doc, first

    def save(self, kind: str, doc: Strict, principal: Principal, depends_on: tuple[str, ...] = ()) -> str:
        assert_role_may_produce(ROLE, ARTIFACT_TYPE)
        digest = key_of(doc)
        if get_artifact(self.record_id(kind, digest)) is None:
            store(principal, self.project_id, f"{KINDS[kind]}-{digest[:32]}", service._json(doc.model_dump(mode="json")),
                  mime="application/json", artifact_type=ARTIFACT_TYPE, subtype=f"avic_{kind}", adapter=self.adapter,
                  depends_on=depends_on)
        self._history.pop(self.record_id(kind, digest), None)
        return digest


def key_of(doc: Strict) -> str:
    """A verdict is keyed by its review, so there is at most one; everything else by its whole content."""
    return doc.review_id if isinstance(doc, Verdict) else canonical_hash(doc.model_dump(mode="json"))


# ------------------------------------------------------------------ the marked element


def locate(drawing: Drawing, element_id: str) -> Box:
    """Bounds of the one drawn path with this id, read from the SVG. Refuses a missing or duplicated id."""
    count = drawing.ids[element_id]
    if count != 1:
        raise Refused(f"{element_id} is {'missing' if count == 0 else 'present more than once'} in this version")
    points = [p for run in drawing.paths.get(element_id, []) for p in run]
    if not points:
        raise Refused(f"{element_id} is not a drawn shape in this version")
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _letterform(recipe: Optional[ConstructionRecipe], element_id: str) -> Optional[str]:
    if recipe is None:
        return None
    c = recipe.construction
    return next((g for i, (ch, g) in enumerate(zip(c.title, c.glyph_refs)) if letter_id(i, ch) == element_id), None)


def _corners(region: Region, canvas: tuple[float, float]) -> Box:
    sx, sy = canvas[0] / SCALE, canvas[1] / SCALE
    return region.x * sx, region.y * sy, (region.x + region.width) * sx, (region.y + region.height) * sy


def _to_region(box: Box, canvas: tuple[float, float]) -> Region:
    x0, y0 = (max(0, math.floor(v * SCALE / size)) for v, size in zip(box[:2], canvas))
    x1, y1 = (min(SCALE, math.ceil(v * SCALE / size)) for v, size in zip(box[2:], canvas))
    return Region(x=x0, y=y0, width=x1 - x0, height=y1 - y0)


def follow(region: Region, before: Box, after: Box, canvas: tuple[float, float]) -> Region:
    """The region at the same place within an element that moved or changed shape, a little wider if it did."""
    if before == after:
        return region
    r, out = _corners(region, canvas), []
    for i, value in enumerate(r):
        axis = i % 2
        at = (value - before[axis]) / (before[axis + 2] - before[axis])
        pad = -MOVED_PADDING_PX if i < 2 else MOVED_PADDING_PX
        out.append(after[axis] + at * (after[axis + 2] - after[axis]) + pad)
    return _to_region((out[0], out[1], out[2], out[3]), canvas)


def _target(reader: Reader, proof: Proof, element_id: Optional[str], region: Region) -> Target:
    """A person's selection on one proof, checked against its drawing."""
    if element_id is None:
        return Target(region=region)
    drawing = reader.drawing(proof.ref)
    x0, y0, x1, y1 = locate(drawing, element_id)
    r = _corners(region, drawing.canvas)
    if r[0] >= x1 or r[2] <= x0 or r[1] >= y1 or r[3] <= y0:
        raise Refused(f"the region does not touch {element_id}")
    return Target(element_id=element_id, letterform=_letterform(reader.recipe(proof), element_id), region=region)


def resolve(reader: Reader, note: Note, candidate: Proof) -> Target:
    """Where the note points in the candidate. ``Refused`` says why a person has to mark it again."""
    old = note.target
    if old.element_id is None:
        raise Refused("this note is not attached to an element, so its place in another version has to be marked by hand")
    after, before = reader.drawing(candidate.ref), reader.drawing(note.observed)
    after_box = locate(after, old.element_id)
    if _letterform(reader.recipe(candidate), old.element_id) != old.letterform:
        raise Refused(f"{old.element_id} was replaced by another letterform")
    try:
        region = follow(old.region, locate(before, old.element_id), after_box, after.canvas)
    except ValueError as exc:
        raise Refused("the marked place falls outside this version") from exc
    return old.model_copy(update={"region": region})


# ------------------------------------------------------------------ succession


def _branched_from(reader: Reader, asset_id: str) -> Optional[Proof]:
    """The parent version an alternative was made from, by the recipe recorded in it. The parent may have moved on while
    the alternative was rendered, so it need not be the parent's latest at that moment."""
    first = reader.proofs(asset_id)[0]
    recipe = reader.recipe(first)
    if recipe is None or not recipe.lineage.parent_asset:
        return None
    try:
        earlier = [p for p in reader.proofs(recipe.lineage.parent_asset) if p.created_at <= first.created_at]
    except LookupError:
        return None
    for parent in reversed(earlier):
        made_from = reader.recipe(parent)
        if made_from is not None and made_from.recipe_hash == recipe.lineage.parent_recipe_hash:
            return parent
    return None


def succeeds(reader: Reader, observed: ProofRef, candidate: ProofRef) -> bool:
    """A later version of the same artwork, or an alternative saved from the observed version or a later one."""
    if candidate.asset_id == observed.asset_id:
        return candidate.svg_version > observed.svg_version
    asset, seen = candidate.asset_id, set()
    while asset not in seen:
        seen.add(asset)
        parent = _branched_from(reader, asset)
        if parent is None:
            return False
        if parent.ref.asset_id == observed.asset_id:
            return parent.ref.svg_version >= observed.svg_version
        asset = parent.ref.asset_id
    return False


# ------------------------------------------------------------------ write


def create(principal: Principal, project_id: str, asset_id: str, *, svg_version: int, preview_version: int, criterion: str,
           element_id: Optional[str], region: Region, viewing: Optional[Viewing], adapter: StorageAdapter) -> dict:
    """Pin a criterion to one exact stored proof. Without ``viewing`` it is an observation until the size is known."""
    if not criterion.strip():
        raise Refused("write down what has to be true")
    if any(intentmod._INJECTION.search(form) for form in intentmod.scan_forms(criterion)):
        raise Refused("the criterion reads like an instruction to the reviewer; describe what must be visible")
    reader = Reader(principal, project_id, adapter)
    proof = reader.proof(asset_id, svg_version, preview_version)
    placement = reader.placement(proof)
    if proof.recipe is None or placement is None:
        raise Refused("notes can be pinned only on an artwork built from a construction recipe")
    if viewing is not None:
        placements.check(placement, viewing)
    reader.preview(proof.ref)
    note = Note(observed=proof.ref, target=_target(reader, proof, element_id, region), criterion=criterion,
                placement=placement, viewing=viewing, author=principal.user_id)
    return note_view(reader, reader.save("note", note, principal))


def _load_note(reader: Reader, asset_id: str, note_id: str) -> tuple[Note, Any]:
    note, first = reader.load("note", note_id, Note)
    if note.observed.asset_id != asset_id or note.author != first.created_by:
        raise LookupError(note_id)
    return note, first


def open_review(principal: Principal, project_id: str, asset_id: str, note_id: str, *, candidate_asset_id: str, svg_version: int,
                adapter: StorageAdapter, element_id: Optional[str] = None, region: Optional[Region] = None, viewing: Optional[Viewing] = None) -> dict:
    """Ask for a verdict on the latest version. ``region`` and ``viewing`` are taken only when the note leaves them open."""
    reader = Reader(principal, project_id, adapter)
    note, _ = _load_note(reader, asset_id, note_id)
    candidate = reader.proof(candidate_asset_id, svg_version)
    if not succeeds(reader, note.observed, candidate.ref):
        raise Refused("this is not a later version of the artwork the note was made on")
    if not reader.is_head(candidate.ref):
        return {"status": "CONFLICT", "reasons": [MOVED_ON]}
    if reader.placement(candidate) != note.placement:
        raise Refused("the brief of this version names another placement than the one this note is about")
    with _one_request_per_note(note):
        asked = _ask(reader, note, candidate, element_id, region, viewing)
    opened = asked.get("review")
    if opened and opened["status"] == "PENDING" and not reader.is_head(candidate.ref):
        # Checked after the commit: a version saved while this was opening did not see the dependency yet.
        mark_approval_stale(opened["approval_id"], "superseded: a newer version was saved")
        return {"status": "CONFLICT", "reasons": [MOVED_ON]}
    return asked


@contextmanager
def _one_request_per_note(note: Note) -> Iterator[None]:
    """Requests for one note take turns, so the first one settles its size and its place in a version."""
    with atomic_transaction() as db:
        if is_postgres():
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"amc-avic-note|{key_of(note)}",))
        yield


def _ask(reader: Reader, note: Note, candidate: Proof, element_id: Optional[str], region: Optional[Region], viewing: Optional[Viewing]) -> dict:
    """Open the one review of this note on this version, or return the one there is."""
    reviews = _reviews(reader, key_of(note)).get(key_of(note), [])
    size = _size(note, viewing, reviews)
    if size is None:
        return {"status": "CLARIFICATION_NEEDED", "reasons": [placements.question(note.placement)], "review": None}
    there = [r for r in reviews if r["candidate"] == candidate.ref.model_dump(mode="json") and r["status"] != "EXPIRED"]
    reader.preview(note.observed), reader.preview(candidate.ref)
    try:
        target, anchor = resolve(reader, note, candidate), "RESOLVED"
    except Refused as exc:
        if region is None:
            return _opened(there[0]) if there else {"status": "REANCHOR_REQUIRED", "reasons": [exc.message], "review": None}
        target, anchor = _target(reader, candidate, element_id, region), "REANCHORED"
    else:
        if region is not None:
            raise Refused("the marked element was found in this version, so its place cannot be changed")
    review = Review(note_id=key_of(note), candidate=candidate.ref, target=target, anchor=anchor, viewing=size)
    if there and key_of(review) not in [r["review_id"] for r in there]:
        return {"status": "CONFLICT", "reasons": [ALREADY_ASKED]}
    return _request(reader, note, review)


def _opened(review: dict) -> dict:
    return {"status": "OPENED", "reasons": [], "review": review}


def _size(note: Note, given: Optional[Viewing], reviews: list[dict]) -> Optional[Viewing]:
    """The one size a note is judged at: its own, else the one its first review was asked for with."""
    known = note.viewing or _reviewed_size(reviews)
    if known is not None and given is not None and given != known:
        raise Refused(f"this note is judged {known.describe()}; pin another note for another size")
    if given is not None:
        placements.check(note.placement, given)
    return known or given


def _reviewed_size(reviews: list[dict]) -> Optional[Viewing]:
    return Viewing.model_validate(reviews[0]["viewing"]) if reviews else None


def _mission(project_id: str, review_id: str) -> str:
    return f"{project_id}:avic-observation:{review_id}"


def _request(reader: Reader, note: Note, review: Review) -> dict:
    from services.langgraph.agency.intake.release import open_artifact_approval

    shown = tuple(reader.stage(review.candidate.asset_id, stage) for stage in ("svg", "preview"))
    review_id = reader.save("review", review, reader.principal, depends_on=shown)
    if _approval(reader, review_id) is None:  # one verdict per note and version: never opened twice
        first = reader.load("review", review_id, Review)[1]
        open_artifact_approval(
            reader.principal, tenant_id=reader.principal.tenant_id, project_id=reader.project_id,
            mission_id=_mission(reader.project_id, review_id), contract_hash=review_id, artifact_id=first.artifact_id, version=1,
            content_hash=first.content_hash, run_pipeline=service.RUN_PIPELINE, policy_version=POLICY, subject_type=SUBJECT_TYPE,
            authority_ref="visual-note-review",
            reason=f"Visual note on {review.candidate.asset_id}, version {review.candidate.svg_version}, as "
                   f"{note.placement.name}, {review.viewing.describe()}: {note.criterion}")
    return _opened(review_view(reader, review_id))


def ai_verdict(principal: Principal, project_id: str, asset_id: str, note_id: str, review_id: str, *, adapter: StorageAdapter,
               decide) -> dict:
    """Let the AI reviewer decide a waiting review. ``decide(approval_id, decision, principal)`` is the approval route's
    own handler. Without a clear answer nothing is stored or decided and the note stays open."""
    reader = Reader(principal, project_id, adapter)
    note, _ = _load_note(reader, asset_id, note_id)
    review, _ = reader.load("review", review_id, Review)
    if review.note_id != key_of(note):
        raise LookupError(review_id)
    approval = _approval(reader, key_of(review))
    if approval is None or approval["status"] != "pending" or not reader.is_head(review.candidate):
        return {"status": "CONFLICT", "reasons": ["This review is no longer waiting for a verdict; reload"]}
    agent = observer.principal_for(principal.tenant_id, project_id)
    try:
        judgement = _judgement(reader, note, review, agent)
    except observer.ObserverUnavailable as exc:
        return {"status": "UNAVAILABLE", "reasons": [str(exc)], "review": review_view(reader, key_of(review))}
    if judgement["verdict"] == "cannot_tell":
        return {"status": "UNDECIDED", "reasons": [judgement["reason"]], "review": review_view(reader, key_of(review))}
    if not reader.is_head(review.candidate):
        return {"status": "CONFLICT", "reasons": [MOVED_ON]}
    decide(approval["approval_id"], "approve" if judgement["verdict"] == "met" else "reject", agent)
    return {"status": "DECIDED", "reasons": [], "review": review_view(reader, key_of(review))}


def _judgement(reader: Reader, note: Note, review: Review, agent: Principal) -> dict:
    """The stored judgement if an earlier attempt got that far, else a new one. Only a clear verdict is stored."""
    stored = _stored_verdict(reader, key_of(review))
    if stored is not None:
        return stored
    if observer.proof_too_small(reader.preview(review.candidate), review.viewing):
        raise observer.ObserverUnavailable(
            f"Matching proof needed: this placement looks {review.viewing.seen_width_px} px wide, more than the stored proof holds. "
            "A person can decide on a real one")
    crops = [observer.crop_at_viewing_size(reader.preview(ref), _fractions(t.region), review.viewing.seen_width_px)
             for ref, t in ((note.observed, note.target), (review.candidate, review.target))]
    judgement = observer.judge(note.criterion, *crops, viewing=review.viewing, authorization_ref=f"avic-observation:{key_of(review)}")
    if judgement["verdict"] == "cannot_tell":
        return judgement
    reader.save("verdict", Verdict(review_id=key_of(review), judgement=judgement), agent)
    kept = _stored_verdict(reader, key_of(review))
    if kept is None:
        raise observer.ObserverUnavailable("The verdict record of this review was not written by the AI reviewer")
    return kept


def _fractions(r: Region) -> Box:
    return r.x / SCALE, r.y / SCALE, r.width / SCALE, r.height / SCALE


def _stored_verdict(reader: Reader, review_id: str) -> Optional[dict]:
    try:
        doc, first = reader.load("verdict", review_id, Verdict)
    except LookupError:
        return None
    return doc.judgement if first.created_by == observer.AGENT_ID and doc.review_id == review_id else None


# ------------------------------------------------------------------ read


def _approval(reader: Reader, review_id: str) -> Optional[dict]:
    """The request bound to this exact review record, whatever became of it."""
    from services.langgraph.agency.intake.release import approval_run_id
    from services.langgraph.persistence.approvals import get_approvals_for_run

    first = reader.load("review", review_id, Review)[1]
    binding = (reader.principal.tenant_id, reader.project_id, SUBJECT_TYPE, POLICY, first.artifact_id, "1", first.content_hash)
    names = ("tenant_id", "project_id", "subject_type", "policy_version", "subject_ref", "subject_version_ref", "subject_hash")
    rows = [a for a in get_approvals_for_run(approval_run_id(_mission(reader.project_id, review_id)))
            if tuple(a.get(n) for n in names) == binding]
    return next((a for a in rows if a.get("decision")), rows[-1] if rows else None)


def review_view(reader: Reader, review_id: str) -> dict:
    review, _ = reader.load("review", review_id, Review)
    review_id, approval = key_of(review), _approval(reader, key_of(review)) or {}
    decision, reviewer = approval.get("decision"), approval.get("reviewer")
    status = {"approve": "MET", "reject": "NOT_MET"}.get(decision or "") or (
        "PENDING" if approval.get("status") == "pending" else "EXPIRED")
    by_ai = reviewer == observer.AGENT_ID
    return {"review_id": review_id, "approval_id": approval.get("approval_id"), "status": status, "anchor": review.anchor,
            "candidate": review.candidate.model_dump(mode="json"), "target": review.target.model_dump(mode="json"),
            "viewing": review.viewing.model_dump(mode="json"), "view": placements.view(review.viewing), "current": reader.is_head(review.candidate),
            "decided_by": {"kind": "AI" if by_ai else "PERSON", "id": reviewer} if decision else None,
            "decided_at": str(approval["decided_at"]) if decision else None,
            "judgement": _stored_verdict(reader, review_id) if by_ai else None}


def _candidates(reader: Reader, note: Note, assets: list[str]) -> list[dict]:
    """The latest version of every genuine successor, with the place the note points to in it. The artwork itself is first."""
    out = []
    for asset_id in sorted(assets, key=lambda a: (a != note.observed.asset_id, a)):
        proofs = reader.proofs(asset_id)
        if not proofs or not reader.is_head(proofs[-1].ref) or not succeeds(reader, note.observed, proofs[-1].ref):
            continue
        entry: dict = {"proof": proofs[-1].ref.model_dump(mode="json"), "target": None, "reanchor_reason": None}
        try:
            entry["target"] = resolve(reader, note, proofs[-1]).model_dump(mode="json")
        except Refused as exc:
            entry["reanchor_reason"] = exc.message
        out.append(entry)
    return out


def note_view(reader: Reader, note_id: str, *, assets: Optional[list[str]] = None, reviews: Optional[list[dict]] = None) -> dict:
    note, first = reader.load("note", note_id, Note)
    size = note.viewing or _reviewed_size(reviews or [])
    return {"note_id": key_of(note), "view": placements.view(size), "size_question": None if size else placements.question(note.placement),
            **note.model_dump(mode="json", exclude={"schema_version"}), "created_at": str(first.created_at),
            "candidates": _candidates(reader, note, assets or []), "reviews": reviews or []}


def _reviews(reader: Reader, note_id: Optional[str] = None) -> dict[str, list[dict]]:
    """Every requested review by note, or only those of one note."""
    found: dict[str, list[dict]] = {}
    for digest in reader.records("review"):
        try:
            review = reader.load("review", digest, Review)[0]
        except LookupError:       # not a record this module wrote
            continue
        if note_id not in (None, review.note_id):
            continue
        view = review_view(reader, key_of(review))
        if view["approval_id"]:   # without a request nobody was asked: an interrupted attempt, or a record made elsewhere
            found.setdefault(review.note_id, []).append(view)
    for group in found.values():
        group.sort(key=lambda r: (r["candidate"]["asset_id"], r["candidate"]["svg_version"]))
    return found


def overview(principal: Principal, project_id: str, asset_id: str, *, adapter: StorageAdapter) -> dict:
    """Every recorded proof of an asset and every note pinned on it."""
    reader = Reader(principal, project_id, adapter)
    proofs = [{**p.ref.model_dump(mode="json"), "created_at": str(p.created_at), "current": reader.is_head(p.ref)}
              for p in reader.proofs(asset_id)]
    notes, digests = [], []
    for digest in reader.records("note"):
        try:
            _load_note(reader, asset_id, digest)
        except LookupError:
            continue
        digests.append(digest)
    if digests:
        assets, reviews = _with_provenance(reader), _reviews(reader)
        by_key = {k[:32]: v for k, v in reviews.items()}
        notes = [note_view(reader, d, assets=assets, reviews=by_key.get(d[:32])) for d in digests]
    return {"asset_id": asset_id, "proofs": proofs, "notes": sorted(notes, key=lambda n: n["created_at"]),
            "elements": _elements(reader, asset_id), "placement": _placement(reader, asset_id), "reviewer": observer.state()}


def _with_provenance(reader: Reader) -> list[str]:
    names = [a["asset_id"] for a in service.list_assets(reader.project_id)]
    return [n for n in names if get_artifact(reader.stage(n, "provenance")) is not None]


def _placement(reader: Reader, asset_id: str) -> Optional[dict]:
    proofs = reader.proofs(asset_id)
    found = reader.placement(proofs[-1]) if proofs else None
    return found.model_dump(mode="json") if found else None


def _elements(reader: Reader, asset_id: str) -> list[str]:
    """Letters a note can be attached to; empty for an artwork that takes no notes."""
    proofs = reader.proofs(asset_id)
    recipe = reader.recipe(proofs[-1]) if proofs else None
    return [letter_id(i, ch) for i, ch in enumerate(recipe.construction.title)] if recipe else []


def proof_bytes(principal: Principal, project_id: str, asset_id: str, svg_version: int, preview_version: int, *,
                adapter: StorageAdapter) -> bytes:
    """The preview recorded with one exact version, never the latest in its place."""
    reader = Reader(principal, project_id, adapter)
    return reader.preview(reader.proof(asset_id, svg_version, preview_version).ref)


__all__ = ["Region", "Viewing", "ai_verdict", "create", "open_review", "overview", "proof_bytes"]
