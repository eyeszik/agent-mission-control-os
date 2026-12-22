"""The server grant: project access and approved identity come from stored records, not the caller."""

from __future__ import annotations

import pytest

from services.langgraph.agency.skills.marketing import context
from services.langgraph.agency.skills.marketing.identity import server_grant
from services.langgraph.persistence.projects import ProjectNotFoundError
from services.langgraph.persistence.vnexus import VnexusNotFound
from services.langgraph.security.auth import Principal
from services.langgraph.tests._vnexus_support import BRAND_DOC, _approve, _draft, make_world


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.delenv(context.SOURCE_ENV, raising=False)
    return make_world(monkeypatch, tmp_path)


def _who(tenant: str, *projects: str) -> Principal:
    return Principal("alice", tenant, "editor", frozenset(projects))


def _copy(grant) -> dict:
    return context.dispatch_marketing_method("copywriter", "copywriting", {"grant": grant}).result


def test_identity_is_unapproved_until_a_reviewer_approves_the_genome(world):
    who = _who(world["tenant"], world["owner"])
    before = server_grant(who, world["owner"], world["brand"])
    assert before.identity is None and before.identity_gap
    assert _copy(before)["reason"] == "IDENTITY_NOT_APPROVED"

    version = _draft(world, "brand", world["brand"], BRAND_DOC)
    assert server_grant(who, world["owner"], world["brand"]).identity is None  # a draft is not an approval
    _approve(world, version)

    after = server_grant(who, world["owner"], world["brand"])
    assert after.identity.brand_id == world["brand"] and after.identity.resolution_hash
    body = _copy(after)
    assert body["status"] != "BLOCKED"
    assert body["context"]["approved_context"]["content"]["values"]["verbal.voice.register"] == "plain"


def test_another_project_inherits_the_brand_through_its_own_scope(world):
    _approve(world, _draft(world, "brand", world["brand"], BRAND_DOC))
    grant = server_grant(_who(world["tenant"], world["owner"], world["other"]), world["other"], world["brand"])
    assert (grant.identity.scope, grant.identity.scope_ref) == ("project", world["other"])


def test_brand_needs_access_to_its_owner_project(world):
    _approve(world, _draft(world, "brand", world["brand"], BRAND_DOC))
    with pytest.raises(PermissionError):
        server_grant(_who(world["tenant"], world["other"]), world["other"], world["brand"])


def test_foreign_tenant_unknown_project_and_unknown_brand_are_refused(world):
    with pytest.raises(PermissionError):
        server_grant(_who("tenant-elsewhere", world["owner"]), world["owner"])
    with pytest.raises(PermissionError):
        server_grant(_who(world["tenant"], world["other"]), world["owner"])
    with pytest.raises(ProjectNotFoundError):
        server_grant(_who(world["tenant"], "no-such-project"), "no-such-project")
    with pytest.raises(VnexusNotFound):
        server_grant(_who(world["tenant"], world["owner"]), world["owner"], "no-such-brand")


def test_no_brand_named_is_a_gap_not_an_error(world):
    grant = server_grant(_who(world["tenant"], world["owner"]), world["owner"])
    assert grant.identity is None and grant.identity_gap == "NO_BRAND_NAMED"
