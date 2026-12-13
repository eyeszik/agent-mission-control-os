"""Approval-bound migration execution manifest (v16.1 readiness): bind, rehearse, invalidate. Never executes.

The pure tests always run. The PostgreSQL tests run only on an ephemeral local server
(AMC_EPHEMERAL_POSTGRES_DSN); otherwise they are skipped as NOT_RUN.
"""

import copy
import importlib.util
import os
from pathlib import Path

import pytest

DSN = os.environ.get("AMC_EPHEMERAL_POSTGRES_DSN")
needs_pg = pytest.mark.skipif(not DSN, reason="AMC_EPHEMERAL_POSTGRES_DSN not set: manifest rehearsal NOT_RUN")
ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("db_migrations_manifest", ROOT / "scripts/db_migrations.py")
mig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mig)

IDENTITY = {"server_version_num": 170006, "system_identifier": "7400000000000000001", "database": "postgres",
            "catalog_sha256": "c" * 64}
ROUND_TRIP = {"base_files": [], "pre_sha256": "a", "post_sha256": "b", "rolled_back_sha256": "a",
              "round_trip": True, "error": None}


def _row(**overrides):
    row = {"migration": mig.migration_files()[-1].name, "state": "PENDING", "eligibility": "ELIGIBLE_FOR_APPROVAL_REVIEW",
           "blockers": [], "has_data_effects": False, "history_status": "NOT_APPLIED"}
    row.update(overrides)
    return row


def _manifest(**overrides):
    kwargs = {"candidate": mig.migration_files()[-1], "detect_row": _row(), "identity": dict(IDENTITY),
              "rehearsal": dict(ROUND_TRIP), "backup_id": "pitr-2026-12-10T00:00Z", "history_source": None}
    kwargs.update(overrides)
    return mig.build_manifest(**kwargs)


# ----------------------------------------------------------------------------- pure: binding and blockers
def test_a_clean_manifest_is_ready_for_review_and_never_authorizes_execution():
    m = _manifest()
    assert m["status"] == "READY_FOR_APPROVAL_REVIEW" and m["blockers"] == []
    assert m["authorizes_execution"] is False and m["execution_authorization"] == "SEPARATE_APPROVAL_REQUIRED"
    assert m["migration"]["sha256"] == mig.file_record(mig.migration_files()[-1])["sha256"]
    assert m["target"] == IDENTITY and m["manifest_sha256"] == mig.manifest_digest(m)
    assert m["backup"] == {"id": "pitr-2026-12-10T00:00Z", "status": "DECLARED_UNVERIFIED"}


@pytest.mark.parametrize("overrides, blocker", [
    ({"backup_id": None}, "BACKUP_MISSING"),
    ({"rehearsal": dict(ROUND_TRIP, round_trip=False, error="boom")}, "REHEARSAL_FAILED"),
    ({"identity": dict(IDENTITY, system_identifier=None)}, "TARGET_IDENTITY_INCOMPLETE"),
    ({"detect_row": _row(blockers=["HISTORY_UNKNOWN"], eligibility="UNVERIFIABLE")}, "HISTORY_UNKNOWN"),
])
def test_each_missing_precondition_blocks_the_manifest(overrides, blocker):
    m = _manifest(**overrides)
    assert m["status"] == "BLOCKED" and blocker in m["blockers"]


def test_a_data_effect_migration_needs_the_backup_to_restore():
    assert _manifest(detect_row=_row(has_data_effects=True))["restore"]["restore_requires_backup"] is True
    assert _manifest()["restore"]["restore_requires_backup"] is False


def test_only_the_first_not_applied_file_can_be_the_candidate():
    report = [{"migration": "a.sql", "state": "APPLIED"}, {"migration": "b.sql", "state": "PENDING"},
              {"migration": "c.sql", "state": "PENDING"}]
    assert mig.select_candidate(report, "b.sql")["migration"] == "b.sql"
    for name in ("a.sql", "c.sql", "zz.sql"):
        with pytest.raises(SystemExit):
            mig.select_candidate(report, name)


# ----------------------------------------------------------------------------- pure: invalidation
def test_an_unchanged_manifest_verifies_current_against_its_approval():
    m = _manifest()
    result = mig.verify_manifest(m, dict(IDENTITY), approved_sha256=m["manifest_sha256"])
    assert result == {"status": "CURRENT", "changes": []}


@pytest.mark.parametrize("identity_change, change", [
    ({"catalog_sha256": "d" * 64}, "TARGET_CATALOG_CHANGED"),
    ({"system_identifier": "7400000000000000002"}, "TARGET_IDENTITY_CHANGED"),
    ({"database": "other"}, "TARGET_IDENTITY_CHANGED"),
])
def test_a_changed_target_makes_the_manifest_stale(identity_change, change):
    result = mig.verify_manifest(_manifest(), dict(IDENTITY, **identity_change))
    assert result["status"] == "STALE" and change in result["changes"]


