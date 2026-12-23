# Production migration playbook: Expand → Backfill → Contract

This is the ordered procedure for moving the AMC schema forward on the production PostgreSQL / Supabase database, and for reversing it. Every SQL step is a committed file. Every check below is executed by `services/langgraph/tests/test_migration_roundtrip.py` on a disposable PostgreSQL server, and CI runs it in the `Backend on PostgreSQL` job.

| Artifact | Location |
| --- | --- |
| Forward migrations (expand) | `supabase/migrations/*.sql`, applied in filename order |
| Compensating rollbacks | `supabase/rollback/<migration>.down.sql`, generated from catalog diffs by `python scripts/db_migrations.py rollback` |
| Field-level mapping | `acceptance/migration_mapping.json`; summary in [`sqlite-to-postgres-mapping.md`](sqlite-to-postgres-mapping.md) |
| Tooling | `scripts/db_migrations.py`. Its scratch `--dsn` must resolve to loopback after libpq parsing (`assert_ephemeral`), and it is the only connection the tool writes. A hosted `--target` is accepted only by `detect`/`manifest`/`verify-manifest`, in a server-confirmed READ ONLY transaction. Write commands refuse `--target`. The tool never applies to production. |

This playbook does not change who runs the production migration step or when; it adds the guards, the rollback and the evidence. The repository does not define a production migration runner or ledger: [`docs/production-activation.md`](../production-activation.md) §1 covers the hosts only, and AMC writes no ledger table. Until the owner names the runner that applied production and where it records history, that history is **UNKNOWN**. See §0b.

## 0. Preconditions (stop if any fails)

**0a. Verify the target, independently of its name.** A database is production only when at least two of these agree, and the owner confirms in writing:

- the production API deployment's `DATABASE_URL` host is `db.<ref>.supabase.co` (or its pooler) for that ref; the owner reads the host in the deployment dashboard and never shares the password;
- `GET <production API>/ready` returns 200 and `GET /version` reports the deployed commit;
- the database's own catalog holds the `amc` schema with live data (`select count(*) from amc.runs`, `select max(created_at) from amc.runs`).

**First launch:** before the first deployment there is no production API and no live data, so use §0e instead of this rule. It applies only while every `amc` table is empty.

On a **clean target** (first initialization, no `amc` schema), the third source cannot corroborate anything: "`amc` absent" is the expected observation, not evidence of identity. In that case **both** of the first two sources are required, plus the owner's written confirmation. The catalog check is then only a precondition (`detect` reports every file `PENDING` and no `amc` objects).

A paused project is never restored to find out. Restore only after the target is verified, as a decision of its own.

**0b. Observe the catalog and reconcile it with history, read only.** Four things are kept separate here, and none of them stands in for another:

| Concept | Source | What it can show |
|---|---|---|
| Catalog observation | `scripts/db_migrations.py detect` (below) | which signature objects exist **by name** now |
| Recorded history | the runner that applied production (owner names it). If the Supabase CLI was used, read `select * from supabase_migrations.schema_migrations` read only; check this, do not assume it | which files were run, and when |
| Reconciliation | the operator, comparing the two above plus object definitions | consistent, divergent, partial or ambiguous |
| Replay eligibility | §0b stop rules, then a separate approval | at most "eligible for approval review", never permission to run |

```bash
python scripts/db_migrations.py detect --dsn postgresql://<user>@127.0.0.1:<port>/postgres --target "$READ_ONLY_TARGET_DSN"
```

`--dsn` is a local, disposable server, which replays the migrations to learn each one's signature (the stable keys it adds that survive to the final migration). `--target` is queried inside a `READ ONLY` transaction and is never migrated. `test_migration_detect.py` proves the result at several prefixes and that the target's catalog is unchanged.

Each row keeps `state`, `present`, `expected` and `missing_examples`, and also carries descriptive decision fields (tested in `test_migration_decision.py` and, natively, in `test_migration_detect.py`):

