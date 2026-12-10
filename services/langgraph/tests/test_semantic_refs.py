"""WP01 / C01: claim↔artifact semantic references through the ContentItem join.

Pure-unit cases drive ``compile_semantic_refs`` with hand-built rows; the
DB-backed cases go through the real content API so the join is the one the
product writes. Nothing here may add a table, a v2 key or an approval.
"""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.agency.project_os.models import AssetRights, Claim, ContentAtom, ContentItem
from services.langgraph.agency.project_os.semantic_refs import ItemLink, claim_seed_artifacts, compile_semantic_refs
from services.langgraph.persistence.project_ops import (
    artifacts_expressing_claim,
    get_content_atom,
    save_content_atom,
    semantic_refs_for_artifact,
)
from services.langgraph.persistence.projects import ProjectNotFoundError, register_asset_rights

H = "b" * 64
T = "2026-12-01T00:00:00+00:00"
CLAIMS = [
    {"claim_id": "c1", "text": "Roasted within 48 hours of shipping.", "evidence_refs": ["ev:roast-log"], "verification": "VERIFIED"},
    {"claim_id": "c2", "text": "Single-origin from Huila, Colombia.", "evidence_refs": ["ev:supplier-cert"], "verification": "VERIFIED"},
]


def _atom_model(version=1, project_id="p1", verification="VERIFIED") -> ContentAtom:
    return ContentAtom(atom_id="at1", tenant_id="t1", project_id=project_id, title="Roast", version=version, content_hash=H, created_at=T,
                       claims=(Claim(claim_id="c1", text=f"claim v{version}", evidence_refs=("ev:b", "ev:a"), verification=verification),),
                       source_refs=("src:atom",))


def _item_model(item_id="ci1", claim_refs=("c1",), rights_ref=None, artifact_id="a1") -> ContentItem:
    return ContentItem(content_item_id=item_id, tenant_id="t1", project_id="p1", atom_id="at1", artifact_id=artifact_id, kind="social_post",
                       channel="linkedin", title="Post", state="PLANNED", version=1, claim_refs=claim_refs, rights_ref=rights_ref,
                       created_by="u1", created_at=T, updated_at=T)


ARTIFACT = {"artifact_id": "a1", "tenant_id": "t1", "project_id": "p1", "version": 3, "content_hash": H,
            "metadata": {"v2": {"source_refs": ["src:artifact"]}}}


def _compile(links, atoms=None, heads=None, rights=(), artifact=ARTIFACT):
    atoms = atoms if atoms is not None else {("at1", 1): _atom_model()}
    return compile_semantic_refs(artifact=artifact, links=links, atoms=atoms, atom_heads=heads or {"at1": 1}, rights=rights)


def _codes(refs) -> list[str]:
    return [issue.code for issue in refs.issues]


# ---------------------------------------------------------------- pure unit


def test_projection_carries_claims_sources_and_head_identity():
    refs = _compile([ItemLink(_item_model(), 1)])
    assert refs.schema_version == "amc-semantic-refs/v1"
    assert (refs.artifact_ref.artifact_id, refs.artifact_ref.version, refs.artifact_ref.content_hash) == ("a1", 3, H)
    assert [(c.claim_id, c.atom_version, c.content_item_id) for c in refs.claims] == [("c1", 1, "ci1")]
    assert refs.claims[0].evidence_refs == ("ev:a", "ev:b")
    assert refs.source_refs == ("src:artifact", "src:atom")
    assert refs.issues == ()


def test_hash_is_independent_of_input_order():
    links = [ItemLink(_item_model("ci2"), 1), ItemLink(_item_model("ci1"), 1)]
    assert _compile(links).refs_hash == _compile(list(reversed(links))).refs_hash
    assert _compile(links).content_item_ids == ("ci1", "ci2")
    assert len(_compile(links).claims) == 1


def test_unknown_claim_and_unverified_evidence_are_reported_not_guessed():
    refs = _compile([ItemLink(_item_model(claim_refs=("c1", "ghost")), 1)], atoms={("at1", 1): _atom_model(verification="UNVERIFIED")})
    assert _codes(refs) == ["UNKNOWN_CLAIM_REF", "UNRESOLVED_EVIDENCE"]
    assert [c.claim_id for c in refs.claims] == ["c1"]


def test_pinned_atom_version_wins_and_supersession_is_flagged():
    atoms = {("at1", 1): _atom_model(1), ("at1", 2): _atom_model(2)}
    refs = _compile([ItemLink(_item_model(), 1)], atoms=atoms, heads={"at1": 2})
    assert refs.claims[0].text == "claim v1"
    assert _codes(refs) == ["ATOM_SUPERSEDED"]


