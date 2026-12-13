"""F-002: ToolExecutionPolicy decides scope coverage for real, and the gateway's decision comes from it.

``authorize`` used to return True for every call, and four methods reported success without doing anything.
``docs/cars.md`` requires both the MCP and the local route to pass through this policy; both go through
``agency.council.gateway.invoke``, which now asks the policy.
"""

from __future__ import annotations

import pytest

from services.langgraph.agency.council import gateway
from services.langgraph.agency.council.gateway import GatewayDenied, invoke
from services.langgraph.security.distributed import ToolExecutionPolicy
from services.langgraph.tests.council_support import council, gated_mission  # noqa: F401 - fixture

POLICY = ToolExecutionPolicy()
CTX = {"tenant_id": "t", "user_id": "u"}


def test_granted_scopes_must_cover_every_required_scope():
    assert POLICY.authorize(CTX, "workspace.read_file", {"workspace:read"}, {"workspace:read", "mcp:read"}) is True
    assert POLICY.authorize(CTX, "workspace.write_scaffold", {"workspace:write"}, {"workspace:read"}) is False
    assert POLICY.authorize(CTX, "workspace.write_scaffold", {"workspace:read", "workspace:write"},
                            {"workspace:write"}) is False


def test_no_principal_or_no_grant_is_refused():
    assert POLICY.authorize(None, "workspace.read_file", {"workspace:read"}, {"workspace:read"}) is False
    assert POLICY.authorize(CTX, "workspace.read_file", {"workspace:read"}) is False, "an unknown grant is not a grant"


@pytest.mark.parametrize("call", [
    lambda p: p.acquire_execution_ownership("job", "worker", 1),
    lambda p: p.execute("tool", {}),
    lambda p: p.validate_result({}),
    lambda p: p.write_audit_event({}),
])
def test_boundaries_owned_elsewhere_refuse_instead_of_reporting_success(call):
    with pytest.raises(NotImplementedError):
        call(POLICY)


def _ctx(mission: dict) -> dict:
    return {"tenant_id": mission["tenant_id"], "project_id": mission["project_id"], "mission_id": mission["mission_id"],
            "user_id": "tester"}


def test_the_gateway_allows_a_covered_call_and_refuses_when_the_policy_refuses(monkeypatch, council):  # noqa: F811
    mission = gated_mission(monkeypatch, council["project_id"])
    assert invoke("workspace.list_files", {}, ctx=_ctx(mission), seat="george")["tool_id"] == "workspace.list_files"
    seen = []

    def refuse(principal, tool_id, scopes, granted=None):
        seen.append((tool_id, frozenset(scopes), frozenset(granted or ())))
        return False

    monkeypatch.setattr(gateway._TOOL_POLICY, "authorize", refuse)
    with pytest.raises(GatewayDenied) as caught:
        invoke("workspace.list_files", {}, ctx=_ctx(mission), seat="george")
    assert caught.value.code == "SCOPE_NOT_GRANTED"
    assert seen == [("workspace.list_files", frozenset({"workspace:read"}), gateway.SEAT_SCOPES["george"])]
