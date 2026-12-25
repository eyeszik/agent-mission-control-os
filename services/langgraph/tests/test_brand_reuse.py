"""An approved brand is reused by a second project at exactly the version it was packed at (AC32, J09).

Real API, real package, real approval path. FICTIONAL brand.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest

from services.langgraph.agency.vnexus.genome import GenomeProvenance, document_from_flat
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests._vnexus_support import FULL_DOC, _approve, _draft, make_world
from services.langgraph.tests.test_vnexus_master_production import _pin, svg

MANIFEST = "package-manifest.json"
MASTER = svg().encode()
BROWSER_PACKAGE = Path(__file__).resolve().parents[3] / "apps/web/e2e/fixtures/brand-package.zip"


@pytest.fixture
def world(monkeypatch, tmp_path):
    return make_world(monkeypatch, tmp_path)


def _as(w, user="alice", role="editor", tenant=None):
    as_user(w["mp"], user, role=role, tenant=tenant or w["tenant"])


def _export(w, project=None, scope="working") -> bytes:
    _as(w, "olivia", "owner", w.get("here"))
    r = client.post(f"/projects/{project or w['owner']}/workspace/package", json={"scope": scope}, headers=headers())
    assert r.status_code == 200, r.text
    return r.content


def _send(w, project: str, action: str, data: bytes, **params):
    _as(w, "olivia", "owner", w.get("here"))
    return client.post(f"/projects/{project}/workspace/package/{action}", content=data, params=params, headers={"Content-Type": "application/zip"})


def _bring_in(w, project: str, data: bytes) -> dict:
    plan = _send(w, project, "inspect", data).json()
    r = _send(w, project, "import", data, plan_hash=plan["plan_hash"])
    assert r.status_code == 201, r.text
    return r.json()


def _files(project: str) -> list[dict]:
    return client.get(f"/projects/{project}/workspace").json()["artifacts"]


def _brand_files(project: str) -> list[dict]:
    return [f for f in _files(project) if f["subtype"] == "imported.vnexus_genome"]


def _start(w, project: str, artifact_id: str, *, status: int = 201) -> dict:
    _as(w, tenant=w.get("here"))
    r = client.post("/vnexus/brands/from-package", json={"project_id": project, "artifact_id": artifact_id}, headers=headers())
    assert r.status_code == status, r.text
    return r.json()


def _reused(w, scope: str = "working") -> dict:
    _bring_in(w, w["other"], _export(w, scope=scope))
    files = _brand_files(w["other"])
    assert files, "an approved brand does not travel with its project's package"
    return _start(w, w["other"], files[0]["artifact_id"])


def _warm(w):
    """The sender approves a second version of the brand."""
    flat = {**FULL_DOC.flatten(), "verbal.voice.register": "warm"}
    return _approve(w, _draft(w, "brand", w["brand"], document_from_flat(flat, constraints=FULL_DOC.constraints)))


def _submit(w, version_id: str) -> str:
    """The reason the approver reads."""
    _as(w, tenant=w.get("here"))
    r = client.post(f"/vnexus/versions/{version_id}/submit", headers=headers())
    assert r.status_code == 200, r.text
    from services.langgraph.persistence.approvals import get_approval

    return get_approval(r.json()["version"]["approval_id"])["reason"]


def _produce(w, brand: str, project: str):
    return client.post(f"/vnexus/brands/{brand}/production/identity", headers={"Idempotency-Key": str(uuid4())}, json={
        "scope": "brand", "scope_ref": brand, "project_id": project, "deliverables": ["monogram"]})


def test_a_brand_is_reused_at_its_pinned_version_in_another_tenant(world):
    w = _pin(world, MASTER)
    package = _export(w)
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        listed = next(f for f in json.loads(z.read(MANIFEST))["files"] if f["subtype"] == "vnexus_genome")
        sent = json.loads(z.read(listed["path"]))
    assert listed["approval"] == "approved" and listed["dependency_refs"] == [w["ref"]]
    assert sent["content_hash"] == w["version"]["content_hash"] and sent["version_id"] == w["version"]["version_id"]

    here, second = f"tenant-recv-{uuid4().hex[:8]}", f"prj-recv-{uuid4().hex[:8]}"
    w = {**w, "here": here}
    _as(w, "olivia", "owner", here)
    assert client.post("/projects", json={"display_name": "Second", "project_id": second, "slug": second}, headers=headers()).status_code == 201
    _bring_in(w, second, package)
    begun = _start(w, second, _brand_files(second)[0]["artifact_id"])
    brand, version = begun["brand"], begun["version"]
    assert brand["owner_project_id"] == second and brand["tenant_id"] == here and brand["brand_id"] != w["brand"]
    assert (version["status"], version["origin"], begun["created"], begun["source_version"]) == ("DRAFT", "IMPORT", True, 1)
    logo = next(f for f in _files(second) if f["content_hash"] == w["sha"])
    values = version["document"]["chromosomes"]
    assert values["visual"]["logo.master_artifact"] == logo["artifact_id"] != w["ref"]                 # this project's own copy
    assert {**values["visual"], "logo.master_artifact": w["ref"]} == w["version"]["document"]["chromosomes"]["visual"]
    assert version["document"]["constraints"] == w["version"]["document"]["constraints"]

    assert _produce(w, brand["brand_id"], second).status_code == 409                                    # their approval is not ours
    local = {**w, "tenant": here}
    assert _approve(local, version)["status"] == "APPROVED"
    made = _produce(w, brand["brand_id"], second)
    assert made.status_code == 200 or made.status_code == 201, made.text


def test_the_second_project_keeps_its_version_when_the_first_moves_on(world):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    begun = _reused(w)
    mine = _approve(w, begun["version"])
    _warm(w)
    resolved = client.get(f"/vnexus/brands/{begun['brand']['brand_id']}/resolve",
                          params={"scope": "brand", "scope_ref": begun["brand"]["brand_id"]}).json()
    assert resolved["resolution"]["values"]["verbal.voice.register"] == "plain", "the reused brand followed the sender's change"
    assert [layer["version_id"] for layer in resolved["layers"]] == [mine["version_id"]]

    _bring_in(w, w["other"], _export(w))                                                                 # moving on is a choice
    newer = next(f for f in _brand_files(w["other"]) if f["artifact_id"] != mine["origin_ref"])
    assert "OTHER_VERSION_HERE" in newer["import_notes"]
    second = _start(w, w["other"], newer["artifact_id"])
    assert second["brand"]["brand_id"] == begun["brand"]["brand_id"] and second["source_version"] == 2
    assert second["version"]["parent_version_id"] == mine["version_id"] and second["version"]["status"] == "DRAFT"
    assert client.get(f"/vnexus/versions/{mine['version_id']}").json()["version"]["status"] == "APPROVED"


def test_starting_twice_gives_the_same_draft(world):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    first = _reused(w)
    again = _start(w, w["other"], first["version"]["origin_ref"])
    assert again["version"]["version_id"] == first["version"]["version_id"] and again["created"] is False


def test_a_rejected_start_can_be_tried_again(world):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    first = _reused(w)["version"]
    _submit(w, first["version_id"])
    approval = client.get(f"/vnexus/versions/{first['version_id']}").json()["version"]["approval_id"]
    _as(w, "bob", "reviewer")
    assert client.post(f"/approvals/{approval}/decide", json={"decision": "reject"}, headers=headers()).status_code == 200
    assert client.get(f"/vnexus/versions/{first['version_id']}").json()["version"]["status"] == "REJECTED"
    again = _start(w, w["other"], first["origin_ref"])
    assert again["created"] and again["version"]["status"] == "DRAFT" and again["version"]["version_id"] != first["version_id"]


def test_a_brand_without_its_logo_file_is_not_started(world):
    """An approved package leaves out a logo that nobody cleared for release; the brand must not start with another one."""
    w = _pin(world, MASTER)
    _bring_in(w, w["other"], _export(w, scope="approved"))
    artifact_id = _brand_files(w["other"])[0]["artifact_id"]
    refused = _start(w, w["other"], artifact_id, status=409)
    assert "logo file" in refused["detail"]
    assert len(client.get("/vnexus/brands").json()["brands"]) == 1                                       # nothing half-made
    _bring_in(w, w["other"], _export(w))
    assert _start(w, w["other"], artifact_id)["created"]


def test_the_approver_is_told_where_it_came_from_and_whether_it_was_edited(world):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    version = _reused(w)["version"]
    reason = _submit(w, version["version_id"])
    assert f"project {w['owner']}, version 1, unchanged since" in reason and "No approval from there counts here" in reason
    client.post(f"/vnexus/versions/{version['version_id']}/withdraw", headers=headers())
    doc = version["document"]
    doc["chromosomes"]["verbal"]["voice.register"] = "warm"
    r = client.put(f"/vnexus/versions/{version['version_id']}", json={"expected_revision": 1, "document": doc})
    assert r.status_code == 200, r.text
    assert "edited here since" in _submit(w, version["version_id"])


def test_an_own_brand_says_nothing_about_a_package(world):
    v = _draft(world, "brand", world["brand"], FULL_DOC)
    assert "came from" not in _submit(world, v["version_id"])


def test_research_from_the_first_project_is_a_statement_here_and_not_evidence(world):
    from services.langgraph.agency.vnexus import portable

    w = world
    cited = document_from_flat(FULL_DOC.flatten(), constraints=FULL_DOC.constraints, provenance=[
        GenomeProvenance(key="strategy.positioning.statement", kind="INFERRED", source_ref="strategy.decision:positioning"),
        GenomeProvenance(key="visual.color.ink", kind="USER_SUPPLIED", source_ref="user:olivia")])
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    file = portable.BrandFile(schema=portable.SCHEMA, brand_id="acme", display_name="Acme", version_id="gv-1", version=1,
                              content_hash=cited.content_hash, document=cited,
                              decisions=[{"ref": "strategy.decision:positioning", "statement": "Small batches"}])
    data = json.dumps(file.model_dump(mode="json", by_alias=True)).encode()
    _bring_in(w, w["other"], _with_brand_bytes(_export(w), data))
    begun = _start(w, w["other"], _brand_files(w["other"])[0]["artifact_id"])
    claim, own = begun["version"]["document"]["provenance"]
    assert claim["source_ref"] == "from-package:strategy.decision:positioning" and claim["kind"] == "IMPORTED"
    assert claim["note"] == f"{w['owner']}: Small batches" and own["source_ref"] == "user:olivia"
    assert "1 of its values rest on research or decisions that were not checked here" in _submit(w, begun["version"]["version_id"])


def _with_brand_bytes(package: bytes, data: bytes, **facts) -> bytes:
    """The same package with its brand file replaced and relisted: hashes match, as a careful forger would do it."""
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        body = {n: z.read(n) for n in z.namelist()}
    manifest = json.loads(body[MANIFEST])
    entry = next(f for f in manifest["files"] if f["subtype"] == "vnexus_genome")
    entry.update(content_hash=hashlib.sha256(data).hexdigest(), **facts)
    body[entry["path"]], body[MANIFEST] = data, json.dumps(manifest).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, content in body.items():
            z.writestr(name, content)
    return out.getvalue()


@pytest.mark.parametrize("change, said", [
    (lambda b: b["document"]["chromosomes"]["visual"].update({"color.accent": "#ffffff"}), "does not match the version"),
    (lambda b: b.update(brand_id="../x"), "can't be read"),
    (lambda b: b.update(extra=1), "can't be read"),
    (lambda b: b.update(document="x"), "can't be read"),
])
def test_a_brand_file_that_was_tampered_with_is_refused(world, change, said):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    package = _export(w)
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        body = json.loads(next(z.read(n) for n in z.namelist() if "/brand-" in n))
    change(body)
    _bring_in(w, w["other"], _with_brand_bytes(package, json.dumps(body).encode()))
    assert said in _start(w, w["other"], _brand_files(w["other"])[0]["artifact_id"], status=422)["detail"]


def test_a_file_changed_here_or_of_another_kind_does_not_start_a_brand(world):
    w = _pin(world, MASTER)
    _bring_in(w, w["other"], _export(w))
    brand = _brand_files(w["other"])[0]
    logo = next(f for f in _files(w["other"]) if f["content_hash"] == w["sha"])
    assert "not a brand" in _start(w, w["other"], logo["artifact_id"], status=422)["detail"]
    _start(w, w["owner"], brand["artifact_id"], status=404)                                              # a file of another project
    r = client.post(f"/projects/{w['other']}/artifacts/{brand['artifact_id']}/revisions", json={"expected_version": 1, "content_text": "{}"})
    assert r.status_code == 200, r.text
    assert "changed here" in _start(w, w["other"], brand["artifact_id"], status=409)["detail"]


def test_a_viewer_or_another_tenant_can_not_start_a_brand(world):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    _bring_in(w, w["other"], _export(w))
    body = {"project_id": w["other"], "artifact_id": _brand_files(w["other"])[0]["artifact_id"]}
    for role, tenant in (("viewer", w["tenant"]), ("owner", "tenant-elsewhere")):
        _as(w, "mallory", role, tenant)
        assert client.post("/vnexus/brands/from-package", json=body, headers=headers()).status_code == 403
    _as(w)
    assert len(client.get("/vnexus/brands").json()["brands"]) == 1


def test_a_project_already_has_its_own_brand(world):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    planned = _send(w, w["owner"], "inspect", _export(w)).json()["files"]
    assert [f["action"] for f in planned] == ["ALREADY_HERE"]


def test_a_project_does_not_start_a_copy_of_its_own_brand(world):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    earlier = _export(w)
    _warm(w)
    _bring_in(w, w["owner"], earlier)
    assert "already has this brand" in _start(w, w["owner"], _brand_files(w["owner"])[0]["artifact_id"], status=409)["detail"]


def test_a_file_that_names_an_own_brand_as_its_source_is_still_brought_in(world):
    """The brand is packed as a file but not stored as one, so nothing can be linked to it."""
    w = _pin(world, MASTER)
    package = _export(w)
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        body = {n: z.read(n) for n in z.namelist()}
    manifest = json.loads(body[MANIFEST])
    logo = next(f for f in manifest["files"] if f["artifact_id"] == w["ref"])
    logo.update(artifact_id=f"{w['owner']}:elsewhere", artifact_key="elsewhere", dependency_refs=[f"vnexus-genome:{w['brand']}"])
    body[MANIFEST], out = json.dumps(manifest).encode(), io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, content in body.items():
            z.writestr(name, content)
    assert len(_bring_in(w, w["owner"], out.getvalue())["created"]) == 1


def test_the_browser_journey_package_can_be_brought_in(world):
    """apps/web/e2e/package-import.spec.ts needs a brand that another project approved; one local principal can not make it."""
    w = world
    if os.environ.get("AMC_REGENERATE_FIXTURES") == "1":
        _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
        BROWSER_PACKAGE.parent.mkdir(parents=True, exist_ok=True)
        BROWSER_PACKAGE.write_bytes(_export(w))
    _bring_in(w, w["other"], BROWSER_PACKAGE.read_bytes())
    assert _start(w, w["other"], _brand_files(w["other"])[0]["artifact_id"])["version"]["status"] == "DRAFT"


def test_a_package_carries_the_version_that_was_just_approved(world):
    """A decision is applied when someone next looks; packing right after it must not carry the version before."""
    w = world
    v = _draft(w, "brand", w["brand"], FULL_DOC)
    _submit(w, v["version_id"])
    approval = client.get(f"/vnexus/versions/{v['version_id']}").json()["version"]["approval_id"]
    _as(w, "bob", "reviewer")
    assert client.post(f"/approvals/{approval}/decide", json={"decision": "approve"}, headers=headers()).status_code == 200
    with zipfile.ZipFile(io.BytesIO(_export(w, scope="approved"))) as z:
        assert any("/brand-" in n for n in z.namelist())


def test_a_brand_whose_research_changed_is_packed_as_out_of_date_only(world, monkeypatch):
    from services.langgraph.agency.vnexus import production

    w = world
    _approve(w, _draft(w, "brand", w["brand"], FULL_DOC))
    version = _reused(w)["version"]
    _submit(w, version["version_id"])
    monkeypatch.setattr(production, "research_findings", lambda layers: [{"ref": "strategy.decision:x"}])
    _as(w, "olivia", "owner")
    assert client.post(f"/projects/{w['owner']}/workspace/package", json={"scope": "approved"}, headers=headers()).status_code == 409
    report = _bring_in(w, w["other"], _export(w))
    assert report["warned"] == [version["origin_ref"]] and report["requests_withdrawn"] == 1, "a waiting reviewer is not told"
    back = client.get(f"/vnexus/versions/{version['version_id']}").json()["version"]
    assert back["status"] == "DRAFT"
    assert "something it was made from had changed in the sender’s project" in _submit(w, version["version_id"])
