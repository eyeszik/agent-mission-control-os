# AMCOS Production Initialization Readiness

- schema_version: `amcos-rehearsal/production-readiness.1`
- generated: 2026-12-03
- mode: EVIDENCE_GROUNDED · READ_ONLY_HOSTED · LOCAL_VERIFICATION
- **terminal_state: `BLOCKED_REQUIRES_OWNER_INPUT`**
- HOSTED_MUTATIONS_BY_THIS_MISSION: **0** · HOSTED_INITIALIZATION_EXECUTED: **NO**
- note: this file does not duplicate the rehearsal evidence; it cites `REPORT.json`,
  `sha256_manifest.json`, `collision_map.json`, `data_preservation.json`, and the repo's own
  `docs/migrations/production-migration-playbook.md`.

## A. Verified baseline

| Fact | Value | How verified |
|---|---|---|
| Repository | `eyeszik/agent-mission-control-os` | `git remote` |
| Current master SHA | `06504511` | `git rev-parse origin/master` |
| = rehearsal baseline + | `42f70823` (rehearsal) + PR #342 (docs-only merge) | `git diff 42f70823 06504511` = 5 docs files, **0** migration/source files |
| Forward migrations | **22** | `supabase/migrations/*.sql` |
| Rollback files | **22** | `supabase/rollback/*.down.sql` |
| Migration digests | **0 SHA-256 mismatches, 0 git-blob mismatches** vs `sha256_manifest.json` | re-hash of all 22 files on current master |
| Local tooling | PostgreSQL 17.12; no Supabase CLI (by design — not used against hosted) | `postgres --version` |

**Evidence classification: VALID.** The migration set is byte-identical to the rehearsal baseline;
nothing in SQL, ordering, permissions, tenant isolation, auth compatibility, data preservation, or
rollback changed after the baseline. The rehearsal results in `REPORT.json` therefore stand, and
independent CI (`Backend on PostgreSQL (migrations + pytest)`) is **green on `06504511`** itself.

**One documentation nit (non-blocking; superseded record in HIRQ v1.0 `05_migration_integrity.md`):** `sha256_manifest.json.data_effect_migrations` lists 13
(a superseded regex over-count). The detector-authoritative count is **2** — `20260824_amc_trust_kernel_v1.sql`
and `20261122_amc_brand_os_pending_approval_unique_v1.sql` — as recorded in `REPORT.json` and
`data_preservation.json`. The two authoritative files are what the manifest and recovery plan use.

## B. Target identity — the governing constraint

The repository **binds to no Supabase project**. Every in-tree reference is a test fixture
(`example.supabase.co`, `proj.supabase.co`, `fixture.supabase.co`). The production database is
designated **only** by owner-set deployment secrets (`DATABASE_URL`, `SUPABASE_URL`), never in source
(`docs/production-activation.md` §2, `.env.example`). There is no `supabase/config.toml` and no
project ref in git history.

The designated target `wttopdrzbsevxggfoejm` is therefore **owner-asserted only** and could not be
corroborated in this session:

- **Repository evidence:** no occurrence of `wttopdrzbsevxggfoejm` or `mission-hub-repository-os` anywhere in-tree or in history.
- **Hosted metadata:** `get_project(wttopdrzbsevxggfoejm)` → `"You do not have permission to perform this action"`. The Supabase integration available to this session lists a **different** organization (`eijdrlmascbstkocyzwy`) with two **INACTIVE** projects (`pwjijeeyebhvjlgmntkl`, `eimsdbhujlfbujcmwpfn`) — **neither is the target**.

The repo's own playbook (`production-migration-playbook.md` §0a) anticipates exactly this: a database
is production only when **two of three** agree — `DATABASE_URL` host = `db.<ref>.supabase.co`,
`GET /ready`=200 + `/version`=deployed commit, and the catalog holds `amc` with live data — **and the
owner confirms in writing**. In this session **zero of three** are observable (no hosted access, no
deployed API, no catalog read). Target verification is owner-gated by the repository's own design.

The prior status further *reports* (owner-asserted, **uncorroborated here**) that the target has: no
`amc` schema, one empty `public.repository_inspections`, one Auth user, and a recorded migration
`20261115165543_create_repository_inspections`. None of these could be observed read-only this session.

## C. Hosted compatibility & preservation — what is and isn't established

- **Synthetic preservation (local, VALID):** on disposable PG17, applying all 22 forward migrations to
  a populated DB left `public.repository_inspections` and `auth.users` **byte-identical** (md5 unchanged,
  0 diff lines) — `data_preservation.json`. Migrations make **81 `amc`-schema creates and 0 writes to
  `auth.*`/`public.*`**; the only auth reference is the FK `amc.tenant_memberships.user_id → auth.users(id)`.
- **This is NOT proof of live preservation** (contract §6). Live preservation can only be asserted after
  read-only inspection of the actual target's catalog, which was not accessible.
