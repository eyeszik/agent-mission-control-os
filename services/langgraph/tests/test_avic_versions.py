"""Constructions through the real /avic routes: adjust, compare, explain, reconstruct, package, approve.

One project is compiled once and shared, because every step is a real Chromium render of a 2400x3600 poster. Tests that
change something use their own asset. Without a renderer they skip as NOT_RUN; the unavailable-renderer test always runs.
"""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest

from services.langgraph.agency.avic import package, recipe, render, service, versions
from services.langgraph.agency.avic.contracts import CapabilityState
from services.langgraph.api.routes._project_common import storage_adapter
from services.langgraph.security.auth import Principal
from services.langgraph.tests._project_os_support import TENANT, as_user, client, headers, new_project
from services.langgraph.tests.test_avic_api import BODY, NEEDS_BROWSER

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = json.loads((ROOT / "sample_frequency_request.json").read_text())


class Studio:
    def __init__(self, project: str):
        self.project, self.base = project, f"/avic/projects/{project}/assets"

    def view(self, asset: str = "frequency") -> dict:
        return client.get(f"{self.base}/{asset}").json()

    def construction(self, asset: str = "frequency") -> dict:
        return client.get(f"{self.base}/{asset}/construction").json()["construction"]

    def post(self, asset: str, action: str, body: dict | None = None):
        return client.post(f"{self.base}/{asset}/{action}", json=body or {}, headers=headers())

    def adjust(self, asset: str, axis: str, value, **extra):
        body = {"axis": axis, "value": value, "base_svg_sha256": self.view(asset)["svg_sha256"], **extra}
        return self.post(asset, "adjust", body)


