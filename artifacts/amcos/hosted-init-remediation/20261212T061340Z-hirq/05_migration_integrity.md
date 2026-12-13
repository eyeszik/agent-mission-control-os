# Migration integrity, data-effect reconciliation, rehearsal

## Integrity against `docs/amcos-v14/rehearsal/sha256_manifest.json` (baseline `42f70823`)

| Check | Result |
| --- | --- |
| Files | 22 forward, 22 rollback; no missing rollback |
| Changes | none added or removed; order identical |
| Hashes | sha256 and rollback sha256 identical for all 22 (**UNCHANGED**) |
| Collision groups | the 4 shared-prefix groups are confirmed. Execution keys on full filenames, so there is no collision |

## SUPERSEDING RECORD — data-effect count (does not edit the historical artifact)

- **Authoritative count: 2.**
  - `20260824_amc_trust_kernel_v1.sql` (06) backfills `subject_type`/`subject_ref`/`version_ref`/`authority_ref`/`policy_version` on existing approvals.
  - `20261122_amc_brand_os_pending_approval_unique_v1.sql` (21) stales duplicate pending approvals, keeping the earliest.
- **Why the historical list says 13:** `sha256_manifest.json.data_effect_migrations` was produced by a word regex `\b(update|insert|delete)\b`. That regex also matches FK clauses (`on delete cascade`, `on update …`). The harness detector (statement-level `^\s*(update|insert into|delete from)\b`) gives 2.
- **Ruled out:**
  - `tenant_rls_v1` contains a DO block that is DDL only;
  - there is no MERGE.
- **Behavioral proof** (`evidence/data_effects.json`):
  - 06 backfilled 3 seeded approvals;
  - 21 staled dup1 and dup2 and left RUN_RESULT rows alone;
  - `auth.users` was preserved;
  - **rollback of 21 does not un-stale rows**, so recovery needs the B2 backup.
- `sha256_manifest.json` stays as historical evidence. This record supersedes only its `data_effect_migrations` field.

## Independent rehearsal (`evidence/rehearsal.json`, PostgreSQL 16.15)

**A. Clean initialization.** All 22 files applied through the documented per-file psql template with `ON_ERROR_STOP` and exited 0. Resulting catalog:

| Metric | Value |
| --- | --- |
| amc tables | 92 |
| RLS enabled | 92 |
| FORCE RLS | 0 |
| tenant policies | 84 |
| columns | 1074 |
| indexes | 213 |
| constraints | 414 |
| functions | 1 |
| SECURITY DEFINER | 0 |
| anon/authenticated grants | 0 |

These match the historical baselines.

**B. Rollback and re-apply.** `rollback_all` left 0 amc relations. Re-applying afterwards reproduced the same catalog digest.

**C. Failure semantics.** A failing file run without `ON_ERROR_STOP` exits **0** (fail-open); with `ON_ERROR_STOP=1` it exits 3. In both cases nothing is committed.

**D. Lock timeout.** With a conflicting lock held on `amc.approvals`, file 21 raised `LockNotAvailable` after 5.0s, and its index was not created.

**E. Preservation.** 25 seeded `public.repository_inspections` rows kept the same md5 and count, and `auth.users` was unchanged.

**F. Data effects.** As described above.

**G. Read-only target.** Covered by the authority tests (`03_remediation_and_tests.md`).

**Runner audit:**

- atomicity is per file only, never across the set;
- the repository defines no exclusivity primitive and no durable receipts (production history is UNKNOWN; see the Phase B spec).