| Field | Values | Meaning |
|---|---|---|
| `definition_status` | `MATCH` / `MISMATCH` / `PARTIAL` / `UNVERIFIABLE` | Present index (uniqueness, columns, operator classes, predicate, validity), policy (roles, command, permissiveness, `USING`, `WITH CHECK`) and function (result, security, volatility, config, definition digest) properties against the scratch replay. A different server major version is `UNVERIFIABLE`, never `MATCH`. |
| `sequence_status` | `CONSISTENT` / `GAP` / `UNKNOWN` | `GAP`: not fully present while a later file is. AMC defines no out-of-order execution, so a gap is unexplained. |
| `history_status`, `history_source` | `UNKNOWN`, `null` | `detect` reads no ledger. |
| `has_data_effects` | bool | the file contains `UPDATE` / `INSERT` / `DELETE` |
| `reconciliation` | `UNVERIFIABLE` while history is unknown | |
| `blockers`, `eligibility` | `INELIGIBLE` / `UNVERIFIABLE` | With unknown history no row is ever `ELIGIBLE_FOR_APPROVAL_REVIEW`. A fully present, matching file is `INELIGIBLE` with `ALREADY_PRESENT` (no replay needed). Every file after one that is not `APPLIED` with matching definitions is `INELIGIBLE` with `EARLIER_MIGRATION_NOT_APPLIED`, so at most the first missing file can be put up for review. |

The command exits 0 whenever it completes; the exit status says nothing about any migration.

What `detect` does **not** prove:

- **It is not history.** A migration whose objects were dropped later reads `PENDING`, even though it was applied. For a single-object migration such as `20261122_amc_brand_os_pending_approval_unique_v1.sql`, one missing index gives `PENDING`, not `PARTIAL`.
- **Names are not definitions.** Index, policy and function signatures are matched by name only. A same-name index that is not unique, has a different predicate or covers different columns still reads `APPLIED`. The same holds for an `amc_tenant_isolation` policy with a different `USING` clause, or a changed `amc.current_tenant_id()` body. Columns and constraints are compared with their definitions.
- **It cannot see data changes.** No catalog read shows whether a migration's `UPDATE` ran. `20260824_amc_trust_kernel_v1.sql` and `20261122_…` both rewrite rows.

**Stop, and do not select any file for replay, if any of these holds:**

1. any migration is `PARTIAL` or `UNDETECTABLE`;
2. the `APPLIED` rows are not one contiguous prefix (a `PENDING` file sits before an `APPLIED` one);
3. recorded history is missing, unreadable or conflicting. Treat it as UNKNOWN, never as "not applied";
4. history says a file was applied but `detect` says `PENDING` or `PARTIAL` (divergence: an object was dropped or never created);
5. a `PENDING` file contains `UPDATE`/`INSERT`/`DELETE` and history cannot show it never ran on this database;
6. an object of an `APPLIED` file has a definition that differs from a clean replay. Compare, read only, `pg_get_indexdef(indexrelid)`, `indisunique` and `pg_get_expr(indpred, indrelid)` from `pg_index`, `qual`/`with_check` from `pg_policies`, and `pg_get_functiondef` against the same values on the `--dsn` scratch replay. For 20261122, expect a **unique** index on `(tenant_id, project_id, subject_ref, subject_type)` with the `status = 'pending'` and Brand OS subject-type predicate;
7. the target was not verified under §0a.

A file passes these checks only when history shows it was never applied, `detect` shows `PENDING` and every earlier file is `APPLIED` with matching definitions. Even then, it is only *eligible for approval review*: the apply step in §1 still needs its own approval, and a clean `detect` result or exit code 0 never authorizes it.

**0c. Read-only preflight for the pending files:**

```sql
select count(*) as approvals from amc.approvals;
select tenant_id, project_id, subject_ref, subject_type, count(*) as n
  from amc.approvals
 where status = 'pending' and subject_type in ('BRAND_OS_SOP_ADOPTION','BRAND_OS_SOURCE')
 group by 1,2,3,4 having count(*) > 1;   -- rows the uniqueness migration will mark stale
```


