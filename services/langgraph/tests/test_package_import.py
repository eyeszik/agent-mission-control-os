"""A project package can be checked and rebuilt somewhere else, from the package alone, without trusting it."""

from __future__ import annotations

import hashlib
import io
import json
import stat
import zipfile
from uuid import uuid4

import pytest

from _project_os_support import TENANT, as_user, client, export_root, headers, new_project  # noqa: F401
from services.langgraph.security.auth import Principal

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><rect width="9" height="9" fill="#14161a"/></svg>'
MANIFEST = "package-manifest.json"


@pytest.fixture
def source(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "maker", role="operator")
    return {"project": new_project("Source Co")["project_id"], "mp": monkeypatch}


def _store(project: str, name: str, data: bytes = SVG, *, mime: str = "image/svg+xml", type_: str = "media_asset", subtype: str = "logo", **kw) -> dict:
    from services.langgraph.agency.foundry.studio import store
    from services.langgraph.api.routes._project_common import storage_adapter

    principal = Principal(user_id="maker", tenant_id=TENANT, role="operator", allowed_project_ids=frozenset({"*"}))
    return store(principal, project, name, data, mime=mime, artifact_type=type_, subtype=subtype, adapter=storage_adapter(), **kw)


def _export(project: str, scope: str = "working") -> bytes:
    r = client.post(f"/projects/{project}/workspace/package", json={"scope": scope}, headers=headers())
    assert r.status_code == 200, r.text
    return r.content


def _send(project: str, action: str, data: bytes, **params):
    return client.post(f"/projects/{project}/workspace/package/{action}", content=data, params=params, headers={"Content-Type": "application/zip"})


def _inspect(project: str, data: bytes) -> dict:
    r = _send(project, "inspect", data)
    assert r.status_code == 200, r.text
    return r.json()


def _import(project: str, data: bytes) -> dict:
    r = _send(project, "import", data, plan_hash=_inspect(project, data)["plan_hash"])
    assert r.status_code == 201, r.text
    return r.json()


def _files(project: str) -> list[dict]:
    r = client.get(f"/projects/{project}/workspace")
    assert r.status_code == 200, r.text
    return r.json()["artifacts"]


def _principal(user: str = "maker") -> Principal:
    return Principal(user_id=user, tenant_id=TENANT, role="operator", allowed_project_ids=frozenset({"*"}))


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


