"""F-001: the council gateway consults the DB-backed shared halt and JTI store on every tool call.

Before this, ``security/distributed`` (shared halt + capability-JTI replay) had no non-test caller: a
halt or token-replay recorded on one worker never reached ``gateway.invoke``. These tests drive the real
``invoke`` and the real shared store, standing in for "another worker" by writing to that store directly.
"""

from __future__ import annotations

import time
from uuid import uuid4

import pytest

from services.langgraph.agency.council import capability as capability_mod
from services.langgraph.agency.council import gateway
from services.langgraph.agency.council.gateway import GatewayDenied, invoke
from services.langgraph.security import distributed
from services.langgraph.tests.council_support import council, gated_mission  # noqa: F401 - fixtures


def _ctx(mission: dict) -> dict:
    return {"tenant_id": mission["tenant_id"], "project_id": mission["project_id"], "mission_id": mission["mission_id"],
            "user_id": "tester"}


def _denied(fn) -> GatewayDenied:
    with pytest.raises(GatewayDenied) as caught:
        fn()
    return caught.value


def _list_files(mission):
    # workspace.list_files is a READ tool: no approval needed, so it exercises halt + jti but not the gate.
    return invoke("workspace.list_files", {}, ctx=_ctx(mission), seat="george")


def test_a_global_halt_on_another_worker_stops_this_gateway(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    assert _list_files(mission)["tool_id"] == "workspace.list_files"  # clear before the halt
    distributed.set_halt(scope="global", scope_key="global", reason="security review", issuer="admin")
    try:
        err = _denied(lambda: _list_files(mission))
        assert (err.code, err.status) == ("SESSION_HALTED", 423), err.code
    finally:
        distributed.clear_halt_shared(scope="global", scope_key="global")
    assert _list_files(mission)["tool_id"] == "workspace.list_files"  # recovers once cleared


def test_a_tenant_halt_stops_only_that_tenant(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    distributed.set_halt(scope="tenant", scope_key=mission["tenant_id"], reason="ir", issuer="admin")
    try:
        assert _denied(lambda: _list_files(mission)).code == "SESSION_HALTED"
    finally:
        distributed.clear_halt_shared(scope="tenant", scope_key=mission["tenant_id"])
    assert _list_files(mission)["tool_id"] == "workspace.list_files"


def test_a_capability_jti_already_seen_on_another_worker_is_refused(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    fixed = "jti" + uuid4().hex  # unique per run: the shared store is the real, persistent amc_local.db

    class _Fixed:
        hex = fixed

    # Force this call's minted token to carry a jti another worker already recorded in the shared store.
    monkeypatch.setattr(capability_mod.uuid, "uuid4", lambda: _Fixed())
    distributed.check_and_record_jti(jti=fixed, issuer="amc", tenant_id=None,
                                     expires_at=int(time.time()) + 3600, now=int(time.time()))
    err = _denied(lambda: _list_files(mission))
    assert (err.code, err.status) == ("CAPABILITY_REPLAYED", 403), err.code


def test_an_unreadable_halt_store_fails_closed(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])

    def boom(**_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(gateway.distributed, "check_any_halt", boom)
    err = _denied(lambda: _list_files(mission))
    assert (err.code, err.status) == ("HALT_STORE_UNREADABLE", 423), err.code


def test_an_unusable_jti_store_fails_closed(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])

    def saturated(**_kwargs):
        raise RuntimeError("VERIFIER_SATURATED")

    monkeypatch.setattr(gateway.distributed, "check_and_record_jti", saturated)
    err = _denied(lambda: _list_files(mission))
    assert (err.code, err.status) == ("CAPABILITY_STORE_UNUSABLE", 503), err.code