def test_an_approval_for_another_manifest_does_not_carry_over():
    result = mig.verify_manifest(_manifest(), dict(IDENTITY), approved_sha256="0" * 64)
    assert result["status"] == "STALE" and "APPROVAL_NOT_FOR_THIS_MANIFEST" in result["changes"]


def test_an_edited_migration_or_rollback_file_makes_the_manifest_stale(tmp_path):
    candidate = mig.migration_files()[-1]
    (tmp_path / "m").mkdir(), (tmp_path / "r").mkdir()
    (tmp_path / "m" / candidate.name).write_bytes(candidate.read_bytes() + b"\n-- edited\n")
    rollback = mig.rollback_file(candidate)
    (tmp_path / "r" / rollback.name).write_bytes(rollback.read_bytes())
    result = mig.verify_manifest(_manifest(), dict(IDENTITY), migrations_dir=tmp_path / "m", rollback_dir=tmp_path / "r")
    assert result["status"] == "STALE" and result["changes"] == ["MIGRATION_FILE_CHANGED"]
    (tmp_path / "r" / rollback.name).write_text("-- different\n")
    assert "ROLLBACK_FILE_CHANGED" in mig.verify_manifest(
        _manifest(), dict(IDENTITY), migrations_dir=tmp_path / "m", rollback_dir=tmp_path / "r")["changes"]


def test_a_hand_edited_manifest_is_tampered_not_current():
    m = _manifest(backup_id=None)
    forged = copy.deepcopy(m)
    forged["status"], forged["blockers"] = "READY_FOR_APPROVAL_REVIEW", []
    assert mig.verify_manifest(forged, dict(IDENTITY))["status"] == "TAMPERED"


def test_a_blocked_manifest_never_verifies_current():
    result = mig.verify_manifest(_manifest(backup_id=None), dict(IDENTITY))
    assert result["status"] == "BLOCKED" and result["changes"] == ["MANIFEST_BLOCKED"]


def test_rehearsal_refuses_a_non_local_server():
    with pytest.raises(SystemExit):
        mig.rehearse("postgresql://u@db.example.com:5432/postgres", mig.migration_files()[-1])


# ----------------------------------------------------------------------------- PostgreSQL: real rehearsal and drift
@pytest.fixture(scope="module")
def expectations():
    return mig.replay_expectations(DSN)


def _target_missing_last(db):
    mig.run_sql(db, mig.SHIM.read_text(encoding="utf-8"))
    for path in mig.migration_files()[:-1]:
        mig.run_sql(db, path.read_text(encoding="utf-8"))


@needs_pg
def test_manifest_for_the_next_migration_rehearses_and_leaves_the_target_untouched(expectations):
    candidate = mig.migration_files()[-1]
    history = {p.name: "APPLIED" for p in mig.migration_files()[:-1]} | {candidate.name: "NOT_APPLIED"}
    with mig.scratch_database(DSN) as db:
        _target_missing_last(db)
        before = mig.snapshot_digest(mig.snapshot(db))
        m = mig.prepare_manifest(DSN, db, candidate.name, "pitr-test", history=history, expectations=expectations)
        assert mig.snapshot_digest(mig.snapshot(db)) == before, "preparing a manifest must not change the target"
        assert m["status"] == "READY_FOR_APPROVAL_REVIEW", m["blockers"]
        assert m["rehearsal"]["round_trip"] is True and m["rehearsal"]["post_sha256"] != m["rehearsal"]["pre_sha256"]
        assert m["target"]["system_identifier"] and m["target"]["catalog_sha256"]
        assert mig.verify_manifest(m, mig.target_identity(db), approved_sha256=m["manifest_sha256"])["status"] == "CURRENT"
        mig.run_sql(db, "create table amc.zz_partial_effect (id int);")  # an interrupted or out-of-band change
        drift = mig.verify_manifest(m, mig.target_identity(db), approved_sha256=m["manifest_sha256"])
    assert drift["status"] == "STALE" and "TARGET_CATALOG_CHANGED" in drift["changes"]


@needs_pg
def test_without_authoritative_history_the_manifest_is_blocked(expectations):
    candidate = mig.migration_files()[-1]
    with mig.scratch_database(DSN) as db:
        _target_missing_last(db)
        m = mig.prepare_manifest(DSN, db, candidate.name, "pitr-test", history=None, expectations=expectations)
    assert m["status"] == "BLOCKED" and "HISTORY_UNKNOWN" in m["blockers"]