@pytest.fixture(scope="module")
def studio(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("AMC_EXPORT_ROOT", str(tmp_path_factory.mktemp("avic") / "exports"))
        mp.setenv("AMC_OBJECT_STORAGE_BACKEND", "local")
        as_user(mp, "alice")
        s = Studio(new_project("Signal and Silence")["project_id"])
        made = client.post(s.base, json=SAMPLE, headers=headers())
        assert made.status_code == 201 and made.json()["status"] == "EVALUATED", made.text
        for cycles in (9, 12):
            r = s.adjust("frequency", "cycles", cycles, save_as=f"frequency-{cycles}")
            assert r.status_code == 200 and r.json()["status"] == "EVALUATED", r.text
        yield s


@pytest.fixture(scope="module")
def rebuilt(studio):
    """Verified receipts for the base and the 9-cycle alternative."""
    receipts = {a: studio.post(a, "reconstruct").json() for a in ("frequency", "frequency-9")}
    return studio, receipts


@NEEDS_BROWSER
def test_base_and_two_alternatives_are_evaluated_from_their_bytes(studio):
    shas = set()
    for asset in ("frequency", "frequency-9", "frequency-12"):
        view = studio.view(asset)
        checks = {c["check"]: c["result"] for c in view["evaluation"]["checks"]}
        assert view["evaluation"]["passed"] and set(checks.values()) == {"PASS"}, checks
        assert {"render_dimensions", "nonblank", "exact_text.exact-copy", "construction.sampling_error", "construction.brief_values"} <= set(checks)
        assert view["consistency"] == {"consistent": True, "stale": []} and view["exact_text"] == ["FREQUENCY"]
        assert client.get(f"{studio.base}/{asset}/preview.png").content.startswith(b"\x89PNG")
        shas.add(view["svg_sha256"])
    assert len(shas) == 3


@NEEDS_BROWSER
def test_alternatives_record_their_parent_and_differ_only_as_declared(studio):
    base = studio.construction()
    assert base["parent"] == {"asset_id": None, "recipe_hash": None} and base["comparable"] == ["frequency-12", "frequency-9"]
    for cycles in (9, 12):
        child = studio.construction(f"frequency-{cycles}")
        assert child["parent"] == {"asset_id": "frequency", "recipe_hash": base["recipe_hash"]}
        assert child["brief_version"] == base["brief_version"] and child["approval_state"] == "NOT_REQUESTED"
        diff = studio.post("frequency", "compare", {"other_asset_id": f"frequency-{cycles}"}).json()
        assert diff["verdict"] == "CONTROLLED" and [d["parameter"] for d in diff["declared"]] == ["cycles"]
        assert diff["rendered"]["status"] == "MEASURED" and 0.05 < diff["rendered"]["changed_ratio"] < 0.6


@NEEDS_BROWSER
def test_same_brief_again_reuses_every_stored_stage(studio):
    before = studio.view()
    again = client.post(studio.base, json=SAMPLE, headers=headers()).json()
    assert {v["action"] for v in again["artifacts"].values()} == {"reused_unchanged"}
    assert studio.view()["svg_sha256"] == before["svg_sha256"]


@NEEDS_BROWSER
def test_region_inspection_resolves_to_the_brief(studio):
    c = studio.construction()
    letter = next(r for r in c["regions"] if r["region_id"] == "letter-1-f")
    assert {q["requirement_id"] for q in letter["requirements"]} >= {"R-TXT-0", "R-CON-0"}
    assert set(letter["checks"].values()) == {"PASS"} and letter["origin"] == "USER_REQUIREMENT"
    line = next(q for q in letter["requirements"] if q["requirement_id"] == "R-CON-0")["compact_line"]
    assert c["compact_prompt"].splitlines()[line - 1].startswith("[R-CON-0 ")
    by_name = {p["name"]: p for p in c["parameters"]}
    assert by_name["amplitude"]["fixed_by_brief"] and not by_name["band_ratio"]["fixed_by_brief"]
    assert by_name["cycles"]["choices"] == [6, 9, 12] and all(p["unit"] for p in c["parameters"])


@NEEDS_BROWSER
def test_refused_changes_store_nothing(studio):
    before = (studio.view(), client.get(studio.base).json())
    for axis, value, extra, why in [
        ("cycles", 6, {}, "already"), ("cycles", 8, {}, "one of"), ("amplitude", 60, {}, "BRIEF: amplitude is 60"),
        ("cycles", 9, {"save_as": "copy-9"}, "DUPLICATE"), ("band_ratio", 0.8, {"save_as": "frequency-9"}, "NAME_TAKEN"),
        ("band_ratio", 0.8, {"locked_axes": ["band_ratio"]}, "locked"), ("band_ratio", 0.99, {}, "less than"),
    ]:
        r = studio.adjust("frequency", axis, value, **extra)
        assert r.status_code == 200 and r.json()["status"] == "REJECTED", r.text
        assert any(why in reason for reason in r.json()["reasons"]), (axis, value, r.json()["reasons"])
    stale = studio.post("frequency", "adjust", {"axis": "cycles", "value": 9, "base_svg_sha256": "0" * 64})
    assert stale.status_code == 409 and stale.json()["detail"]["status"] == "CONFLICT"
    edit = {"op": "recolor", "args": {"object_id": "letter-1-f", "palette_key": "fog"}, "base_svg_sha256": before[0]["svg_sha256"]}
    assert studio.post("frequency", "edits", edit).json()["reasons"][0].startswith("CONSTRUCTED")
    assert (studio.view(), client.get(studio.base).json()) == before


@NEEDS_BROWSER
def test_a_change_can_be_looked_at_before_it_is_made(studio):
    before = client.get(studio.base).json()
    ok = studio.post("frequency", "compare", {"axis": "cycles", "value": 9}).json()
    assert ok["stored"] is False and ok["brief_departures"] == [] and ok["rendered"]["status"] == "NOT_RUN"
    assert studio.post("frequency", "compare", {"axis": "amplitude", "value": 60}).json()["brief_departures"] == [
        "amplitude is 60, the brief says 48"]
    for body in ({}, {"axis": "cycles"}, {"axis": "cycles", "value": 9, "other_asset_id": "frequency-9"}, {"axis": "title", "value": 1}):
        assert studio.post("frequency", "compare", body).status_code == 422, body
    assert client.get(studio.base).json() == before


@NEEDS_BROWSER
def test_reconstruction_is_independent_and_verified(rebuilt):
    _, receipts = rebuilt
    for receipt in receipts.values():
        assert receipt["status"] == "VERIFIED" and set(receipt["levels"].values()) == {"PASS"}
        assert receipt["svg_class"] == "BYTE_IDENTICAL" and receipt["preview_class"] in {"BYTE_IDENTICAL", "DETERMINISTIC_PIPELINE"}
        assert receipt["rendered"]["difference"] <= service.RENDER_TOLERANCE
        assert set(receipt["capsule"]) == {"format", "compiler_version", "brief", "brand", "recipe", "expected", "environment", "instructions"}


@NEEDS_BROWSER
def test_package_is_complete_verified_and_detects_every_change(rebuilt):
    studio, _ = rebuilt
    r = studio.post("frequency", "package", {"include": ["frequency-9"]})
    assert r.status_code == 200 and r.headers["x-amc-content-sha256"] == hashlib.sha256(r.content).hexdigest()
    assert package.verify(r.content, project_id=studio.project) == []
    assert studio.post("frequency", "package", {"include": ["frequency-9"]}).content == r.content
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        files = {n: z.read(n) for n in z.namelist()}
    manifest = json.loads(files[package.MANIFEST])
    rows = {f["path"]: f for f in manifest["files"]}
    assert hashlib.sha256(files["frequency-9/master.svg"]).hexdigest() == studio.view("frequency-9")["svg_sha256"]
    row = rows["frequency/master.svg"]
    assert row["project_id"] == studio.project and row["rights_status"] == "ORIGINAL_NO_REFERENCES" and row["requirement_refs"]
    assert "comparison/frequency__frequency-9.json" in files and r.headers["x-amc-content-sha256"] not in files[package.MANIFEST].decode()
    repacked = {k: v for k, v in files.items() if k != "frequency/preview.png"}
    assert package.verify(package.build_zip(repacked.items())) == ["MISSING frequency/preview.png"]
    altered = {**files, "frequency/recipe.json": files["frequency/recipe.json"] + b" "}
    assert package.verify(package.build_zip(altered.items())) == ["HASH_MISMATCH frequency/recipe.json"]


@NEEDS_BROWSER
def test_package_refuses_a_version_that_was_never_reconstructed(studio):
    r = studio.post("frequency-12", "package")
    assert r.status_code == 409 and r.json()["detail"] == "The package is not complete. frequency-12: MISSING reconstruction.json"


@NEEDS_BROWSER
def test_another_projects_construction_cannot_be_compared_or_packed(studio, monkeypatch):
    other = Studio(new_project("Someone else")["project_id"])
    assert other.post("frequency", "compare", {"other_asset_id": "frequency-9"}).status_code == 404
    as_user(monkeypatch, "victor", role="viewer", tenant=TENANT)
    assert studio.construction()["recipe_hash"]
    for action, body in [("adjust", {"axis": "cycles", "value": 9, "base_svg_sha256": "0" * 64}), ("reconstruct", {}), ("package", {}),
                         ("compare", {"other_asset_id": "frequency-9"})]:
        assert studio.post("frequency", action, body).status_code == 403, action


@NEEDS_BROWSER
def test_a_new_version_inherits_neither_approval_nor_receipt(studio, monkeypatch):
    made = studio.adjust("frequency", "band_ratio", 0.72, save_as="weight")
    assert made.json()["status"] == "EVALUATED", made.text
    opened = studio.post("weight", "approval").json()
    as_user(monkeypatch, "bob", role="approver")
    assert client.post(f"/approvals/{opened['approval_id']}/decide", json={"decision": "approve"}, headers=headers()).status_code == 200
    as_user(monkeypatch, "alice")
    assert studio.construction("weight")["approval_state"] == "APPROVED"
    assert studio.post("weight", "reconstruct").json()["status"] == "VERIFIED"
    changed = studio.adjust("weight", "band_ratio", 0.68).json()
    assert changed["status"] == "EVALUATED" and changed["artifacts"]["svg"]["version"] == 2
    after = studio.construction("weight")
    assert after["approval_state"] == "NOT_REQUESTED" and after["reconstruction"] is None and after["parent"]["asset_id"] is None
    assert "NOT_RECONSTRUCTED" in studio.post("weight", "package").json()["detail"]
    blocked = studio.post("weight", "release", {"approval_id": opened["approval_id"]}).json()
    assert blocked["status"] == "BLOCKED"


@NEEDS_BROWSER
def test_an_interrupted_change_is_detected_blocked_and_recovered_from_the_recipe(studio):
    assert studio.adjust("frequency", "band_ratio", 0.82, save_as="crash").json()["status"] == "EVALUATED"
    adapter = storage_adapter()
    stored = service.stored_recipe(studio.project, "crash", adapter)
    child = recipe.mutate(stored, "band_ratio", 0.84)
    alice = Principal(user_id="alice", tenant_id=TENANT, role="admin", allowed_project_ids=frozenset({studio.project}))
    service._put(alice, studio.project, "crash", "recipe", service._json(child.model_dump(mode="json")), adapter=adapter)
    assert studio.view("crash")["consistency"] == {"consistent": False, "stale": ["scene", "svg", "evaluation", "preview", "provenance"]}
    assert studio.post("crash", "approval").json()["status"] == "BLOCKED"
    assert studio.post("crash", "reconstruct").json()["status"] == "FAILED"
    assert client.post(f"{studio.base}/crash/recompile", headers=headers()).json()["status"] == "EVALUATED"
    assert studio.view("crash")["consistency"]["consistent"]
    assert studio.post("crash", "reconstruct").json()["status"] == "VERIFIED"


def _interrupt_after_the_recipe(studio, asset: str, value: float) -> recipe.ConstructionRecipe:
    """Leave ``asset`` as a crash does: the new recipe is stored, nothing derived from it is."""
    adapter = storage_adapter()
    child = recipe.mutate(service.stored_recipe(studio.project, asset, adapter), "band_ratio", value)
    alice = Principal(user_id="alice", tenant_id=TENANT, role="admin", allowed_project_ids=frozenset({studio.project}))
    service._put(alice, studio.project, asset, "recipe", service._json(child.model_dump(mode="json")), adapter=adapter)
    return child


@NEEDS_BROWSER
def test_a_recovered_asset_names_its_current_recipe_in_its_history_and_its_package(studio):
    assert studio.adjust("frequency", "band_ratio", 0.86, save_as="history").json()["status"] == "EVALUATED"
    child = _interrupt_after_the_recipe(studio, "history", 0.88)
    assert client.post(f"{studio.base}/history/recompile", headers=headers()).json()["status"] == "EVALUATED"
    adapter = storage_adapter()
    history = json.loads(versions._bytes(studio.project, "history", "provenance", adapter))
    assert history["construction"]["construction_hash"] == child.construction_hash, "the history names a recipe that is no longer stored"
    assert history["construction"]["recipe_hash"] == child.recipe_hash
    for stage in ("intent", "brand", "references", "recipe", "mapping", "scene", "svg", "preview", "evaluation"):
        assert history["files"][stage]["sha256"] == hashlib.sha256(versions._bytes(studio.project, "history", stage, adapter)).hexdigest(), stage
    assert studio.post("history", "reconstruct").json()["status"] == "VERIFIED"
    package_ = studio.post("history", "package")
    assert package_.status_code == 200, package_.text
    listed = json.loads(zipfile.ZipFile(io.BytesIO(package_.content)).read("export-manifest.json"))
    assert child.construction_hash in json.dumps(listed) and package.verify(package_.content) == []


@NEEDS_BROWSER
def test_a_history_or_mapping_of_another_version_is_stale_and_recompile_repairs_it(studio):
    adapter = storage_adapter()
    alice = Principal(user_id="alice", tenant_id=TENANT, role="admin", allowed_project_ids=frozenset({studio.project}))
    assert studio.adjust("frequency", "band_ratio", 0.62, save_as="mixed").json()["status"] == "EVALUATED"
    for stage, change in (("provenance", lambda d: d["construction"].update(recipe_hash="0" * 64)), ("mapping", lambda d: d.update(brief_version="0" * 64))):
        good = versions._bytes(studio.project, "mixed", stage, adapter)
        doc = json.loads(good)
        change(doc)
        service._put(alice, studio.project, "mixed", stage, service._json(doc), adapter=adapter)
        assert studio.view("mixed")["consistency"] == {"consistent": False, "stale": [stage]}, "a record of another version passed as current"
        assert client.post(f"{studio.base}/mixed/recompile", headers=headers()).json()["status"] == "EVALUATED"
        assert studio.view("mixed")["consistency"]["consistent"]
        assert json.loads(versions._bytes(studio.project, "mixed", "mapping", adapter))["brief_version"] == studio.construction("mixed")["brief_version"]


@NEEDS_BROWSER
@pytest.mark.parametrize("before", ["present", "missing"])
def test_a_recovery_that_loses_a_race_leaves_the_winners_mapping_alone(studio, monkeypatch, before):
    """Another compile stores a mapping while this recovery renders. The recovery must write nothing over it."""
    asset, value = f"race-{before}", 0.64 if before == "present" else 0.74  # weights no other test here stores
    assert studio.adjust("frequency", "band_ratio", value, save_as=asset).json()["status"] == "EVALUATED"
    _interrupt_after_the_recipe(studio, asset, value + 0.01)
    adapter = storage_adapter()
    alice = Principal(user_id="alice", tenant_id=TENANT, role="admin", allowed_project_ids=frozenset({studio.project}))
    winner = service._json({**json.loads(versions._bytes(studio.project, asset, "mapping", adapter)), "brief_version": "f" * 64})
    scene, produce, read = versions._bytes(studio.project, asset, "scene", adapter), service._produce, service.observe

    def other_compile_finishes(*args, **kwargs):
        made = produce(*args, **kwargs)
        monkeypatch.setattr(service, "observe", read)
        service._put(alice, studio.project, asset, "mapping", winner, adapter=adapter)
        return made

    def no_mapping_yet(artifact_id, *args, **kwargs):
        if artifact_id == service._artifact_id(studio.project, asset, "mapping"):
            raise LookupError(artifact_id)
        return read(artifact_id, *args, **kwargs)
    monkeypatch.setattr(service, "_produce", other_compile_finishes)
    if before == "missing":
        monkeypatch.setattr(service, "observe", no_mapping_yet)
    out = client.post(f"{studio.base}/{asset}/recompile", headers=headers())
    assert versions._bytes(studio.project, asset, "mapping", adapter) == winner, "a losing recovery replaced the winner's mapping"
    assert out.status_code == 409 and out.json()["detail"]["status"] == "CONFLICT"
    assert versions._bytes(studio.project, asset, "scene", adapter) == scene


@NEEDS_BROWSER
def test_a_poster_saved_with_host_text_stays_usable_and_a_new_compile_outlines_it(studio, tmp_path):
    adapter = storage_adapter()
    alice = Principal(user_id="alice", tenant_id=TENANT, role="admin", allowed_project_ids=frozenset({studio.project}))
    doc = service.stored_recipe(studio.project, "frequency", adapter).model_dump()
    doc["construction"] |= {"operator_sequence": recipe.HOST_TEXT_SEQUENCE}
    doc["construction"]["parameters"]["band_ratio"] = 0.58           # a weight no other test here stores
    old = recipe.ConstructionRecipe.model_validate(doc)
    made = service.compile_asset(alice, studio.project, service.stored_requirement(studio.project, "frequency", adapter),
                                 brand=service._load(studio.project, "frequency", adapter)[1], style_profile=recipe.PROFILE_ID, adapter=adapter, work_dir=tmp_path,
                                 recipe=old, asset_id="saved-before")
    assert made["status"] == "EVALUATED", made.get("reasons")
    before = studio.view("saved-before")["svg_sha256"]
    steps = [o["operator_id"] for o in studio.construction("saved-before")["operators"]]
    assert "text.outline" not in steps and "text.outline" in [o["operator_id"] for o in studio.construction()["operators"]]
    assert studio.post("saved-before", "recompile").status_code == 200 and studio.view("saved-before")["svg_sha256"] == before
    receipt = studio.post("saved-before", "reconstruct").json()
    assert receipt["status"] == "VERIFIED" and "not embedded" in receipt["capsule"]["environment"]["text_font"]
    assert studio.adjust("saved-before", "band_ratio", 0.59).json()["status"] == "EVALUATED"
    assert not service.stored_recipe(studio.project, "saved-before", adapter).outlined_text


@NEEDS_BROWSER
def test_another_style_cannot_take_the_name_of_a_construction(studio):
    before = studio.view("frequency-12")
    body = {**BODY, "requirement": {**BODY["requirement"], "asset_id": "frequency-12"}}
    out = client.post(studio.base, json=body, headers=headers()).json()
    assert out["status"] == "REJECTED", "a different brief replaced a construction and left it unreadable"
    assert out["reasons"] == ["NAME_TAKEN: 'frequency-12' is built from a recipe; use another name for a different style"]
    assert studio.view("frequency-12") == before and studio.construction("frequency-12")["parameters"]


@NEEDS_BROWSER
def test_compiling_the_original_brief_again_recovers_an_asset_that_lost_its_own_brief(studio):
    """What the older version left behind: the recipe of one brief under the intent of another."""
    brief = {**SAMPLE, "requirement": {**SAMPLE["requirement"], "asset_id": "lost-brief"}}
    assert client.post(studio.base, json=brief, headers=headers()).json()["status"] == "EVALUATED"
    adapter = storage_adapter()
    alice = Principal(user_id="alice", tenant_id=TENANT, role="admin", allowed_project_ids=frozenset({studio.project}))
    doc = json.loads(versions._bytes(studio.project, "lost-brief", "intent", adapter))
    doc["intent"] = service.compile_intent(service.AssetRequirement.model_validate(BODY["requirement"]),
                                           style_profile=BODY["style_profile"]).model_dump(mode="json")
    service._put(alice, studio.project, "lost-brief", "intent", service._json(doc), adapter=adapter)
    assert client.get(f"{studio.base}/lost-brief").status_code == 422
    assert client.post(studio.base, json=brief, headers=headers()).json()["status"] == "EVALUATED"
    assert studio.view("lost-brief")["consistency"]["consistent"]


def _never_finishes(cmd, **_kwargs):
    raise subprocess.TimeoutExpired(cmd, 1)


def _killed(cmd, **_kwargs):
    return subprocess.CompletedProcess(cmd, -9, "", "")


@NEEDS_BROWSER
@pytest.mark.parametrize("ends", [_never_finishes, _killed])
def test_a_rebuild_that_never_answers_keeps_the_verified_receipt(rebuilt, monkeypatch, ends):
    studio, receipts = rebuilt
    with monkeypatch.context() as m:
        m.setattr(versions.subprocess, "run", ends)
        receipt = studio.post("frequency-9", "reconstruct").json()
    assert receipt["status"] == "BLOCKED", "a rebuild that never answered was recorded as a difference"
    assert receipt["levels"] == {"R1_stored_bytes": "PASS", "R2_stored_scene": "PASS", "R3_recipe_only": "NOT_RUN"}
    assert receipt["svg_class"] == receipt["preview_class"] == "UNVERIFIED"
    assert studio.construction("frequency-9")["reconstruction"] == receipts["frequency-9"]
    assert studio.post("frequency-9", "package").status_code == 200


@NEEDS_BROWSER
def test_a_rebuild_that_refuses_the_recipe_is_still_a_failure(studio, monkeypatch):
    assert studio.adjust("frequency", "band_ratio", 0.66, save_as="refused").json()["status"] == "EVALUATED"
    monkeypatch.setattr(versions.subprocess, "run", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 2, '{"refused": "other recipe"}\n', ""))
    receipt = studio.post("refused", "reconstruct").json()
    assert receipt["status"] == "FAILED" and receipt["levels"]["R3_recipe_only"] == "FAIL"