1. Take a point-in-time backup and record its id. The rollbacks restore **schema only**. `20260824_amc_trust_kernel_v1.down.sql` carries `DATA CHANGE NOT REVERSED`, because its up migration rewrites rows; those rows come back only from the backup.
2. CI is green on the exact commit being deployed, including `Backend on PostgreSQL (migrations + pytest)`, which runs the round-trip suite.
3. Pick the upgrade path:
   - From the last known production state (prior baseline `bb91590a`), the upgrade applies only the newer files. The suite proves this produces the same catalog as a clean init, and that no already-applied file was edited in place.

**0d. Approval-bound execution manifest (after the backup in 0c, before any approval):**

`detect` describes; the manifest binds. It ties one candidate file to everything an approver is deciding on, and its `manifest_sha256` is the value the approval records through the existing approval path. It never applies anything: `authorizes_execution` is always `false`, and running the file in §1 still needs its own, separate production approval.

```bash
python scripts/db_migrations.py manifest --dsn "$EPHEMERAL_DSN" --target "$TARGET_DSN" \
  --migration <next file> --backup-id <id from 0c> --history history.json --out manifest.json
python scripts/db_migrations.py verify-manifest --dsn "$EPHEMERAL_DSN" --target "$TARGET_DSN" \
  --manifest manifest.json --approved-sha256 <digest the approval recorded>
```

| Field | What it binds |
| --- | --- |
| `target` | `server_version_num`, `system_identifier` (from `pg_control_system()`), `database`, and a sha256 of the catalog, all read in a `READ ONLY` transaction. An unreadable `system_identifier` is `TARGET_IDENTITY_INCOMPLETE`, never guessed. |
| `migration` | File name and sha256 of its bytes. Only the first file that is not `APPLIED` is accepted (§0b). |
| `detect`, `history_source` | The §0b decision row for that file, and the sha256 of the history file it was given. Without authoritative history the row carries `HISTORY_UNKNOWN` and the manifest is `BLOCKED`. |
| `rehearsal` | On a scratch database on `--dsn` (local only): every earlier file, then the candidate, then its rollback. `round_trip` is true only when the rollback restores the pre-candidate catalog exactly and the candidate changed something. |
| `backup`, `restore` | The id from 0c (`DECLARED_UNVERIFIED`: the tool cannot see provider backups, so the approver confirms it exists), the rollback's sha256, and `restore_requires_backup` when the file changes data or its rollback carries `DATA CHANGE NOT REVERSED`. |

`status` is `READY_FOR_APPROVAL_REVIEW` only with an empty `blockers` list. `verify-manifest` exits 0 only when it reports `CURRENT`:

- `STALE` means something changed since the manifest was made: `MIGRATION_FILE_CHANGED`, `ROLLBACK_FILE_CHANGED`, `TARGET_IDENTITY_CHANGED`, `TARGET_CATALOG_CHANGED`, or `APPROVAL_NOT_FOR_THIS_MANIFEST`. The approval no longer applies. Build a new manifest and get a new approval.
- `TAMPERED` means the manifest's own digest no longer matches its contents.
- `BLOCKED` means it was never ready.

Run `verify-manifest` immediately before the §1 apply. After a failed or interrupted apply, the effect is unknown. Re-run `detect` and build a fresh manifest before any retry: a `TARGET_CATALOG_CHANGED` result is exactly that case, and the old approval must not be reused.

Limits: the catalog digest covers schema objects, not row data, so a data-only change on the target between manifest and apply is not detected. The rehearsal replays the repository's files on an empty scratch database, not a copy of the target's data.

**0e. First launch (empty database, no production API yet).** The rules above identify production by its live API, its data and a recorded history. Before a first launch none of those exist, so they could never pass. `scripts/first_launch.py` replaces them with facts that can be proven while the database is empty:

| Instead of | It checks |
|---|---|
| A live API and live data (§0a) | The DSN reaches the Supabase project whose reference the owner confirmed in writing |
| Recorded history (§0b stop rules 3 to 5) | Every `amc` table has zero rows, so no migration can change or lose data |
| One manifest per file (§0d) | What is applied is an unbroken prefix with matching definitions, and the remaining files rehearse cleanly in order and roll back to the same catalog |

```bash
python scripts/first_launch.py --dsn "$EPHEMERAL_DSN" --target "$TARGET_DSN" --project-ref <ref> --out record.json
```

