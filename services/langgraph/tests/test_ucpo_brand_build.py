"""A08: a brand's own look survives the sandboxed build and real Chromium. FICTIONAL brand; NOT_RUN skips never pass."""
from __future__ import annotations

import pytest

from services.langgraph.agency.ucpo import service
from services.langgraph.agency.ucpo.sandbox import probe_isolation
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests.test_ucpo_brand_palette import _site, _with_master, world  # noqa: F401
from services.langgraph.tests.test_vnexus_master_production import GROUND, SHAPES, svg

pytestmark = pytest.mark.skipif(not probe_isolation().available, reason="NOT_RUN: sandbox isolation unavailable")


def test_a_brand_site_passes_real_browser_checks_with_its_own_colours_and_mark(world):  # noqa: F811
    w = world
    ref, values = _with_master(w, svg(GROUND + SHAPES).encode())
    body, _ = _site(w, values)
    tick = service.run_build_tick(body["site"]["job_id"])
    view = client.get(f"/ucpo/projects/{w['owner']}/sites/northline").json()
    failed = [c for c in (view["browser_qa"] or {}).get("checks", []) if c["result"] != "PASS"]
    assert view["browser_qa"]["status"] == "PASSED", failed
    assert tick.final_state == "WAITING_APPROVAL", tick
    marks = [c for c in view["browser_qa"]["checks"] if c["check"] == "brand_mark"]
    assert len(marks) == 7 and all(c["result"] == "PASS" for c in marks)
    assert view["coverage"]["coverage"] == 1.0
    as_user(w["mp"], "bob", role="reviewer", tenant=w["tenant"])
    decided = client.post(f"/approvals/{view['approval']['approval_id']}/decide", json={"decision": "approve"}, headers=headers())
    assert decided.status_code == 200, decided.text
    as_user(w["mp"], "alice", role="operator", tenant=w["tenant"])
    assert client.get(f"/ucpo/projects/{w['owner']}/sites/northline").json()["release"]["allowed"] is True

    from services.langgraph.persistence.projects import invalidate_project_artifacts

    invalidate_project_artifacts(project_id=w["owner"], artifact_ids=[ref], actor="alice", reason_ref="test",
                                 reason="fictional: mark withdrawn")
    after = client.get(f"/ucpo/projects/{w['owner']}/sites/northline").json()["release"]
    assert after["allowed"] is False and any("PROOF_STALE:image-brand-mark" in r for r in after["reasons"])
