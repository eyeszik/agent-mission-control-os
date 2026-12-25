"""A governed write looks up what it needs. It does not read everything the platform has ever recorded."""

from __future__ import annotations

from uuid import uuid4

import pytest

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.reliability import InMemoryReliabilityStore, SqliteReliabilityStore
from services.langgraph.agency.reliability.models import PolicyEffect
from services.langgraph.agency.reliability.service import ZERO_HASH, ProductionTrustKernel, ReliabilityError
from services.langgraph.persistence import trust_kernel


def _scope() -> dict[str, str]:
    return {"tenant_id": f"tenant-{uuid4().hex[:8]}", "project_id": f"prj-{uuid4().hex[:8]}"}


def _decide(kernel: ProductionTrustKernel, scope: dict[str, str]) -> None:
    ref = f"d-{uuid4().hex}"
    kernel.record_policy_decision(**scope, decision_id=ref, subject_ref=ref, action="create", target="artifact",
                                  policy_version="t/v1", policy_input={"ref": ref}, effect=PolicyEffect.ALLOW)


@pytest.fixture(params=["database", "memory", "sqlite-file"])
def kernel(request, tmp_path) -> ProductionTrustKernel:
    store = {"database": trust_kernel.DatabaseReliabilityStore, "memory": InMemoryReliabilityStore,
             "sqlite-file": lambda: SqliteReliabilityStore(tmp_path / "trust.db")}[request.param]()
    return ProductionTrustKernel(store)


def test_a_write_reads_the_same_amount_however_long_the_history_is(monkeypatch):
    kernel, scope = ProductionTrustKernel(trust_kernel.DatabaseReliabilityStore()), _scope()
    kernel.bind_project(**scope)
    _decide(kernel, scope)  # so there is a newest entry to continue from, on an empty database too
    read: list[object] = []
    parse = trust_kernel._payload_to_model
    monkeypatch.setattr(trust_kernel, "_payload_to_model", lambda *args: read.append(args[0]) or parse(*args))

    def records_read() -> int:
        read.clear()
        _decide(kernel, scope)
        return len(read)

    before = records_read()
    for _ in range(12):
        _decide(kernel, scope)
    assert records_read() == before, "a write reads the whole trust history"
    assert before <= 3


def test_every_store_answers_lookups_from_what_was_written(kernel):
    scope, key = _scope(), f"m-{uuid4().hex}"
    assert kernel.store.lookup("outbox", key) is None
    kernel.bind_project(**scope)
    message = kernel.enqueue_outbox(**scope, message_id=key, topic="t", payload={"a": 1}, payload_ref="r", idempotency_key=key)
    claim = kernel.claim_idempotency(**scope, idempotency_key=key, operation_id="op", request={"a": 1})
    case = kernel.open_recovery_case(**scope, operation_id="op", reason="OBSERVATION_MISMATCH")
    state = kernel.store.state
    assert kernel.store.lookup("bindings", scope["project_id"]) == state.bindings[scope["project_id"]]
    assert kernel.store.lookup("outbox", key) == state.outbox[key] == message
    assert kernel.store.lookup("idempotency", key) == state.idempotency[key] == claim
    assert kernel.store.lookup("recovery", case.recovery_id) == state.recovery[case.recovery_id] == case


def test_the_audit_chain_continues_from_the_newest_entry(kernel):
    scope = _scope()
    kernel.bind_project(**scope)
    with kernel.store.transaction() as tx:
        tip = kernel.store.audit_tip(tx)
    for _ in range(3):
        _decide(kernel, scope)
    added = kernel.store.state.audits[-3:]
    assert added[0].previous_hash == (tip.checkpoint_hash if tip else ZERO_HASH)
    assert [a.seq for a in added] == [added[0].seq + i for i in range(3)]
    assert [a.previous_hash for a in added[1:]] == [a.checkpoint_hash for a in added[:2]]


def test_scope_is_still_refused_for_unknown_foreign_and_altered_bindings(kernel):
    scope, other = _scope(), _scope()
    with pytest.raises(ReliabilityError, match="UNKNOWN_PROJECT_SCOPE"):
        kernel.assert_scope(**scope)
    binding = kernel.bind_project(**scope)
    with pytest.raises(ReliabilityError, match="CROSS_TENANT_ACCESS_DENIED"):
        kernel.assert_scope(tenant_id=other["tenant_id"], project_id=scope["project_id"])
    with pytest.raises(ReliabilityError, match="PROJECT_ALREADY_BOUND_TO_DIFFERENT_TENANT"):
        kernel.bind_project(tenant_id=other["tenant_id"], project_id=scope["project_id"])
    with kernel.store.transaction() as tx:
        kernel.store.put_binding(tx, binding.model_copy(update={"binding_hash": canonical_hash("altered")}))
    with pytest.raises(ReliabilityError, match="PROJECT_SCOPE_BINDING_TAMPERED"):
        kernel.assert_scope(**scope)
