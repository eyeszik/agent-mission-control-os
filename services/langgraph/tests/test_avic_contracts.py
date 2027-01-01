"""AVIC Python/TypeScript parity: a fixture recorded from the real /avic routes parses with the Zod twins.

Regenerate with AMC_REGENERATE_FIXTURES=1 (needs local Chromium: the fixture is a real render).
packages/shared/tests/avic.test.ts parses the same fixture, so backend shape == fixture shape ==
what the frontend accepts.
"""

from __future__ import annotations

import json
import os
import re
import typing
from pathlib import Path
from uuid import uuid4

from services.langgraph.agency.avic.contracts import CapabilityState, Result
from services.langgraph.tests._project_os_support import as_user, client, export_root, headers, new_project  # noqa: F401
from services.langgraph.tests.test_avic_api import ASSET, BODY, NEEDS_BROWSER
from services.langgraph.tests.test_avic_observations import CRITERION, MET, WALL, model
from services.langgraph.tests.test_vnexus_contracts import _shape_matches, structure

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "packages" / "shared" / "tests" / "fixtures" / "avic.json"
SCHEMA_TS = ROOT / "packages" / "shared" / "src" / "schemas" / "avic.ts"


def _ts_enum(name: str) -> list[str]:
    match = re.search(rf"export const {name} = z\.enum\(\[(.*?)\]\)", SCHEMA_TS.read_text(encoding="utf-8"), re.DOTALL)
    assert match, name
    return re.findall(r"'([^']+)'", match.group(1))


def test_enums_match_the_python_contracts():
    from services.langgraph.agency.avic.capabilities import STATES

    assert _ts_enum("AvicCheckResultSchema") == [r.value for r in Result]
    assert set(_ts_enum("AvicCapabilityStateSchema")) == STATES
    assert set(_ts_enum("AvicProfileStateSchema")) == {s.value for s in CapabilityState}
    from services.langgraph.api.routes.avic import EditRequest

    from services.langgraph.agency.avic.preserve import Finding
    from services.langgraph.agency.avic.recipe import AXES

    assert _ts_enum("AvicAxisSchema") == list(AXES) and _ts_enum("AvicFindingSchema") == [f.value for f in Finding]
    assert _ts_enum("AvicEditOpSchema") == list(typing.get_args(EditRequest.model_fields["op"].annotation))


def capture_construction(base: str) -> dict:
    """The construction routes, on a project that already has one ordinary asset."""
    sample = json.loads((ROOT / "sample_frequency_request.json").read_text(encoding="utf-8"))
    assert client.post(base, json=sample, headers=headers()).status_code == 201
    asset = f"{base}/frequency"
    change = {"axis": "cycles", "value": 9, "base_svg_sha256": client.get(asset).json()["svg_sha256"]}

    def post(action: str, body: dict | None = None) -> dict:
        return client.post(f"{asset}/{action}", json=body or {}, headers=headers()).json()
    return {
        "change_preview": post("compare", {"axis": "cycles", "value": 9}),
        "adjust_rejected": post("adjust", {**change, "value": 6}),
        "adjust_response": post("adjust", {**change, "save_as": "frequency-9"}),
        "comparison": post("compare", {"other_asset_id": "frequency-9"}),
        "reconstruction": post("reconstruct"),
        "construction": client.get(f"{asset}/construction").json(),
        "no_construction": client.get(f"{base}/{ASSET}/construction").json(),
    }


def capture_notes(base: str, monkeypatch) -> dict:
    """A note on ``frequency``, checked on the alternative saved from it. The AI reviewer's model is a stand-in."""
    asset, other = f"{base}/frequency", f"{base}/frequency-9"
    proof = client.get(f"{asset}/notes").json()["proofs"][0]
    note = client.post(f"{asset}/notes", headers=headers(), json={
        "svg_version": proof["svg_version"], "preview_version": proof["preview_version"], "criterion": CRITERION,
        "element_id": "letter-4-q", "region": {"x": 1000, "y": 5000, "width": 2500, "height": 1200}, "viewing": WALL}).json()
    reviews = f"{asset}/notes/{note['note_id']}/reviews"
    version = client.get(f"{other}/notes").json()["proofs"][0]["svg_version"]
    opened = client.post(reviews, headers=headers(), json={"candidate_asset_id": "frequency-9", "svg_version": version}).json()
    model(monkeypatch, MET)
    decided = client.post(f"{reviews}/{opened['review']['review_id']}/ai-verdict", headers=headers()).json()
    loose = client.post(f"{asset}/notes", headers=headers(), json={
        "svg_version": proof["svg_version"], "preview_version": proof["preview_version"], "criterion": "The word reads at a glance.",
        "region": {"x": 0, "y": 0, "width": 9000, "height": 9000}}).json()
    asked = client.post(f"{asset}/notes/{loose['note_id']}/reviews", headers=headers(),
                        json={"candidate_asset_id": "frequency-9", "svg_version": version}).json()
    return {"note_without_size": loose, "note_size_question": asked, "note": note, "note_review": opened, "note_verdict": decided, "notes": client.get(f"{asset}/notes").json(),
            "no_notes": client.get(f"{base}/{ASSET}/notes").json()}


def capture(monkeypatch) -> dict:
    as_user(monkeypatch, "alice")
    project = new_project("AVIC fixture")["project_id"]
    base = f"/avic/projects/{project}/assets"
    compiled = client.post(base, json=BODY, headers=headers())
    assert compiled.status_code == 201, compiled.text
    view = client.get(f"{base}/{ASSET}").json()
    edit = {"op": "recolor", "args": {"object_id": "motif-ring-inner", "palette_key": "fog", "field": "stroke"},
            "base_svg_sha256": view["svg_sha256"]}
    edited = client.post(f"{base}/{ASSET}/edits", json=edit, headers=headers())
    conflict = client.post(f"{base}/{ASSET}/edits", json=edit, headers={"Idempotency-Key": str(uuid4())})
    # A render fault rejects the first edit, so the stale-base conflict never happens; show why.
    assert conflict.status_code == 409, (edited.status_code, edited.text[:600], conflict.text[:600])
    approval = client.post(f"{base}/{ASSET}/approval", headers=headers()).json()
    release = client.post(f"{base}/{ASSET}/release", json={"approval_id": approval["approval_id"]}, headers=headers()).json()
    return {
        "capabilities": client.get("/avic/capabilities").json(),
        "asset_list": client.get(base).json(),
        "compile_response": compiled.json(),
        "asset_view": view,
        "edit_response": edited.json(),
        "conflict": conflict.json(),
        "recompile_response": client.post(f"{base}/{ASSET}/recompile", headers=headers()).json(),
        "approval_response": approval,
        "release_response": release,
        "asset_view_after": client.get(f"{base}/{ASSET}").json(),
        **capture_construction(base),
        **capture_notes(base, monkeypatch),
    }


@NEEDS_BROWSER
def test_recorded_fixture_matches_live_responses(monkeypatch, export_root):  # noqa: F811
    live = capture(monkeypatch)
    text = json.dumps(live)
    assert "/tmp/" not in text and "/home/" not in text and "/root/" not in text
    if os.environ.get("AMC_REGENERATE_FIXTURES") == "1" or not FIXTURE.exists():
        FIXTURE.write_text(json.dumps(live, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert set(live) == set(recorded)
    assert _shape_matches(structure(live), structure(recorded)) == []