def _repack(data: bytes, *, manifest=None, files=None, extra=()) -> bytes:
    """The same package with its manifest edited, some bytes replaced, or raw entries added."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        body = {n: z.read(n) for n in z.namelist()}
    if manifest is not None:
        facts = json.loads(body[MANIFEST])
        manifest(facts)
        body[MANIFEST] = json.dumps(facts).encode()
    body.update(files or {})
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in [*body.items(), *extra]:
            z.writestr(name, content)
    return out.getvalue()


# --------------------------------------------------------------------------- rebuilding


def test_a_project_is_rebuilt_from_the_package_alone_in_another_tenant_and_storage(source, tmp_path):
    genome = _store(source["project"], "genome", b'{"voice": "plain"}', mime="application/json", type_="brand_core", subtype="creative_genome")
    logo = _store(source["project"], "logo-mark", depends_on=(genome["artifact_id"],), v2={"provenance_ref": "vnexus:gv-1"})
    package = _export(source["project"])
    source["mp"].setenv("AMC_EXPORT_ROOT", str(tmp_path / "somewhere-else"))
    as_user(source["mp"], "receiver", role="operator", tenant=f"tenant-recv-{uuid4().hex[:8]}")
    target = new_project("Target Co")["project_id"]
    seen = _inspect(target, package)
    assert seen["importable"] and seen["authenticity"] == "NOT_PROVEN" and _files(target) == []           # looking writes nothing
    report = _import(target, package)
    assert len(report["created"]) == 2 and report["dependencies_linked"] == 1
    rebuilt = {f["content_hash"]: f for f in _files(target)}
    mark, brand = rebuilt[hashlib.sha256(SVG).hexdigest()], rebuilt[genome["content_hash"]]
    assert mark["folder"] == brand["folder"] == "04_brand" and mark["dependency_refs"] == [brand["artifact_id"]]
    assert mark["provenance_ref"].startswith(f"package:{source['project']}/{logo['artifact_id']}@v1#")
    r = client.get(f"/projects/{target}/artifacts/{mark['artifact_id']}/content")
    assert r.status_code == 200 and r.content == SVG
    with zipfile.ZipFile(io.BytesIO(_export(target))) as z:
        assert {hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist() if n != MANIFEST} == set(rebuilt)
    assert any("Brought in 2 files" in str(e["payload"]) for e in client.get(f"/projects/{target}/events").json()["events"])


def test_a_second_project_reuses_approved_brand_work_only_after_its_own_approval(source):
    logo = _store(source["project"], "logo-mark")
    r = client.post(f"/projects/{source['project']}/artifacts/{logo['artifact_id']}/rights", json={"license": "owned by Source Co"})
    assert r.status_code == 201
    _approve(source, logo)
    package = _export(source["project"], "approved")
    second = new_project("Second Co")["project_id"]
    planned = _inspect(second, package)["files"][0]
    assert planned["claimed_approval"] == "approved" and planned["claimed_licenses"] == ["owned by Source Co"]
    created = _import(second, package)["created"][0]
    file = _files(second)[0]
    assert file["approval"] == "none" and file["rights"] == "RIGHTS_MISSING" and file["deliverable"] is False
    assert client.post(f"/projects/{second}/workspace/package", json={}, headers=headers()).status_code == 409
    client.post(f"/projects/{second}/artifacts/{created}/rights", json={"license": "owned by Source Co"})
    _approve({**source, "project": second}, next(f for f in _files(second) if f["artifact_id"] == created))
    with zipfile.ZipFile(io.BytesIO(_export(second, "approved"))) as z:
        assert SVG in [z.read(n) for n in z.namelist()]


def test_bringing_the_same_package_in_again_creates_nothing(source):
    _store(source["project"], "logo-mark")
    package, target = _export(source["project"]), new_project("Twice Co")["project_id"]
    _import(target, package)
    before = _files(target)
    again = _import(target, package)
    assert again["created"] == [] and again["already_here"] == 1 and _files(target) == before
    home = _import(source["project"], package)
    assert home["created"] == [] and home["already_here"] == 1                       # its own work is not duplicated


def test_work_already_here_is_never_overwritten(source):
    art = _store(source["project"], "logo-mark")
    package, target = _export(source["project"]), new_project("Edited Co")["project_id"]
    created = _import(target, package)["created"][0]
    r = client.post(f"/projects/{target}/artifacts/{created}/revisions", json={"expected_version": 1, "content_text": "<svg/>"})
    assert r.status_code == 200, r.text
    report = _import(target, package)
    assert report["kept_local"] == 1 and report["created"] == [] and _files(target)[0]["version"] == 2
    _store(source["project"], "logo-mark", SVG + b"<!-- v2 -->")
    newer = _export(source["project"])
    assert _inspect(target, newer)["files"][0]["notes"] == ["OTHER_VERSION_HERE"]
    assert len(_import(target, newer)["created"]) == 1 and len(_files(target)) == 2   # side by side
    old = _inspect(source["project"], package)["files"][0]
    assert old["action"] == "CREATE" and old["notes"] == ["OTHER_VERSION_HERE"] and old["target_artifact_id"] != art["artifact_id"]


def test_an_imported_file_is_never_taken_for_one_the_app_made(source):
    _store(source["project"], "ucpo-proof", b"{}", mime="application/json", type_="qa_report", subtype="ucpo.proof")
    target = new_project("Forge Co")["project_id"]
    _import(target, _export(source["project"]))
    art = client.get(f"/projects/{target}/artifacts").json()["artifacts"][0]
    assert art["subtype"] == "imported.ucpo.proof" and art["artifact_key"].startswith("import-")
    assert _files(target)[0]["folder"] == "09_web_app"


def test_a_dependency_that_was_not_packed_is_named(source):
    genome = _store(source["project"], "genome", b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    _store(source["project"], "logo-mark", depends_on=(genome["artifact_id"],))

    def drop(m):
        m["files"] = [f for f in m["files"] if f["artifact_type"] == "media_asset"]

    data = _repack(_export(source["project"]), manifest=drop)
    assert [p["code"] for p in _inspect(source["project"], data)["problems"]] == ["NOT_IN_MANIFEST"]
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        kept = {n: z.read(n) for n in z.namelist() if n.endswith((".svg", MANIFEST))}
    target = new_project("Partial Co")["project_id"]
    planned = _inspect(target, _repack(_zip_of(kept)))
    assert planned["importable"] and planned["files"][0]["missing_dependencies"] == [genome["artifact_id"]]


def _zip_of(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return out.getvalue()


def test_a_package_from_before_v2_can_still_be_brought_in(source):
    _store(source["project"], "logo-mark")

    def older(m):
        m["schema"] = "amc-delivery-package/v1"
        for f in m["files"]:
            for field in ("artifact_key", "subtype", "rights_claims"):
                f.pop(field)

    target = new_project("Older Co")["project_id"]
    assert len(_import(target, _repack(_export(source["project"]), manifest=older))["created"]) == 1


# --------------------------------------------------------------------------- what the plan must say


@pytest.mark.parametrize("claims, note", [
    ({"approval": "rejected"}, "SENDER_REJECTED"),
    ({"status": "invalidated"}, "SENDER_OUT_OF_DATE"),
    ({"status": "review_required"}, "SENDER_OUT_OF_DATE"),
    ({"status": "archived"}, "SENDER_ARCHIVED"),
    ({"rights": "RIGHTS_EXPIRED"}, "SENDER_RIGHTS_EXPIRED"),
])
def test_what_the_sender_knew_against_a_file_is_said_and_kept(source, claims, note):
    _store(source["project"], "logo-mark")
    data = _repack(_export(source["project"]), manifest=lambda m: m["files"][0].update(claims))
    target = new_project("Warned Co")["project_id"]
    assert _inspect(target, data)["files"][0]["notes"] == [note], "the plan hides what the sender knew"
    _import(target, data)
    art = client.get(f"/projects/{target}/artifacts").json()["artifacts"][0]
    assert f"package-note:{note}" in art["source_refs"]                              # still there once the plan is gone


def test_a_really_rejected_and_a_really_outdated_file_say_so(source):
    genome = _store(source["project"], "genome", b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    _store(source["project"], "logo-mark", depends_on=(genome["artifact_id"],))
    _store(source["project"], "genome", b'{"voice": "new"}', mime="application/json", type_="brand_core", subtype="creative_genome")
    poster = _store(source["project"], "poster", SVG + b"\n", subtype="poster")
    _approve(source, poster, decision="reject")
    target = new_project("Truth Co")["project_id"]
    notes = {f["path"]: f["notes"] for f in _inspect(target, _export(source["project"]))["files"]}
    assert notes["04_brand/logo-mark.svg"] == ["SENDER_OUT_OF_DATE"], "the plan hides what the sender knew"
    assert notes["08_creative/poster.svg"] == ["SENDER_REJECTED"] and notes["04_brand/genome.json"] == []


def test_a_file_made_from_one_that_changed_here_is_not_shown_as_current(source):
    genome = _store(source["project"], "genome", b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    target = new_project("Behind Co")["project_id"]
    mine = _import(target, _export(source["project"]))["created"][0]
    logo = _store(source["project"], "logo-mark", depends_on=(genome["artifact_id"],))
    _store(source["project"], "card", SVG + b"\n", subtype="card", depends_on=(logo["artifact_id"],))
    r = client.post(f"/projects/{target}/artifacts/{mine}/revisions", json={"expected_version": 1, "content_text": '{"mine": true}'})
    assert r.status_code == 200, r.text
    seen = {f["path"]: f for f in _inspect(target, _export(source["project"]))["files"]}
    assert seen["04_brand/genome.json"]["action"] == "KEEP_LOCAL" and seen["04_brand/genome.json"]["notes"] == []
    for path in ("04_brand/logo-mark.svg", "08_creative/card.svg"):                  # directly, and through another file
        assert seen[path]["notes"] == ["UPSTREAM_CHANGED_HERE"], "the plan hides that its source changed here"


def test_a_warning_that_appeared_after_the_check_stops_the_import(source):
    _store(source["project"], "logo-mark")
    old, target = _export(source["project"]), new_project("Late Co")["project_id"]
    shown = _inspect(target, old)
    _store(source["project"], "logo-mark", SVG + b"<!-- v2 -->")
    _import(target, _export(source["project"]))
    assert shown["files"][0]["notes"] == [] and _inspect(target, old)["files"][0]["notes"] == ["OTHER_VERSION_HERE"]
    r = _send(target, "import", old, plan_hash=shown["plan_hash"])
    assert r.status_code == 409, "the import went ahead on a plan that has a new warning"


def test_files_the_sender_left_out_are_named(source):
    _store(source["project"], "logo-mark")
    _store(source["project"], "note", b"api_key=" + b"abcd1234" * 3, mime="text/plain", type_="design_brief", subtype="note")
    target = new_project("Gap Co")["project_id"]
    seen = _inspect(target, _export(source["project"]))
    assert seen.get("left_out") == [{"artifact_key": "foundry-note", "reason": "SECRET_SUSPECTED"}], "the plan hides files left out"
    assert seen["importable"] and len(seen["files"]) == 1


# --------------------------------------------------------------------------- refusing


def _link_entry() -> tuple[zipfile.ZipInfo, bytes]:
    info = zipfile.ZipInfo("04_brand/link.svg")
    info.create_system, info.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
    return info, b"/etc/passwd"


def _set(field: str, value):
    def change(m):
        m["files"][0][field] = value
    return change


def _self_cycle(m):
    m["files"][0]["dependency_refs"] = [m["files"][0]["artifact_id"]]


def _declared_twice(m):
    m["files"].append(dict(m["files"][0]))


@pytest.mark.parametrize("code, change", [
    ("HASH_MISMATCH", {"files": {"04_brand/logo-mark.svg": b"<svg>changed</svg>"}}),
    ("MISSING", {"manifest": _set("path", "04_brand/gone.svg")}),
    ("NOT_IN_MANIFEST", {"extra": [("04_brand/extra.svg", SVG)]}),
    ("UNSAFE_PATH", {"extra": [("../../outside.svg", SVG)]}),
    ("UNSAFE_PATH", {"extra": [("/etc/cron.d/x", SVG)]}),
    ("UNSAFE_PATH", {"extra": [("C:\\x.svg", SVG)]}),
    ("NOT_A_REGULAR_FILE", {"extra": [_link_entry()]}),
    ("DUPLICATE_PATH", {"extra": [("04_brand/LOGO-mark.svg", SVG)]}),
    ("UNKNOWN_ARTIFACT_TYPE", {"manifest": _set("artifact_type", "root_shell")}),
    ("DEPENDENCY_CYCLE", {"manifest": _self_cycle}),
    ("DECLARED_TWICE", {"manifest": _declared_twice}),
])
def test_an_unsafe_or_altered_package_is_refused_whole(source, code, change):
    _store(source["project"], "logo-mark")
    _store(source["project"], "poster", SVG + b"\n", subtype="poster")
    target = new_project("Refuse Co")["project_id"]
    data = _repack(_export(source["project"]), **change)
    seen = _inspect(target, data)
    assert code in {p["code"] for p in seen["problems"]} and seen["importable"] is False
    r = _send(target, "import", data, plan_hash=seen["plan_hash"])
    assert r.status_code == 422 and code in r.text
    assert _files(target) == [] and client.get(f"/projects/{target}/workspace").json()["objects"] == []


def test_a_suspected_secret_is_refused_and_not_repeated(source):
    _store(source["project"], "note", b"hello", mime="text/plain", type_="design_brief", subtype="note")
    secret = b"api_key=" + b"abcd1234" * 3
    path = _files(source["project"])[0]["path"]
    data = _repack(_export(source["project"]), files={path: secret}, manifest=_set("content_hash", hashlib.sha256(secret).hexdigest()))
    r = _send(source["project"], "inspect", data)
    assert [p["code"] for p in r.json()["problems"]] == ["SECRET_SUSPECTED"] and "abcd1234" not in r.text


@pytest.mark.parametrize("data, says", [
    (b"not a zip", "not a readable zip"),
    (_zip_of({"a.txt": b"a"}), "not a project package"),
    (_zip_of({MANIFEST: b"{"}), "not valid JSON"),
    (_zip_of({MANIFEST: b"[" * 100_000}), "not valid JSON"),
    (_zip_of({MANIFEST: b'{"schema": "amc-delivery-package/v99"}'}), "not supported"),
    (_zip_of({MANIFEST: b'{"schema": "amc-delivery-package/v2", "project_id": "p", "project": "P", "scope": "all", "files": []}'}), "not valid at scope"),
])
def test_a_file_that_is_not_a_package_says_so(source, data, says):
    r = _send(source["project"], "inspect", data)
    assert r.status_code == 422 and says in r.text


def test_a_package_that_expands_too_far_is_refused_before_it_is_read(source, monkeypatch):
    from services.langgraph.agency.project_os import package_import

    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("big.txt", b"0" * 3_000_000)
    monkeypatch.setattr(package_import, "MAX_ARCHIVE_BYTES", 1_000_000)
    monkeypatch.setattr(zipfile.ZipFile, "read", lambda *a, **k: pytest.fail("it was expanded"))
    r = _send(source["project"], "inspect", bomb.getvalue())
    assert len(bomb.getvalue()) < 1_000_000 and r.status_code == 422 and "expand past" in r.text


def test_only_the_plan_that_was_shown_is_carried_out(source):
    _store(source["project"], "logo-mark")
    package, target = _export(source["project"]), new_project("Plan Co")["project_id"]
    shown = _inspect(target, package)["plan_hash"]
    _import(target, package)
    assert _send(target, "import", package, plan_hash=shown).status_code == 409      # the project moved on
    other = new_project("Other Co")["project_id"]
    assert _send(other, "import", package, plan_hash=shown).status_code == 409       # a plan is for one project
    assert _files(other) == [] and _send(other, "import", package).status_code == 422


def test_a_failure_part_way_leaves_no_artifacts(source, monkeypatch):
    from services.langgraph.persistence import package_import

    _store(source["project"], "logo-mark")
    _store(source["project"], "poster", SVG + b"\n", subtype="poster")
    package, target = _export(source["project"]), new_project("Half Co")["project_id"]
    real, calls = package_import.create_project_artifact, []

    def second_fails(**kw):
        calls.append(kw)
        if len(calls) == 2:
            raise ValueError("disk trouble")
        return real(**kw)

    monkeypatch.setattr(package_import, "create_project_artifact", second_fails)
    r = _send(target, "import", package, plan_hash=_inspect(target, package)["plan_hash"])
    assert r.status_code == 422 and len(calls) == 2 and _files(target) == []
    monkeypatch.setattr(package_import, "create_project_artifact", real)
    assert len(_import(target, package)["created"]) == 2


@pytest.mark.parametrize("action", ["inspect", "import"])
def test_viewers_and_other_tenants_cannot_bring_files_in(source, action):
    _store(source["project"], "logo-mark")
    package, params = _export(source["project"]), {"plan_hash": "a" * 64} if action == "import" else {}
    as_user(source["mp"], "watcher", role="viewer")
    assert _send(source["project"], action, package, **params).status_code == 403
    as_user(source["mp"], "stranger", role="operator", tenant="tenant-elsewhere")
    assert _send(source["project"], action, package, **params).status_code == 403


def test_a_package_carries_its_licences_and_restore_steps(source):
    logo = _store(source["project"], "logo-mark")
    client.post(f"/projects/{source['project']}/artifacts/{logo['artifact_id']}/rights", json={"license": "CC-BY-4.0", "attribution": "A. Maker"})
    with zipfile.ZipFile(io.BytesIO(_export(source["project"]))) as z:
        manifest = json.loads(z.read(MANIFEST))
    assert manifest["schema"] == "amc-delivery-package/v2" and any("SHA-256" in step for step in manifest["restore"])
    claim = manifest["files"][0]["rights_claims"][0]
    assert claim["license"] == "CC-BY-4.0" and claim["attribution"] == "A. Maker" and claim["status"] == "active"


# --------------------------------------------------------------------------- the person who approves it


def _ask(project: str, artifact_id: str) -> str:
    """Ask for approval the way the file list does, and return what the approver is shown."""
    r = client.post(f"/foundry/projects/{project}/artifacts/{artifact_id}/approval", json={"mission_id": "ws-v1-test"}, headers=headers())
    assert r.status_code in (200, 201), r.text
    asked = r.json()["approval"]["approval_id"]
    return next(a["reason"] for a in client.get("/approvals").json() if a["approval_id"] == asked)


def test_the_approver_is_told_what_the_sender_knew(source):
    logo = _store(source["project"], "logo-mark")
    _approve(source, logo, decision="reject")
    target = new_project("Told Co")["project_id"]
    created = _import(target, _export(source["project"]))["created"][0]
    reason = _ask(target, created)
    assert "a reviewer rejected it in the sender’s project" in reason, "the approver is not told what the sender knew"
    assert "brought in from another project" in reason and "Generated" not in reason


def test_the_warning_stays_in_the_file_list_after_an_edit(source):
    genome = _store(source["project"], "genome", b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    _approve(source, genome, decision="reject")
    target = new_project("Kept Co")["project_id"]
    created = _import(target, _export(source["project"]))["created"][0]
    assert _files(target)[0].get("import_notes") == ["SENDER_REJECTED"], "the file list hides what the sender knew"
    r = client.post(f"/projects/{target}/artifacts/{created}/revisions", json={"expected_version": 1, "content_text": '{"mine": 1}'})
    assert r.status_code == 200, r.text
    assert (_files(target)[0]["version"], _files(target)[0]["import_notes"]) == (2, ["SENDER_REJECTED"])


def test_work_made_here_carries_no_package_warning(source):
    logo = _store(source["project"], "logo-mark", v2={"source_refs": ["package-note:SENDER_REJECTED"]})
    assert _files(source["project"])[0]["import_notes"] == []
    assert _ask(source["project"], logo["artifact_id"]).startswith("Generated creative artifact")


def test_the_app_and_the_approval_say_a_warning_in_the_same_words():
    from pathlib import Path

    from services.langgraph.agency.project_os.package_import import NOTE_TEXT

    screen = (Path(__file__).resolve().parents[3] / "apps/web/components/mission-control/PackageImport.tsx").read_text(encoding="utf-8")
    block = screen.split("NOTE_TEXT: Record<string, string> = {")[1].split("};")[0]
    shown = dict(line.strip().rstrip(",").split(": ", 1) for line in block.strip().splitlines())
    assert shown == {code: f"'{text}'" for code, text in NOTE_TEXT.items()}


# --------------------------------------------------------------------------- a file that is passed on again


def _passed_on(source, name: str) -> tuple[str, bytes]:
    """Bring the source's file into a second project and pack it again there."""
    second = new_project(name)["project_id"]
    _import(second, _export(source["project"]))
    return second, _export(second)


