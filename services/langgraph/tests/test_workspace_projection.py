"""A07: stored artifacts appear in the project workspace, can be reopened, and leave only as approved packages."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

import pytest

from _project_os_support import TENANT, as_user, client, export_root, headers, new_project  # noqa: F401
from services.langgraph.agency.kernel.ontology import ArtifactType
from services.langgraph.agency.project_os.projection import file_name, folder_for
from services.langgraph.agency.project_os.storage import StorageIntegrityError, scoped_bytes
from services.langgraph.agency.project_os.vocabulary import WORKSPACE_FOLDERS
from services.langgraph.agency.project_os.workspace import project_root
from services.langgraph.security.auth import Principal


@pytest.fixture
def w(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "maker", role="operator")
    project = new_project("Workspace Co")["project_id"]
    return {"project": project, "root": project_root(export_root, TENANT, project), "export": export_root, "mp": monkeypatch}


def _principal(user: str = "maker") -> Principal:
    return Principal(user_id=user, tenant_id=TENANT, role="operator", allowed_project_ids=frozenset({"*"}))


def _store(w, name: str, data: bytes, *, mime: str = "image/svg+xml", type_: str = "media_asset", subtype: str = "logo",
           project: str | None = None, **kw) -> dict:
    from services.langgraph.agency.foundry.studio import store
    from services.langgraph.api.routes._project_common import storage_adapter

    return store(_principal(), project or w["project"], name, data, mime=mime, artifact_type=type_, subtype=subtype,
                 adapter=storage_adapter(), **kw)


def _approve(w, art: dict, *, decision: str = "approve", subject: str = "CREATIVE_ARTIFACT") -> None:
    from services.langgraph.agency.intake.release import open_artifact_approval

    approval = open_artifact_approval(
        _principal(), tenant_id=TENANT, project_id=w["project"], mission_id=f"m-{art['artifact_id']}-{art['version']}", contract_hash="c",
        artifact_id=art["artifact_id"], version=art["version"], content_hash=art["content_hash"], run_pipeline="creative_foundry",
        policy_version="t/v1", subject_type=subject, reason="Release this file")
    as_user(w["mp"], "reviewer", role="approver")
    r = client.post(f"/approvals/{approval['approval_id']}/decide", json={"decision": decision}, headers=headers())
    assert r.status_code == 200, r.text
    as_user(w["mp"], "maker", role="operator")


def _post(w, path: str, body: dict | None = None):
    return client.post(f"/projects/{w['project']}/workspace/{path}", json=body or {}, headers=headers())


def _entries(w) -> dict[str, dict]:
    r = client.get(f"/projects/{w['project']}/workspace")
    assert r.status_code == 200, r.text
    return {e["artifact_key"]: e for e in r.json()["artifacts"]}


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><rect width="9" height="9" fill="#14161a"/></svg>'


# --------------------------------------------------------------------------- where a file goes


def test_every_artifact_type_has_a_known_folder():
    assert {folder_for(t.value, None) for t in ArtifactType} <= set(WORKSPACE_FOLDERS)


@pytest.mark.parametrize("type_, subtype, folder", [
    ("media_asset", "logo", "04_brand"), ("media_asset", "vnexus_direction_candidate", "08_creative"),
    ("identity_guidelines", "vnexus_brandbook_html", "04_brand"), ("app_build_spec", "ucpo.build", "09_web_app"),
    ("media_asset", "upload", "01_sources"), ("design_token_set", "dtcg", "06_design"), ("research_brief", None, "02_research"),
    ("media_asset", None, "08_creative")])
def test_folders_follow_what_the_artifact_is(type_, subtype, folder):
    assert folder_for(type_, subtype) == folder


def test_file_names_are_clean_and_safe():
    assert file_name("foundry-mark.svg", "image/svg+xml") == "mark.svg" and file_name("brief", "text/plain") == "brief.txt"
    assert file_name("foundry-site.v2.svg", "image/png") == "site-v2-svg.png"        # never two misleading extensions
    assert file_name("foundry-logo-mark", "image/svg+xml") == "logo-mark.svg"
    evil = file_name("../../etc/passwd", "text/plain")
    assert file_name("con", "text/plain") != "con.txt" and file_name("foundry-con", "text/plain") != "con.txt"  # reserved on Windows
    assert "/" not in evil and not evil.startswith(".") and evil.endswith(".txt")
    long = [file_name("k" * 300 + tail, "image/png") for tail in "ab"]
    assert long[0] != long[1]
    assert file_name("x", "application/x-unknown").endswith(".bin")
    assert len(file_name("k" * 300, "image/png")) <= 120


def test_two_artifacts_never_share_a_file(w):
    for name in ("mark.svg", "mark"):
        _store(w, name, SVG + name.encode())
    client.post(f"/projects/{w['project']}/artifacts", json={"artifact_key": "mark", "artifact_type": "identity_guidelines",
                "content_text": "<svg/>", "v2": {"mime_type": "image/svg+xml"}})
    paths = {k: e["path"] for k, e in _entries(w).items()}
    assert len(paths) == 3 == len(set(paths.values())), paths
    assert _post(w, "materialize").json()["written"] == 3
    assert len(_zip(_post(w, "package", {"scope": "working"})).namelist()) == 4


# --------------------------------------------------------------------------- the projection


def test_stored_work_is_written_into_the_workspace_with_its_facts(w):
    genome = _store(w, "genome", b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    logo = _store(w, "logo-mark", SVG, depends_on=(genome["artifact_id"],), v2={"provenance_ref": "vnexus:gv-1"})
    before = _entries(w)["foundry-logo-mark"]
    assert before["disk_state"] == "NOT_WRITTEN" and before["path"] == "04_brand/logo-mark.svg"
    r = _post(w, "materialize")
    assert r.status_code == 200, r.text
    assert r.json()["written"] == 2 and r.json()["skipped"] == []
    assert (w["root"] / before["path"]).read_bytes() == SVG
    e = _entries(w)["foundry-logo-mark"]
    assert e["disk_state"] == "CURRENT" and e["content_hash"] == hashlib.sha256(SVG).hexdigest() and e["version"] == 1
    assert e["mime_type"] == "image/svg+xml" and e["dependency_refs"] == [genome["artifact_id"]]
    assert e["provenance_ref"] == "vnexus:gv-1" and e["approval"] == "none" and e["rights"] == "RIGHTS_MISSING"
    assert e["validation"] == "NOT_RECORDED" and e["deliverable"] is False and "NOT_APPROVED" in e["blocked_by"]
    index = json.loads((w["root"] / ".amc" / "manifests" / "workspace-index.json").read_text())
    assert index["files"]["04_brand/logo-mark.svg"]["version_ref"] == f"{logo['artifact_id']}:v1"
    status = (w["root"] / "00_admin" / "PROJECT-STATUS.md").read_text()
    assert "04_brand/logo-mark.svg" in status and "none" in status
    assert _post(w, "materialize").json()["written"] == 0                          # nothing changed


def test_a_new_version_replaces_the_file_and_is_reported_out_of_date_first(w):
    _store(w, "logo-mark", SVG)
    _post(w, "materialize")
    _store(w, "logo-mark", SVG.replace(b"#14161a", b"#c2410c"))
    assert _entries(w)["foundry-logo-mark"]["disk_state"] == "OUT_OF_DATE"
    assert _post(w, "materialize").json()["written"] == 1
    assert b"#c2410c" in (w["root"] / "04_brand" / "logo-mark.svg").read_bytes()


def test_a_file_someone_edited_is_kept_aside_and_never_read_back(w):
    _store(w, "logo-mark", SVG)
    _post(w, "materialize")
    path = w["root"] / "04_brand" / "logo-mark.svg"
    path.write_bytes(b"my edit")
    assert _entries(w)["foundry-logo-mark"]["disk_state"] == "EDITED"
    report = _post(w, "materialize").json()
    assert path.read_bytes() == SVG
    assert [(w["root"] / kept).read_bytes() for kept in report["edits_kept"]] == [b"my edit"]
    assert report["edits_kept"][0].startswith("21_archive/")


def test_a_file_whose_type_changed_moves_and_leaves_no_old_copy(w):
    _store(w, "note", b"one", mime="text/plain", type_="copy_variant", subtype="note")
    _post(w, "materialize")
    old = w["root"] / _entries(w)["foundry-note"]["path"]
    assert old.is_file()
    _store(w, "note", b"# two", mime="text/markdown", type_="copy_variant", subtype="note")
    report = _post(w, "materialize").json()
    new = w["root"] / _entries(w)["foundry-note"]["path"]
    assert new.suffix == ".md" and new.read_bytes() == b"# two" and not old.exists()
    assert report["removed"] == 1 and report["edits_kept"] == []                    # our own copy is not an edit


def test_an_edited_file_survives_even_when_its_artifact_moved_away(w):
    _store(w, "note", b"one", mime="text/plain", type_="copy_variant", subtype="note")
    _post(w, "materialize")
    (w["root"] / _entries(w)["foundry-note"]["path"]).write_bytes(b"my words")
    _store(w, "note", b"# two", mime="text/markdown", type_="copy_variant", subtype="note")
    report = _post(w, "materialize").json()
    assert report["removed"] == 0 and [(w["root"] / k).read_bytes() for k in report["edits_kept"]] == [b"my words"]


def test_a_symlink_in_the_workspace_cannot_redirect_a_write(w, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (w["root"] / "04_brand").symlink_to(outside, target_is_directory=True)
    _store(w, "logo-mark", SVG)
    assert _post(w, "materialize").status_code == 400
    assert list(outside.iterdir()) == []


def test_damaged_and_secret_bearing_files_are_skipped_with_a_reason(w):
    good = _store(w, "logo-mark", SVG)
    bad = _store(w, "broken", SVG + b" ")
    _store(w, "leaky", b"api_key: not-a-real-value-1", mime="text/plain", type_="copy_variant", subtype="note")
    blob = next((w["root"] / ".amc" / "objects").rglob(bad["content_hash"]))
    blob.write_bytes(b"tampered")
    report = _post(w, "materialize").json()
    assert report["written"] == 1 and good["version"] == 1
    assert {s["artifact_key"]: s["reason"] for s in report["skipped"]} == {
        "foundry-broken": "BYTES_DO_NOT_MATCH_HASH", "foundry-leaky": "SECRET_SUSPECTED"}
    assert not (w["root"] / "10_content" / "leaky.txt").exists()


# --------------------------------------------------------------------------- reopening one file


def test_any_stored_artifact_can_be_reopened_and_downloaded(w):
    text = client.post(f"/projects/{w['project']}/artifacts", json={"artifact_key": "brief", "artifact_type": "design_brief",
                       "content_text": "hello", "v2": {"mime_type": "text/plain"}}).json()["artifact"]
    url = f"/projects/{w['project']}/artifacts/{text['artifact_id']}/content"
    r = client.get(url)
    assert r.content == b"hello" and r.headers["x-content-type-options"] == "nosniff" and "sandbox" in r.headers["content-security-policy"]
    assert r.headers["x-amc-content-sha256"] == hashlib.sha256(b"hello").hexdigest() and "content-disposition" not in r.headers
    assert client.get(url + "?download=true").headers["content-disposition"] == f'attachment; filename="{_entries(w)["brief"]["path"].split("/")[1]}"'


def test_another_project_or_tenant_cannot_open_or_export(w):
    art = _store(w, "logo-mark", SVG)
    other = new_project("Other Co")["project_id"]
    assert client.get(f"/projects/{other}/artifacts/{art['artifact_id']}/content").status_code == 404
    as_user(w["mp"], "stranger", role="admin", tenant="tenant-elsewhere")
    assert client.get(f"/projects/{w['project']}/artifacts/{art['artifact_id']}/content").status_code == 403
    assert _post(w, "materialize").status_code == 403 and _post(w, "package").status_code == 403


# --------------------------------------------------------------------------- a caller-named storage location


def _victim(w) -> tuple[str, str]:
    victim = new_project("Victim Co")["project_id"]
    art = _store(w, "plan", b"victim plan", mime="text/plain", type_="copy_variant", subtype="note", project=victim)
    return victim, f"local://{TENANT}/{victim}/{art['content_hash']}"


@pytest.mark.parametrize("how", ["create", "revise", "branch"])
def test_a_caller_cannot_name_where_bytes_are_stored(w, how):
    _, uri = _victim(w)
    base = f"/projects/{w['project']}/artifacts"
    body = {"artifact_key": "mine", "artifact_type": "copy_variant", "content_text": "mine"}
    if how == "create":
        r = client.post(base, json={**body, "v2": {"storage_uri": uri}})
    else:
        mine = client.post(base, json=body).json()["artifact"]["artifact_id"]
        r = client.post(f"{base}/{mine}/revisions", json={"expected_version": 1, "v2_patch": {"storage_uri": uri}}) if how == "revise" \
            else client.post(f"{base}/{mine}/branch", json={"branch_key": "b", "v2": {"storage_uri": uri}})
    assert r.status_code == 422 and "storage_uri" in r.text


def test_bytes_of_another_project_are_refused_even_if_a_row_points_there(w):
    from services.langgraph.api.routes._project_common import storage_adapter

    victim, uri = _victim(w)
    assert scoped_bytes(storage_adapter(), uri, tenant_id=TENANT, project_id=victim) == b"victim plan"
    for tenant, project in ((TENANT, w["project"]), ("tenant-elsewhere", victim)):
        with pytest.raises(StorageIntegrityError):
            scoped_bytes(storage_adapter(), uri, tenant_id=tenant, project_id=project)


# --------------------------------------------------------------------------- the delivery package


def _zip(r) -> zipfile.ZipFile:
    assert r.status_code == 200, r.text
    assert r.headers["x-amc-content-sha256"] == hashlib.sha256(r.content).hexdigest()
    return zipfile.ZipFile(io.BytesIO(r.content))


def test_a_package_holds_only_work_approved_at_its_exact_version(w):
    ok, pending = _store(w, "logo-mark", SVG), _store(w, "poster", SVG + b"\n", subtype="poster")
    revised, refused = _store(w, "icon", SVG + b"\n\n"), _store(w, "draft", SVG + b"\n\n\n")
    for art in (ok, revised):
        _approve(w, art)
    _approve(w, refused, decision="reject")
    for art in (ok, pending, revised, refused):
        r = client.post(f"/projects/{w['project']}/artifacts/{art['artifact_id']}/rights", json={"license": "owned"})
        assert r.status_code == 201, r.text
    _store(w, "icon", SVG + b"<!-- later -->")
    z = _zip(_post(w, "package"))
    assert z.read("04_brand/logo-mark.svg") == SVG
    manifest = json.loads(z.read("package-manifest.json"))
    assert {i.date_time for i in z.infolist()} == {(1980, 1, 1, 0, 0, 0)}
    assert set(z.namelist()) == {"04_brand/logo-mark.svg", "package-manifest.json"}
    assert [f["path"] for f in manifest["files"]] == ["04_brand/logo-mark.svg"] and manifest["scope"] == "approved"
    assert manifest["files"][0]["content_hash"] == ok["content_hash"] and "storage_uri" not in json.dumps(manifest)
    blocked = {k: e["blocked_by"] for k, e in _entries(w).items()}
    assert blocked["foundry-logo-mark"] == [] and blocked["foundry-poster"] == ["NOT_APPROVED"]
    assert blocked["foundry-icon"] == ["NOT_APPROVED"] and blocked["foundry-draft"] == ["REJECTED"]
    assert _post(w, "package").content == _post(w, "package").content                # same work, same bytes


def _sql(statement: str, table_name: str, values: tuple) -> None:
    from services.langgraph.persistence.database import table, transaction

    with transaction(write=True) as db:
        db.execute(statement.format(t=table(table_name)), values)


def test_an_old_approval_never_covers_new_bytes_even_if_it_was_not_marked_stale(w):
    note = _store(w, "note", b"one", mime="text/plain", type_="copy_variant", subtype="note")
    _approve(w, note)
    _store(w, "note", b"two", mime="text/plain", type_="copy_variant", subtype="note")
    _sql("UPDATE {t} SET status = 'resolved' WHERE subject_ref = ?", "approvals", (note["artifact_id"],))
    assert _entries(w)["foundry-note"]["blocked_by"] == ["NOT_APPROVED"]


def test_bytes_that_are_not_the_recorded_version_are_refused(w):
    note, other = (_store(w, n, n.encode(), mime="text/plain", type_="copy_variant", subtype="note") for n in ("note", "other"))
    _sql("UPDATE {t} SET content_hash = ? WHERE artifact_id = ?", "agency_artifacts", (other["content_hash"], note["artifact_id"]))
    assert client.get(f"/projects/{w['project']}/artifacts/{note['artifact_id']}/content").status_code == 409


def test_media_without_rights_and_invalidated_work_never_ship(w):
    genome = _store(w, "genome", b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    logo = _store(w, "logo-mark", SVG, depends_on=(genome["artifact_id"],))
    _approve(w, logo)
    assert _entries(w)["foundry-logo-mark"]["blocked_by"] == ["RIGHTS_MISSING"]
    r = _post(w, "package")
    assert r.status_code == 409 and "nothing" in r.text.lower()
    client.post(f"/projects/{w['project']}/artifacts/{logo['artifact_id']}/rights", json={"license": "owned"})
    assert _entries(w)["foundry-logo-mark"]["deliverable"] is True
    _store(w, "genome", b'{"v":2}', mime="application/json", type_="brand_core", subtype="creative_genome")
    assert "INVALIDATED" in _entries(w)["foundry-logo-mark"]["blocked_by"]


def test_a_working_copy_says_it_is_not_a_delivery(w):
    _store(w, "logo-mark", SVG)
    z = _zip(_post(w, "package", {"scope": "working"}))
    manifest = json.loads(z.read("package-manifest.json"))
    assert manifest["scope"] == "working" and "NOT A DELIVERY" in manifest["note"]
    assert manifest["files"][0]["approval"] == "none"


@pytest.mark.parametrize("scope", ["approved", "working"])
def test_a_viewer_cannot_export_the_project(w, scope):
    _store(w, "logo-mark", SVG)
    as_user(w["mp"], "looker", role="viewer")
    assert _post(w, "package", {"scope": scope}).status_code == 403 and _post(w, "materialize").status_code == 403
    assert client.get(f"/projects/{w['project']}/workspace").status_code == 200


def test_an_export_is_recorded_in_the_project_history(w):
    _store(w, "logo-mark", SVG)
    _post(w, "package", {"scope": "working"})
    events = client.get(f"/projects/{w['project']}/events").json()["events"]
    export = [e for e in events if (e.get("payload") or {}).get("export_scope") == "working"]
    assert len(export) == 1 and export[0]["actor"] == "maker" and export[0]["payload"]["file_count"] == 1


def test_an_oversized_package_is_refused_before_it_is_built(w):
    _store(w, "logo-mark", SVG)
    w["mp"].setattr("services.langgraph.persistence.workspace_projection.MAX_PACKAGE_BYTES", 10)
    r = _post(w, "package", {"scope": "working"})
    assert r.status_code == 422 and "limit" in r.text


@pytest.mark.parametrize("scope, status", [("approved", 409), ("working", 200)])
def test_a_file_that_cannot_be_packed_is_named_not_dropped(w, scope, status):
    _store(w, "logo-mark", SVG)
    leaky = _store(w, "leaky", b"api_key: not-a-real-value-1", mime="text/plain", type_="copy_variant", subtype="note")
    _approve(w, leaky)
    r = _post(w, "package", {"scope": scope})
    assert r.status_code == status
    if scope == "approved":
        assert "foundry-leaky" in r.text and "SECRET_SUSPECTED" in r.text and "not-a-real" not in r.text
    else:
        manifest = json.loads(_zip(r).read("package-manifest.json"))
        assert manifest["left_out"] == [{"artifact_key": "foundry-leaky", "reason": "SECRET_SUSPECTED"}]


def test_approving_something_else_about_a_file_does_not_release_it(w):
    note = _store(w, "note", b"words", mime="text/plain", type_="copy_variant", subtype="note")
    _approve(w, note, subject="VNEXUS_DIRECTION_SELECTION")
    assert _entries(w)["foundry-note"]["blocked_by"] == ["NOT_APPROVED"]
    _approve(w, note)
    assert _entries(w)["foundry-note"]["blocked_by"] == []


def test_a_stored_file_is_reused_by_reference(w):
    logo = _store(w, "logo-mark", SVG)
    r = client.post(f"/projects/{w['project']}/artifacts/{logo['artifact_id']}/branch", json={"branch_key": "logo-social"})
    assert r.status_code == 201, r.text
    copy = _entries(w)["logo-social"]
    assert copy["content_hash"] == logo["content_hash"] and copy["dependency_refs"] == [logo["artifact_id"]]
    assert client.get(f"/projects/{w['project']}/artifacts/{copy['artifact_id']}/content").content == SVG


def test_an_artifact_kept_outside_project_storage_is_listed_but_not_served(w):
    r = client.post(f"/projects/{w['project']}/artifacts", json={"artifact_key": "x", "artifact_type": "copy_variant", "content_text": "t"})
    _sql("UPDATE {t} SET content_location = ? WHERE artifact_id = ?", "agency_artifacts",
         ("exports/run-1/x.md", r.json()["artifact"]["artifact_id"]))
    _approve(w, r.json()["artifact"])
    assert _entries(w)["x"]["blocked_by"] == ["NOT_IN_PROJECT_STORAGE"]
    _approve(w, _store(w, "note", b"words", mime="text/plain", type_="copy_variant", subtype="note"))
    assert "10_content/note.txt" in _zip(_post(w, "package")).namelist()            # it does not hold back the rest
    assert _post(w, "materialize").json()["skipped"] == [{"artifact_key": "x", "reason": "NOT_IN_PROJECT_STORAGE"}]
    assert client.get(f"/projects/{w['project']}/artifacts/{r.json()['artifact']['artifact_id']}/content").status_code == 409