@NEEDS_BROWSER
def test_a_lost_renderer_never_verifies_a_reconstruction(studio, monkeypatch):
    monkeypatch.setattr(render, "renderer_state", lambda: (CapabilityState.BLOCKED, ["chromium missing"], None))
    receipt = studio.post("frequency-12", "reconstruct").json()
    assert receipt["status"] == "BLOCKED" and receipt["preview_class"] == "UNVERIFIED" and set(receipt["levels"].values()) == {"PASS"}
    assert "PROVISIONAL" not in str(studio.post("frequency-12", "package").json()) and studio.post("frequency-12", "package").status_code == 409


def test_without_a_renderer_a_construction_is_blocked_and_not_stored(monkeypatch, tmp_path):
    monkeypatch.setenv("AMC_EXPORT_ROOT", str(tmp_path / "exports"))
    monkeypatch.setattr(render, "renderer_state", lambda: (CapabilityState.BLOCKED, ["chromium missing"], None))
    as_user(monkeypatch, "alice")
    s = Studio(new_project("No renderer")["project_id"])
    r = client.post(s.base, json=SAMPLE, headers={"Idempotency-Key": str(uuid4())})
    assert r.json()["status"] == "BLOCKED" and "RENDER_BLOCKED:chromium missing" in r.json()["reasons"]
    assert client.get(s.base).json() == {"assets": []}


