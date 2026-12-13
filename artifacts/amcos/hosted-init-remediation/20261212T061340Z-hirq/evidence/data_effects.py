"""Populated-case proof of the row effects of migrations 06 (trust kernel backfill) and 21 (Brand OS stale marking)."""
import json, sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path.cwd()))
from scripts import db_migrations as mig  # noqa: E402

DSN = "postgresql://amc@127.0.0.1:55440/postgres"
files = mig.migration_files()
out = {}
with mig.scratch_database(DSN) as db:
    mig.run_sql(db, mig.SHIM.read_text())
    for p in files[:5]:
        mig.run_sql(db, p.read_text())
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("insert into auth.users(id) select gen_random_uuid() from generate_series(1,3)")
        c.execute("insert into amc.tenants(tenant_id, name) values ('t1','T1')")
        c.execute("insert into amc.projects(project_id, tenant_id, name) values ('p1','t1','P1')")
        req = c.execute("""select column_name, data_type from information_schema.columns where table_schema='amc' and table_name='runs'
                           and is_nullable='NO' and column_default is null""").fetchall()
        out["runs_required_cols"] = req
        vals = {"run_id": "r{}", "tenant_id": "t1", "project_id": "p1"}
        for i in range(3):
            cols, args = [], []
            for name, typ in req:
                cols.append(name)
                args.append(vals.get(name, "x").format(i) if typ == "text" else ({"jsonb": "{}"}.get(typ, None)))
            c.execute(f"insert into amc.runs({','.join(cols)}) values ({','.join(['%s']*len(cols))})", args)
        areq = c.execute("""select column_name, data_type from information_schema.columns where table_schema='amc' and table_name='approvals'
                            and is_nullable='NO' and column_default is null""").fetchall()
        out["approvals_required_cols"] = areq
        for i in range(3):
            row = {"approval_id": f"a{i}", "run_id": f"r{i}", "tenant_id": "t1", "project_id": "p1"}
            cols = [n for n, _ in areq]
            c.execute(f"insert into amc.approvals({','.join(cols)}) values ({','.join(['%s']*len(cols))})",
                      [row.get(n, "x") for n in cols])
        before06 = c.execute("select approval_id, status from amc.approvals order by 1").fetchall()
    mig.run_sql(db, files[5].read_text())
    with psycopg.connect(db) as c:
        after06 = c.execute("select approval_id, subject_type, subject_ref, subject_version_ref, authority_ref, policy_version from amc.approvals order by 1").fetchall()
    out["m06"] = {"file": files[5].name, "before": before06, "after": after06}
    for p in files[6:20]:
        mig.run_sql(db, p.read_text())
    with psycopg.connect(db, autocommit=True) as c:
        for i, sub in enumerate(["BRAND_OS_SOURCE"] * 3 + ["RUN_RESULT"] * 2):
            c.execute("""insert into amc.approvals(approval_id, run_id, tenant_id, project_id, reason, status, subject_type, subject_ref,
                         subject_version_ref, authority_ref, policy_version, created_at)
                         values (%s,'r0','t1','p1','x','pending',%s,'subj-1','v1','human-review','amc-approval/v1', now() + (%s||' seconds')::interval)""",
                      (f"dup{i}", sub, str(i)))
        before21 = c.execute("select approval_id, status from amc.approvals where approval_id like 'dup%%' order by 1").fetchall()
    mig.run_sql(db, files[20].read_text())
    with psycopg.connect(db) as c:
        after21 = c.execute("select approval_id, status, stale_reason from amc.approvals where approval_id like 'dup%%' order by 1").fetchall()
        auth_n = c.execute("select count(*) from auth.users").fetchone()[0]
    out["m21"] = {"file": files[20].name, "before": before21, "after": after21}
    out["auth_users_after_all_but_22"] = auth_n
    # rollback of 21 does not restore stale rows
    mig.run_sql(db, mig.rollback_file(files[20]).read_text())
    with psycopg.connect(db) as c:
        out["m21_after_rollback"] = c.execute("select approval_id, status from amc.approvals where approval_id like 'dup%%' order by 1").fetchall()
Path(sys.argv[1]).write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, indent=1, default=str))
