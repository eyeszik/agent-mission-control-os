# AMCOS Production Initialization Manifest

- schema_version: `amcos-rehearsal/production-init-manifest.1`
- generated: 2026-12-03
- **status: prepared for review — NOT executed. No command here was run against hosted infrastructure.**
- authority binding: this manifest instantiates `docs/migrations/production-migration-playbook.md`
  (Expand→Backfill→Contract) for a **clean initialization of all 22 forward migrations**. It adds no new
  framework; it binds the existing mechanism to the target and records exact commands + digests.
- secrets appear as `<PLACEHOLDER>` only.

## 1. Identity & integrity

| | |
|---|---|
| Repository | `eyeszik/agent-mission-control-os` |
| Master SHA | `06504511` (verify `git rev-parse origin/master` immediately before apply) |
| Migration-set manifest | `docs/amcos-v14/rehearsal/sha256_manifest.json` (22 files, per-file SHA-256 + git-blob; **0 mismatches** on current master) |
| Target project ref | `wttopdrzbsevxggfoejm` — **UNCORROBORATED this session** (see `production_readiness.md` §B); must pass playbook §0a before apply |
| Verified database identity | **PENDING owner §0a verification** |
| Execution mechanism | per-file transaction template (§4 below), filename order, owner's designated runner; **NOT** the Supabase CLI ledger |

## 2. Canonical migrations & dispositions

Count: **22**. Ordered list + individual SHA-256/git-blob digests: `sha256_manifest.json.migrations`
(order 1…22). Deterministic order = `sorted(glob('supabase/migrations/*.sql'))` by **full filename**.

**Data-effect migrations (detector-authoritative): 2** — order 06 `20260824_amc_trust_kernel_v1.sql`
(backfills `amc.approvals` governance columns) and order 21 `20261122_amc_brand_os_pending_approval_unique_v1.sql`
(stale-marks duplicate pending Brand OS approvals, builds partial unique index). The other 20 are pure DDL.

**Disposition (fail-closed):**
- Until playbook §0b `detect` is run **read-only against the actual target**, every migration's
  disposition versus the real target is **`UNKNOWN_BLOCKED`**.
- **Conditional clean-init path:** if §0a confirms the target and §0b `detect` shows **no `amc` schema**
  (owner-reported state), all 22 = **`PENDING`** and this is a clean initialization — the exact case the
  rehearsal proved (`REPORT.json`: 92 tables / 92 RLS / 0 FORCE / 84 tenant policies; preservation 0 diff).
- No migration may be marked `ALREADY_APPLIED_VERIFIED` without the §0b definition comparison (check 6)
  **and** recorded history from the owner-named runner. Names/ledger entries alone never qualify (playbook §0b).

Collision handling: the 4 shared date-prefix groups (`collision_map.json`) do not affect execution because
the mechanism orders by full filename and writes no `schema_migrations.version`. No renumbering is performed.

## 3. Preconditions (all must hold; stop otherwise) — playbook §0

1. **§0a target verified** (2 of 3: `DATABASE_URL` host / `/ready`+`/version` / `amc` catalog) + **written owner confirmation**.
2. **§0b read-only `detect`** against the target returns a contiguous disposition with **no** PARTIAL/UNDETECTABLE/GAP, history reconciled (runner named), and — for clean init — **no `amc` schema present**.
3. **§0c preflight** (read-only) recorded:
   ```sql
   select count(*) as approvals from amc.approvals;   -- expect relation-absent on a clean target
   select tenant_id, project_id, subject_ref, subject_type, count(*) as n
     from amc.approvals
    where status='pending' and subject_type in ('BRAND_OS_SOP_ADOPTION','BRAND_OS_SOURCE')
    group by 1,2,3,4 having count(*) > 1;              -- rows mig 21 would stale; expect none on clean target
   ```
4. **Backup recorded** — point-in-time backup id captured (B2); rollbacks are schema-only.
5. **CI green** on the exact deployed commit, incl. `Backend on PostgreSQL (migrations + pytest)` — ✅ confirmed on `06504511`.
6. Required role can create schema `amc`, types, tables, indexes, functions, policies, and `REVOKE` from `anon`/`authenticated`; `auth.users` exists (FK target). Extensions required by the migrations must be present (verify in §0b).

## 4. Expand — exact apply procedure (per file, in filename order)