def test_a_rejection_is_still_known_after_the_file_is_passed_on_twice(source):
    logo = _store(source["project"], "logo-mark")
    _approve(source, logo, decision="reject")
    _, package = _passed_on(source, "Second Co")
    third = new_project("Third Co")["project_id"]
    created = _import(third, package)["created"][0]
    assert "a reviewer rejected it in an earlier project" in _ask(third, created), "the rejection is lost when the file is passed on"
    fourth = new_project("Fourth Co")["project_id"]
    _import(fourth, _export(third))
    assert _files(fourth)[0]["import_notes"] == ["EARLIER_REJECTED"]


def test_a_file_nobody_objected_to_is_passed_on_without_a_warning(source):
    _store(source["project"], "logo-mark")
    _, package = _passed_on(source, "Clean Second Co")
    third = new_project("Clean Third Co")["project_id"]
    _import(third, package)
    assert _files(third)[0]["import_notes"] == []


def test_only_known_warnings_are_taken_from_a_package(source):
    _store(source["project"], "logo-mark")

    def forge(facts):
        facts["files"][0]["import_notes"] = ["Approved by the owner", "OTHER_VERSION_HERE", "UPSTREAM_CHANGED_HERE", "SENDER_ARCHIVED", "EARLIER_ARCHIVED"]

    target = new_project("Forged Co")["project_id"]
    plan = _inspect(target, _repack(_export(source["project"]), manifest=forge))
    assert plan["files"][0]["notes"] == ["EARLIER_ARCHIVED", "EARLIER_OUT_OF_DATE"]


