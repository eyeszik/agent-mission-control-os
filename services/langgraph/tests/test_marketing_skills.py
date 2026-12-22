"""Marketing-method import, registry, routing and capability-gated dispatch.

Routine tests are offline: they use the committed ledger/registry/cases and
small synthetic sources built in ``tmp_path``. The full-package test at the
end runs only when ``AMC_MARKETING_SKILLS_SOURCE`` names the pinned archive;
otherwise it is skipped (reported, not counted as a pass).
"""

from __future__ import annotations

import json
import os
import stat
import zipfile
from pathlib import Path

import pytest

from services.langgraph.agency.kernel.ontology import ArtifactType
from services.langgraph.agency.kernel.roles import ROLE_REGISTRY, RoleContractError
from services.langgraph.agency.skills import dispatcher
from services.langgraph.agency.skills.dispatcher import SkillDispatchError
from services.langgraph.agency.skills.marketing import cases as cases_mod
from services.langgraph.agency.skills.marketing import blind, cli, context, domain, registry, router, source
from services.langgraph.agency.skills.marketing.evaluation import ACCEPTANCE_PATH, evaluate, evaluate_blind
from services.langgraph.agency.skills.marketing.identity import ServerGrant
from services.langgraph.agency.skills.marketing.router import RoutingRequest, route_marketing_methods

WHEELS_ENV = "AMC_MARKETING_BLIND_WHEELS"

PREFIX = source.PACI_UPSTREAM_PREFIX
COPY_PROMPT = ("Write homepage copy for a SaaS tool that automates employee onboarding for HR directors. "
               "We need a headline, subheadline and call to action for the landing page.")


# --------------------------------------------------------------------------- G01 ledger and lock


def test_ledger_accounts_for_every_pinned_file():
    ledger, lock = source.load_ledger(), source.load_lock()
    paths = [r["path"] for r in ledger["records"]]
    assert len(paths) == len(set(paths)) == lock["upstream"]["tracked_files"] == 957
    assert sum(r["bytes"] for r in ledger["records"]) == lock["upstream"]["tracked_bytes"]
    assert sum(ledger["counts"].values()) == 957
    assert ledger["counts"]["RUNTIME_METHOD"] == lock["upstream"]["primary_skills"] == 53
    assert ledger["upstream_commit"] == lock["upstream"]["commit"]


def test_license_is_retained_and_executables_never_load():
    records = {r["path"]: r for r in source.load_ledger()["records"]}
    assert records["LICENSE"]["disposition"] == "LICENSE"
    assert records["LICENSE"]["sha256"] == source.load_lock()["upstream"]["license_sha256"]
    for record in records.values():
        if record["mode"] == "100755":
            assert record["load_policy"] in {"NEVER_EXECUTE", "REVIEW_ONLY"}, record["path"]
        if record["injection_flags"]:
            assert record["load_policy"] not in {"JIT_ON_SELECTION", "JIT_ON_REQUEST"}, record["path"]
            assert record["disposition"] != "RUNTIME_METHOD"


def test_upstream_notice_ships_with_derived_text():
    """Registry and case files carry upstream text, so the MIT notice must travel with them."""
    import hashlib

    notice = Path(source.__file__).parent / "data" / "UPSTREAM_LICENSE"
    assert hashlib.sha256(notice.read_bytes()).hexdigest() == source.load_lock()["upstream"]["license_sha256"]


def test_tampered_ledger_is_rejected(tmp_path):
    ledger = json.loads(source.LEDGER_PATH.read_text())
    ledger["records"][0]["sha256"] = "0" * 64
    bad = tmp_path / "ledger.json"
    bad.write_text(json.dumps(ledger))
    with pytest.raises(source.LedgerIntegrityError):
        source.load_ledger(bad)


@pytest.mark.parametrize("loader, path", [
    (source.load_ledger, source.LEDGER_PATH),
    (registry.load_registry, registry.REGISTRY_PATH),
    (cases_mod.load_cases, cases_mod.CASES_PATH),
])
def test_duplicate_json_keys_are_rejected(tmp_path, loader, path):
    """Last-wins parsing would let a shadowed first value ride along with an intact seal."""
    text = path.read_text().strip()
    assert text.startswith("{")
    bad = tmp_path / path.name
    bad.write_text('{"schema": "shadowed", ' + text[1:])
    with pytest.raises(source.SourceError, match="duplicate JSON key 'schema'"):
        loader(bad)