Run by the owner's designated production runner, **one transaction per file**, always as
`psql -X -v ON_ERROR_STOP=1 "$PROD_DSN" -f <wrapper>` (the DSN comes from the runner's secret store and is never printed).
Stop at the first non-zero exit. Without `ON_ERROR_STOP`, a failed file is rolled back but psql exits **0** and
the runner moves on (fail-open). Atomicity is **per file, not per set**. After a failure at file *k*, files
1…*k−1* stay committed, so re-run `detect` and build a fresh manifest before any retry. Exactly one runner may
execute: no concurrent apply, enforced by the owner's runbook. Record one receipt per file (filename, sha256,
start/end UTC, exit code) outside the database, because AMC writes no ledger:

```sql
begin;
set local lock_timeout = '5s';
set local statement_timeout = '120s';
\i supabase/migrations/<file>.sql
commit;
```

Apply order 01→22 from `sha256_manifest.json.migrations`. Notes from playbook §1:
- Orders 01–19 are additive (create-if-not-exists, new indexes, nullable columns, constraint widenings); none needs `CREATE INDEX CONCURRENTLY` (each index ships with its new table).
- Order 20 `…tenant_rls_v1`: `ENABLE ROW LEVEL SECURITY` (not FORCE) on every `amc` table + `amc_tenant_isolation` on the 84 with `tenant_id`; brief `ACCESS EXCLUSIVE` per table in one txn; aborts whole-file on a 5s lock. Keep `AMC_DB_RLS_MODE=off`.
- Order 21 `…brand_os_pending_approval_unique_v1`: builds the partial unique index inside the txn (SHARE lock, one scan). Acceptable only when §0c shows a small/empty `amc.approvals`; on a large populated table, split into a data file + a `CONCURRENTLY` file first.

If any lock times out, that file's txn aborts and nothing is applied — retry off-peak; never raise the timeout.

## 5. Post-apply verification — playbook §6

1. `GET /ready` → 200 (config valid + `ping_database()` ok).
2. PostgreSQL backend suite on a staging copy (`AMC_DATABASE_BACKEND=postgres`).
3. Read-only re-run of `scripts/db_migrations.py detect` against the target: every file `APPLIED`; repeat §0b check-6 definition comparison; re-read recorded history. Exit status is not the postcondition.
4. Acceptance catalog (expect, from `REPORT.json`): `amc` tables **92**, RLS enabled **92**, FORCE **0**, `amc_tenant_isolation` **84**, columns **1074** (= 1065 mapped + 9 pg-only); `anon`/`authenticated` denied on `amc.*`.
5. Record in the release record: backup id, applied files, catalog digest from `acceptance/migration_mapping.json`.

## 6. Failure checkpoints & recovery — playbook §4

- Per-file txn: any failure rolls back that file atomically; earlier files remain applied (partial-completion is detectable by re-running read-only `detect`).
- To reverse: `supabase/rollback/<file>.down.sql`, newest first, one txn each (same timeouts).
- **Data recovery:** `20260824_amc_trust_kernel_v1.down.sql` = `DATA CHANGE NOT REVERSED`; `20261122_…` staled rows are not un-staled. On a true clean init both touched **0** pre-existing rows, so there is nothing to recover; otherwise rows return **only from the §0c/§4 backup**.
- A narrowing-`CHECK` rollback fails by design if rows already use new values (e.g. `stale`): resolve rows first, never drop the constraint.

## 7. Concurrency / window

Bounded locks (5s) make apply online-safe for the additive files; order 20/21 take brief exclusive/share
locks. A low-traffic window is advised but not strictly required while `AMC_DB_RLS_MODE=off`. Concurrent
writes during order 21 wait on the SHARE lock for one scan.

## 8. Exclusions

No publication/paid-media/send enablement; no `FORCE ROW LEVEL SECURITY`; no scoped-RLS activation (separate
owner decision, `docs/migrations/tenant-rls.md`); no Supabase CLI ledger writes; no namespace renumbering; no
hosted mutation by the preparing session.

## 9. Independent verification already on record

- Digest identity: 22/22 SHA-256 + git-blob match on current master (0 mismatches).
- CI `Backend on PostgreSQL (migrations + pytest)` = **success on `06504511`** (full round-trip + detect + tenant-RLS suite) — an independent path, not the preparer's own routine.
- Rehearsal `REPORT.json`: clean init, ordering, rollback, tenant isolation, empty+populated data effects, synthetic preservation — all VALID (migrations unchanged since baseline).