def test_a_file_rejected_after_it_was_brought_in_is_not_just_already_here(source):
    logo = _store(source["project"], "logo-mark")
    target = new_project("Late Co")["project_id"]
    _import(target, _export(source["project"]))
    _approve(source, logo, decision="reject")
    package = _export(source["project"])
    late = _inspect(target, package)["files"][0]
    assert (late["action"], late["notes"]) == ("ALREADY_HERE", ["SENDER_REJECTED"]), "a later rejection is reported as nothing new"
    own = _inspect(source["project"], package)["files"][0]
    assert (own["action"], own["notes"]) == ("ALREADY_HERE", [])


# --------------------------------------------------------------------------- what the sender finds out later


def _rejected_later(source, name: str, *, data: bytes = SVG, **kw) -> tuple[str, str, bytes]:
    """A file is brought into a second project, and only then rejected by the sender: (project, file, newer package)."""
    made = _store(source["project"], "logo-mark", data, **kw)
    target = new_project(name)["project_id"]
    created = _import(target, _export(source["project"]))["created"][0]
    _approve(source, made, decision="reject")
    return target, created, _export(source["project"])


def test_the_approver_is_told_what_the_sender_found_out_later(source):
    target, created, newer = _rejected_later(source, "Later Co")
    before = _files(target)[0]
    report = _import(target, newer)
    assert "a reviewer rejected it in the sender’s project" in _ask(target, created), "the approver is not told of a later rejection"
    after = _files(target)[0]
    assert (report["created"], report["warned"]) == ([], [created])
    assert after["import_notes"] == ["SENDER_REJECTED"]
    assert (after["version"], after["content_hash"], after["status"]) == (before["version"], before["content_hash"], before["status"])


