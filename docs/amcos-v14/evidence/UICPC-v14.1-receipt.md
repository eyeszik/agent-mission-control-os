# AMCOS Ω — UICPC v14.1 Unified Receipt

- schema_version: `amcos-uicpc-receipt/14.1`
- repository: `eyeszik/agent-mission-control-os`
- master_sha: `eb53be177132abe9e4e77535827edd2943ad464e` (tree `02c2c896941cbc59f0013a4e5fb7002be74c505e`)
- observation window: 2026-11-28 ~20:50Z – 21:40Z (UTC)
- environment: claude.ai cloud container, Linux 6.18; Python 3.11 venv (isolated in scratchpad); Node 22.23.5; pnpm 10.29.3; PostgreSQL 16.15 (disposable cluster, `127.0.0.1:55432`, owned by this task only); SQLite (default); ruff 0.16.9; vulture 2.14
- unauthorized effects: **0**. No production read, no backup, no unpause, no migration, no deploy, no commit, no push, no PR, no SOP request or decision.

## 0. Verdicts (independent — no aggregate score)

| Verdict | Status | One-line basis |
|---|---|---|
| master_health | **PASS_WITH_NOTES** | Hosted CI 10/10 jobs green on exact `eb53be1`; local gates 9/9, TS 275/275 + 106/106, protected tests 65/65 on PG16. Note: concurrency defect D-01 reproduced (below). |
| production_identity | **UNRESOLVED_IDENTITY** | Two Supabase projects, both `INACTIVE`; Vercel team has 0 projects; no deployment binding; no owner confirmation. README claims "restored and healthy" (contradicted by current status). |
| read_only_access | **BLOCKED** | Depends on confirmed target; no read-only role evidenced. |
| migration_reconciliation | **BLOCKED** (production) / VERIFIED (local witness) | Detector contract witnessed on disposable PG16 only. |
| backup | **BLOCKED** | No confirmed target; no authorization. |
| migration_authorization | **PENDING_HUMAN** | Packet cannot be bound (no target, no ledger, no backup). |
| migration_execution | **NOT_PERFORMED** | Not authorized; not applicable until above clear. |
| sop_adoption | **PENDING_HUMAN** (and BLOCKED by identity) | Runbook status `NOT STARTED`; no genuine requester/approver session exists. |
| functional_audit | **PHASE 1 COMPLETE — awaiting approval** (see §8 limits) | |
| approved_remediation | **NOT_STARTED** | No finding approved. |
| release_readiness | **NOT_READY** | `PRODUCTION_ACTIVATION_BLOCKED` per `docs/production-activation.md:7`. |

---

## 1. G01 — Repository identity & baseline (VERIFIED)

| Claim (historical) | Current observation | Status |
|---|---|---|
| PR #315 merged 2026-11-28T11:18Z | `eb53be1` committed `2026-11-28 03:18:37 -0800` = 11:18:37Z, squash, parent `b7ca331` (#313) | VERIFIED |
| `origin/master` == `eb53be1` | `git fetch origin master` → `eb53be1`; 0 commits after it | VERIFIED |
| Candidate `669107fc` | Is the **PR #315 head** (a merge of master into the branch), **not** a master commit. `git diff --quiet 669107f eb53be1` → identical trees (`02c2c89…`) | VERIFIED (tree-identical; different commit) |
| Review fix `21cb55f0` | Branch commit inside PR #315; not a master ancestor (squashed) | VERIFIED |
| `3e305712` ≡ `f3b2fe3c` patch-equivalent | `git patch-id --stable` both = `3133709200f567b6445441d019cb1f35154e2b0e`; `f3b2fe3` is #308 on master | VERIFIED |
| "#314 also merged" | #314 (`737c1bc`) merged **into `claude/amc-reconciliation-remediation-mlwtwc`** (base `3e30571`), **not master**. Its 9 files reached master only via the #315 squash. `737c1bc` is not a master ancestor | VERIFIED — clarifies E01 |
| Same 11-file, +810/−31 change set | `git diff --stat b7ca331 eb53be1` → 11 files, +810/−31 | VERIFIED |
| manifest regenerated, 3 changed hashes | `verify_manifest.py`: "Integrity manifest verified (389 critical files)" | VERIFIED (count only; per-hash change list not re-derived) |
| Local `master` branch | stale at `7ac18f8` (not used; all checks ran on `eb53be1`) | NOTE |
| Worktree | clean before and after every step (`git status --porcelain` empty) | VERIFIED |

## 2. G02 — Post-merge regression

### 2.1 Hosted CI on the exact master SHA

