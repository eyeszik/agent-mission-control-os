"""F-003: the trust audit chain is readable through the native, project-authorized runtime router.

The former ``reliability/api.py`` declared ``/trust/audit`` but was never mounted (now removed). The native ``/runtime/projects/{id}/trust``
routes already serve the snapshot, outbox and recovery, so the audit read joins them there, under the same
``authorize_project`` check, instead of mounting a second trust router.
"""

from __future__ import annotations

import json
from importlib import reload
from uuid import uuid4

from fastapi.testclient import TestClient


def _client(monkeypatch, tmp_path, project_id: str) -> TestClient:
    monkeypatch.setenv("AMC_AUTH_MODE", "local")
    monkeypatch.setenv("AMC_LOCAL_USER_ID", "local-user")
    monkeypatch.setenv("AMC_LOCAL_TENANT_ID", "tenant_1")
    monkeypatch.setenv("AMC_LOCAL_PROJECT_IDS", project_id)
    monkeypatch.setenv("AMC_DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("AMC_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.delenv("AMC_HMAC_SECRET", raising=False)
    # DB_PATH is read once at import, so the env var alone does not isolate this test; repoint the module, which
    # transaction() resolves at call time. The tamper test below must never touch a shared database.
    from services.langgraph.persistence import sqlite_db
    monkeypatch.setattr(sqlite_db, "DB_PATH", str(tmp_path / "audit.db"))
    from services.langgraph.app import main as main_module
    reload(main_module)
    return TestClient(main_module.app)


def _open_case(project_id: str, tenant_id: str = "tenant_1", n: int = 0) -> None:
    from services.langgraph.app.runtime_support import trust_kernel
    kernel = trust_kernel()
    kernel.bind_project(tenant_id=tenant_id, project_id=project_id)
    kernel.open_recovery_case(tenant_id=tenant_id, project_id=project_id, operation_id=f"op-{n}",
                              reason="EXECUTION_WITHOUT_OBSERVATION")


def test_the_audit_chain_of_an_authorized_project_is_complete_ordered_and_valid(monkeypatch, tmp_path):
    project_id, other = f"proj-audit-{uuid4()}", f"proj-audit-other-{uuid4()}"
    client = _client(monkeypatch, tmp_path, project_id)
    for n in range(10):  # more than the 8 the snapshot keeps
        _open_case(project_id, n=n)
    _open_case(other, tenant_id="tenant_2")
    body = client.get(f"/runtime/projects/{project_id}/trust/audit").json()
    assert (body["tenant_id"], body["project_id"], body["chain_valid"]) == ("tenant_1", project_id, True)
    assert len(body["checkpoints"]) == 10, "every checkpoint, not the snapshot's recent 8"
    assert len(client.get(f"/runtime/projects/{project_id}/trust").json()["recent_audit_events"]) == 8
    assert {c["event_type"] for c in body["checkpoints"]} == {"recovery_opened"}
    seqs = [c["seq"] for c in body["checkpoints"]]
    assert seqs == sorted(seqs)
    assert {(c["tenant_id"], c["project_id"]) for c in body["checkpoints"]} == {("tenant_1", project_id)}


def test_a_project_outside_the_principal_scope_is_refused(monkeypatch, tmp_path):
    project_id = f"proj-audit-{uuid4()}"
    client = _client(monkeypatch, tmp_path, project_id)
    foreign = f"proj-audit-foreign-{uuid4()}"
    _open_case(foreign, tenant_id="tenant_2")
    response = client.get(f"/runtime/projects/{foreign}/trust/audit")
    assert response.status_code in (403, 404), response.text
    assert "checkpoints" not in response.text


def test_a_tampered_checkpoint_makes_the_chain_invalid(monkeypatch, tmp_path):
    project_id = f"proj-audit-{uuid4()}"
    client = _client(monkeypatch, tmp_path, project_id)
    from services.langgraph.persistence import sqlite_db
    assert sqlite_db.DB_PATH == str(tmp_path / "audit.db"), "refuse to tamper with anything but this test's own file"
    _open_case(project_id)
    from services.langgraph.persistence.database import transaction, table
    with transaction(write=True) as db:
        row = db.execute(f"SELECT seq, payload FROM {table('audit_checkpoints')} ORDER BY seq DESC LIMIT 1").fetchone()
        payload = json.loads(row["payload"])
        payload["object_ref"] = "rewritten-after-the-fact"
        db.execute(f"UPDATE {table('audit_checkpoints')} SET payload = ? WHERE seq = ?", (json.dumps(payload), row["seq"]))
    assert client.get(f"/runtime/projects/{project_id}/trust/audit").json()["chain_valid"] is False