- **Version compatibility:** rehearsal ran on PG 17.12; target is *reported* PG 17.11. Same major; no
  version-specific incompatibility is expected, but this is unconfirmed against the real catalog.
- **Extensions / Supabase-managed schemas / existing object conflicts:** not observable this session.

## D. Backup & recovery (B2)

No backup/PITR inspection capability is exposed by the Supabase integration available here, and the
target is inaccessible regardless. Backup status for `wttopdrzbsevxggfoejm` is therefore
**`RECOVERY_UNVERIFIED` → BLOCKED**. The playbook (§0c step 1, §1 table, §4) requires a recorded
point-in-time backup **before** apply because the two data-effect migrations are **not** restored by the
schema-only rollbacks:

- `20260824_amc_trust_kernel_v1.down.sql` carries `DATA CHANGE NOT REVERSED` (its up migration rewrites `amc.approvals` rows).
- `20261122_…` marks duplicate pending Brand OS approvals `stale`; the rollback drops the index but does **not** un-stale rows.

On a clean target both effects touch **0 pre-existing rows** (proven empty-case), so the data-loss
window is empty for a true clean init — but that depends on the §0a/§0b confirmation that the target is
clean, which is owner-gated.

## E. Blocker resolution

| Blocker | State | Basis |
|---|---|---|
| **B1 historical_target_reconciliation** | **BLOCKED** | Identity-scheme reconciliation is RESOLVED at the repository level (see §F); target-identity corroboration (§0a) and read-only catalog/history observation (§0b) cannot be completed — target inaccessible, repo binds to no ref. |
| **B2 backup_inventory** | **BLOCKED** | No backup inspection capability + target inaccessible; needs owner dashboard restore-point evidence. |
| **B3 owner_approval** | **REQUIRED** | Unconditional; see `owner_approval.md`. |

## F. Selected initialization approach (repository-native; nothing new invented)

The repo already defines the mechanism — `docs/migrations/production-migration-playbook.md`
(Expand → Backfill → Contract). **Strategy A** is adopted:

- **Apply mechanism:** the per-file transaction template from §1 —
  `begin; set local lock_timeout='5s'; set local statement_timeout='120s'; \i supabase/migrations/<file>.sql; commit;` —
  in **filename order**, one transaction per file, run by the **owner's designated production runner**
  with `psql -X -v ON_ERROR_STOP=1`, stopping at the first non-zero exit. Without `ON_ERROR_STOP`, psql
  rolls back a failed file but **exits 0**, and the runner would continue to the next file (proven in the HIRQ
  rehearsal). Atomicity is per file only: a failure at file *k* leaves files 1…*k−1* committed.
- **The 8-digit/14-digit scheme hazard is avoided, not patched:** execution keys on **full filenames**,
  never on a numeric `schema_migrations.version`, so the 4 shared-prefix collision groups
  (`collision_map.json`) cannot collide. The AMC set is **not** routed through the Supabase CLI ledger.
  No namespace normalization is performed (it would drift every `manifest.json`/`sha256_manifest.json`
  hash and is unjustified).
- **`scripts/db_migrations.py` is the verification harness, not the applier.** It has two connection roles:
  - `--dsn` is the scratch/replay database. `assert_ephemeral` refuses it unless every effective host is
    loopback, after libpq parsing, so `?host=`/`?hostaddr=` overrides, `service=` entries and the
    `PGHOSTADDR`/`PGSERVICE`/`PGSERVICEFILE` variables are refused too. It is the only connection the harness writes to.
  - `--target` is the hosted database. Only `detect`, `manifest` and `verify-manifest` accept it. They open it in a
    server-confirmed `READ ONLY` transaction, which is always rolled back. `apply`, `rollback`, `mapping` and
    `backfill` refuse `--target`.
  Hosted mutation through the harness is prohibited and not possible: it has no code path that writes a target.
  It is still not the production applier (§F). Superseding note: the earlier wording here ("refuses any
  non-localhost host") was accurate only for `--dsn`; HIRQ v1.0 (Codex P2 on PR #369) corrected it.
- **Preservation strategy:** additive-only (all 22 are expand steps); no `public`/`auth` writes.
- **Recovery limitation:** rollbacks are schema-only; data-effect migrations 06 and 21 recover rows only
  from the pre-apply backup (B2).

## G. Remaining blockers → owner

See `owner_approval.md` for the single consolidated request. In dependency order the owner must supply:
1. **B1/§0a:** written confirmation that `wttopdrzbsevxggfoejm` is the intended production target, plus
   either read-only access for this tooling or a read-only `§0a`+`§0b` snapshot (catalog of `amc`,
   `public.repository_inspections` shape + count, `auth.users` count, extensions, and the recorded
   migration history with the **name of the runner** that applied it).
2. **B2:** a recorded point-in-time backup id for that project, with retention and restore-permission evidence.
3. **B3:** the approval record in `owner_approval.md`, after B1/B2 evidence is in hand.
