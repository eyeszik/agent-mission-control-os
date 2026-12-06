# AMCOS Hosted Initialization — Owner Approval

- schema_version: `amcos-rehearsal/owner-approval.1`
- generated: 2026-12-03
- **This file is NOT approval.** It is (1) the consolidated owner-input request needed to clear B1/B2,
  and (2) the approval record template to complete once that evidence is in hand. No hosted action is
  authorized or performed by the preparing session.

## Part 1 — Consolidated owner input required (dependency order)

All independent technical work is complete (baseline VALID, mechanism selected, manifest prepared,
verification on record). The remaining gates are owner-only. Please provide, in order:

### R1 — Target identity + read-only observation (clears B1)
- **Exact missing input:** written confirmation that `wttopdrzbsevxggfoejm` is the intended AMCOS
  production target, **and** one of:
  - (a) read-only access to that project for this tooling (currently `get_project` returns *permission
    denied*; the integration here only sees org `eijdrlmascbstkocyzwy`'s two INACTIVE projects, neither
    the target); or
  - (b) a read-only snapshot covering playbook §0a+§0b: presence/absence of schema `amc`; shape + row
    **count** of `public.repository_inspections`; `auth.users` **count** (aggregate only — no raw
    records); installed extensions; and the recorded migration history **with the name of the runner
    that applied it**.
- **Why necessary:** the repo binds to no project ref; target identity and current catalog state cannot
  be corroborated otherwise, and dispositions stay `UNKNOWN_BLOCKED` until §0b `detect` runs read-only
  against the real target (playbook §0b).
- **Where to obtain:** Supabase dashboard → project `wttopdrzbsevxggfoejm` → Database / Migrations;
  deployment dashboard for the `DATABASE_URL` host and `/ready`+`/version`.
- **Gate satisfied:** B1 `historical_target_reconciliation`.
- **Independent work can continue without it:** none remaining — this is on the critical path.

### R2 — Backup / restore point (clears B2)
- **Exact missing input:** a recorded point-in-time backup id (or logical backup) for
  `wttopdrzbsevxggfoejm`, with UTC timestamp, retention, restore permissions/prerequisites, and whether a
  restore has ever been tested (`BACKUP_PRESENT` / `BACKUP_RESTORE_ELIGIBLE` / `RESTORE_TESTED`).
- **Why necessary:** the two data-effect migrations (06, 21) are not reversed by the schema-only
  rollbacks; apply must not proceed without a restore point (playbook §0c/§1/§4). No backup/PITR
  inspection capability is exposed to this session, and the target is inaccessible.
- **Where to obtain:** Supabase dashboard → project → Database → Backups (do **not** enable paid PITR or
  restore to find out).
- **Gate satisfied:** B2 `backup_inventory`.

### R3 — Approval (B3)
- Complete Part 2 once R1 and R2 evidence exist. B3 is `REQUIRED` regardless of technical readiness.

## Part 2 — Authorization record (draft — NOT valid until every `<PENDING>` field is filled)

This record authorizes a **separate, future execution mission** to apply the 22-migration clean
initialization against the hosted target. It is **not** valid while any `<PENDING>` field remains, and
completing it does not itself execute anything — the execution mission re-checks every precondition
and aborts on drift (see `production_initialization_manifest.md` §3 and Part 3 below).

```
=============================================================================
APPROVE_AMCOS_HOSTED_INITIALIZATION                          [DRAFT — REVIEW]
=============================================================================
PROJECT_REF:         wttopdrzbsevxggfoejm            # owner-asserted; in an org this tooling cannot reach
DATABASE_IDENTITY:   <PENDING — R1/§0a>              # fill from playbook §0a: 2-of-3 agreement
                                                     #   (DATABASE_URL host = db.wttopdrzbsevxggfoejm.supabase.co
                                                     #    / GET /ready=200 + /version=deployed commit
                                                     #    / catalog holds amc) + written owner confirmation
MASTER_SHA:          <deployed commit>               # re-verify `git rev-parse origin/master` at execution
                                                     #   (master advances on every merge; do not hardcode)
MANIFEST_SHA256:     docs/amcos-v14/rehearsal/sha256_manifest.json  (22 files)
                                                     #   RE-HASH all 22 migrations at execution; require 0 mismatches
EXECUTION_MECHANISM: playbook §1 per-file txn template, filename order, owner's designated runner
                     (begin; set local lock_timeout='5s'; set local statement_timeout='120s';
                      \i supabase/migrations/<file>.sql; commit;)
                     NOT the Supabase CLI migration ledger; no schema_migrations.version writes
RESTORE_POINT:       <PENDING — R2>                   # recorded point-in-time / logical backup id + UTC timestamp;
                                                     #   mandatory BEFORE apply (data-effect migs not reversed
                                                     #   by the schema-only rollbacks)
MAINTENANCE_WINDOW:  <owner-chosen>                   # low-traffic advised, not required while AMC_DB_RLS_MODE=off
SCOPE:               clean init of 22 forward amc migrations
                     -> 92 tables / 92 RLS-enabled / 0 FORCE / 84 amc_tenant_isolation policies
                     (expect-state from REPORT.json; confirm via §0b detect on the real target first)
RECOVERY_AUTHORITY:  apply rollbacks newest-first (schema only), one txn each, same timeouts;
                     restore RESTORE_POINT for data-effect rows (migrations 06 + 21)
EXCLUSIONS:          no publication / paid-media / send enablement;
                     no FORCE ROW LEVEL SECURITY; no scoped-RLS activation;
                     no Supabase CLI ledger writes; no namespace renumbering;
                     preserve public.repository_inspections + auth.users + all unrelated objects;
                     no hosted mutation outside the 22-migration apply above
-----------------------------------------------------------------------------
APPROVED_BY:         <owner name / GitHub handle>
APPROVAL_DATE:       <YYYY-MM-DD, UTC>
APPROVAL_METHOD:     <where recorded — e.g. signed commit to this file, signed note>
PRECONDITIONS_MET:   [ ] R1 target identity verified (§0a)   [ ] R2 restore point recorded
                     [ ] CI green on the deployed commit      [ ] §0b read-only detect shows clean target
=============================================================================
```

## Part 3 — Execution-phase preconditions (a future, separately authorized mission)

Before its first mutation, the execution phase must independently re-check, and abort on drift:
target identity (§0a), manifest integrity (re-hash vs `sha256_manifest.json`), master SHA, backup
validity, read-only `detect` on the target (§0b), and current authorization. Material drift invalidates
this package and requires fresh owner approval.
