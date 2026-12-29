"""A client can't be archived while a Foundry or agency mission, a variant or a brief is still being worked on.

These run inside one request, so each test looks from inside the work, after it stored its files. FICTIONAL client."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.agency.agency_os import briefs, missions
from services.langgraph.agency.foundry import studio
from services.langgraph.agency.intake import runner
from services.langgraph.api.routes import foundry
from services.langgraph.persistence import runs
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.tenancy import ClientNotActive
from services.langgraph.security.auth import Principal
from services.langgraph.tests._ace12_support import FINANCE, OWNER, act_as, make_world
from services.langgraph.tests.test_client_work_gate import FOUNDRY

KINDS = {"mission": (runner, "run_mission"), "brief": (studio, "store"), "foundry": (studio.Mission, "run"), "variant": (foundry, "create_variant")}
BLOCKER = "1 mission(s) or brief(s) still being worked on must finish"


@pytest.fixture
def w(monkeypatch, tmp_path):
    world = make_world(monkeypatch, tmp_path)
    act_as(world, OWNER)
    client_id = client.post("/agency-os/clients", json={"display_name": "Halden (fictional)", "notes": ""}).json()["client"]["client_id"]
    assert client.post(f"/agency-os/clients/{client_id}/projects", json={"project_id": world["project"]}).status_code == 201
    return {**world, "url": f"/agency-os/clients/{client_id}"}


def _start(w: dict, kind: str):
    project = w["project"]
    path, body = {
        "mission": ("/agency-os/missions", {"brief": "Create an SVG logo mark.", "project_id": project}),
        "brief": (f"/agency-os/projects/{project}/briefs", {"brief": "Write our brand strategy"}),
        "foundry": (f"/foundry/projects/{project}/missions", FOUNDRY),
        "variant": (f"/foundry/projects/{project}/variants", {"dimensions": ["composition"], "seed": 7}),
    }[kind]
    return client.post(path, json=body, headers=headers())


def _during(w: dict, kind: str, look) -> None:
    """Call ``look`` once the work has done everything but end."""
    if kind == "variant":  # a variant needs an earlier mission to vary
        assert _start(w, "foundry").status_code == 201
    owner, name = KINDS[kind]
    real = getattr(owner, name)

    def work_then_look(*args, **kwargs):
        result = real(*args, **kwargs)
        look()
        return result

    w["mp"].setattr(owner, name, work_then_look)


def _leave(w: dict) -> None:
    assert client.post(f"{w['url']}/offboarding").status_code == 200


def _report(w: dict) -> dict:
    return client.get(f"{w['url']}/offboarding").json()


def _records(w: dict) -> list[dict]:
    with transaction() as db:
        rows = db.execute(f"SELECT run_id, status FROM {table('runs')} WHERE tenant_id = ? AND pipeline = 'request_work'", (w["tenant"],)).fetchall()
    return [{"run_id": r["run_id"], "status": r["status"]} for r in rows]


def _crashed(w: dict, minutes: int) -> str:
    """What a process that died during the work leaves behind."""
    run_id, at = f"work-{uuid4().hex}", (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    runs.create_run_record(run_id, w["tenant"], w["project"], "request_work", "executing", {})
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('runs')} SET updated_at = ? WHERE run_id = ?", (at, run_id))
    return run_id


@pytest.mark.parametrize("kind", list(KINDS))
def test_work_in_progress_stops_the_archive_until_it_ends(w, kind):
    seen = []

    def look():
        _leave(w)
        seen.append((client.post(f"{w['url']}/archive"), _report(w)))

    _during(w, kind, look)
    done = _start(w, kind)
    assert done.status_code == 201, done.text
    ((refused, report),) = seen
    assert refused.status_code == 409, f"archived while a {kind} was still running"
    assert BLOCKER in refused.text and BLOCKER in report["blockers"] and len(report["unfinished_missions"]) == 1
    assert client.post(f"{w['url']}/archive").status_code == 200


def test_a_mission_or_brief_for_a_client_that_is_leaving_is_refused_and_not_recorded(w):
    _leave(w)
    owner = Principal(user_id=OWNER, tenant_id=w["tenant"], role="owner", allowed_project_ids=frozenset({"*"}))
    with pytest.raises(ClientNotActive):
        missions.launch(owner, brief="Create an SVG logo mark.", project_id=w["project"])
    with pytest.raises(ClientNotActive):
        briefs.save(owner, w["project"], brief="Write our brand strategy", details=briefs.BriefDetails(), expected_version=0)
    assert [_start(w, kind).status_code for kind in ("mission", "brief")] == [403, 403] and _records(w) == []


@pytest.mark.parametrize("kind", list(KINDS))
def test_work_that_fails_does_not_hold_the_client(w, kind):
    def fail():
        raise ValueError("fixture")

    _during(w, kind, fail)
    assert _start(w, kind).status_code >= 400
    assert "failed" in {r["status"] for r in _records(w)}
    _leave(w)
    assert client.post(f"{w['url']}/archive").status_code == 200


def test_hidden_work_stops_it_without_being_named(w):
    run_id = _crashed(w, 1)
    assert client.post(f"{w['url']}/projects", json={"project_id": w["other"]}).status_code == 201
    _leave(w)
    act_as(w, FINANCE, projects=w["other"])
    assert client.post(f"{w['url']}/archive").status_code == 409
    report = client.get(f"{w['url']}/offboarding")
    assert run_id not in report.text and w["project"] not in report.text and report.json()["unfinished_missions"] == []


def test_work_whose_process_died_stops_counting(w):
    """Nobody can cancel or finish it, so it must not hold the client for good."""
    run_id = _crashed(w, 14)
    _leave(w)
    assert _report(w)["unfinished_missions"] == [run_id]
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('runs')} SET updated_at = ? WHERE run_id = ?",
                   ((datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat(), run_id))
    assert client.post(f"{w['url']}/archive").status_code == 200


def test_long_work_keeps_counting(w, monkeypatch):
    """The heartbeat renews the record, so work longer than the crash window still holds the client."""
    beat, real = threading.Event(), runs.compare_and_set_run_status

    def renew(*args, **kwargs):
        changed = real(*args, **kwargs)
        beat.set()
        return changed

    monkeypatch.setattr(runs, "ACTIVE_RUN_WINDOW_SECONDS", 0.3)
    monkeypatch.setattr(runs, "compare_and_set_run_status", renew)
    with runs.request_work(tenant_id=w["tenant"], project_id=w["project"], actor=OWNER, kind="agency_mission"):
        with transaction(write=True) as db:
            db.execute(f"UPDATE {table('runs')} SET updated_at = '2020-01-01T00:00:00+00:00' WHERE pipeline = 'request_work' AND tenant_id = ?", (w["tenant"],))
        beat.clear()
        assert beat.wait(10), "no heartbeat"
        monkeypatch.setattr(runs, "ACTIVE_RUN_WINDOW_SECONDS", 900)
        assert len(_report(w)["unfinished_missions"]) == 1
    assert _report(w)["unfinished_missions"] == []


def test_it_does_not_use_up_the_run_limits(w, monkeypatch):
    monkeypatch.setenv("AMC_MAX_RUNS_PER_TENANT_PER_HOUR", "1")
    monkeypatch.setenv("AMC_MAX_ACTIVE_RUNS_PER_TENANT", "1")
    _crashed(w, 0)
    runs.create_run_record(f"run-{uuid4().hex}", w["tenant"], w["project"], "fixture", "running", {}, enforce_limits=True)
    with pytest.raises(runs.RunLimitExceeded):
        runs.create_run_record(f"run-{uuid4().hex}", w["tenant"], w["project"], "fixture", "running", {}, enforce_limits=True)
