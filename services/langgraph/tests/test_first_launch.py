"""What a first launch relies on: the schema check behind /ready, the first-launch check, and the bootstrap SQL.

The PostgreSQL tests run only on an ephemeral local server (AMC_EPHEMERAL_POSTGRES_DSN); otherwise they are
skipped as NOT_RUN. CI runs them in "Backend on PostgreSQL"; the image itself is proven by container_smoke.py.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from scripts import first_launch, schema_expectations
from services.langgraph.app.main import app
from services.langgraph.persistence import schema_readiness

mig = first_launch.migrations
ROOT = Path(__file__).resolve().parents[3]
DSN = os.environ.get("AMC_EPHEMERAL_POSTGRES_DSN")
needs_pg = pytest.mark.skipif(not DSN, reason="AMC_EPHEMERAL_POSTGRES_DSN not set: first-launch database checks NOT_RUN")
REF = "abcdefghijklmnopqrst"
OWNER, REVIEWER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def scratch():
    with mig.scratch_database(DSN) as db:
        mig.run_sql(db, mig.SHIM.read_text(encoding="utf-8"))
        yield db


def _execute(dsn: str, query: str) -> None:
    with psycopg.connect(dsn) as conn:
        conn.execute(query)


def _ready(monkeypatch, dsn: str):
    monkeypatch.setenv("AMC_DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("AMC_DB_POOL_MAX", "0")
    monkeypatch.setenv("DATABASE_URL", dsn)
    return TestClient(app).get("/ready")


# ----------------------------------------------------------------------------- /ready
def test_every_migration_has_an_expectation():
    """Runs without PostgreSQL, so a new migration without a regenerated file fails everywhere."""
    expected = schema_readiness.expected_objects()
    assert list(expected) == [path.name for path in mig.migration_files()], "run scripts/schema_expectations.py"
    assert all(expected.values())


@needs_pg
def test_expectations_match_a_clean_replay():
    assert schema_expectations.main(["--dsn", DSN, "--check"]) == 0


@needs_pg
def test_ready_refuses_an_empty_database_and_accepts_a_migrated_one(monkeypatch, scratch):
    empty = _ready(monkeypatch, scratch)
    assert empty.status_code == 503
    assert any("migrations are not applied" in error for error in empty.json()["errors"])
    mig.apply_all(scratch)
    full = _ready(monkeypatch, scratch)
    assert full.status_code == 200, full.json()["errors"]


@needs_pg
def test_ready_names_the_first_missing_migration(monkeypatch, scratch):
    files = mig.migration_files()
    mig.apply_all(scratch, files[:-1])
    response = _ready(monkeypatch, scratch)
    assert response.status_code == 503
    assert f"1 of {len(files)}" in response.text and files[-1].name in response.text


@needs_pg
def test_ready_sees_a_constraint_that_was_put_back_to_an_older_definition(monkeypatch, scratch):
    mig.apply_all(scratch)
    last = mig.migration_files()[-1]
    mig.run_sql(scratch, mig.rollback_file(last).read_text(encoding="utf-8"))
    assert last.name in _ready(monkeypatch, scratch).text


# ----------------------------------------------------------------------------- first launch
@pytest.mark.parametrize("dsn, matches", [
    (f"postgresql://postgres:x@db.{REF}.supabase.co:5432/postgres", True),
    (f"postgresql://postgres.{REF}:x@aws-0-us-east-1.pooler.supabase.com:5432/postgres", True),
    ("postgresql://postgres:x@db.zzzzzzzzzzzzzzzzzzzz.supabase.co:5432/postgres", False),
    ("postgresql://postgres.other:x@aws-0-us-east-1.pooler.supabase.com:5432/postgres", False),
    (f"postgresql://postgres.{REF}:x@evil.example.com:5432/postgres", False),
    (f"postgresql://postgres:x@db.{REF}.supabase.co.example.com:5432/postgres", False),
    (f"postgresql://postgres:x@db.{REF}.supabase.co:5432/postgres?hostaddr=203.0.113.9", False),
    (f"postgresql://postgres:x@127.0.0.1/postgres?application_name=db.{REF}.supabase.co", False),
])
def test_the_target_must_be_the_confirmed_project(dsn, matches):
    assert first_launch.target_matches_ref(dsn, REF) is matches


def test_an_empty_reference_matches_nothing():
    assert first_launch.target_matches_ref("postgresql://postgres@db..supabase.co/postgres", "") is False


@needs_pg
@pytest.mark.parametrize("applied", [0, 2])
def test_an_empty_database_is_ready_for_review_and_untouched(scratch, applied):
    files = mig.migration_files()
    mig.apply_all(scratch, files[:applied])
    before = mig.snapshot_digest(mig.snapshot(scratch))
    record = first_launch.evaluate(DSN, scratch, REF, True)
    assert (record["status"], record["blockers"]) == (first_launch.READY, [])
    assert [f["name"] for f in record["pending"]] == [p.name for p in files[applied:]]
    assert record["authorizes_execution"] is False
    assert mig.snapshot_digest(mig.snapshot(scratch)) == before
    assert first_launch.evaluate(DSN, scratch, REF, True)["record_sha256"] == record["record_sha256"]


@needs_pg
def test_applying_a_file_invalidates_the_approved_record(scratch):
    files = mig.migration_files()
    before = first_launch.evaluate(DSN, scratch, REF, True)["record_sha256"]
    mig.apply_all(scratch, files[:1])
    assert first_launch.evaluate(DSN, scratch, REF, True)["record_sha256"] != before


@needs_pg
def test_one_row_ends_the_first_launch(scratch):
    mig.apply_all(scratch, mig.migration_files()[:2])
    _execute(scratch, "insert into amc.tenants (tenant_id, name) values ('t', 'T')")
    record = first_launch.evaluate(DSN, scratch, REF, True)
    assert record["blockers"] == ["AMC_TABLES_HAVE_ROWS"] and record["tables_with_rows"] == ["tenants"]


@needs_pg
def test_a_changed_or_incomplete_schema_is_blocked(scratch):
    mig.apply_all(scratch, mig.migration_files()[:2])
    _execute(scratch, "alter table amc.runs drop column pipeline")
    assert "NOT_A_CLEAN_PREFIX" in first_launch.evaluate(DSN, scratch, REF, True)["blockers"]


@needs_pg
def test_a_finished_or_unconfirmed_target_is_blocked(scratch):
    mig.apply_all(scratch)
    record = first_launch.evaluate(DSN, scratch, REF, False)
    assert record["blockers"] == ["TARGET_IS_NOT_THE_CONFIRMED_PROJECT", "NOTHING_PENDING"]
    assert record["status"] == first_launch.BLOCKED


# ----------------------------------------------------------------------------- bootstrap
def _bootstrap(dsn: str, owner: str = OWNER, reviewer: str = REVIEWER) -> subprocess.CompletedProcess:
    values = {"tenant_id": "tenant_1", "tenant_name": "Agency's own", "owner_id": owner, "reviewer_id": reviewer}
    flags = [part for key, value in values.items() for part in ("-v", f"{key}={value}")]
    return subprocess.run([shutil.which("psql") or "psql", "-X", dsn, *flags, "-f",
                           str(ROOT / "supabase/bootstrap/first_tenant.sql")], capture_output=True, text=True, timeout=60)


def _memberships(dsn: str) -> list[tuple]:
    with psycopg.connect(dsn) as conn:
        return conn.execute("select user_id::text, role, allowed_project_ids, active from amc.tenant_memberships order by role").fetchall()


@pytest.fixture
def people(scratch):
    mig.apply_all(scratch)
    _execute(scratch, "alter table auth.users add column email_confirmed_at timestamptz")
    _execute(scratch, f"insert into auth.users values ('{OWNER}', now()), ('{REVIEWER}', now())")
    return scratch


needs_psql = pytest.mark.skipif(not shutil.which("psql"), reason="psql not installed: bootstrap NOT_RUN")


@needs_pg
@needs_psql
def test_bootstrap_creates_two_people_and_repeats_safely(people):
    for _ in range(2):
        result = _bootstrap(people)
        assert result.returncode == 0, result.stderr
    assert _memberships(people) == [(OWNER, "owner", ["*"], True), (REVIEWER, "reviewer", ["*"], True)]


@needs_pg
@needs_psql
@pytest.mark.parametrize("change, people_ids, message", [
    ("select 1", {"reviewer": OWNER}, "two different people"),
    (f"update auth.users set email_confirmed_at = null where id = '{REVIEWER}'", {}, "has not confirmed"),
    (f"delete from auth.users where id = '{OWNER}'", {}, "does not exist"),
])
def test_bootstrap_refuses_and_writes_nothing(people, change, people_ids, message):
    _execute(people, change)
    result = _bootstrap(people, **people_ids)
    assert result.returncode != 0 and message in result.stderr
    assert _memberships(people) == []


@needs_pg
@needs_psql
def test_bootstrap_never_changes_an_existing_membership(people):
    _execute(people, "insert into amc.tenants (tenant_id, name) values ('tenant_1', 'T')")
    _execute(people, f"insert into amc.tenant_memberships (tenant_id, user_id, role) values ('tenant_1', '{OWNER}', 'viewer')")
    result = _bootstrap(people)
    assert result.returncode != 0 and "different role" in result.stderr
    assert _memberships(people) == [(OWNER, "viewer", [], True)]
