"""GET /operations/recovery: a read-only, tenant-scoped view of what needs recovery attention.

It reports observed state from the existing stores (worker queue, durable runtime, intents, outbox, approvals)
and never changes it. A listed item is "needs attention", not "verified recoverable".
The response is recorded in packages/shared/tests/fixtures/operations-recovery.json (regenerate with
AMC_REGENERATE_FIXTURES=1); packages/shared/tests/recovery.test.ts parses it with the Zod twin.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from services.langgraph.api.routes.operations import RECOVERY_ACTIONS, RecoveryKind
from services.langgraph.app.main import app
from services.langgraph.persistence.approvals import create_approval_request
from services.langgraph.persistence.database import json_param, table, transaction
from services.langgraph.persistence.durable_runs import create_job
from services.langgraph.persistence.jobs import enqueue_job
from services.langgraph.persistence.operations import RECOVERY_SOURCES
from services.langgraph.persistence.runs import create_run_record
from services.langgraph.tests.test_vnexus_contracts import _shape_matches, structure

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "packages/shared/tests/fixtures/operations-recovery.json"
SCHEMA_TS = ROOT / "packages/shared/src/schemas/recovery.ts"
KINDS = list(RECOVERY_ACTIONS)
client = TestClient(app)


@pytest.fixture
def tenant(monkeypatch):
    tenant_id = f"tenant-recovery-{uuid4().hex[:8]}"
    monkeypatch.setenv("AMC_LOCAL_TENANT_ID", tenant_id)
    monkeypatch.setenv("AMC_LOCAL_PROJECT_IDS", "*")
    return tenant_id


def _stamp(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _queue_job(tenant_id: str, project_id: str, status: str, lease_seconds: float | None) -> str:
    job = enqueue_job("agency.create", tenant_id, project_id, {"run_id": f"run-{uuid4().hex[:8]}"})
    lease = _stamp(lease_seconds) if lease_seconds is not None else None
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('amc_jobs')} SET status = ?, lease_expires_at = ? WHERE job_id = ?",
                   (status, lease, job["job_id"]))
    return job["job_id"]


def _durable_job(tenant_id: str, project_id: str, state: str, lease_seconds: float | None) -> str:
    job = create_job(tenant_id=tenant_id, project_id=project_id, kind="test.recovery", spec={}, spec_hash="h" * 64,
                     requested_by="test-operator", due_at=datetime.now(timezone.utc))
    lease = _stamp(lease_seconds) if lease_seconds is not None else None
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('durable_jobs')} SET state = ?, lease_expires_at = ? WHERE job_id = ?",
                   (state, lease, job["job_id"]))
    return job["job_id"]


def _unconfirmed_intent(tenant_id: str, project_id: str, job_id: str) -> str:
    key = f"intent-{uuid4().hex[:10]}"
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('durable_intents')} (idempotency_key, job_id, tenant_id, project_id, logical_tick, "
            "operation, target, input_hash, contract_version, retry_class, pre_image, status, fencing_token, receipt, "
            "created_at) VALUES (?, ?, ?, ?, 1, 'provider.call', 'provider', ?, 'v1', 'NON_RETRYABLE', ?, "
            "'UNCONFIRMED', 1, ?, ?)",
            (key, job_id, tenant_id, project_id, "i" * 64, json_param({}), json_param({}), _stamp(0)))
    return key


def _pending_approval(tenant_id: str, project_id: str) -> str:
    run_id = f"run-{uuid4().hex[:10]}"
    create_run_record(run_id, tenant_id, project_id, "agency", "awaiting_approval", {})
    return create_approval_request(run_id, tenant_id, project_id, "release review", 0.5)["approval_id"]


def _seed(tenant_id: str, project_id: str) -> dict[str, str]:
    durable = _durable_job(tenant_id, project_id, "RUNNING", -60)
    return {
        "interrupted_jobs": _queue_job(tenant_id, project_id, "running", -60),
        "dead_letter_jobs": _queue_job(tenant_id, project_id, "dead_letter", None),
        "interrupted_durable_jobs": durable,
        "stuck_durable_jobs": _durable_job(tenant_id, project_id, "BLOCKED_PROVIDER", None),
        "unconfirmed_intents": _unconfirmed_intent(tenant_id, project_id, durable),
        "pending_approvals": _pending_approval(tenant_id, project_id),
    }


def _signals(body: dict) -> dict[str, dict]:
    return {s["kind"]: s for s in body["signals"]}


def test_an_empty_tenant_reports_every_signal_at_zero(tenant):
    response = client.get("/operations/recovery")
    assert response.status_code == 200
    body = response.json()
    assert [s["kind"] for s in body["signals"]] == KINDS
    assert all(s["count"] == 0 and s["items"] == [] for s in body["signals"])
    assert body["attention_required"] is False and body["evidence"] == "OBSERVED_STATE_ONLY"
    assert body["tenant_id"] == tenant


def test_each_recovery_condition_is_reported_once_with_its_action(tenant):
    project = f"proj-recovery-{uuid4().hex[:8]}"
    seeded = _seed(tenant, project)
    signals = _signals(client.get("/operations/recovery").json())
    for kind, ref in seeded.items():
        assert signals[kind]["count"] == 1, kind
        assert signals[kind]["items"][0]["ref"] == ref and signals[kind]["items"][0]["project_id"] == project
        assert signals[kind]["action"] == RECOVERY_ACTIONS[kind]
    assert signals["failed_outbox"]["count"] == 0


def test_a_live_lease_is_not_reported_as_interrupted(tenant):
    project = f"proj-recovery-{uuid4().hex[:8]}"
    _queue_job(tenant, project, "running", 300)
    _durable_job(tenant, project, "RUNNING", 300)
    signals = _signals(client.get("/operations/recovery").json())
    assert signals["interrupted_jobs"]["count"] == 0 and signals["interrupted_durable_jobs"]["count"] == 0


def test_reading_recovery_state_changes_nothing(tenant):
    project = f"proj-recovery-{uuid4().hex[:8]}"
    job_id = _queue_job(tenant, project, "running", -60)
    client.get("/operations/recovery")
    with transaction() as db:
        row = db.execute(f"SELECT status, claim_token FROM {table('amc_jobs')} WHERE job_id = ?", (job_id,)).fetchone()
    assert row["status"] == "running" and row["claim_token"] is None


def test_another_tenants_state_is_never_visible(tenant, monkeypatch):
    _seed(tenant, f"proj-recovery-{uuid4().hex[:8]}")
    monkeypatch.setenv("AMC_LOCAL_TENANT_ID", f"tenant-other-{uuid4().hex[:8]}")
    body = client.get("/operations/recovery").json()
    assert body["attention_required"] is False


def test_a_project_scoped_principal_sees_only_its_projects(tenant, monkeypatch):
    mine, other = f"proj-mine-{uuid4().hex[:8]}", f"proj-other-{uuid4().hex[:8]}"
    _pending_approval(tenant, mine)
    _pending_approval(tenant, other)
    monkeypatch.setenv("AMC_LOCAL_PROJECT_IDS", mine)
    signals = _signals(client.get("/operations/recovery").json())
    assert [i["project_id"] for i in signals["pending_approvals"]["items"]] == [mine]
    assert client.get("/operations/recovery", params={"project_id": other}).status_code == 403
    scoped = client.get("/operations/recovery", params={"project_id": mine}).json()
    assert scoped["project_id"] == mine and _signals(scoped)["pending_approvals"]["count"] == 1


def test_the_zod_kind_vocabulary_matches_python():
    match = re.search(r"export const OperationsRecoveryKindSchema = z\.enum\(\[(.*?)\]\)", SCHEMA_TS.read_text(encoding="utf-8"),
                      re.DOTALL)
    assert match and re.findall(r"'([^']+)'", match.group(1)) == KINDS
    assert list(RecoveryKind.__args__) == KINDS == [*RECOVERY_SOURCES, "unresolved_actions"]


def test_recorded_fixture_matches_the_live_response(tenant):
    _seed(tenant, f"proj-recovery-{uuid4().hex[:8]}")
    live = {"empty": client.get("/operations/recovery", params={"project_id": "proj-none"}).json(),
            "attention": client.get("/operations/recovery").json()}
    if os.environ.get("AMC_REGENERATE_FIXTURES") == "1" or not FIXTURE.exists():
        FIXTURE.write_text(json.dumps(live, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert _shape_matches(structure(live), structure(recorded)) == []