`--dsn` must be a local server of the same major version as the target. The backup (0c) and the CI check still apply. The command reads the target only. `READY_FOR_APPROVAL_REVIEW` is not permission: the owner approves the record's `record_sha256`, naming the project, and that one approval covers exactly the files it lists.

Immediately before applying, run it again with `--approved-sha256 <digest>`; it exits 0 only if nothing changed. Then apply the listed files in order as in §1, one transaction each, with a receipt per file. If one fails, stop: the approval no longer matches, so make a new record.

One row in any `amc` table ends the first launch for good. From then on only §0a to §0d apply.

## 1. Expand (additive, online)

Apply only the files that passed every §0b check (or are listed in an approved §0e record) and whose apply step was approved, in order, one transaction per file, with bounded locks. "`PENDING` in `detect`" on its own never qualifies a file:

```sql
-- run as: psql -X -v ON_ERROR_STOP=1 "$DSN" -f <this wrapper>   (stop at the first non-zero exit)
begin;
set local lock_timeout = '5s';        -- never queue behind a long transaction
set local statement_timeout = '120s';
\i supabase/migrations/<file>.sql
commit;
```

`ON_ERROR_STOP=1` is mandatory. Without it, an error inside the file makes `commit` roll back, but psql still exits 0, so the runner treats a failed file as applied and moves on. Atomicity is per file, not across the set: a failure at file *k* leaves files 1…*k−1* committed. Only one runner may apply at a time. Keep one receipt per file (filename, sha256, start/end UTC, exit code) outside the database.

`scripts/db_migrations.py apply` uses exactly these settings. If a lock times out, nothing is applied: retry outside peak load, never raise the timeout to force it through.

The first 19 migrations are expand steps:
- `create … if not exists`, new indexes, added nullable columns;
- constraint widenings that only admit new values (`approval_stale_status_v1`, `durable_intent_uncertainty_v2`).

None of those 19 needs `CREATE INDEX CONCURRENTLY`, because each index is created together with its new table. A future index on a populated table must use `CONCURRENTLY`, outside a transaction, as its own file.

**Review of the two newer files.**

| File | What it does | Locks and data | Rollback |
|---|---|---|---|
| `20261121_amc_tenant_rls_v1.sql` | Adds `amc.current_tenant_id()`; enables (not forces) RLS on every `amc` table; adds `amc_tenant_isolation` on the 84 tables with `tenant_id`. | `ENABLE ROW LEVEL SECURITY` takes a brief `ACCESS EXCLUSIVE` lock on each table, all in one transaction. If any table is busy for 5 s, the whole file aborts and nothing changes. No data change. The owning backend role stays exempt, so behaviour is unchanged while `AMC_DB_RLS_MODE=off`. | Generated; restores the pre-RLS catalog exactly (tested). |
| `20261122_amc_brand_os_pending_approval_unique_v1.sql` | Marks duplicate pending Brand OS approvals `stale` (keeps the earliest), then builds a partial unique index on `amc.approvals`. | **Deviates from the rule above.** The index is built on a populated table inside the transaction, not `CONCURRENTLY`: it holds a `SHARE` lock on `approvals` (writes wait) for one full scan. Acceptable when 0c shows a small `approvals` table. On a large one, split it into a data file plus a `CONCURRENTLY` file before applying. **Data change:** the duplicate rows become `stale` and are not restored by the rollback. | Generated; drops the index; staled rows come back only from the backup. |

**Later file.** `20261222_amc_publication_account_window_v1.sql` adds two nullable columns to `amc.publication_attempts` and builds a partial index on `sent_at is not null`. Adding the columns takes a brief `ACCESS EXCLUSIVE` lock and rewrites nothing. The index is built inside the transaction, which also deviates from the rule above: every existing row has a null `sent_at`, so the index starts empty, but the build still scans the table once while writes wait. Apply it **before** deploying the backend that writes these columns. Its rollback drops both columns, and with them the record of recent sends, so stop live publishing for 24 hours first.

