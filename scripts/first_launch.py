#!/usr/bin/env python3
"""May this database receive its first full set of migrations? Read only on the target; applies nothing.

The per-file procedure (docs/migrations/production-migration-playbook.md §0) identifies production by its live API
and data, and needs a recorded migration history. Before a first launch none of those exist. This check replaces
them with facts that can be proven while the database is still empty:

* the DSN reaches the Supabase project whose reference the owner confirmed in writing;
* what is already applied is an unbroken prefix whose definitions match a clean replay;
* every ``amc`` table has zero rows, so no migration can change or lose data;
* the remaining files, applied in order after that prefix and then rolled back, restore the same catalog.

Any row in any ``amc`` table ends the first launch: from then on only the per-file procedure applies.

    python scripts/first_launch.py --dsn <local PostgreSQL, same major version> --target "$TARGET_DSN" \\
        --project-ref <ref> [--approved-sha256 <digest the owner approved>] [--out record.json]

Exit 0 only when the status is READY_FOR_APPROVAL_REVIEW and, when given, the approved digest still matches. The
record never authorizes anything: applying the files needs its own approval, which names the project and digest.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

sys.path.insert(0, str(Path(__file__).resolve().parent))

import db_migrations as migrations  # noqa: E402

READY, BLOCKED = "READY_FOR_APPROVAL_REVIEW", "BLOCKED"
_POOLER_SUFFIX = ".pooler.supabase.com"
_REDIRECTS = ("hostaddr", "service")


def target_matches_ref(dsn: str, ref: str) -> bool:
    """True when libpq would connect to this Supabase project: its direct host, or a pooler as its user."""
    params = conninfo_to_dict(dsn)
    if not ref or any(params.get(name) for name in _REDIRECTS):
        return False
    host, user = params.get("host") or "", params.get("user") or ""
    if host == f"db.{ref}.supabase.co":
        return True
    return host.endswith(_POOLER_SUFFIX) and "," not in host and user.endswith(f".{ref}")


def tables_with_rows(target_dsn: str) -> list[str]:
    with migrations.readonly_target(target_dsn) as conn:
        names = [r[0] for r in conn.execute("select tablename from pg_tables where schemaname = 'amc' order by 1")]
        query = "select exists (select 1 from {})"
        return [n for n in names if conn.execute(
            sql.SQL(query).format(sql.Identifier("amc", n))).fetchone()[0]]


def rehearse_pending(dsn: str, applied: list[Path], pending: list[Path]) -> str | None:
    """Apply the prefix, then every pending file, then their rollbacks, on a scratch database. None on success."""
    with migrations.scratch_database(dsn) as db:
        migrations.apply_all(db, applied)
        before = migrations.snapshot_digest(migrations.snapshot(db))
        try:
            for path in pending:
                migrations.run_sql(db, path.read_text(encoding="utf-8"))
            for path in reversed(pending):
                migrations.run_sql(db, migrations.rollback_file(path).read_text(encoding="utf-8"))
        except (psycopg.Error, FileNotFoundError) as exc:
            return f"{type(exc).__name__}: {exc}"[:300]
        after = migrations.snapshot_digest(migrations.snapshot(db))
    return None if after == before else "the rollbacks did not restore the starting catalog"


def _prefix_blockers(report: list[dict]) -> list[str]:
    """Anything but matching APPLIED files followed only by PENDING ones."""
    states = [row["state"] for row in report]
    applied = states.count("APPLIED")
    blockers = [] if states == ["APPLIED"] * applied + ["PENDING"] * (len(states) - applied) else ["NOT_A_CLEAN_PREFIX"]
    unmatched = [row for row in report[:applied] if row["definition_status"] != "MATCH"]
    return blockers + (["APPLIED_DEFINITIONS_NOT_MATCHED"] if unmatched else [])


def evaluate(dsn: str, target_dsn: str, ref: str, ref_matches: bool) -> dict:
    """The record for one target. Deterministic, so a re-run on an unchanged target has the same digest."""
    signatures, expected = migrations.replay_expectations(dsn)
    report = migrations.detect_applied(signatures, migrations.readonly_snapshot(target_dsn), expected)
    pending = [migrations.MIGRATIONS / row["migration"] for row in report if row["state"] != "APPLIED"]
    applied = [migrations.MIGRATIONS / row["migration"] for row in report if row["state"] == "APPLIED"]
    populated = tables_with_rows(target_dsn)
    blockers = [] if ref_matches else ["TARGET_IS_NOT_THE_CONFIRMED_PROJECT"]
    blockers += _prefix_blockers(report)
    blockers += ["AMC_TABLES_HAVE_ROWS"] if populated else []
    blockers += [] if pending else ["NOTHING_PENDING"]
    failure = None if blockers else rehearse_pending(dsn, applied, pending)
    blockers += ["REHEARSAL_FAILED"] if failure else []
    record = {
        "schema": "amc-first-launch/v1", "project_ref": ref, "target": migrations.target_identity(target_dsn),
        "applied": [path.name for path in applied], "pending": [migrations.file_record(p) for p in pending],
        "tables_with_rows": populated, "rehearsal_error": failure, "blockers": blockers,
        "status": BLOCKED if blockers else READY, "authorizes_execution": False,
    }
    return {**record, "record_sha256": migrations.manifest_digest(record)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dsn", required=True, help="maintenance DSN on a local, disposable server")
    parser.add_argument("--target", required=True, help="DSN of the database to inspect; opened read only")
    parser.add_argument("--project-ref", required=True, help="Supabase project reference the owner confirmed")
    parser.add_argument("--approved-sha256", help="record_sha256 the owner approved; exit 1 when it no longer matches")
    parser.add_argument("--out", help="also write the record here")
    args = parser.parse_args(argv)
    migrations.assert_ephemeral(args.dsn)
    record = evaluate(args.dsn, args.target, args.project_ref, target_matches_ref(args.target, args.project_ref))
    text = json.dumps(record, indent=1)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    if args.approved_sha256 and args.approved_sha256 != record["record_sha256"]:
        print("APPROVAL_NOT_FOR_THIS_RECORD: the target or the files changed since the approval", file=sys.stderr)
        return 1
    return 0 if record["status"] == READY else 1


if __name__ == "__main__":
    raise SystemExit(main())