def test_missing_and_cross_project_atoms_contribute_no_claims():
    missing = _compile([ItemLink(_item_model(), 1)], atoms={})
    assert _codes(missing) == ["ATOM_MISSING"] and missing.claims == ()
    foreign = _compile([ItemLink(_item_model(), 1)], atoms={("at1", 1): _atom_model(project_id="p2")})
    assert _codes(foreign) == ["CROSS_PROJECT_REF"] and foreign.claims == ()


def test_rights_refs_union_records_and_flag_unknown_refs():
    own = AssetRights(rights_id="r1", tenant_id="t1", project_id="p1", artifact_id="a1", license="stock", status="active", created_at=T)
    other = AssetRights(rights_id="r2", tenant_id="t1", project_id="p1", artifact_id="a9", license="stock", status="active", created_at=T)
    refs = _compile([ItemLink(_item_model(rights_ref="r2"), 1)], rights=[own, other])
    assert refs.rights_refs == ("r1", "r2")
    assert [(i.code, i.subject) for i in refs.issues] == [("UNKNOWN_RIGHTS_REF", "r2")]


def test_claim_seeds_use_only_the_explicit_join():
    links = [ItemLink(_item_model("ci1", artifact_id="a2"), 1), ItemLink(_item_model("ci2", artifact_id="a1"), 1),
             ItemLink(_item_model("ci3", claim_refs=("c2",), artifact_id="a3"), 1)]
    assert claim_seed_artifacts(links, claim_id="c1") == ("a1", "a2")
    assert claim_seed_artifacts(links, claim_id="c1", atom_id="other") == ()


# ---------------------------------------------------------------- DB-backed


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")


def _item(pid: str, claims=CLAIMS) -> tuple[dict, dict]:
    atom = client.post(f"/projects/{pid}/content/atoms", json={"title": "Fresh roast", "claims": claims, "source_refs": ["src:ops"]})
    assert atom.status_code == 201, atom.text
    item = client.post(f"/projects/{pid}/content/items", json={"atom_id": atom.json()["atom"]["atom_id"], "kind": "social_post", "channel": "linkedin"})
    assert item.status_code == 201, item.text
    return atom.json()["atom"], item.json()["item"]


def test_persisted_join_projects_the_item_claims_for_its_artifact():
    pid = new_project()["project_id"]
    atom, item = _item(pid)
    refs = semantic_refs_for_artifact(project_id=pid, artifact_id=item["artifact_id"])
    assert refs.project_id == pid and refs.content_item_ids == (item["content_item_id"],)
    assert [c.claim_id for c in refs.claims] == sorted(item["claim_refs"])
    assert all(c.atom_id == atom["atom_id"] and c.atom_version == 1 for c in refs.claims)
    assert "src:ops" in refs.source_refs and refs.issues == ()
    assert semantic_refs_for_artifact(project_id=pid, artifact_id=item["artifact_id"]).refs_hash == refs.refs_hash


def test_claim_change_seeds_the_artifact_and_flags_the_stale_derivation():
    pid = new_project()["project_id"]
    atom, item = _item(pid)
    claim_id = item["claim_refs"][0]
    assert artifacts_expressing_claim(project_id=pid, claim_id=claim_id) == (item["artifact_id"],)
    changed = [dict(c, text=c["text"] + " (revised)") for c in CLAIMS]
    head = get_content_atom(atom["atom_id"])
    save_content_atom(tenant_id=head.tenant_id, project_id=pid, actor="writer-1", title="Fresh roast", claims=changed,
                      source_refs=["src:ops"], atom_id=atom["atom_id"])
    refs = semantic_refs_for_artifact(project_id=pid, artifact_id=item["artifact_id"])
    assert "ATOM_SUPERSEDED" in [i.code for i in refs.issues]
    assert all(c.atom_version == 1 and "(revised)" not in c.text for c in refs.claims)


def test_registered_rights_appear_and_other_projects_are_invisible():
    pid = new_project()["project_id"]
    _, item = _item(pid)
    rights = register_asset_rights(project_id=pid, artifact_id=item["artifact_id"], license="owned")
    assert semantic_refs_for_artifact(project_id=pid, artifact_id=item["artifact_id"]).rights_refs == (rights.rights_id,)
    other = new_project("Other")["project_id"]
    with pytest.raises(ProjectNotFoundError):
        semantic_refs_for_artifact(project_id=other, artifact_id=item["artifact_id"])
    assert artifacts_expressing_claim(project_id=other, claim_id=item["claim_refs"][0]) == ()


def test_projection_writes_nothing():
    pid = new_project()["project_id"]
    _, item = _item(pid)
    before = client.get(f"/projects/{pid}/events").json()["events"]
    semantic_refs_for_artifact(project_id=pid, artifact_id=item["artifact_id"])
    artifacts_expressing_claim(project_id=pid, claim_id="c1")
    assert client.get(f"/projects/{pid}/events").json()["events"] == before