**Later file.** `20261222_amc_publication_withdrawal_v1.sql` widens three check constraints (`scheduled_jobs.job_kind`, `publication_attempts.state`, `publication_receipts.kind`) for withdrawing a post. Each constraint is dropped and added again, which takes an `ACCESS EXCLUSIVE` lock and scans the table once to validate; no row changes. Apply it **before** deploying the backend that writes these values. Its rollback restores the narrower checks and **fails** if any withdrawal has been recorded: that is deliberate, because those rows are history and must not be dropped to make it pass.

The two files in the table do not switch on enforcement. Keep `AMC_DB_RLS_MODE=off` and the existing application role. `FORCE ROW LEVEL SECURITY` and scoped mode wait for every tenant-scoped route, background worker and cross-tenant operation to be handled and for staging isolation tests to pass (`docs/migrations/tenant-rls.md`).

## 2. Backfill (idempotent, chunked, tenant-scoped)

Only needed when data moves between stores, for example importing a local SQLite workspace into production:

```bash
python scripts/db_migrations.py backfill --dsn <ephemeral-or-staging> --sqlite local.db \
  --tables tenants,projects,runs,approvals --tenant <tenant_id>
```

How it works:
- Tables are copied in foreign-key order, in fixed-size chunks by `rowid`, one transaction per chunk, using `insert … on conflict do nothing`. A re-run is a no-op.
- Values are translated with the mapping's rules:
  - JSON text → `jsonb`;
  - ISO / `YYYY-MM-DD HH:MM:SS` text → `timestamptz` (naive values are UTC);
  - 0/1 → `boolean`.
- **Verify:** for every table, the row count and a SHA-256 over the canonicalised rows must match on both sides. Any mismatch is a failed backfill, not a warning.

## 3. Contract (only after soak)

No contract step is pending. Every current migration is additive.

When one is needed (drop a column, tighten a constraint), the order is:
1. Ship code that no longer reads or writes the old shape, and soak it for at least one release.
2. Ship the destructive migration as its own file.
3. Commit a hand-reviewed rollback for it. The generator refuses to write a rollback for a dropped column or a type change, because data cannot be recreated from the catalog.

## 4. Rollback (compensating, newest first)

```bash
python scripts/db_migrations.py apply --dsn <dsn> --down   # every rollback, newest first
```

To roll back one step, run its `supabase/rollback/<migration>.down.sql`. Each file is a single transaction with the same lock and statement timeouts.

The suite proves:
- every single migration rolls back to the exact catalog before it;
- clean init → full rollback → re-migrate is catalog-identical.

A rollback that restores a narrower `CHECK` constraint fails if rows already use the new values (for example approvals in `stale`). That failure is intended: resolve those rows first, never drop the constraint.

## 5. Authorization model (what is and is not enforced in the database)

- `amc` is revoked from the Supabase Data API roles. The suite proves `anon` and `authenticated` get `permission denied` on `amc.approvals`, `amc.runs` and `amc.tenant_memberships`.
- Tenant and project authorization is server-side: verified Supabase JWT → `amc.tenant_memberships`. Browser-supplied tenant or reviewer values are never authoritative.
- **Row-level security** is enabled (not forced) on every `amc` table by `20261121_amc_tenant_rls_v1.sql`, with `amc_tenant_isolation` on the 84 tables with `tenant_id`. The owning backend role is exempt, so it is defence in depth only until a non-owner role and scoped mode are activated. That activation is a separate owner decision, with its own staging gate (`docs/migrations/tenant-rls.md`). The PostgreSQL tests in `test_tenant_rls.py` and `test_tenant_rls_enforcement.py` cover it.

## 6. Post-apply verification

1. `/ready` returns 200 (config valid and `ping_database()` succeeds).
2. Run the PostgreSQL backend suite against a staging copy (`AMC_DATABASE_BACKEND=postgres`).
3. Record the backup id, the applied files and the catalog digest from `acceptance/migration_mapping.json` in the release record.
4. Re-run `scripts/db_migrations.py detect` against the target: every file must now be `APPLIED`. That is necessary, not sufficient: repeat the §0b definition comparison (check 6) and re-read recorded history. The apply command's exit status is not the postcondition.
