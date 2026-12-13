"""HIRQ independent rehearsal on a disposable local PostgreSQL. Writes JSON evidence to argv[1]."""
import json, subprocess, sys, hashlib, threading, time
from pathlib import Path
import psycopg

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
from scripts import db_migrations as mig  # noqa: E402

DSN = "postgresql://amc@127.0.0.1:55440/postgres"
OUT = {}


def metrics(db):
    with psycopg.connect(db) as c:
        q = lambda s: c.execute(s).fetchone()[0]
        return {
            "server_version": q("show server_version"),
            "amc_tables": q("select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='amc' and c.relkind in ('r','p')"),
            "rls_enabled": q("select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='amc' and c.relkind in ('r','p') and c.relrowsecurity"),
            "force_rls": q("select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='amc' and c.relforcerowsecurity"),
            "tenant_isolation_policies": q("select count(*) from pg_policies where schemaname='amc' and policyname='amc_tenant_isolation'"),
            "all_amc_policies": q("select count(*) from pg_policies where schemaname='amc'"),
            "columns": q("select count(*) from information_schema.columns where table_schema='amc'"),
            "functions": q("select count(*) from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='amc'"),
            "security_definer_functions": q("select count(*) from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='amc' and p.prosecdef"),
            "secdef_without_search_path": q("select count(*) from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='amc' and p.prosecdef and not exists (select 1 from unnest(coalesce(p.proconfig,'{}')) x where x like 'search_path=%')"),
            "anon_authenticated_table_grants": q("select count(*) from information_schema.role_table_grants where table_schema='amc' and grantee in ('anon','authenticated')"),
            "public_schema_amc_usage": q("select has_schema_privilege('public','amc','USAGE')"),
            "indexes": q("select count(*) from pg_indexes where schemaname='amc'"),
            "constraints": q("select count(*) from pg_constraint k join pg_namespace n on n.oid=k.connamespace where n.nspname='amc'"),
        }


def psql(db, script, on_error_stop):
    args = ["psql", "-X", "-q", db] + (["-v", "ON_ERROR_STOP=1"] if on_error_stop else [])
    p = subprocess.run(args, input=script, text=True, capture_output=True)
    return p.returncode, p.stderr.strip().splitlines()[-1:] if p.stderr else []


def template(file):
    return (f"begin;\nset local lock_timeout = '5s';\nset local statement_timeout = '120s';\n\\i {file}\ncommit;\n")


files = mig.migration_files()
OUT["inventory"] = {"forward": len(files), "rollback": len(list(mig.ROLLBACK.glob('*.down.sql'))),
                    "order": [p.name for p in files],
                    "missing_rollbacks": [p.name for p in files if not mig.rollback_file(p).exists()]}

# A. clean init via the documented per-file psql template (with ON_ERROR_STOP), filename order
with mig.scratch_database(DSN) as db:
    rc, err = psql(db, open(mig.SHIM).read(), True)
    per = []
    for p in files:
        rc, err = psql(db, template(str(p)), True)
        per.append({"file": p.name, "exit": rc})
    OUT["clean_init_psql_template"] = {"all_exit_0": all(x["exit"] == 0 for x in per), "files": len(per), "metrics": metrics(db)}
    full_snap = mig.snapshot(db)
    # rollback round trip back to shim-only
    mig.rollback_all(db)
    with psycopg.connect(db) as c:
        left = c.execute("select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='amc'").fetchone()[0]
    OUT["rollback_all"] = {"amc_relations_left": left}
    mig.apply_all.__wrapped__ if hasattr(mig.apply_all, "__wrapped__") else None
    for p in files:
        mig.run_sql(db, p.read_text())
    OUT["reapply_after_rollback_matches"] = mig.snapshot_digest(mig.snapshot(db)) == mig.snapshot_digest(full_snap)

# B. psql failure semantics: injected failing file, with and without ON_ERROR_STOP
bad = Path(sys.argv[1]).parent / "bad_migration.sql"
bad.write_text("create table amc.hirq_probe_a(x int);\nselect 1/0;\ncreate table amc.hirq_probe_b(x int);\n")
sem = {}
for stop in (False, True):
    with mig.scratch_database(DSN) as db:
        psql(db, "create schema amc;", True)
        rc, err = psql(db, template(str(bad)), stop)
        with psycopg.connect(db) as c:
            n = c.execute("select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='amc'").fetchone()[0]
        sem["ON_ERROR_STOP=1" if stop else "default"] = {"exit_code": rc, "tables_committed": n, "last_stderr": err}
OUT["psql_failure_semantics"] = sem

# C. lock timeout: hold ACCESS SHARE+ on approvals, apply 21 (needs SHARE lock -> conflicts with ROW EXCLUSIVE holder)
with mig.scratch_database(DSN) as db:
    mig.run_sql(db, open(mig.SHIM).read())
    for p in files[:20]:
        mig.run_sql(db, p.read_text())
    holder = psycopg.connect(db)
    holder.execute("lock table amc.approvals in row exclusive mode")
    t0 = time.time()
    try:
        mig.run_sql(db, files[20].read_text())
        res = "APPLIED_UNEXPECTEDLY"
    except psycopg.errors.LockNotAvailable as e:
        res = "LockNotAvailable"
    except Exception as e:  # noqa: BLE001 - record the class
        res = type(e).__name__
    waited = round(time.time() - t0, 1)
    holder.rollback(); holder.close()
    with psycopg.connect(db) as c:
        idx = c.execute("select count(*) from pg_indexes where schemaname='amc' and indexname like '%brand_os%pending%'").fetchone()[0]
    OUT["lock_timeout"] = {"result": res, "seconds": waited, "file21_index_present_after": idx}

# D. data preservation + data effects of 06 and 21, populated case
with mig.scratch_database(DSN) as db:
    mig.run_sql(db, open(mig.SHIM).read())
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("create table if not exists public.repository_inspections(id bigserial primary key, repo text not null, created_at timestamptz default now())")
        c.execute("insert into public.repository_inspections(repo) select 'r'||g from generate_series(1,25) g")
        has_auth = c.execute("select to_regclass('auth.users') is not null").fetchone()[0]
        if has_auth:
            cols = [r[0] for r in c.execute("select column_name from information_schema.columns where table_schema='auth' and table_name='users'")]
            OUT.setdefault("notes", []).append(f"shim auth.users columns: {cols}")
    def digest(db):
        with psycopg.connect(db) as c:
            ri = c.execute("select md5(string_agg(id||':'||repo, ',' order by id)), count(*) from public.repository_inspections").fetchone()
            au = c.execute("select count(*) from auth.users").fetchone()[0] if c.execute("select to_regclass('auth.users') is not null").fetchone()[0] else None
        return {"repository_inspections": list(ri), "auth_users_count": au}
    before = digest(db)
    for p in files[:5]:
        mig.run_sql(db, p.read_text())
    OUT["data_effect_06_source"] = [l.strip() for l in files[5].read_text().splitlines() if l.strip().lower().startswith(("update", "insert", "delete"))]
    OUT["data_effect_21_source"] = [l.strip() for l in files[20].read_text().splitlines() if l.strip().lower().startswith(("update", "insert", "delete"))]
    for p in files[5:20]:
        mig.run_sql(db, p.read_text())
    after = digest(db)
    OUT["preservation_public_auth"] = {"before": before, "after": after, "unchanged": before == after}

Path(sys.argv[1]).write_text(json.dumps(OUT, indent=1, default=str))
print(json.dumps(OUT, indent=1, default=str)[:6000])
