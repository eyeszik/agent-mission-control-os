# AMCOS Production-Readiness Refresh — 2026-12-08

- schema_version: `amcos-rehearsal/readiness-refresh.1`
- generated: 2026-12-08
- mode: EVIDENCE_GROUNDED · READ_ONLY_HOSTED · LOCAL_VERIFICATION
- **production_status: `PREPARATION_ONLY` / hosted initialization `BLOCKED`**
- HOSTED_MUTATIONS_BY_THIS_SESSION: **0** · HOSTED_INITIALIZATION_EXECUTED: **NO**
- companion to (does not replace): `production_readiness.md`, `production_initialization_manifest.md`,
  `owner_approval.md`. Historical evidence in those files keeps its original dates and values.

This refresh records (1) a local CI repair against current master and (2) a re-attempt of the
read-only hosted verification from **this** runtime (Claude Code). Local success never establishes
hosted CI success or production readiness.

## A. Historical evidence (unchanged; see prior records for original dates)

- PG17 clean-init rehearsal — `REPORT.json` (92 tables / 92 RLS / 0 FORCE / 84 tenant policies;
  synthetic preservation 0 diff). Migration set byte-identical to baseline; 0 digest mismatches.
- Repo-native execution mechanism selected — `docs/migrations/production-migration-playbook.md`
  (Expand→Backfill→Contract), per-file transactions in filename order, **not** the Supabase CLI ledger.
- Target-identity and backup blockers (B1/B2) were already owner-gated; B3 approval unconditional.
- Prior dated third-party observation (2026-12-07, a **different** runtime): candidate project
  reportedly ACTIVE_HEALTHY, PG 17.11, no `amc` schema, 2 `public.repository_inspections` rows,
  1 Auth user, ledger entry `20261115165543 / create_repository_inspections`. **Not reproduced here**
  (see §C) and not treated as current proof, production binding, or approval.

## B. Current observations — local CI repair (2026-12-08)

Base: `origin/master` = `a0ab6e07d9e9ca4e523d04a8e6bcb43ae010f3e3`. Isolated worktree branch
`fix/ci-local-repair-20261208`. Three CI jobs that were red on `a0ab6e07` were reproduced and repaired;
all three traced to already-merged dependabot updates whose guards/pins were never synchronized:

| Job | Root cause | Fix | Acceptance |
|---|---|---|---|
| Backend — verify repository invariants | `@playwright/test` 1.65.1→1.65.2 (#355) merged, guard still pinned 1.65.1 | sync guard (devDependency + both lockfile tokens) to 1.65.2 | `verify_repository_invariants.py` PASS; guard still rejects a wrong pin |
| Backend on PostgreSQL — manifest regression | integrity pins stale vs merged dependabot (#354/#355/#356) + guard edit | regenerate 4 `git_blob_sha` via repo workflow; each == `git hash-object` | `verify_manifest.py` PASS (391 files); `test_manifest_regressions` PASS (negative assertions intact) |
| Dependency audit — council extra | `filelock==4.2.9` had 30 advisories (fixed 4.3.0) | pin `filelock==4.3.0` in `constraints-council.txt` | `[dev,council]` resolves; `pip-audit` exit 0 with existing waivers only |

Patch touches no application logic, migrations, hosted state, or security boundaries. The audit was
not disabled, no new `--ignore-vuln` waivers were added, and the manifest negative tests were not weakened.

## C. Local verification (source-bound, this environment)

- Python 3.13.18 (gates) / Python 3.11.18 venv (council audit, matching CI); Node 22.23.5;
  pnpm 10.29.3; psql (PostgreSQL) 17.12.
- Seven verifier gates: all PASS (`verify_repository_invariants`, `verify_production_readiness`,
  `verify_auth_bindings`, `verify_ontology_parity`, `verify_design_tokens`, `verify_manifest`,
  `verify_guidance_registry`).
- `test_manifest_regressions.py`: 1 passed. Playwright-adjacent tests (`test_qa_provision_script`,
  `test_ci_annotation_scripts`, `test_browser_binary_resolution`): 17 passed, 1 infra-skip.
- Council reproduction (isolated 3.11 venv): install exit 0 with `filelock==4.3.0`; `pip-audit`
  (exact CI waivers) → "No known vulnerabilities found", exit 0. `amc-langgraph` skip is the normal
  local-editable note; a `tomli` resolver warning is pre-existing auditor-env noise, not an audit finding.

## D. Current observations — read-only hosted inspection (this runtime)

Attempted via the Supabase connector available to Claude Code in this session:

- Accessible scope: **one** organization `eijdrlmascbstkocyzwy` ("eyeszik's Org"), containing exactly
  two projects — `pwjijeeyebhvjlgmntkl` (INACTIVE, PG 17.6) and `eimsdbhujlfbujcmwpfn`
  ("ACE Visual Compiler", ACTIVE_HEALTHY, PG 17.11). **Neither is the candidate target.**
- Candidate target `wttopdrzbsevxggfoejm`: `get_project` → **"You do not have permission to perform
  this action."** It resides in a different account/org this session cannot reach.
- Therefore the 2026-12-07 third-party observations could **not** be reproduced or corroborated here.
  Per the task's own caution, another runtime's access does not grant Claude Code the same access.

## E. Unverified production gates (remain BLOCKED — owner-only)

| Gate | State | Why |
|---|---|---|
| §0a deployment binding / target identity (B1) | **BLOCKED / UNVERIFIED** | repo binds to no project ref; target in an unreachable org; no deployed API `/ready`+`/version` or `DATABASE_URL` host observable here. A matching name/healthy DB is insufficient per §0a. |
| Migration history reconciliation | **UNKNOWN_BLOCKED** | ledger/catalog of the real target not readable; missing AMC objects/entries do not prove migrations never ran. |
| Restore-point evidence (B2) | **UNVERIFIED** | no backup/PITR inspection capability exposed + target inaccessible. "Missing capability" ≠ "no backups." No paid PITR enabled, no restore, no backup created. |
| Approval (B3) | **REQUIRED** | `owner_approval.md` template/draft is not approval. Hosted initialization stays blocked. |

## F. Future, approval-dependent actions (not performed here)

1. Owner supplies, from the target project's **own** Supabase account: §0a binding confirmation +
   §0b read-only snapshot (schema `amc`, `public.repository_inspections` shape+count, `auth.users`
   count, extensions, migration history + runner name).
2. Owner supplies a project-bound restore-point id (UTC timestamp, retention, restore authority).
3. Owner completes the R3 `APPROVE_AMCOS_HOSTED_INITIALIZATION` record (`owner_approval.md` Part 2).
4. A separate, explicitly-authorized execution mission re-checks every precondition (§0a identity,
   manifest re-hash, master SHA, backup validity, §0b detect) and aborts on drift before any mutation.

Nothing in this refresh authorizes or performs a hosted action.