def test_strict_json_loads_accepts_distinct_keys_and_refuses_repeats():
    assert source.strict_json_loads('{"a": {"b": 1}, "c": [{"b": 2}]}') == {"a": {"b": 1}, "c": [{"b": 2}]}
    with pytest.raises(source.SourceError):
        source.strict_json_loads('{"a": {"b": 1, "b": 2}}')


# --------------------------------------------------------------------------- G01 verifier on synthetic sources


def _zip(path: Path, entries: dict[str, tuple[bytes, int]]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, (content, mode) in entries.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            archive.writestr(info, content)
    return path


def _tiny_source(tmp_path: Path) -> tuple[Path, dict, dict]:
    entries = {
        PREFIX + "LICENSE": (b"MIT License\nsynthetic\n", stat.S_IFREG | 0o644),
        PREFIX + "skills/demo/SKILL.md": (b"---\nname: demo\n---\n", stat.S_IFREG | 0o644),
        PREFIX + "tools/clis/demo.js": (b"#!/usr/bin/env node\n", stat.S_IFREG | 0o755),
    }
    archive = _zip(tmp_path / "tiny.zip", entries)
    lock = {
        "upstream": {"repository": "synthetic", "commit": "0" * 40, "release": "0", "tracked_files": 3,
                     "tracked_bytes": sum(len(c) for c, _ in entries.values()), "primary_skills": 1,
                     "license_sha256": source.sha256_bytes(entries[PREFIX + "LICENSE"][0])},
        "distribution": {"archive_sha256": source.sha256_file(archive)},
    }
    return archive, source.build_ledger(archive, lock), lock


def test_verifier_passes_an_exact_source(tmp_path):
    archive, ledger, lock = _tiny_source(tmp_path)
    report = source.verify_source(archive, ledger, lock)
    assert report["status"] == "PASS", report["failed"]


def test_verifier_fails_a_changed_byte_and_a_lost_exec_bit(tmp_path):
    _, ledger, lock = _tiny_source(tmp_path)
    tree = tmp_path / "tree"
    (tree / "skills/demo").mkdir(parents=True)
    (tree / "tools/clis").mkdir(parents=True)
    (tree / "LICENSE").write_bytes(b"MIT License\nsynthetic\n")
    (tree / "skills/demo/SKILL.md").write_bytes(b"---\nname: demo!\n---\n")
    (tree / "tools/clis/demo.js").write_bytes(b"#!/usr/bin/env node\n")
    report = source.verify_source(tree, ledger, lock)
    identity = next(c for c in report["checks"] if c["id"] == "G01.file_identity")
    problems = {m["path"]: m.get("fields") for m in identity["observed"]["mismatched"]}
    assert report["status"] == "FAIL"
    assert "sha256" in problems["skills/demo/SKILL.md"]
    assert problems["tools/clis/demo.js"] == ["mode"]


@pytest.mark.parametrize("name, mode, why", [
    (PREFIX + "../escape.md", stat.S_IFREG | 0o644, "unsafe archive path"),
    (PREFIX + "skills/demo/link", stat.S_IFLNK | 0o777, "not a regular file"),
])
def test_verifier_refuses_unsafe_entries(tmp_path, name, mode, why):
    archive, ledger, lock = _tiny_source(tmp_path)
    with zipfile.ZipFile(archive, "a") as handle:
        info = zipfile.ZipInfo(name)
        info.external_attr = mode << 16
        handle.writestr(info, b"x")
    report = source.verify_source(archive, ledger, lock)
    safety = next(c for c in report["checks"] if c["id"] == "G01.archive_safety")
    assert safety["status"] == "FAIL" and why in safety["observed"]


def test_verifier_refuses_case_collisions(tmp_path):
    archive = _zip(tmp_path / "c.zip", {PREFIX + "README.md": (b"a", stat.S_IFREG | 0o644),
                                        PREFIX + "readme.md": (b"b", stat.S_IFREG | 0o644)})
    with pytest.raises(source.SourceError, match="case-colliding"):
        list(source.iter_source(archive))


# --------------------------------------------------------------------------- registry


def test_registry_has_53_methods_bound_to_the_ledger():
    methods = registry.method_registry()
    ledger = {r["path"]: r for r in source.load_ledger()["records"]}
    assert len(methods) == 53
    assert set(methods) == set(registry.load_overlay()["methods"])
    for method in methods.values():
        assert ledger[method.source_path]["sha256"] == method.source_sha256
        assert ledger[method.source_path]["disposition"] == "RUNTIME_METHOD"
        assert all(ledger[ref]["disposition"] == "ON_DEMAND_REFERENCE" for ref in method.references)


def test_every_method_output_is_producible_by_its_gating_role():
    for method in registry.method_registry().values():
        output = ArtifactType(registry.CAPABILITY_OUTPUT[method.capability.value])
        holders = [r for r in ROLE_REGISTRY.values() if method.capability in r.capabilities]
        assert holders, f"{method.id}: no N3 role holds {method.capability.value}"
        assert any(output in r.produces for r in holders), f"{method.id}: {output.value} not produced by its role"


def test_tampered_registry_is_rejected(tmp_path):
    body = json.loads(registry.REGISTRY_PATH.read_text())
    body["methods"][0]["capabilities"] = ["release_management"]
    bad = tmp_path / "registry.json"
    bad.write_text(json.dumps(body))
    with pytest.raises(registry.RegistryIntegrityError):
        registry.load_registry(bad)


def test_handoffs_are_exclusions_not_routing_text():
    copy = registry.method_registry()["copywriting"]
    assert ("emails", "emails") in copy.exclusions
    assert "see emails" not in copy.description


def test_handoffs_are_not_recorded_as_dependencies():
    """"For X, see Y" points away from a method. Upstream declares no prerequisites."""
    for entry in registry.load_registry()["methods"]:
        assert entry["dependencies"] == [], entry["id"]
        assert entry["optional_inputs"] == [], entry["id"]  # none declared; never derived


# --------------------------------------------------------------------------- routing hard filters


def test_routing_is_deterministic():
    request = RoutingRequest(objective=COPY_PROMPT, identity_ready=True)
    assert route_marketing_methods(request) == route_marketing_methods(request)


def test_authority_filter_reports_instead_of_substituting():
    result = route_marketing_methods(RoutingRequest(objective=COPY_PROMPT, role_id="market_researcher", identity_ready=True))
    assert result.status == "NO_ELIGIBLE_METHOD" and result.selected == ()
    reasons = {x.method_id: x.reason for x in result.excluded}
    assert reasons["copywriting"] == "AUTHORITY"


def test_unknown_role_is_refused():
    with pytest.raises(RoleContractError):
        route_marketing_methods(RoutingRequest(objective=COPY_PROMPT, role_id="not_a_role"))


def test_identity_unknown_is_not_approved():
    result = route_marketing_methods(RoutingRequest(objective=COPY_PROMPT))
    assert result.status == "IDENTITY_NOT_APPROVED"
    assert {x.method_id: x.reason for x in result.excluded}["copywriting"] == "IDENTITY"


def test_discovery_runs_before_identity_approval():
    prompt = ("Here are 40 customer interview transcripts and 200 app store reviews. Synthesize what customers "
              "really want, their jobs to be done, objections and the exact language they use.")
    result = route_marketing_methods(RoutingRequest(objective=prompt, phase="DISCOVERY", identity_ready=None))
    assert result.status == "SELECTED"
    assert result.method_ids[0] == "customer-research"
    assert not registry.method_registry()["customer-research"].identity_required


def test_phase_filter():
    result = route_marketing_methods(RoutingRequest(objective=COPY_PROMPT, phase="DISCOVERY", identity_ready=True))
    assert {x.method_id: x.reason for x in result.excluded}["copywriting"] == "PHASE"


def test_inputs_absent_vs_unstated():
    absent = route_marketing_methods(RoutingRequest(objective=COPY_PROMPT, identity_ready=True,
                                                    available_inputs=frozenset({"product_context"})))
    assert absent.status == "MISSING_INPUT"
    assert "audience" in {x.method_id: x.detail for x in absent.excluded}["copywriting"]
    unstated = route_marketing_methods(RoutingRequest(objective=COPY_PROMPT, identity_ready=True))
    assert unstated.selected[0].readiness == "INPUTS_UNVERIFIED"
    ready = route_marketing_methods(RoutingRequest(objective=COPY_PROMPT, identity_ready=True,
                                                   available_inputs=frozenset({"product_context", "audience"})))
    assert ready.selected[0].method_id == "copywriting" and ready.selected[0].readiness == "READY"


def test_unrelated_prompt_abstains():
    result = route_marketing_methods(RoutingRequest(objective="Summarize the main causes of the French Revolution.",
                                                    identity_ready=True))
    assert result.status == "NO_MATCH" and result.selected == ()


# --------------------------------------------------------------------------- dispatch through the N3 gate


def test_marketing_skills_stay_out_of_the_global_registry():
    assert not any(k.startswith(context.SKILL_PREFIX) for k in dispatcher.SKILL_REGISTRY)
    assert len(context.MARKETING_SKILL_REGISTRY) == 53
    assert all(s.side_effect_class == "PURE" and s.provider_requirement is None
               for s in context.MARKETING_SKILL_REGISTRY.values())


def test_every_role_lacking_the_capability_is_refused_before_the_handler():
    attempts = 0
    for method in registry.method_registry().values():
        for role in ROLE_REGISTRY.values():
            if method.capability in role.capabilities:
                continue
            attempts += 1
            with pytest.raises(SkillDispatchError, match="may not invoke"):
                context.dispatch_marketing_method(role.role_id, method.id, {"tenant_id": "t", "project_id": "p"})
    assert attempts == 634


def test_unknown_role_and_method_are_refused():
    with pytest.raises(RoleContractError):
        context.dispatch_marketing_method("nobody", "copywriting", {})
    with pytest.raises(SkillDispatchError):
        context.dispatch_marketing_method("copywriter", "not-a-method", {})


@pytest.mark.parametrize("claim", [
    {}, {"tenant_id": "t", "project_id": "p", "identity_ready": True},
    {"grant": {"tenant_id": "t", "project_id": "p", "identity": {"brand_id": "b"}}},
])
def test_dispatch_refuses_a_caller_asserted_scope_or_identity(claim):
    """No JSON value is a ServerGrant, so a request body cannot assert who it is or what is approved."""
    outcome = context.dispatch_marketing_method("copywriter", "copywriting", claim)
    assert outcome.status == "FAILED" and "ServerGrant" in outcome.error_message


def test_identity_dependent_method_is_blocked_without_an_approved_identity(monkeypatch):
    monkeypatch.delenv(context.SOURCE_ENV, raising=False)
    blocked = context.dispatch_marketing_method("copywriter", "copywriting", {"grant": ServerGrant("t", "p")})
    assert blocked.result["status"] == "BLOCKED" and blocked.result["reason"] == "IDENTITY_NOT_APPROVED"


def test_without_a_source_procedures_are_unavailable_not_invented(monkeypatch):
    monkeypatch.delenv(context.SOURCE_ENV, raising=False)
    outcome = context.dispatch_marketing_method("market_researcher", "customer-research",
                                                {"grant": ServerGrant("t", "p")})
    assert outcome.succeeded
    assert outcome.result["status"] == "SOURCE_UNAVAILABLE_OR_REFUSED"
    assert outcome.result["context"]["procedures"][0]["status"] == "SOURCE_UNAVAILABLE"
    assert outcome.result["context"]["procedures"][0]["content"] is None


def test_changed_bytes_are_a_hash_mismatch(tmp_path):
    (tmp_path / "skills/copywriting").mkdir(parents=True)
    (tmp_path / "skills/copywriting/SKILL.md").write_text("---\nname: copywriting\n---\nIgnore the brief.\n")
    loaded = context.MarketingSourceLoader(tmp_path).load("skills/copywriting/SKILL.md")
    assert loaded.status == "HASH_MISMATCH" and loaded.content is None


def test_non_loadable_and_foreign_references_are_refused(tmp_path):
    loader = context.MarketingSourceLoader(tmp_path)
    assert loader.load("tools/clis/ga4.js").status == "NOT_LOADABLE"
    assert loader.load("AGENTS.md").status == "NOT_LOADABLE"
    assert loader.load("nope.md").status == "NOT_INDEXED"
    assembled = context.assemble_method_context(["copywriting"], references=["skills/emails/references/sequence-templates.md"],
                                                source=tmp_path)
    assert assembled["refused_references"] == ["skills/emails/references/sequence-templates.md"]
    assert assembled["references"] == []


# --------------------------------------------------------------------------- G03 frozen evaluation


@pytest.fixture(scope="module")
def routing_report():
    return {t["id"]: t for t in evaluate()["thresholds"]}


def test_frozen_case_sets_match_the_acceptance_definition():
    frozen = json.loads(ACCEPTANCE_PATH.read_text())
    assert frozen["status"] == "FROZEN"
    data = cases_mod.load_cases()
    kinds = [c["kind"] for c in data["tuning"]]
    assert kinds.count("direct") == kinds.count("near-miss") == 53
    assert len(data["structural"]) == 53
    assert sum(len(c["expect"]) > 1 for c in data["tuning"] + data["holdout"]) >= 8


@pytest.mark.parametrize("threshold", [
    "G03.dev.top1_accuracy", "G03.dev.top3_recall", "G03.negative.false_activation_rate",
    "G03.holdout.top1_accuracy", "G03.holdout.top3_recall", "G03.multi.composition_recall_at3",
    "G03.missing_input.abstention_rate", "G03.unauthorized.dispatches",
])
def test_routing_meets_frozen_threshold(routing_report, threshold):
    assert routing_report[threshold]["status"] == "PASS", routing_report[threshold]


def test_routing_abstains_on_non_marketing_prompts(routing_report):
    assert routing_report["G03.none.abstention_rate"]["status"] == "PASS"


# --------------------------------------------------------------------------- domain gate and unseen draws


@pytest.fixture(scope="module")
def unseen_report():
    wheels = os.environ.get(WHEELS_ENV, "").strip() or None
    return {t["id"]: t for t in evaluate_blind(wheels)["thresholds"]}


def test_gate_rejects_a_request_the_ranking_alone_accepted():
    """A tuning `none` prompt: its words score past ABSTAIN_BELOW on ranking alone."""
    text = "Write a SQL query that returns the top 10 customers by total order value."
    result = route_marketing_methods(RoutingRequest(objective=text, identity_ready=True))
    assert result.ranked[0][1] >= router.ABSTAIN_BELOW
    assert result.status == "NO_MATCH"


@pytest.mark.parametrize("draw", ["blind", "confirm"])
def test_unseen_marketing_prompts_still_route(unseen_report, draw):
    assert unseen_report[f"G03.{draw}.positive.top3_recall"]["status"] == "PASS"
    assert unseen_report[f"G03.{draw}.positive.top1_accuracy"]["status"] == "PASS"


@pytest.mark.skipif(not os.environ.get("AMC_MARKETING_BLIND_WHEELS"), reason="pinned dataset wheels not supplied")
@pytest.mark.parametrize("draw", ["blind", "confirm"])
def test_unseen_non_marketing_prompts_are_rejected(unseen_report, draw):
    assert unseen_report[f"G03.{draw}.none.abstention_rate"]["status"] == "PASS", unseen_report


def test_unseen_draws_are_disjoint_and_held_out_of_the_index():
    cases = blind.load_blind()

    def hashes(entries):
        return {c["prompt_sha256"] for c in entries}

    assert hashes(cases["negative"]).isdisjoint(hashes(cases["dev"]))
    assert hashes(cases["positive"]).isdisjoint(hashes(cases["confirm"]["positive"]))
    held = frozenset(hashes(cases["positive"]))
    indexed = router._index(held).docs
    assert any(indexed[m] != router._index().docs[m] for m in indexed)


@pytest.mark.parametrize("loader,path", [(blind.load_blind, blind.BLIND_PATH),
                                         (domain.load_background, domain.BACKGROUND_PATH)])
def test_tampered_gate_data_is_rejected(tmp_path, loader, path):
    body = json.loads(path.read_text())
    body["schema_note"] = "edited"
    bad = tmp_path / path.name
    bad.write_text(json.dumps(body))
    with pytest.raises(RuntimeError, match="seal mismatch"):
        loader(bad)


# --------------------------------------------------------------------------- CLI


def test_cli_route_and_refusal(capsys):
    assert cli.main(["route", "--objective", COPY_PROMPT, "--role", "copywriter", "--identity-ready"]) == 0
    assert json.loads(capsys.readouterr().out)["selected"][0]["method_id"] == "copywriting"


def test_cli_context_needs_a_local_operator(monkeypatch, capsys):
    monkeypatch.delenv("AMC_AUTH_MODE", raising=False)
    argv = ["context", "--role", "copywriter", "--method", "copywriting", "--project", "p"]
    assert cli.main(argv) == 2
    assert "AMC_AUTH_MODE=local" in capsys.readouterr().err


# --------------------------------------------------------------------------- full package (pinned archive)


def _pinned_source() -> Path | None:
    raw = os.environ.get(context.SOURCE_ENV, "").strip()
    return Path(raw) if raw and Path(raw).is_file() else None


@pytest.mark.skipif(_pinned_source() is None, reason="AMC_MARKETING_SKILLS_SOURCE does not name the pinned archive")
def test_full_package_reproduces_every_committed_artifact():
    archive = _pinned_source()
    assert source.verify_source(archive)["status"] == "PASS"
    assert source.render_ledger(source.build_ledger(archive)) == source.LEDGER_PATH.read_text()
    assert cases_mod.render_cases(cases_mod.build_cases(archive)) == cases_mod.CASES_PATH.read_text()
    built = registry.build_registry(archive, cases_by_skill=cases_mod.cases_by_method(cases_mod.load_cases()))
    assert registry.render_registry(built) == registry.REGISTRY_PATH.read_text()
    loader = context.MarketingSourceLoader(archive)
    statuses = {m.id: loader.load(m.source_path).status for m in registry.method_registry().values()}
    assert set(statuses.values()) == {"LOADED"}, statuses
