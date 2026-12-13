"""Authority boundary of scripts/db_migrations.py: ``--dsn`` is a local scratch server, ``--target`` is read only.

The pure tests need no database. The PostgreSQL tests run only on an ephemeral local server
(AMC_EPHEMERAL_POSTGRES_DSN) and are otherwise skipped as NOT_RUN; they use a scratch database as the "target",
never a hosted one.
"""

import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("db_migrations_authority", ROOT / "scripts/db_migrations.py")
mig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mig)

DSN = os.environ.get("AMC_EPHEMERAL_POSTGRES_DSN")
needs_pg = pytest.mark.skipif(not DSN, reason="AMC_EPHEMERAL_POSTGRES_DSN not set: authority PostgreSQL checks NOT_RUN")
SECRET = "s3cr3t-pw"


@pytest.fixture(autouse=True)
def _clean_libpq_env(monkeypatch):
    for name in mig._REDIRECTING_ENV:
        monkeypatch.delenv(name, raising=False)


# ----------------------------------------------------------------------------- scratch (--dsn) guard
@pytest.mark.parametrize("dsn", [
    "postgresql://amc@127.0.0.1:5432/postgres",
    "postgresql://amc@localhost/postgres",
    "postgres://amc@[::1]:5432/postgres",
    f"postgresql://amc:{SECRET}@127.0.0.1:5432/postgres?hostaddr=127.0.0.1",
])
def test_local_scratch_dsn_is_accepted(dsn):
    mig.assert_ephemeral(dsn)


@pytest.mark.parametrize("dsn", [
    f"postgresql://amc:{SECRET}@db.example.supabase.co:5432/postgres",
    # The URL authority says localhost, but libpq connects to the query-parameter host/hostaddr.
    f"postgresql://amc:{SECRET}@localhost/postgres?host=db.example.supabase.co",
    f"postgresql://amc:{SECRET}@127.0.0.1/postgres?hostaddr=203.0.113.5",
    f"postgresql://amc:{SECRET}@localhost/postgres?service=prod",
    f"postgresql://amc:{SECRET}@localhost,db.example.supabase.co/postgres",
    f"host=127.0.0.1 user=amc password={SECRET} dbname=postgres",  # keyword form: not accepted as scratch
    "postgresql:///postgres?host=/var/run/postgresql",  # socket of an unknown server
])
def test_non_ephemeral_scratch_dsn_is_refused_without_leaking_the_password(dsn):
    with pytest.raises(SystemExit, match="refusing non-local") as exc:
        mig.assert_ephemeral(dsn)
    assert SECRET not in str(exc.value)


@pytest.mark.parametrize("name,value", [("PGHOSTADDR", "203.0.113.5"), ("PGSERVICE", "prod"),
                                        ("PGSERVICEFILE", "/tmp/pg_service.conf")])
def test_libpq_environment_that_can_redirect_a_local_dsn_is_refused(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit, match=name):
        mig.assert_ephemeral("postgresql://amc@127.0.0.1:5432/postgres")


@pytest.mark.parametrize("command", ["apply", "rollback", "mapping", "backfill"])
def test_commands_that_write_to_dsn_refuse_a_target(command):
    # apply/rollback/mapping/backfill act on --dsn only; a --target would let an operator believe the target was
    # migrated (or point the wrong DSN at the wrong flag). Refused before any connection is opened.
    with pytest.raises(SystemExit, match=f"refusing {command} with --target"):
        mig.main([command, "--dsn", "postgresql://amc@127.0.0.1:1/postgres",
                  "--target", f"postgresql://amc:{SECRET}@db.example.supabase.co/postgres"])


def test_hosted_dsn_passed_as_scratch_is_refused_even_with_a_target():
    with pytest.raises(SystemExit, match="refusing non-local") as exc:
        mig.main(["detect", "--dsn", f"postgresql://amc:{SECRET}@db.example.supabase.co/postgres",
                  "--target", "postgresql://amc@127.0.0.1:1/postgres"])
    assert SECRET not in str(exc.value)


def test_target_commands_are_exactly_the_read_only_ones():
    assert set(mig.TARGET_COMMANDS) == {"detect", "manifest", "verify-manifest"}


# ----------------------------------------------------------------------------- target (--target) is read only
@needs_pg
def test_target_transaction_is_server_confirmed_read_only_and_rejects_writes():
    psycopg = pytest.importorskip("psycopg")
    with mig.scratch_database(DSN) as target:
        with mig.readonly_target(target) as conn:
            assert conn.execute("show transaction_read_only").fetchone()[0] == "on"
            with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
                conn.execute("create table probe_write(x int)")
        with psycopg.connect(target) as check:
            assert check.execute("select to_regclass('public.probe_write')").fetchone()[0] is None


@needs_pg
def test_target_connection_is_closed_and_rolled_back_after_an_error():
    pytest.importorskip("psycopg")
    with mig.scratch_database(DSN) as target:
        holder = {}
        with pytest.raises(RuntimeError):
            with mig.readonly_target(target) as conn:
                holder["conn"] = conn
                raise RuntimeError("boom")
        assert holder["conn"].closed


@needs_pg
def test_detect_reads_the_target_and_leaves_its_catalog_unchanged():
    pytest.importorskip("psycopg")
    with mig.scratch_database(DSN) as target:
        mig.run_sql(target, mig.SHIM.read_text(encoding="utf-8"))
        before = mig.snapshot_digest(mig.snapshot(target))
        assert mig.main(["detect", "--dsn", DSN, "--target", target]) == 0
        assert mig.snapshot_digest(mig.snapshot(target)) == before


@needs_pg
def test_unreachable_target_fails_without_leaking_the_password():
    psycopg = pytest.importorskip("psycopg")
    with pytest.raises(psycopg.OperationalError) as exc:
        with mig.readonly_target(f"postgresql://amc:{SECRET}@127.0.0.1:1/postgres?connect_timeout=2"):
            pass
    assert SECRET not in str(exc.value)


@needs_pg
def test_target_refused_by_the_server_is_an_error_not_a_result():
    psycopg = pytest.importorskip("psycopg")
    with pytest.raises(psycopg.OperationalError) as exc:
        with mig.readonly_target(f"{DSN.rsplit('/', 1)[0]}/amc_db_that_does_not_exist_{os.getpid()}"):
            pass
    assert "does not exist" in str(exc.value)