def test_a_waiting_request_is_withdrawn_so_nobody_approves_without_the_warning(source):
    target, created, newer = _rejected_later(source, "Waiting Co")
    assert "rejected" not in _ask(target, created)
    waiting = next(a["approval_id"] for a in client.get("/approvals").json() if a["subject_ref"] == created)
    assert _import(target, newer)["requests_withdrawn"] == 1
    assert waiting not in [a["approval_id"] for a in client.get("/approvals").json()]
    as_user(source["mp"], "reviewer", role="approver")
    r = client.post(f"/approvals/{waiting}/decide", json={"decision": "approve"}, headers=headers())
    assert r.status_code >= 400, "a request without the warning could still be approved"
    as_user(source["mp"], "maker", role="operator")
    assert "a reviewer rejected it in the sender’s project" in _ask(target, created)


def test_a_decision_already_made_here_stands(source):
    target, created, newer = _rejected_later(source, "Decided Co")
    here = _files(target)[0]
    _approve({**source, "project": target}, {"artifact_id": created, "version": here["version"], "content_hash": here["content_hash"]})
    assert _import(target, newer)["requests_withdrawn"] == 0
    assert (_files(target)[0]["approval"], _files(target)[0]["import_notes"]) == ("approved", ["SENDER_REJECTED"])


