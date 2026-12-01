"""D-004 (F-001/F-002): the council gateway enforces the shared, multi-worker security policy.

Through the real tool path (``gateway.invoke``):
* authorization is the policy's real check (fail closed), not an unconditional True;
* a halt published by any worker (shared ``asi10_halts``) refuses the call with 423 on every worker;
* a halt raised by this worker's ASI10 guard is published, binds a fresh worker, and the owner's
  ``clear_halt`` lifts it everywhere;
* a capability ``jti`` already accepted elsewhere (shared ``capability_jtis``) is refused even when this
  worker's in-process registry has never seen it.
Another worker is simulated by an empty in-process state (guard registry, JTI registry); the shared state is
the suite's real database.
"""

from __future__ import annotations

import pytest

from services.langgraph.agency.council import capability as capability_mod
from services.langgraph.agency.council import gateway
from services.langgraph.agency.council.gateway import GatewayDenied, invoke
from services.langgraph.agency.reliability import execution_bounds
from services.langgraph.security.distributed import (
    ToolExecutionPolicy,
    check_halt,
    clear_halt_shared,
    session_halt_key,
    set_halt,
)
from services.langgraph.tests.council_support import council, gated_mission  # noqa: F401 - fixture


def _ctx(mission: dict) -> dict:
    return {"tenant_id": mission["tenant_id"], "project_id": mission["project_id"], "mission_id": mission["mission_id"],
            "user_id": "tester"}


def _session(mission: dict) -> tuple:
    return (mission["tenant_id"], mission["project_id"], mission["mission_id"])


def _list(mission: dict) -> dict:
    return invoke("workspace.list_files", {}, ctx=_ctx(mission), seat="george")["result"]


def _denied(fn) -> GatewayDenied:
    with pytest.raises(GatewayDenied) as caught:
        fn()
    return caught.value


def test_policy_authorization_is_real_and_fails_closed():
    policy = ToolExecutionPolicy()
    assert policy.authorize("george", "workspace.read_file", {"workspace:read"}, granted={"workspace:read"})
    assert not policy.authorize("george", "workspace.write_scaffold", {"workspace:write"}, granted={"workspace:read"})
    assert not policy.authorize("george", "workspace.read_file", {"workspace:read"}, granted=None)
    assert not policy.authorize(None, "workspace.read_file", set(), granted={"workspace:read"})
    assert not policy.authorize("", "workspace.read_file", set(), granted={"workspace:read"})
    assert not policy.authorize("george", "", set(), granted={"workspace:read"})


def test_legitimate_read_still_runs_and_scope_gaps_are_denied(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    assert "files" in _list(mission)
    error = _denied(lambda: invoke("workspace.write_scaffold", {"files": []}, ctx=_ctx(mission), seat="george"))
    assert error.code == "SCOPE_NOT_GRANTED"


def test_a_halt_published_by_another_worker_refuses_the_call(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    key = session_halt_key(_session(mission))
    set_halt(scope="job", scope_key=key, reason="halted on worker B", issuer="asi10")
    try:
        error = _denied(lambda: _list(mission))
        assert (error.code, error.status) == ("SESSION_HALTED", 423)
    finally:
        clear_halt_shared(scope="job", scope_key=key)
    assert "files" in _list(mission)


def test_a_tenant_halt_refuses_every_mission_of_that_tenant(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    set_halt(scope="tenant", scope_key=mission["tenant_id"], reason="tenant halt", issuer="operator")
    try:
        assert _denied(lambda: _list(mission)).status == 423
    finally:
        clear_halt_shared(scope="tenant", scope_key=mission["tenant_id"])


def test_a_local_asi10_halt_is_published_and_cleared_everywhere(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    session, key = _session(mission), session_halt_key(_session(mission))
    guard = execution_bounds.guard_for(session)
    for code in ("VELOCITY_EXCEEDED",) * guard.limits.max_strikes:
        guard._strike(code)
    assert guard.halted
    assert _denied(lambda: _list(mission)).status == 423
    assert check_halt(scope="job", scope_key=key) is not None, "the halt is published to the shared table"
    # A fresh worker has no guard for this session, yet it is still refused through the shared halt.
    monkeypatch.delitem(execution_bounds._REGISTRY, session)
    assert _denied(lambda: _list(mission)).status == 423
    monkeypatch.setitem(execution_bounds._REGISTRY, session, guard)
    execution_bounds.clear_halt(session, "Dana Owner", note="reviewed the strikes")
    assert check_halt(scope="job", scope_key=key) is None
    assert "files" in _list(mission)


def test_a_capability_replayed_on_another_worker_is_refused(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    issuer = capability_mod.default_issuer()
    real_mint = issuer.mint
    minted: list[str] = []

    def mint_once(**kwargs):
        if not minted:
            minted.append(real_mint(**kwargs))
        return minted[0]  # the same token, hence the same jti, every time

    monkeypatch.setattr(issuer, "mint", mint_once)
    monkeypatch.setattr(capability_mod, "default_issuer", lambda: issuer)
    assert "files" in _list(mission)
    # Worker B: its in-process registry has never seen the jti; only the shared table has.
    monkeypatch.setattr(gateway, "_CAPABILITY_JTI", capability_mod.JTIRegistry())
    error = _denied(lambda: _list(mission))
    assert error.code == "CAPABILITY_INVALID" and "JTI_REPLAYED" in str(error)