def test_the_construction_modules_add_no_store_or_approval_path():
    source = "".join(Path(m.__file__).read_text() for m in (versions, package, recipe))
    assert "INSERT " not in source and "CREATE TABLE" not in source and "open_artifact_approval" not in source


@NEEDS_BROWSER
def test_drawings_are_rendered_without_the_gpu_rasterizer(tmp_path):
    """Chromium's software GPU drew about one poster in twenty with different edge pixels, so an unchanged drawing could
    be reported as not rebuilt."""
    from services.langgraph.agency.visual.browser import rasterize_svg

    drawing = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><path d="M0 0L8 3L0 8Z"/></svg>'
    run = rasterize_svg(drawing, width=64, height=64, out_dir=tmp_path)
    assert run["status"] == "PASSED", run["findings"]
    assert "--disable-gpu-rasterization" in run["result"].get("launch_args", []), "GPU rasterization makes renders unrepeatable"


@NEEDS_BROWSER
def test_a_busy_renderer_does_not_replace_a_verified_receipt(studio, monkeypatch):
    preview = client.get(f"{studio.base}/frequency-12/preview.png").content
    outcome = {"status": "PASSED", "png": preview, "renderer_version": "stored preview", "render_ms": 1, "findings": []}
    monkeypatch.setattr(render, "render", lambda *_a, **_k: outcome)
    assert studio.post("frequency-12", "reconstruct").json()["status"] == "VERIFIED"
    monkeypatch.setattr(render, "render", lambda *_a, **_k: {**outcome, "status": "BLOCKED", "png": None, "findings": ["RENDER_CAPACITY"]})
    assert studio.post("frequency-12", "reconstruct").json()["status"] == "BLOCKED"
    kept = studio.construction("frequency-12")["reconstruction"]["status"]
    assert kept == "VERIFIED", f"the verified receipt was replaced by {kept}"