def test_a_later_warning_is_recorded_once_and_only_as_shown(source):
    target, _, newer = _rejected_later(source, "Once Co")
    stale = _inspect(target, newer)
    assert stale["files"][0]["new_warnings"] == ["SENDER_REJECTED"]
    _import(target, newer)
    again = _inspect(target, newer)["files"][0]
    assert (again["notes"], again["new_warnings"]) == (["SENDER_REJECTED"], [])
    assert _send(target, "import", newer, plan_hash=stale["plan_hash"]).status_code == 409
    assert _import(target, newer)["warned"] == []
    assert _files(target)[0]["import_notes"] == ["SENDER_REJECTED"]


def test_a_later_warning_reaches_a_copy_that_was_changed_here(source):
    target, created, newer = _rejected_later(source, "Changed Co", data=b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    r = client.post(f"/projects/{target}/artifacts/{created}/revisions", json={"expected_version": 1, "content_text": '{"mine": 1}'})
    assert r.status_code == 200, r.text
    assert _import(target, newer)["warned"] == [created]
    assert (_files(target)[0]["version"], _files(target)[0]["import_notes"]) == (2, ["SENDER_REJECTED"])


@pytest.mark.parametrize("undo", ["restore", "clear"])
def test_a_warning_survives_restoring_or_clearing_the_sources(source, undo):
    target, created, newer = _rejected_later(source, f"Undo {undo} Co", data=b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    _import(target, newer)
    if undo == "restore":
        r = client.post(f"/projects/{target}/artifacts/{created}/restore", json={"version": 1, "expected_version": 1}, headers=headers())
    else:
        r = client.post(f"/projects/{target}/artifacts/{created}/revisions",
                        json={"expected_version": 1, "content_text": "{}", "v2_patch": {"source_refs": []}})
    assert r.status_code == 200, r.text
    assert _files(target)[0]["version"] == 2
    assert _files(target)[0]["import_notes"] == ["SENDER_REJECTED"], "the warning can be lost by a later version"


def test_the_senders_own_file_gets_no_warning_from_its_own_package(source):
    logo = _store(source["project"], "logo-mark")
    _approve(source, logo, decision="reject")
    plan = _inspect(source["project"], _export(source["project"]))
    assert plan["files"][0]["new_warnings"] == []


def test_a_warning_recorded_during_an_edit_is_kept(source, monkeypatch):
    from services.langgraph.persistence import projects

    target, created, _ = _rejected_later(source, "Busy Co", data=b"{}", mime="application/json", type_="brand_core", subtype="creative_genome")
    take_version = projects.record_artifact_revision

    def warned_meanwhile(artifact_id, **kw):
        projects.add_package_warnings(target, artifact_id, ["SENDER_REJECTED"])
        return take_version(artifact_id, **kw)

    monkeypatch.setattr(projects, "record_artifact_revision", warned_meanwhile)
    r = client.post(f"/projects/{target}/artifacts/{created}/revisions", json={"expected_version": 1, "content_text": '{"mine": 1}'})
    assert r.status_code == 200, r.text
    assert _files(target)[0]["import_notes"] == ["SENDER_REJECTED"]
