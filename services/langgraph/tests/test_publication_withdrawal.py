"""Withdrawing a post: only a read-back says it is gone, one request has one effect, and a crash loses nothing."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.persistence import publication_withdrawal, scheduled_claims
from services.langgraph.persistence.database import is_postgres, table, transaction
from services.langgraph.persistence.project_ops import run_scheduler_tick
from services.langgraph.tests.test_project_content_calendar import _FakeLive, _live, _move, _scheduled

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")


class _Removable(_FakeLive):
    """A live stand-in whose removal can lie, time out, or leave the read-back unanswered."""

    can_remove = True

    def __init__(self, *, takes_down: bool = True, remove_error: Exception | None = None):
        super().__init__()
        self.takes_down, self.remove_error, self.blind = takes_down, remove_error, False
        self.remove_calls = 0

    def remove(self, external_ref):
        self.remove_calls += 1
        if self.takes_down:
            self.ledger.clear()
        if self.remove_error:
            raise self.remove_error
        return True

    def verify(self, *, idempotency_key):
        if self.blind:
            raise TimeoutError("read-back timed out")
        return super().verify(idempotency_key=idempotency_key)


def _tick(pid: str) -> list[dict]:
    return run_scheduler_tick(now=datetime.now(timezone.utc), worker_id="w", project_id=pid)["results"]


def _published(monkeypatch, provider: _FakeLive | None = None) -> tuple[str, dict]:
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=datetime.now(timezone.utc) - timedelta(minutes=1))
    if provider is not None:
        _live(monkeypatch, provider)
    assert _tick(pid)[0]["status"] == "DELIVERED"
    return pid, _post(pid)


def _post(pid: str) -> dict:
    return client.get(f"/projects/{pid}/publications").json()["posts"][0]


def _withdraw(pid: str, post: dict, **body):
    return client.post(f"/projects/{pid}/publications/{post['attempt_id']}/withdraw",
                       json={"reason": "wrong price", "expected_state": post["state"], **body})


def _item(pid: str) -> dict:
    return client.get(f"/projects/{pid}/content/items").json()["items"][0]


def _receipts(pid: str) -> list[dict]:
    attempt = client.get(f"/projects/{pid}/publications").json()["attempts"][0]
    return [receipt["payload"] for receipt in attempt["receipts"] if receipt["kind"] == "withdrawal"]


def _abandon(pid: str) -> None:
    """Age the withdrawal's lease, as if its worker had stopped long ago."""
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('scheduled_jobs')} SET updated_at = ? WHERE project_id = ? AND job_kind = 'WITHDRAW'",
                   ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), pid))


def _open_cases(pid: str) -> int:
    from services.langgraph.app.runtime_support import trust_kernel
    from _project_os_support import TENANT

    return trust_kernel().snapshot(tenant_id=TENANT, project_id=pid).open_recovery_cases


# -- the plain path ----------------------------------------------------------