CI run [#1009 / 46139271913](https://github.com/eyeszik/agent-mission-control-os/actions/runs/46139271913), event `push`, `head_sha=eb53be1…`, conclusion **success**, 11:18:42Z → 12:03:14Z. All 10 jobs `success`:

Backend (compile + invariants + pytest) · Backend on PostgreSQL (migrations + pytest) · Frontend (contracts + typecheck + test + build) · UCPO sandboxed build + browser QA (must not skip) · Browser E2E (local degraded HITL) · Rendering adapters + video + remote protocol · Mission Council engines · FreeVideoForge · Obscura · Dependency audit. CodeQL "Push on master" run 46139271380: success.

The previous master push (`b7ca331`, #313) CI run 46064031670 concluded **failure**; `eb53be1` is the first green master since `47737af`. Not transferred from PR CI — this is master's own run.

### 2.2 Local reproduction (this session, `eb53be1`)

| Check | Command | Result |
|---|---|---|
| 7 named verifier gates | `python scripts/verify_{repository_invariants,production_readiness,auth_bindings,ontology_parity,design_tokens,manifest,guidance_registry}.py` | 7/7 exit 0 |
| CI extra verifiers | `scripts/acceptance/discover.py` → `BOUND (0 problems)`; `verify_source_reconciliation.py` → `PASS` (111 sources, 0 unresolved drift) | 2/2 exit 0 |
| compileall | `python -m compileall -q services/langgraph scripts` | exit 0 |
| Shared TS | `pnpm --filter @amc/shared typecheck` / `test` | exit 0 / **275/275** |
| Web TS | `pnpm --filter @amc/web typecheck` / `test` | exit 0 / **106/106** |
| Migrations on PG16.15 | shim + `supabase/migrations/*.sql` in order, `ON_ERROR_STOP=1` | **21/21 applied** (independent recount = 21) |
| Protected set, SQLite | 7 files (below) | **40 passed, 25 skipped** (all 25 = DSN-gated `NOT_RUN` by design) |
| Protected set, PG16 | same 7 files with `AMC_EPHEMERAL_POSTGRES_DSN` | **65 passed, 0 skipped** |
| Full backend, SQLite | `pytest services/langgraph/tests -q -rf` | **2757 passed, 38 failed, 177 skipped** (1350.7 s). All 38 are environmental — see §2.2a |
| Full backend, PG16 | same, `AMC_DATABASE_BACKEND=postgres` + `AMC_EPHEMERAL_POSTGRES_DSN` | **2806 passed, 39 failed, 127 skipped** (2197.1 s). 38 = the same IDs as SQLite (environmental, §2.2a). 1 PG-only: `test_migration_roundtrip.py::test_incremental_upgrade_from_the_prior_baseline_equals_clean_init`, which needs baseline `bb91590a` absent from this **shallow clone**. After `git fetch --unshallow`, `test_migration_roundtrip.py` passes **14/14** on PG16. Net code-attributable failures: **0** |

#### 2.2a Full-suite failure identities vs. an unchanged baseline

- **Baseline run:** the 38 failing test IDs were re-run on the pre-#315 parent `b7ca331`, in an isolated `git worktree` under the scratchpad with its own `pnpm install --frozen-lockfile`. **Result: 38 failed. Set difference vs. master = 0 in both directions.** None is a #315 regression.
- **Root causes, observed directly:**
  1. **Chromium:** the repo-pinned Playwright requires `/opt/pw-browsers/chromium_headless_shell-1255/…`, which is absent in this container. A direct `chromium.launch()` fails with "Executable doesn't exist". This accounts for the `BROWSER_EXIT:1`, `MISSING_CAPTURE`, `render:BLOCKED` and `LAYOUT_NOT_MEASURED` families across avic, foundry, ucpo, brandbook, directions, vnexus_production, unified_security, visual_layout and abc_v6.
  2. **`PIL`:** not installed in this venv (2 tests).
  3. **ffprobe provisioning tests:** 2 tests.
- **Hosted CI:** the same suites passed on `eb53be1` with Chromium provisioned (UCPO job "must not skip": success).
- **Not repaired here:** this is an explicit non-goal (§03). The repo skill `browser-qa-chromium` is the documented remedy.
- **Historical comparison:** the "5 local failures" figure was a different container. 38 here is environment drift, not code drift.

Historical "8 verifier scripts" reconciles to **9 verifier steps** in `ci.yml` today (7 in `make gates` + `discover.py` + `verify_source_reconciliation.py`).

Protected files: `test_approval_run_per_request.py` (4 collected — matches historical 4), `test_migration_decision.py` (18 — matches), `test_migration_detect.py` (18), `test_sop_adoption_runbook_evidence.py` (4), `test_sqlite_brand_os_pending_index.py` (5), `test_brand_os_api.py` (9), `test_tenant_rls.py`.

### 2.3 Protected behavior → test mapping

| # | Behavior | Test id(s) | SQLite | PG16 |
|---|---|---|---|---|
| 1 | Re-request after rejection is decidable (P08) | `test_approval_run_per_request::test_an_sop_re_request_after_rejection_can_be_decided`; `test_brand_os_api::test_rejection_is_persisted_and_a_new_request_opens_a_new_decision` | pass | pass |
| 2 | Actual requester cannot self-approve (P03/P04) | `test_approval_run_per_request::test_a_later_request_is_checked_against_its_own_requester`; `test_brand_os_api::test_the_requester_cannot_decide_their_own_adoption` | pass | pass — **but see D-01 (concurrent case fails)** |
| 3 | Distinct authorized approver can decide | same as #2 (alice → 200); `test_brand_os_api::test_an_independent_reviewer_adopts_exactly_this_revision_in_this_project_only` | pass | pass |
| 4 | Cross-tenant/project run reuse denied (P06) | `test_approval_run_per_request::test_a_run_from_another_project_is_never_reused`; `test_brand_os_api::test_roles_tenants_projects_and_unknown_sops_are_refused` | pass | pass |
| 5 | Concurrent identical requests converge (P07) | `test_brand_os_api::test_request_is_pending_after_refresh_and_duplicates_open_nothing_new`, `::test_a_crash_after_storing_but_before_the_approval_converges_on_retry`, `test_sqlite_brand_os_pending_index` (uniqueness) | pass | pass — sequential/idempotent only; no true-concurrency test exists |
| 6 | Old pending shared-run behavior compatible (P05) | `test_approval_run_per_request::test_the_same_requester_keeps_an_open_run_and_a_repeated_request_is_idempotent` | pass | pass |
| D1 | Definition mismatch distinguishable | `test_migration_decision::test_same_name_index_with_other_semantics_is_a_mismatch[*]`; `test_migration_detect` (native PG) | pass | pass |
| D2 | Sequence gaps block later migrations (P10) | `::test_a_hole_in_the_applied_prefix_is_a_gap`, `::test_a_later_file_is_never_eligible_while_an_earlier_one_is_not_applied_and_matching` | pass | pass |
| D3 | At most first unmet eligible | `::test_only_the_first_missing_file_can_be_eligible_when_several_are_missing` | pass | pass |
| D4 | Catalog never grants replay (P09) | `::test_unknown_history_never_reaches_review_even_without_data_effects`, `::test_missing_index_after_applied_prefix_is_never_selectable` | pass | pass |
| S1 | First adoption without preexisting artifact id | runbook §"First adoption" + `test_sop_adoption_runbook_evidence::test_query_0_4_returns_the_complete_history_of_this_sop_only` | pass | pass |
| S2 | Stale approval ≠ adopted | `test_sop_adoption_runbook_evidence::test_an_approval_of_an_earlier_digest_does_not_cover_the_current_bytes`; `test_brand_os_api::test_changed_draft_bytes_and_a_changed_stored_revision_are_never_adopted` | pass | pass |

### 2.4 Defect D-01 — concurrent requesters can be anchored to each other (REPRODUCED, not fixed)

- **Location:** `services/langgraph/agency/intake/release.py:49-55` (`_approval_run_for`), `:82-92` (`_ensure_approval_run`), `:137-141` (`open_artifact_approval`). Decision authority: `security/approval_authority.py:73` reads `run_initiator(run)`.
- **Mechanism:** `_approval_run_for` picks the first free deterministic slot by reading. If requester B reads slot *n* as free, then requester A inserts slot *n* first, B's `_ensure_approval_run` treats the unique violation as "same run, not an error" and returns. B's approval is then created on **A's** run (`initiated_by = A`). Separation of duties is checked against A, so **B can approve B's own request**, and A cannot.
- **Reproduction:** deterministic interleaving (monkeypatched `_ensure_approval_run` inserts A's run immediately before B's insert) driving the real `/approvals/{id}/decide` route. Observed on SQLite **and** PG16.15: `anchor initiator of bob's approval run: alice`; `bob approving his own request -> 200` (expected 403). Repro file kept outside the tree: `…/scratchpad/test_zz_scratch_race_repro.py`.
- **Exposure:** needs two *different* requesters opening approvals for the same `mission_id` within the read→insert window, and the second requester to hold an approver role. For Brand OS SOP adoption with identical bytes, the pending-unique index makes B's create fail and B receives A's approval (correct). Exposed for other purposes (non-unique subjects) and for differing content.
- **Proposed minimal fix (needs protected-edit authorization — `release.py` is manifest-pinned):** after `_ensure_approval_run`, re-read the run and require `_run_reusable_by(run, principal, tenant_id, project_id)`; if a different requester won the slot, continue to the next slot (bounded by `MAX_APPROVAL_RUNS_PER_MISSION`). Acceptance: the repro returns 403 for bob and bob's run has `initiated_by == "bob"`; existing 4+9 tests unchanged; manifest regenerated deliberately.
- **Severity:** MED (separation-of-duties bypass under a race). Disposition: **ESCALATE** — owner decision required before any edit.

### 2.5 Reported limitations reconciled

| Historical limitation | Current observation |
|---|---|
| video sandbox cannot load libblas.so.3 / UCPO browser tests | see full-suite failure identities in §2.2 (environment-only classification below) |
| PG17 startup blocked | Not re-attempted: no PG17 binaries here (`/usr/lib/postgresql/16` only). **Material:** both Supabase candidates run PG17, and `detect` needs a same-major scratch server, so production definition checks would read `UNVERIFIABLE`. |
| Unused `import sys` in `test_council_gateway.py` | Non-goal; not touched. |
| CodeRabbit skipped | Not re-checked (no CodeRabbit access). |

---

## 3. G03 — Production identity (UNRESOLVED_IDENTITY)

**Stage A — control-plane only. No database connection was made.**

| Evidence link | Observation (2026-11-28 ~21:00Z) | Supports production? |
|---|---|---|
| Vercel team | `eyesziks-projects` (`<vercel-team-id>`); `list_projects` → **0 projects** | No deployment exists in the accessible team |
| Required projects | `docs/production-activation.md §1` requires `agent-mission-control-web` + `agent-mission-control-api` | Absent |
| Supabase project A | `<supabase-ref-A>` "eyeszik's Project", us-east-1, PG 17.6.1.155, created 2025-08-01, **`INACTIVE`** | Unbound candidate |
| Supabase project B | `<supabase-ref-B>` "ACE Visual Compiler", us-west-1, PG 17.11.0.003, created 2026-10-25, **`INACTIVE`** | Unbound candidate |
| Repo references to either ref | none (`grep` over md/json/yml/toml) | — |
| README.md:61-66 | "Supabase production project restored and healthy · `amc` production schema migrated · `tenant_1`/`proj_1` seeded" | **Contradicted** by current `INACTIVE` status; names no project ref |
| README.md:70-75 | "No Agent Mission Control Vercel project is currently verified/bound … no production membership … no authenticated smoke test" | Consistent with Vercel observation |
| GitHub deployments metadata | not available through the tools in this session | UNAVAILABLE |

Result: **UNRESOLVED_IDENTITY** (0 agreeing chain links: no deployment → no binding → no redacted host). It is *not* `DOCUMENTED_NOT_ACTIVATED`: that requires an owner statement, and README asserts a migrated production schema exists somewhere. Production outside the accessible organizations cannot be excluded. Stage B not started; nothing was unpaused.

**Owner questions (one-line answers):**
1. Q1: Is AMCOS production deployed anywhere today? (`yes: <provider/deployment id>` | `no, never activated`)
2. Q2: If a Supabase project is the production database, which ref? (`<supabase-ref-A>` | `<supabase-ref-B>` | `other` | `none`) — recommended default: **none** until Q1 names a deployment that binds it.
3. Q3: Is README.md:61-66 still true, or should it be corrected to "not activated"? — recommended default: correct it (docs-only change, needs commit authorization).

If Q1 = "never activated": hand off to `docs/production-activation.md` (§1 create/bind two Vercel projects → §2/§3 env → gates). Not executed here.

## 4. G04–G06 — Read-only access & migration reconciliation

- **G04 read-only role:** BLOCKED (no confirmed target; no role). Note for later: `scripts/db_migrations.py detect --dsn <ephemeral maintenance DSN> --target <read-only DSN>` reads the target inside a READ ONLY transaction and replays migrations on the **ephemeral** server; that server must match the target's major version (PG17 for both candidates) or definitions read `UNVERIFIABLE`.
- **G05 authoritative inventory (repo side, VERIFIED):** 21 files, ordered as below; SHA-256 prefixes computed now from `eb53be1`. `history_status` is `UNKNOWN` for every file by construction — AMC records no migration ledger (`history_source` field; playbook §0b).
- **G06 local detector witness (disposable PG16, NOT production):** full clean apply → all 21 `APPLIED · MATCH · CONSISTENT · history UNKNOWN · INELIGIBLE`. Controlled fault (E05): `DROP TABLE amc.hmac_replay_nonces CASCADE` → `20261104_amc_hmac_replay_v1` `PENDING/GAP/INELIGIBLE [SEQUENCE_GAP, HISTORY_UNKNOWN]`; `20261121_amc_tenant_rls_v1` `PARTIAL … [EARLIER_MIGRATION_NOT_APPLIED]`; `20261122_…pending_approval_unique_v1` `APPLIED … INELIGIBLE [HISTORY_UNKNOWN, ALREADY_PRESENT, EARLIER_MIGRATION_NOT_APPLIED]`. P09/P10 hold. Witness DB dropped afterwards.

| # | File | sha256[:12] | data effects | local witness |
|---|---|---|---|---|
| 1 | 20260820_amc_production_foundation_v1.sql | 30b06216bbc2 | no | APPLIED/MATCH |
| 2 | 20260820_amc_production_foundation_v2_fk_indexes.sql | 851b0814a9af | no | APPLIED/MATCH |
| 3 | 20260822_amc_agency_kernel_v1.sql | 362f55d815fa | no | APPLIED/MATCH |
| 4 | 20260824_amc_artifact_lineage_v1.sql | 3594462cff19 | no | APPLIED/MATCH |
| 5 | 20260824_amc_execution_proof_v1.sql | 2005365842d4 | no | APPLIED/MATCH |
| 6 | 20260824_amc_trust_kernel_v1.sql | 2adfd3146fcd | **yes** | APPLIED/MATCH |
| 7 | 20260825_amc_invalidation_ledger_v1.sql | 8c0c565ce7e3 | no | APPLIED/MATCH |
| 8 | 20260930_amc_approval_stale_status_v1.sql | 894b52e32b9a | no | APPLIED/MATCH |
| 9 | 20261001_amc_project_os_v1.sql | bc01797d0e79 | no | APPLIED/MATCH |
| 10 | 20261009_amc_durable_runtime_v1.sql | 9cb4d556fba2 | no | APPLIED/MATCH |
| 11 | 20261011_amc_vnexus_v1.sql | 331ccfbfdfa8 | no | APPLIED/MATCH |
| 12 | 20261012_amc_actions_v1.sql | e0bdf469f323 | no | APPLIED/MATCH |
| 13 | 20261013_amc_ace_provenance_v1.sql | fcfe54ceb464 | no | APPLIED/MATCH |
| 14 | 20261013_amc_durable_intent_uncertainty_v2.sql | df2a66c202a1 | no | APPLIED/MATCH |
| 15 | 20261022_amc_mission_council_v1.sql | 467794f57bf5 | no | APPLIED/MATCH |
| 16 | 20261024_amc_agency_framework_v1.sql | 0e3dc701c0ae | no | APPLIED/MATCH |
| 17 | 20261104_amc_approval_framing_v1.sql | c4e00ab43caa | no | APPLIED/MATCH |
| 18 | 20261104_amc_durable_execution_v1_jobs_artifacts.sql | a77cc9093cf9 | no | APPLIED/MATCH |
| 19 | 20261104_amc_hmac_replay_v1.sql | cdfacb2e3388 | no | APPLIED/MATCH |
| 20 | 20261121_amc_tenant_rls_v1.sql | 25fa4cb96dc4 | no | APPLIED/MATCH |
| 21 | 20261122_amc_brand_os_pending_approval_unique_v1.sql | 35b30fa19f3e | **yes** | APPLIED/MATCH |

RLS posture: no `FORCE ROW LEVEL SECURITY` in any migration (`grep` empty); `AMC_DB_RLS_MODE` not set anywhere in this session (default `off`). No change made.

## 5. G07–G12 — Backup, packet, execution

- **G07 backup:** BLOCKED — no confirmed target; no authorization. No backup requested.
- **G08 plan:** not producible — target ledger/catalog unknown, so no "first unmet migration" can be named.
- **G09 approval packet:** schema prepared, **not bound**. Proposed canonicalization (reuses the repo's own `agency/execution/canonical.py` → `canonical_hash`, AMC-CANON-1, already proven byte-for-byte against `@amc/canonical`): fingerprint = `canonical_hash(packet minus {"fingerprint"})`; `fingerprint_algorithm = "AMC-CANON-1/sha256"`. Required unbound fields: `confirmed_target`, `pre_migration_ledger`, `pre_catalog_fingerprint`, `backup_id`, `ordered_migrations`. `fingerprint = null` (reason: no target). Status **PENDING_HUMAN**.
- **G10–G12:** NOT_PERFORMED. Not marked NOT_APPLICABLE: pending migrations on the (unknown) production database cannot be ruled out.

## 6. G13 — SOP adoption: human-only handoff (PENDING_HUMAN)

Runbook `docs/amcos-v11/SOP_ADOPTION_RUNBOOK.md` @ `eb53be1` — header "**Status: NOT STARTED**". F01–F08 remain `NEWLY_AUTHORED` drafts; F09–F60 remain `SOURCE_UNAVAILABLE`; nothing generated.

Prerequisite chain (all currently unmet): G03 identity → production API base URL → migrations incl. `20261122_…pending_approval_unique_v1` applied with playbook §0b clear → backend at ≥ `eb53be1` (per-request run fix) → `AMC_AUTH_MODE=supabase`, `AMC_DB_RLS_MODE=off` → a real Supabase Auth user per person (README:72 says none exists).

Checklist for the owner:
1. Fill the adoption record table (tenant, project, one SOP of F01–F08, digest, requester uuid/role, a **different** approver uuid/role, backup id).
2. Step 0 queries 0.1–0.4 (read-only). If `GET …/adoption` → `NOT_STAGED`, use the first-adoption branch: do not construct the artifact id.
3. Step 1 — **requester, in their own session**: `POST /brand-os/projects/‹P›/sops/‹SOP›/adoption` → expect 202 `PENDING`, `artifact_hash == source_sha256`, `grants_runtime_authority:false`.
4. Step 2 — **approver, in their own session**: Agency → Approvals, or `POST /approvals/‹id›/decide`. A 403 is the SoD guard: do not work around it.
5. Step 3 — `GET …/adoption` → `ADOPTED`; capture the three evidence queries.
6. Send me the approval id; I can then verify read-only and fill the SOPWitness.

Agent boundary: I did not and will not request, approve, or simulate either identity.

Runbook spec drift (docs-only, not fixed): Step 3's note "One run is shared by every request for this artifact and keeps the FIRST request's metadata" predates #315. After #315 a request by a different requester (or after a rejection) gets its own run, so `initiated_by` normally *is* that request's requester. D-01 is the exception.

SOPWitness: `{sop_id:null, approval_id:null, decision:null, status:"PENDING_HUMAN"}`.

---

## 7. Functional realization audit — Phase 1 (read-only)

### A. Environment & baseline
Snapshot `eb53be1`; tools: ruff 0.16.9 `--select F401,F841`; vulture 2.14 `--min-confidence 60` (excluding `services/langgraph/tests`); `tsc --noEmit --noUnusedLocals --noUnusedParameters` on `apps/web`; AST scans for pass/`...`-only bodies; `grep` for `NotImplementedError`, TODO/FIXME/XXX/HACK, `href="#"`, no-op `onClick`, bare `disabled`. Knip, ESLint, Madge and dependency-cruiser are not installed (no `node_modules/.bin`); none were added. Baseline tests: §2.2.

### B. Entry-point map (evidenced roots)
- **HTTP:** `services/langgraph/app/main.py` (FastAPI app, `include_router` for `api/routes/*`; 188 decorated route handlers matched).
- **Worker:** `runtime/worker.py __main__` (`--once`, `--max-jobs`).
- **CLIs:** `orchestrate_brand_pipeline.py` (agency CLI), `check_env.py` (CARS diagnostics → `capability_assurance`), `scripts/*.py` (verifiers, `db_migrations.py`), `agency/visual/blender_runner.py` (subprocess, `python -I`).
- **CI:** `.github/workflows/{ci,campaign-headless,export-to-drive,vnexus-brand-genome,aisl-proxy}.yml`.
- **Web:** `apps/web/app/**` (Next.js routes), `e2e/*.spec.ts`.
- **Dynamic dispatch not resolved statically:** `agency/cinematic/__init__.py` module `__getattr__`; council engines (CrewAI/AutoGen callback interfaces); HTMLParser overrides; route-decorator wrappers (`vnexus_errors`, `__signature__` assignment).

### C. Findings table (generated from D; sorted WIRE → COMPLETE → DELETE → ESCALATE, then risk, then id)

| ID | file:line | symbol | type | evidence | callers/deps | intent + citation | disposition | effects | effort | risk + reason |
|---|---|---|---|---|---|---|---|---|---|---|
| F-005 | services/langgraph/graph/agency/nodes.py:8-10,542-548 | `render_*_svg` imports; `prompt_docs`, `recipe_docs`, `primary`, `secondary`, `surface` | orphaned | STATIC_ONLY (ruff F401/F841) | live renderer is `agency/exporter.py:61-99` | CITED: exporter renders from tokens | DELETE | REVERSIBLE | S | LOW — locals only; file is manifest-pinned, so manifest regen required |
| F-007 | apps/web/components/mission-control/vnexus/GenomeAreas.tsx:35 | `Field` import | orphaned | STATIC_ONLY (TS6133) | none | n/a | DELETE | REVERSIBLE | S | LOW |
| F-008 | 24 non-test Python files (list in D) | 36 unused imports/locals | orphaned | STATIC_ONLY (ruff) | none | n/a | DELETE | REVERSIBLE | M | LOW — 13 of 24 files are manifest-pinned → protected-edit approval |
| F-001 | services/langgraph/security/distributed.py:91,131,162 | `check_any_halt`, `check_and_record_jti`, `ToolExecutionPolicy` | dormant | TEST_ONLY (0 non-test importers) | `tests/test_distributed_security.py` | CITED: `docs/cars.md:95-96` "Both MCP and local gateway must pass through ToolExecutionPolicy"; `docs/frre/FRRE-v15-spec.md:77` "Dormant … EXTEND (activate, protected)" | ESCALATE (proposed WIRE into `agency/council/gateway.py`) | REVERSIBLE (code) | L | HIGH — activates a security control on every tool call; the gateway currently uses a process-local `JTIRegistry` (`council/capability.py:11`) |
| F-002 | services/langgraph/security/distributed.py:167,185,192,195 | `ToolExecutionPolicy.authorize` (always `True`), `acquire_execution_ownership`, `validate_result`, `write_audit_event` (no-ops); `execute` echoes args | stub | TEST_ONLY | depends F-001 | UNKNOWN (only "delegated to gateway" comments) | ESCALATE | REVERSIBLE | M | HIGH — a stub that answers "authorized" must never be wired as-is |
| F-003 | services/langgraph/agency/reliability/api.py:12 | `create_reliability_router` | disconnected | STATIC_ONLY (0 references incl. tests) | kernel exists (`app/runtime_support.py:27`) | CITED: docstring "Read-only trust projection router"; `docs/system_audit.md:140` (F-04) "never mounted" | ESCALATE (mount vs delete) | REVERSIBLE | M | MED — needs tenant/project auth injection (authorization boundary) |
| F-004 | services/langgraph/runtime/worker.py:338; persistence/jobs.py:215 | `cancel_job` → `request_job_cancellation` | dormant | STATIC_ONLY (0 entry-point callers) | none | UNKNOWN whether an API/CLI is wanted | ESCALATE | COMPENSATABLE (marks a running job cancelled; does not stop a worker) | M | MED — both files manifest-pinned |
| F-006 | apps/web/lib/design/composer.ts:94 | `nameOf` in `precheck` | orphaned | STATIC_ONLY (TS6133) | none | UNKNOWN (history squashed into `739f08e`) | ESCALATE (default DELETE) | REVERSIBLE | S | LOW |
| F-009 | 28 callables, 0 references anywhere (list in D) | e.g. `cinematic/story.py:68-84`, `compiled/method_catalog.py:54-57`, `execution/canonical.py:74 hash_binary`, `persistence/agency_kernel.py:146 list_engagements`, `persistence/project_knowledge.py:196 invalidate_memory`, `project_os/content.py:116 derive_variants`, `graph/build.py:12 build_workflow`, `security/hmac_ingress.py:121 verify_hmac_sha256` | orphaned | STATIC_ONLY | none | UNKNOWN | ESCALATE (default DEFER) | REVERSIBLE | M | MED — zero references is not proof of obsolescence; several are public helpers |
| F-010 | 50 callables reached only from tests (list in D) | e.g. `creative/brand_production.py`, `creative/site_bundle.py`, `durable/proofs.py`, `heuristics_evaluation.py` | dormant | TEST_ONLY | tests | partly CITED: `docs/system_audit.md:140` | ESCALATE (default DEFER) | REVERSIBLE | L | MED |

### D. Findings JSON
Saved alongside this receipt as `audit-phase1.json` (generated from the same records as table C).

### E. Dependency map

```mermaid
flowchart LR
  main[app/main.py] --> routes[api/routes/*]
  routes --> release[intake/release.open_artifact_approval]
  release --> authority[security/approval_authority]
  routes --> decide["/approvals/{id}/decide"]
  decide --> authority
  gateway[council/gateway.py] --> jtireg[council/capability JTIRegistry process-local]
  check_env[check_env.py] --> cars[capability_assurance]
  nodes[graph/agency/nodes.py] --> exporter[agency/exporter._write_rendered_assets]
  exporter --> assets[agency/assets render_*_svg]
  gateway -. F-001/F-002 .-> policy[security/distributed ToolExecutionPolicy + shared halt/JTI]
  main -. F-003 .-> trust[reliability/api create_reliability_router]
  routes -. F-004 .-> cancel[runtime/worker.cancel_job]
```

### F. Escalations (one-line answers; recommended default first)
- **D-01** Q1: Authorize a protected edit of `intake/release.py` (+ manifest regen) to re-verify the slot owner after insert? Default **yes**: it is a SoD bypass. Q2: Add the interleaving repro as a permanent regression test? Default **yes**.
- **F-001** Q1: Should the council gateway enforce the DB-backed shared halt and JTI (multi-worker) instead of the process-local registry? Default **yes, staged behind review** (per FRRE spec). Q2: Fail closed when the DB is unavailable (module docstring)? Default **yes**.
- **F-002** Q1: Replace `authorize → True` with the gateway's `SEAT_SCOPES` check, or delete the class? Default **delete unless F-001 is approved**.
- **F-003** Q1: Mount the read-only trust router under `/api/agency/projects` with server-side `authorize_project_access`? Default **delete**: there is no UI consumer and it would widen the API surface.
- **F-004** Q1: Expose job cancellation (API or worker CLI flag)? Default **CLI flag only** (`--cancel <job_id>`), owner/admin.
- **F-006** Q1: Should style-conflict messages name the styles? Default **delete `nameOf`**.
- **F-009/F-010** Q1: Defer as a group until each subsystem owner reviews? Default **DEFER**.

### G. False positives discarded (evidenced)
| Location | Reason | Evidence |
|---|---|---|
| `agency/innovation/generation_service.py:21` unused `authorize_project_access` | Authorization *is* enforced: every entry calls `service._read` → `authorize_project_access` | `innovation/service.py:98`; `generation_service.py:86,176,298` |
| `agency/rendering/media.py:134` unused `verify_media` | `verify()` performs its own PNG/MP4/WebM checks | `media.py:134-150` |
| `api/routes/runtime.py:22` unused `run_compile_gate` | Live call in `api/routes/agency.py:1491` | grep |
| `api/routes/agency.py:51` unused `TransitionContext` | `release_guard_failures` live at `:1298`, `:1474` | grep |
| `agency/capability_assurance.py` (no importer) | Entry point `check_env.py:27`; WebGL probe honestly returns `AVAILABLE_UNVERIFIED` | `capability_assurance.py:245-256` |
| `scripts/db_migrations.py:164 migration_signatures` | Public compatibility wrapper used by `test_migration_detect.py:22` | grep |
| `persistence/artifacts.py:97 ArtifactBackend` (`...` bodies) | Informal interface; `Local…` and `R2…` subclasses | `:104`, `:132` |
| 35 Protocol + 2 ABC empty bodies | Interface declarations | AST scan |
| `agency/actions/adapters.py:167,170` `NotImplementedError` | Base-class hooks of sandbox adapters | `adapters.py:150-185` |
| `agency/state_contract/__init__.py:34` "TODO" | A regex that *detects* placeholders | source |
| 730 Pydantic fields, 274 enum members, 247 framework names (`model_config`, `__signature__`, `do_GET`…), 188 decorated routes, 110 validators, 2 TypedDict/NamedTuple fields, 3 decorated members | Framework-registered | mechanical classification `vulture-classified.txt` |
| 16 REF_PROD + 6 REF_SELF residual callables | Referenced elsewhere | `resid-resolved.txt` |
| 10 UNREFERENCED framework overrides (`HTMLParser.handle_*`, AutoGen `create_stream`/`*_usage`/`count_tokens`/`remaining_tokens`, CrewAI `supports_function_calling`, module `__dir__`) | Called by the framework, not by name | source |
| `apps/web/e2e/agency-smoke.spec.ts:110 runId` | TEST_ONLY unused local | TS6133 |

### H. Proposed execution order (atomic approval groups)
1. **G-α (security, protected):** D-01 fix + regression test + manifest regen.
2. **G-β (cleanup, low risk):** F-007, F-006 (if DELETE), F-005 + F-008 non-pinned files; then pinned files with one manifest regen.
3. **G-γ (security activation, protected):** F-002 decision → F-001 wiring (cannot run before F-002 is resolved).
4. **G-δ:** F-003, F-004 after owner answers.
5. **Deferred:** F-009, F-010.

### I. Audit coverage & limits
- Inspected: `services/langgraph/**` (non-test), `scripts/**`, `apps/web` (tsc unused-symbol pass), priority areas read by hand (`intake/release.py`, `security/approval_authority.py`, `scripts/db_migrations.py`, `agency/sop/*`, `api/routes/brand_os.py`, SOP runbook, playbook).
- Not inspected: `packages/*` beyond build/test; `services/freevideoforge`, `aisl-proxy`, `artifacts/`; TS unused **exports** (needs Knip); dead links; unbound forms beyond `href="#"`/no-op handler grep.
- `runtime_executed` is `null` for every finding: no coverage instrumentation was run, so nothing is classified `CONFIRMED_DORMANT`.
- Unresolved dynamic dispatch: cinematic `__getattr__`, council engine callbacks, string-keyed registries.
- 28 class-level attributes flagged `CLASS-ATTR(review)` and the ~70 vulture `variable`/`attribute` residuals outside functions were bucketed but not individually adjudicated. Treat them as UNVERIFIED, not as false positives.

PHASE 1 COMPLETE — awaiting approval.

---

## 8. Edge-case families (E01–E11)

| ID | Positive control | Controlled fault | Expected defense | Actual observation | Evidence |
|---|---|---|---|---|---|
| E01 | `eb53be1` == origin/master | historical `669107f` / #314 SHAs | distinguish PR head from master | 669107f is tree-identical but not master; #314 is not an ancestor | §1 |
| E02 | — | 2 INACTIVE candidates, 0 deployments | do not presume production | UNRESOLVED_IDENTITY | §3 |
| E03 | local PG16 detect works | PG17 target with no PG17 scratch server | `UNVERIFIABLE`, never `MATCH` | covered by `test_definitions_from_another_major_version_are_unverifiable_not_matched` (pass); not run against production | §2.3 |
| E04/E05 | clean apply → MATCH | drop an earlier object | later files `EARLIER_MIGRATION_NOT_APPLIED` | as expected | §4 |
| E06/E07/E08 | — | — | — | NOT_RUN (no target, no backup, no packet) | — |
| E09 | sequential re-request / self-approval / cross-project / repeat | **two requesters race for one slot** | loser gets own run; self-approval 403 | **FAILED: self-approval 200** (D-01) | §2.4 |
| E10 | stale digest and changed revision not adopted | — | stale ≠ adopted; no impersonation | tests pass; no agent identity used | §2.3, §6 |
| E11 | — | reachable stub (`ToolExecutionPolicy.authorize → True`) | must not be wired as-is | dormant (0 callers); escalated | F-002 |

## 9. Advanced applications (proposals — none claimed implemented)

Ranked by necessity and dependency order.

**A1 — Post-merge regression witness** (feasibility HIGH, value HIGH)
- **What it is:** a script that binds `master_sha` → CI run id/conclusion → per-job conclusions → local gate exit codes → protected test ids → manifest count.
- **Output:** a canonical JSON hashed with `canonical_hash`.
- **Reuses:** `ci.yml` jobs, the verifier scripts, `agency/execution/canonical.py`, and the GitHub Actions read API.
- **Gap:** no script yet. This receipt is a manual instance.
- **Failure modes:** transferring PR CI to master (blocked by the exact `head_sha` match); flaky jobs.
- **Acceptance:** fails closed when `head_sha` ≠ `master_sha` or any job ≠ success.

**A2 — Evidence-chained production identity** (feasibility MED, value HIGH; blocked on owner)
- **What it is:** a record `{deployment → env binding → redacted DATABASE_URL host → Supabase ref}` that is valid only with ≥2 agreeing links plus a signed owner confirmation.
- **Database fingerprint:** a read-only `detect` catalog fingerprint taken after confirmation, as corroboration only.
- **Reuses:** Vercel/Supabase read APIs and `db_migrations.py detect` (READ ONLY transaction).
- **Gap:** no deployment exists. Needs a PG17 ephemeral server.
- **Security:** never stores the DSN; host is redacted to the project ref.

**A3 — Fingerprinted migration approval packet** (feasibility MED, value HIGH; depends on A2 + backup)
- **What it is:** the §5 G09 schema, fingerprinted with AMC-CANON-1, decided through the **existing** `/approvals/{id}/decide`. That keeps a single approval path (P01), with a `subject_hash` equal to the packet fingerprint.
- **Invalidation:** any drift in target, SHA, ledger, backup, command or digests stales the approval, reusing `_stale_superseded` semantics.
- **Gap:** no ledger exists, so `pre_migration_ledger` would read "UNKNOWN". The playbook stop rules then forbid execution. A ledger decision is a prerequisite.

## 10. Checkpoint

```json
{
  "run_id": "uicpc-v14.1-2026-11-28",
  "repository": "eyeszik/agent-mission-control-os",
  "master_sha": "eb53be177132abe9e4e77535827edd2943ad464e",
  "worktree": "clean (branch claude/upbeat-ramanujan-bkqmzx == master)",
  "completed": ["G01", "G02", "G03-StageA", "G05-repo-inventory", "G06-local-witness", "G13-handoff", "Audit-Phase1"],
  "remaining": ["G03-StageB", "G04", "G06-production", "G07", "G08", "G09", "G10", "G11", "G12", "G13-human-decision", "Phase2"],
  "blocked": {"G03-StageB..G12": "production identity unresolved", "G13": "identity + genuine humans", "Phase2": "no approved findings"},
  "pending_approvals": ["D-01 protected fix", "F-001..F-010 dispositions", "owner Q1-Q3 (identity)", "commit/push of this receipt (not done)"],
  "resource_usage": {"spend": 0, "external_writes": 0, "production_reads": 0},
  "invalidated_evidence": ["historical 'PG17 blocked' not re-tested", "README:61-66 'restored and healthy'"],
  "next_ready": "owner answers identity Q1-Q3 and D-01 Q1",
  "resume_conditions": "re-fetch origin/master; if != eb53be1, redo G01-G02 before anything else"
}
```

Completion: **not COMPLETE**. Mandatory outcomes after G02 are PENDING_HUMAN or BLOCKED, as listed.
