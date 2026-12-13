# AMCOS Database Initialization Manifest (SPEC-ONLY)

- schema_version: `amcos-rehearsal/init-manifest.1`
- generated: 2026-12-02
- **status: specification, not an execution authorization.** This manifest describes *how* a clean
  AMCOS initialization is performed and *what* it must produce. It does **not** authorize running it
  against any hosted database. The rehearsal that validated it ran only on disposable PostgreSQL 17.

## 1. Target & safety envelope

| | |
|---|---|
| Rehearsal target | disposable PostgreSQL 17.12 at `127.0.0.1:55433` (localhost only) |
| Intended production target (DESCRIBED, NOT TOUCHED) | Supabase project `wttopdrzbsevxggfoejm`, PostgreSQL 17.11 |
| Hosted mutations performed | **0** — no connection from a migration executor to hosted Supabase |
| Localhost safety guard | `scripts/db_migrations.py` `assert_ephemeral` retained; `AMC_EPHEMERAL_POSTGRES_DSN` must be loopback |
| Supabase CI shim | `supabase/ci/supabase_shim.sql` used only against scratch PostgreSQL (creates `anon`/`authenticated` roles + `auth.users(id uuid)`); **never** applied to hosted Supabase |

## 2. Forward initialization — ordered unit list

Apply order is `sorted(glob('supabase/migrations/*.sql'))` by **full filename** (the order used by
`scripts/db_migrations.py`, `test_migration_roundtrip`, and the detector). 22 forward migrations;
each has a catalog-diff rollback at `supabase/rollback/<stem>.down.sql`.

```
01 20260820_amc_production_foundation_v1.sql          12 20261012_amc_actions_v1.sql
02 20260820_amc_production_foundation_v2_fk_indexes   13 20261013_amc_ace_provenance_v1.sql
03 20260822_amc_agency_kernel_v1.sql                  14 20261013_amc_durable_intent_uncertainty_v2.sql
04 20260824_amc_artifact_lineage_v1.sql               15 20261022_amc_mission_council_v1.sql
05 20260824_amc_execution_proof_v1.sql                16 20261024_amc_agency_framework_v1.sql
06 20260824_amc_trust_kernel_v1.sql       [data]      17 20261104_amc_approval_framing_v1.sql
07 20260825_amc_invalidation_ledger_v1.sql            18 20261104_amc_durable_execution_v1_jobs_artifacts.sql
08 20260930_amc_approval_stale_status_v1.sql          19 20261104_amc_hmac_replay_v1.sql
09 20261001_amc_project_os_v1.sql                     20 20261121_amc_tenant_rls_v1.sql
10 20261009_amc_durable_runtime_v1.sql                21 20261122_amc_brand_os_pending_approval_unique_v1.sql [data]
11 20261011_amc_vnexus_v1.sql                         22 20261130_amc_distributed_security_v1.sql
```

`[data]` = migration with authoritative data effects (detector `has_data_effects`): **only** units 06
and 21. All other 20 units are pure DDL/structure. See `data_preservation.json` for the empty-case and
populated-case proofs of both.

## 3. Acceptance gate (verified LIVE on the rehearsal DB after clean init)

| Invariant | Required | Observed | Source |
|---|---|---|---|
| amc tables | 92 | **92** | `pg_tables` |
| RLS enabled | 92 | **92** | `pg_class.relrowsecurity` |
| FORCE RLS | 0 | **0** | `pg_class.relforcerowsecurity` |
| `amc_tenant_isolation` policies | 84 | **84** | `pg_policies` |
| total amc policies | 84 | **84** | `pg_policies` |
| tables with `tenant_id` | 84 | **84** | `information_schema.columns` |
| policy without tenant_id (bad) | 0 | **0** | IFF invariant |
| tenant_id without policy (bad) | 0 | **0** | IFF invariant |
| total amc columns | 1074 | **1074** = 1065 MAPPED + 9 POSTGRES_ONLY | `information_schema.columns` |

Mapping reconciliation (`acceptance/migration_mapping.json`): 89 MAPPED + 1 RENAMED + 2 POSTGRES_ONLY
= 92 PG tables; 9 LOCAL_ONLY (SQLite-only); columns MAPPED=1065, NOT_IN_POSTGRES=0, POSTGRES_ONLY=9.
The 8 policy-free amc tables (92−84) are all tenant-id-free; among them the 3 global security tables
(`asi10_halts`, `capability_jtis`, `hmac_replay_nonces`) are RLS-enabled, policy-free, tenant-id-free
by design (system-wide uniqueness / visibility).

## 4. Data preservation (applies to any target that already holds data)

Proven on a populated disposable DB (synthetic `public.repository_inspections` + synthetic `auth.users`,
no real Auth details): applying all 22 forward migrations leaves `public`+`auth` **byte-identical**
(schema, constraints, grants, and row md5 all unchanged; 0 diff lines). amc init is purely additive —
81 amc-schema creates, 0 writes to `auth.*`/`public.*`; the only auth reference is the FK target
`amc.tenant_memberships.user_id → auth.users(id)`. Details in `data_preservation.json`.

## 5. Rollback

Each forward unit has a committed catalog-diff rollback (`supabase/rollback/*.down.sql`);
`test_migration_roundtrip` exercises forward→rollback→forward on PostgreSQL 16 and 17.

## 6. Live-initialization blockers (MUST clear before anyone authorizes a hosted init)

These are **not** rehearsal failures — the rehearsal passed. They are owner-only gates on the real
initialization, out of this session's authority:

1. **Historical-target reconciliation (UNRESOLVED).** The hosted target already records one migration
   `20261115165543_create_repository_inspections` under Supabase's 14-digit timestamp scheme. The amc
   set uses 8-digit date prefixes and **must not** be driven through the Supabase CLI migration ledger
   (see `collision_map.json` §deployment_version_hazard: 4 shared prefixes would collide on
   `schema_migrations.version`). Choosing the reconciliation path (out-of-band raw apply vs. renumbering)
   is an owner decision; renumbering is not done here (it would drift every `manifest.json` hash).
2. **Backup inventory (UNVERIFIED).** No verified restore point for the hosted DB has been confirmed.
   Live init must not proceed without one.
3. **Owner approval (REQUIRED).** No instruction in scope authorizes initializing the hosted database;
   the contract explicitly scopes this work to the *rehearsal before* authorizing initialization.