def test_a_dry_run_post_is_withdrawn_and_another_process_agrees(monkeypatch):
    pid, post = _published(monkeypatch)
    assert post["mode"] == "DRY_RUN" and post["public"] is False and post["withdraw_block"] is None
    done = _withdraw(pid, post)
    assert done.status_code == 200, done.text
    assert done.json()["post"]["state"] == "WITHDRAWN" and done.json()["post"]["withdraw_block"] == "ALREADY_WITHDRAWN"
    script = (
        "import sys; from services.langgraph.persistence.project_ops import list_publication_attempts as attempts;"
        "from services.langgraph.persistence.publication_sandbox import SandboxLedger;"
        "a = attempts(sys.argv[1])[0]; print(a.state.value, a.idempotency_key in SandboxLedger(a.tenant_id))"
    )
    env = {**os.environ, "PYTHONPATH": f"{ROOT}:{ROOT / 'services/langgraph'}"}
    if not is_postgres():
        from services.langgraph.persistence import sqlite_db

        env["AMC_DB_PATH"] = str(sqlite_db.DB_PATH)
    seen = subprocess.run([sys.executable, "-c", script, pid], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert seen.stdout.split() == ["WITHDRAWN", "False"], seen.stderr


def test_a_live_post_is_withdrawn_and_its_history_kept(monkeypatch):
    provider = _Removable()
    pid, post = _published(monkeypatch, provider)
    item = _item(pid)
    due = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    assert client.post(f"/projects/{pid}/content/items/{item['content_item_id']}/refresh", json={"due_at": due}).status_code == 201
    assert post["public"] is True
    after = _withdraw(pid, post).json()["post"]
    assert after["state"] == "WITHDRAWN" and after["public"] is False and provider.remove_calls == 1
    assert _item(pid)["state"] == "REFRESH_DUE"
    attempt = client.get(f"/projects/{pid}/publications").json()["attempts"][0]
    assert attempt["external_ref"] == "live:1"
    assert [r["kind"] for r in attempt["receipts"]] == ["dispatch_permit", "execution", "observation", "withdrawal"]
    assert _receipts(pid)[0]["requested_by"] == "writer-1" and _receipts(pid)[0]["reason"] == "wrong price"
    jobs = {job["job_kind"]: job for job in client.get(f"/projects/{pid}/calendar").json()["jobs"]}
    assert jobs["REFRESH"]["status"] == "CANCELLED" and jobs["REFRESH"]["block_reasons"] == ["POST_WITHDRAWN"]
    events = client.get(f"/projects/{pid}/events").json()["events"]
    assert "PUBLISHED" in [e["event_type"] for e in events] and "WITHDRAWN" in [e["event_type"] for e in events]


# -- who may ask, and for what ----------------------------------------------


def test_other_tenants_projects_and_roles_are_refused_and_learn_nothing(monkeypatch):
    pid, post = _published(monkeypatch)
    missing = {**post, "attempt_id": "pub-does-not-exist"}
    other = new_project()["project_id"]
    wrong_project = _withdraw(other, post)
    assert wrong_project.status_code == 404 and wrong_project.json()["detail"] == _withdraw(other, missing).json()["detail"]
    as_user(monkeypatch, "viewer-1", role="viewer")
    assert _withdraw(pid, post).status_code == 403 and _withdraw(pid, post).json() == _withdraw(pid, missing).json()
    as_user(monkeypatch, "admin-2", tenant="tenant-other")
    assert _withdraw(pid, post).status_code == 403 and _withdraw(pid, post).json() == _withdraw(pid, missing).json()
    as_user(monkeypatch, "writer-1")
    assert _post(pid)["state"] == "VERIFIED"


@pytest.mark.parametrize("body", [{"reason": ""}, {"reason": "    "}, {"reason": None}, {"expected_state": "NOPE"}])
def test_a_reason_and_a_known_state_are_required(monkeypatch, body):
    pid, post = _published(monkeypatch)
    assert _withdraw(pid, post, **body).status_code == 422 and _post(pid)["state"] == "VERIFIED"


def test_a_changed_post_and_a_repeat_request_have_no_effect(monkeypatch):
    provider = _Removable()
    pid, post = _published(monkeypatch, provider)
    assert _withdraw(pid, post, expected_state="UNCERTAIN").status_code == 409 and provider.remove_calls == 0
    assert _withdraw(pid, post).status_code == 200
    assert _withdraw(pid, post).status_code == 409
    assert _withdraw(pid, post, expected_state="WITHDRAWN").status_code == 409
    assert provider.remove_calls == 1 and len(_receipts(pid)) == 1


def test_two_simultaneous_requests_make_one_withdrawal(monkeypatch):
    provider = _Removable()
    pid, post = _published(monkeypatch, provider)
    together, begin, codes = threading.Barrier(2), publication_withdrawal._begin, []

    def paused(*args, **kwargs):
        together.wait(10)  # both have already read VERIFIED
        return begin(*args, **kwargs)

    monkeypatch.setattr(publication_withdrawal, "_begin", paused)
    threads = [threading.Thread(target=lambda: codes.append(_withdraw(pid, post).status_code)) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert sorted(codes) == [200, 409] and provider.remove_calls == 1 and _post(pid)["state"] == "WITHDRAWN"


@pytest.mark.parametrize("attribute", ["missing", "false"])
def test_a_channel_that_cannot_remove_says_so_before_anyone_confirms(monkeypatch, attribute):
    provider = _FakeLive()
    if attribute == "false":
        provider.can_remove = False
    pid, post = _published(monkeypatch, provider)
    assert post["withdraw_block"] == "REMOVAL_NOT_SUPPORTED"
    refused = _withdraw(pid, post)
    assert refused.status_code == 409 and "REMOVAL_NOT_SUPPORTED" in refused.text and _post(pid)["state"] == "VERIFIED"


def test_only_the_provider_that_published_may_be_asked(monkeypatch):
    pid, _ = _published(monkeypatch, _Removable())
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")
    assert _post(pid)["withdraw_block"] == "PROVIDER_UNAVAILABLE" and _post(pid)["public"] is True


# -- the read-back decides ---------------------------------------------------


def test_a_provider_that_says_true_but_leaves_the_post_up_is_reported_as_still_public(monkeypatch):
    provider = _Removable(takes_down=False)
    pid, post = _published(monkeypatch, provider)
    after = _withdraw(pid, post).json()["post"]
    assert after["state"] == "VERIFIED" and after["error"] == "WITHDRAWAL_STILL_PUBLIC" and after["public"] is True
    assert _receipts(pid)[0]["remove_returned"] is True and _receipts(pid)[0]["matches"] is False
    assert _item(pid)["state"] == "VERIFIED" and after["withdraw_block"] is None
    provider.takes_down = True
    assert _withdraw(pid, after).json()["post"]["state"] == "WITHDRAWN" and _post(pid)["error"] is None


def test_a_timeout_after_the_post_went_down_ends_correctly_without_a_second_removal(monkeypatch):
    provider = _Removable(remove_error=TimeoutError("no answer"))
    pid, post = _published(monkeypatch, provider)
    assert _withdraw(pid, post).json()["post"]["state"] == "WITHDRAWN" and provider.remove_calls == 1
    assert _receipts(pid)[0]["remove_returned"] == "TimeoutError"


def test_an_unanswered_read_back_is_unknown_and_settled_later(monkeypatch):
    provider = _Removable()
    pid, post = _published(monkeypatch, provider)
    provider.blind = True
    after = _withdraw(pid, post).json()["post"]
    assert after["state"] == "WITHDRAWAL_UNCERTAIN" and after["public"] is True and after["withdraw_block"] == "WITHDRAWAL_IN_PROGRESS"
    assert _withdraw(pid, after).status_code == 409
    assert _open_cases(pid) == 1
    provider.blind = False
    _abandon(pid)
    assert _tick(pid)[0]["status"] == "WITHDRAWN"
    assert provider.remove_calls == 1 and _open_cases(pid) == 0 and _item(pid)["state"] == "REFRESH_DUE"


def test_when_tries_run_out_it_stays_unknown_until_a_person_asks_again(monkeypatch):
    provider = _Removable(takes_down=False)
    pid, post = _published(monkeypatch, provider)
    provider.blind = True
    _withdraw(pid, post)
    for _ in range(scheduled_claims.MAX_CLAIMS + 1):
        _abandon(pid)
        _tick(pid)
    stuck = _post(pid)
    assert stuck["state"] == "WITHDRAWAL_UNCERTAIN" and stuck["withdraw_block"] is None and _open_cases(pid) == 1
    assert provider.remove_calls == 1  # nothing was removed blind while nobody could see the result
    provider.blind, provider.takes_down = False, True
    assert _withdraw(pid, stuck).json()["post"]["state"] == "WITHDRAWN" and _open_cases(pid) == 0


# -- crashes, freezes, edits -------------------------------------------------


@pytest.mark.parametrize("crash_at, removals", [("before", 1), ("after", 1)])
def test_a_crash_after_the_intent_is_recovered(monkeypatch, crash_at, removals):
    provider = _Removable()
    pid, post = _published(monkeypatch, provider)

    class Died(BaseException):
        pass

    def died(*args, **kwargs):
        raise Died

    with monkeypatch.context() as crash:
        crash.setattr(publication_withdrawal, "run_withdrawal" if crash_at == "before" else "_record", died)
        with pytest.raises(Died):
            publication_withdrawal.request_withdrawal(
                project_id=pid, attempt_id=post["attempt_id"], actor="writer-1", reason="wrong price", expected_state="VERIFIED")
    assert _post(pid)["state"] == "WITHDRAWING" and _post(pid)["public"] is True
    _abandon(pid)
    assert [r["status"] for r in _tick(pid)] == ["WITHDRAWN"]
    assert provider.remove_calls == removals and _post(pid)["state"] == "WITHDRAWN" and _tick(pid) == []


def test_a_freeze_allows_withdrawing_and_still_blocks_publishing(monkeypatch):
    provider = _Removable()
    pid, post = _published(monkeypatch, provider)
    made = client.post("/actions/freezes", json={"scope_kind": "PROJECT", "scope_ref": pid, "reason": "incident"})
    assert made.status_code == 201, made.text
    second = _scheduled(monkeypatch, pid, when=datetime.now(timezone.utc) - timedelta(minutes=1))
    assert _withdraw(pid, post).json()["post"]["state"] == "WITHDRAWN"
    (blocked,) = _tick(pid)
    assert blocked["job_id"] == second["job"]["job_id"] and blocked["status"] == "BLOCKED"
    assert blocked["reasons"][0].startswith("DISPATCH_FROZEN:") and provider.publish_calls == 1


def test_editing_the_content_does_not_cancel_a_withdrawal(monkeypatch):
    provider = _Removable()
    pid, post = _published(monkeypatch, provider)
    monkeypatch.setattr(publication_withdrawal, "run_withdrawal", lambda *a, **k: {})
    _withdraw(pid, post)
    monkeypatch.undo()
    as_user(monkeypatch, "writer-1")
    _live(monkeypatch, provider)
    item = _item(pid)
    revised = client.post(f"/projects/{pid}/content/items/{item['content_item_id']}/revise", json={"expected_version": item["version"], "body_patch": {"hook": "New"}})
    assert revised.status_code == 200, revised.text
    (job,) = [j for j in client.get(f"/projects/{pid}/calendar").json()["jobs"] if j["job_kind"] == "WITHDRAW"]
    assert job["status"] == "PENDING"
    assert client.post(f"/projects/{pid}/scheduled-jobs/{job['job_id']}/cancel").status_code == 409
    assert "WITHDRAW" not in {e["job_kind"] for e in client.get(f"/projects/{pid}/calendar/entries?include_closed=true").json()["entries"]}
    assert _tick(pid)[0]["status"] == "WITHDRAWN" and _item(pid)["state"] == "REFRESH_DUE"


def test_publishing_again_needs_a_new_version_and_a_new_approval(monkeypatch):
    provider = _Removable()
    pid, post = _published(monkeypatch, provider)
    _withdraw(pid, post)
    item_id = _item(pid)["content_item_id"]
    ref, due = f"/projects/{pid}/content/items/{item_id}", (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()

    def approve() -> None:
        for target in ("IN_PRODUCTION", "REVIEW"):
            assert _move(pid, item_id, target).status_code == 200
        as_user(monkeypatch, "editor-1", role="reviewer")
        assert _move(pid, item_id, "APPROVED").status_code == 200
        as_user(monkeypatch, "writer-1")
        assert _move(pid, item_id, "READY").status_code == 200

    approve()
    same_version = client.post(f"{ref}/schedule", json={"scheduled_for": due})
    assert same_version.status_code == 409 and "withdrawn" in same_version.text
    assert client.post(f"{ref}/revise", json={"expected_version": _item(pid)["version"], "body_patch": {"hook": "Right price"}}).status_code == 200
    assert client.post(f"{ref}/schedule", json={"scheduled_for": due}).status_code == 409  # the new version is not approved
    assert _move(pid, item_id, "REVIEW").status_code == 200
    as_user(monkeypatch, "editor-1", role="reviewer")
    assert _move(pid, item_id, "APPROVED").status_code == 200
    as_user(monkeypatch, "writer-1")
    assert _move(pid, item_id, "READY").status_code == 200
    assert client.post(f"{ref}/schedule", json={"scheduled_for": due}).status_code == 201
    assert _tick(pid)[0]["status"] == "DELIVERED" and provider.publish_calls == 2
    posts = client.get(f"/projects/{pid}/publications").json()["posts"]
    assert sorted((p["state"], p["public"]) for p in posts) == [("VERIFIED", True), ("WITHDRAWN", False)]


def test_the_sqlite_upgrade_keeps_every_attempt_and_receipt(tmp_path, monkeypatch):
    """The upgrade rebuilds the parent table; with foreign keys on, that would delete the receipts."""
    from services.langgraph.persistence import sqlite_db

    path = str(tmp_path / "old.db")
    monkeypatch.setattr(sqlite_db, "DB_PATH", path)
    steps = sqlite_db._MIGRATIONS
    monkeypatch.setattr(sqlite_db, "_MIGRATIONS", [step for step in steps if step[0] < 26])
    sqlite_db.init_db()
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO publication_attempts (attempt_id, tenant_id, project_id, content_item_id, provider, mode, state, request_hash,"
                   " idempotency_key, readback, created_at, updated_at, sent_at) VALUES ('a','t','p','c','x','LIVE','VERIFIED','h','k','{}',?,?,?)", (now, now, now))
        db.execute("INSERT INTO publication_receipts VALUES ('r','a','t','p','execution','{}','h',?)", (now,))
    monkeypatch.setattr(sqlite_db, "_MIGRATIONS", steps)
    sqlite_db.init_db()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT attempt_id, sent_at FROM publication_attempts").fetchall() == [("a", now)]
        assert db.execute("SELECT receipt_id, attempt_id FROM publication_receipts").fetchall() == [("r", "a")]
        db.execute("UPDATE publication_attempts SET state = 'WITHDRAWING'")
        assert db.execute("PRAGMA foreign_key_list(publication_receipts)").fetchall()[0][2] == "publication_attempts"
