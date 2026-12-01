"""D-005 (F-003): the trust audit chain is readable through the mounted runtime router, scoped to one project.

``GET /runtime/projects/{project_id}/trust/audit`` returns this project's audit checkpoints, the head hash and
whether the whole hash chain verifies. Checkpoints come from the real trust kernel (recovery-case operations),
never from fixtures written to the response.
"""

from __future__ import annotations

import json
import uuid
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from services.langgraph.agency.reliability.service import ZERO_HASH
from services.langgraph.app.main import app
from services.langgraph.app.runtime_support import trust_kernel
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.runs import create_run_record
from services.langgraph.tests._project_os_support import as_user

client = TestClient(app)
TENANT = "tenant-events-test"  # the suite's default local principal tenant


@pytest.fixture
def isolated_audit_db(tmp_path, monkeypatch):
    """A fresh SQLite database so this test is the only writer of the global audit chain.

    ``verify_audit_chain()`` (and so the endpoint's ``chain_valid``) is a property of the whole chain, not of
    one project, so chain-integrity assertions must not share a database with the rest of the suite, where other
    audit writers would make the global chain's validity non-deterministic. The endpoint resolves
    ``sqlite_db.DB_PATH`` per request, so repointing it here isolates every call the test makes.
    """
    from services.langgraph.persistence import sqlite_db

    monkeypatch.setattr(sqlite_db, "DB_PATH", str(tmp_path / f"audit_{uuid.uuid4().hex[:8]}.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("AMC_DATABASE_BACKEND", "sqlite")


def _project_with_audits() -> str:
    run_id, project_id = f"run-audit-{uuid4()}", f"proj-audit-{uuid4()}"
    create_run_record(run_id, TENANT, project_id, "branding_marketing_agency", "failed", {})
    kernel = trust_kernel()
    kernel.bind_project(tenant_id=TENANT, project_id=project_id)
    recovery = kernel.open_recovery_case(tenant_id=TENANT, project_id=project_id, operation_id=f"agency.resume:{run_id}",
                                         reason="EXECUTION_WITHOUT_OBSERVATION", execution_ref=run_id)
    resolved = client.post(f"/runtime/projects/{project_id}/trust/recovery/{recovery.recovery_id}/resolve",
                           json={"status": "RECONCILED", "run_id": run_id}, headers={"Idempotency-Key": str(uuid4())})
    assert resolved.status_code == 200, resolved.text
    return project_id


def test_the_audit_chain_of_one_project_is_returned_and_verifies(isolated_audit_db):
    project_id = _project_with_audits()
    _project_with_audits()  # another project's checkpoints must never appear in this one's read
    body = client.get(f"/runtime/projects/{project_id}/trust/audit").json()
    assert body["project_id"] == project_id and body["chain_valid"] is True
    assert body["checkpoint_count"] >= 1 and len(body["checkpoints"]) == body["checkpoint_count"]
    assert {(c["tenant_id"], c["project_id"]) for c in body["checkpoints"]} == {(TENANT, project_id)}
    assert body["head_hash"] == body["checkpoints"][-1]["checkpoint_hash"]
    assert "recovery_resolved" in {c["event_type"] for c in body["checkpoints"]}
    seqs = [c["seq"] for c in body["checkpoints"]]
    assert seqs == sorted(seqs)


def test_a_project_without_checkpoints_reads_as_empty_not_as_an_error():
    project_id = f"proj-audit-empty-{uuid4()}"
    body = client.get(f"/runtime/projects/{project_id}/trust/audit").json()
    assert body["checkpoint_count"] == 0 and body["checkpoints"] == [] and body["head_hash"] == ZERO_HASH


def test_limit_bounds_the_page_and_is_validated():
    project_id = _project_with_audits()
    one = client.get(f"/runtime/projects/{project_id}/trust/audit", params={"limit": 1}).json()
    assert len(one["checkpoints"]) == 1 and one["checkpoints"][0]["checkpoint_hash"] == one["head_hash"]
    assert client.get(f"/runtime/projects/{project_id}/trust/audit", params={"limit": 0}).status_code == 422
    assert client.get(f"/runtime/projects/{project_id}/trust/audit", params={"limit": 501}).status_code == 422


def test_another_tenant_cannot_read_the_audit(monkeypatch):
    project_id = _project_with_audits()
    as_user(monkeypatch, "mallory", role="admin", tenant="tenant-other-" + uuid4().hex[:6], projects="*")
    response = client.get(f"/runtime/projects/{project_id}/trust/audit")
    assert response.status_code == 403, response.text
    assert "checkpoints" not in response.text


def _payload(project_id: str) -> tuple[int, object]:
    with transaction() as db:
        row = db.execute(f"SELECT seq, payload FROM {table('audit_checkpoints')} WHERE project_id = ? ORDER BY seq LIMIT 1",
                         [project_id]).fetchone()
    return int(row["seq"]), row["payload"]


def _write_payload(seq: int, payload: object) -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('audit_checkpoints')} SET payload = ? WHERE seq = ?", [text, seq])


def test_a_tampered_persisted_checkpoint_makes_the_chain_invalid(isolated_audit_db):
    project_id = _project_with_audits()
    seq, original = _payload(project_id)
    tampered = json.loads(original) if isinstance(original, str) else dict(original)
    tampered["payload_hash"] = "f" * 64
    _write_payload(seq, tampered)
    try:
        assert client.get(f"/runtime/projects/{project_id}/trust/audit").json()["chain_valid"] is False
    finally:
        _write_payload(seq, original)
    assert client.get(f"/runtime/projects/{project_id}/trust/audit").json()["chain_valid"] is True
