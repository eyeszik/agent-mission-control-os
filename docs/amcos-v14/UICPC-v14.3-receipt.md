# AMCOS Ω — UICPC v14.3 receipt: functional realization, security remediation, verified closure

- schema_version: `amcos-uicpc-receipt/14.3`
- repository: `eyeszik/agent-mission-control-os`
- base_sha: `eb53be177132abe9e4e77535827edd2943ad464e` (PR #315 squash; `origin/master` unchanged during this work)
- branch: `claude/upbeat-ramanujan-bkqmzx` (local commits only — **not pushed**, no PR, no merge, no deploy)
- candidate_sha: the commit that adds this receipt; the code candidate verified below is `919cc93` + the doc-only commit containing this file
- lineage: v14.1 receipt (`evidence/UICPC-v14.1-receipt.md`, sanitized; original hashes in `evidence/ORIGINAL_SHA256SUMS`)
- unauthorized effects: **0** — no production connection, backup, unpause, migration, deploy, push or external write; no human identity used

## 1. Verdicts (independent)

| Verdict | Status | Basis |
|---|---|---|
| local_engineering | **VERIFIED (local)** | 8 local commits; gates 9/9; manifest 389; TS + web build green; full SQLite suite and PG16/PG17 runs with every failure identity explained (§6) |
| security | **VERIFIED for D-01 and F-002; F-001 ESCALATED** | D-01 fixed with pre-fix counterexamples on SQLite and PG16; F-002 removes the always-allow policy; F-001 DB wiring needs a migration outside the approved scope |
| functional_realization | **PARTIAL (8/9 ≈ 0.89)** | see §4 — F-001 DB wiring is escalated, not realized |
| audit_coverage | **VERIFIED: 0 unassessed** | 130 grouped candidates + 78 F-009/F-010 callables each carry one disposition |
| CI | **NOT_RUN for the candidate** | branch not pushed; hosted CI evidence exists only for `eb53be1` (v14.1: 10/10) |
| production_readiness | **BLOCKED** | production identity unresolved; `PRODUCTION_ACTIVATION_BLOCKED` |
| migration_authorization | **PENDING_HUMAN / BLOCKED** | no confirmed target, no ledger, no backup |
| genuine_SOP_adoption | **PENDING_HUMAN** | no genuine requester/approver decision exists; none simulated |

Local engineering completion ≠ global completion. Global status: **ESCALATE** (F-001 migration decision, production identity, human SOP adoption).

## 2. Commits (local, on `claude/upbeat-ramanujan-bkqmzx`)

| SHA | Change |
|---|---|
| `141f592` | preserve v14.1 receipt, audit JSON, D-01 repro, detector witnesses (sanitized) |
| `a622040` | **D-01** fix + regression tests |
| `e8bac2e` | F-005..F-008 cleanups; SOP runbook step 3 corrected |
| `d09b356` | **F-004** worker `--cancel` with truthful outcomes |
| `ba599d3` | **F-003** native `/runtime/projects/{id}/trust/audit` |
| `014d44e` | **F-002** real `ToolExecutionPolicy.authorize`; gateway asks it; no-op stubs fail closed |
| `8bc5cfa` | 130-candidate and F-009/F-010 assessments; calendar doc truth fix |
| `919cc93` | FreeVideoForge: explicitly configured missing ffmpeg/ffprobe is reported missing (defect surfaced by env remediation) |

## 3. D-01 closure certificate

- **Severity:** MED — a separation-of-duties bypass under a race.
- **Requirements:** I1–I10.
- **Original reproduction:** `evidence/d01-race-repro.original.py.txt`. The requester self-approved with HTTP 200, expected 403, on SQLite and PG16.
- **Root cause:** `_ensure_approval_run` accepted a lost insert as "the same run" without checking who won it. The loser's approval was attached to the winner's run, and `assert_may_decide_approval` reads `run_initiator(run)`.
- **Fix** (`agency/intake/release.py:_claim_approval_run`): a slot is this request's only when, after the insert (or a concurrent one) lands, the stored run is reusable by this requester; otherwise the next slot is tried.
  - The run's primary key is the cross-worker arbiter. `initiated_by` is immutable: the only metadata writer, `require_run_instructions`, adds `instructions_required` only.
  - No process-local lock is involved.
- **Positive and negative tests** (`tests/test_approval_run_per_request.py`, driving `/approvals/{id}/decide`):
  - interleaving, both orders: loser → own run, self-approval 403, other party 200;
  - a barrier-synchronised concurrent pair of distinct requesters, using separate DB connections;
  - concurrent identical Brand OS requests still converge on one approval (I7);
  - the existing re-request, cross-project, idempotency and legacy-run tests.
- **Disconfirmation:**
  - **Pre-fix:** 3 new tests fail on SQLite and on PG16; the convergence test passes, as it should.
  - **Post-fix:** 8/8.
  - **Concurrency stability:** 5 repeats green.
- **Results:**
  - **Targeted:** 88/88 on SQLite and PG16 (approval, Brand OS API, SOP evidence, pending index, intake mission); 94/94 on PG17.
  - **Cumulative:** §6.
- **The nine shared callers:** all route through `open_artifact_approval`. Their suites are in the full run: avic, vnexus (genome, brandbook, directions, fabric), foundry, visual engine, durable visual job, rendering, ucpo, operating framework, innovation, intake, sop.
- **Limitations:**
  - Worker coordination is proven with concurrent DB connections in one process, not separate OS processes.
  - Synthetic identities only; nothing here is SOP-adoption evidence.
- **Status:** VERIFIED (local).

## 4. Findings F-001 – F-010

| ID | Outcome | Evidence |
|---|---|---|
| F-001 shared halt + JTI wiring | **ESCALATE** | `asi10_halts` / `capability_jtis` have no migration. They are created by runtime DDL that swallows errors, and `capability_jtis` has `tenant_id` but no `amc_tenant_isolation` policy, so wiring would violate `test_tenant_rls.py:63` on PostgreSQL. The required migration (#22), the `sqlite_db.py` change and the playbook change are protected edits outside the approved scope. |
| F-002 `ToolExecutionPolicy` stub | **VERIFIED** (`014d44e`) | `authorize` requires granted ⊇ required, and refuses an unknown grant. The four no-ops raise and name the real owner. The gateway's scope decision comes from the policy, and both local and MCP calls pass through `invoke`. Tested 34/34, MCP route not skipped (council extra installed), SQLite and PG16. |
| F-003 trust router | **VERIFIED** (`ba599d3`), re-dispositioned | The unmounted router duplicated native `/runtime/projects/{id}/trust*` reads that the web client already consumes. The only capability with no live equivalent, the full audit chain plus validity, is now native under `authorize_project`. Tests cover completeness beyond the snapshot's 8, scope refusal, and tamper → `chain_valid=false`, all on an isolated DB. Deleting `reliability/api.py` is proposed, not done. |
| F-004 job cancellation | **VERIFIED** (`d09b356`) | `python -m services.langgraph.runtime.worker --cancel <id>` (real subprocess). Outcomes: queued → CANCELLED and never claimed; running → CANCELLED with the late `complete_job` refused by the fence; terminal → NOT_CANCELLABLE; unknown → NOT_FOUND. Effects are never rolled back. SQLite + PG16. |
| F-005 nodes.py residue | **VERIFIED** (`e8bac2e`) | Rendering stays in `exporter._write_rendered_assets`. |
| F-006 composer `nameOf` | **VERIFIED** (`e8bac2e`) | Deleted per its documented default. Web tests 106/106. |
| F-007 GenomeAreas `Field` | **VERIFIED** (`e8bac2e`) | |
| F-008 unused imports/locals | **VERIFIED** (`e8bac2e`) | 37 imports in 23 files, each checked first for monkeypatch and re-export use. 2 dead locals removed with their behaviour kept. Lint findings 215 → 170, 0 new. |
| F-009 (28 unreferenced callables) | **ACCOUNTED** | `evidence/f009-f010-assessment.json`. No consumer or intent is evidenced, so nothing was connected and nothing deleted. One deletion proposal: `graph/build.py`, which needs chain analysis first. |
| F-010 (50 test-only callables) | **ACCOUNTED** | 5 intentional (offline calibration, operator RLS diagnostic, paid-media NOT_AVAILABLE, idempotency semantics); 2 escalated (`set_halt` → F-001; `adaptive_reschedule` → semantics decision, doc corrected); the rest DEFER. |

**Functional realization:**
- **Denominator:** 9 approved mandatory items (D-01, F-001..F-008).
- **Verified:** 8 — D-01, F-002..F-008. **Escalated:** F-001 (DB wiring).
- **Ratio:** 8/9 ≈ 0.89, so exhaustive completion is **not** claimed.
- `adaptive_reschedule` (F-010) and the ffprobe fix sit outside that denominator. The first is escalated; the second is fixed.

## 5. Complete candidate assessment (A5)

`evidence/class-attribute-assessment.json` covers all 130 previously grouped candidates (28 class attributes + 102 non-callable residuals).

| Disposition | Count |
|---|---|
| EVIDENCED_FALSE_POSITIVE | 116 |
| CONFIRMED_FINDING (all LOW, none behavioural) | 12 |
| INTENTIONAL_BEHAVIOR | 2 |
| UNRESOLVED | **0** |

The 12 confirmed findings are write-only `InMemoryEnvelope.enqueued_at_monotonic`, dead `SLOT_WAIT_S`, the vestigial `ticks.fail(from_running)` (shown harmless against `fsm.py:54,56`), 4 unread RoleOS registry attributes, and unread constants (`FAILURE_CLASSES`, `LENS_RANGE`, `GAPS`, `LABELS`, `SOURCE`).

Traced and cleared:
- `EXCLUDED_TOOLS` is enforced by allowlist construction and proven by a test.
- `SANDBOX_ENV` is a deliberate test export.
- `ADAPTER_VERSION` is used.

**Additional defect found and fixed (A6):** in `freevideoforge/ffmpeg.py`, an explicit ffmpeg/ffprobe path that did not exist was silently replaced by the `PATH` binary. CI hid this because its runner has no ffprobe. Now an explicit path resolves to itself or to nothing (`919cc93`); `test_ffprobe_provisioning.py` is 6/6 with ffprobe present.

**Test-isolation note (pre-existing, reported):** `AMC_DB_PATH` set via `monkeypatch.setenv` does not isolate once `sqlite_db` is imported, because `DB_PATH` is read at import. `test_runtime_trust_projection.py` relies on that pattern. My own first version of the trust-audit tamper test did too, and wrote one row into the session-local `amc_local.db`; that DB was discarded and the test now repoints `sqlite_db.DB_PATH` and asserts it before tampering. The shared chain was re-verified valid with 0 tampered rows.

## 6. Verification results (candidate)

| Check | Result |
|---|---|
| Verifier gates (7 + discover + source reconciliation) | 9/9 exit 0 |
| Manifest | verified, 389 files, every regeneration deliberate (changed pins: release.py; 14 cleanup files; worker.py; runtime.py; gateway.py) |
| compileall | exit 0 |
| `@amc/shared` build / typecheck / test | 0 / 0 / 275/275 |
| Workspace packages build / typecheck / test | 0 / 0 / 20 suites, 556 tests |
| Web typecheck / test / production build | 0 / 106/106 / 0 |
| Browser E2E (CI local-stack config) | **24 passed, 3 skipped** (opt-in Obscura specs gated by `E2E_OBSCURA_*`), 0 failed |
| Full backend, SQLite | **2911 passed, 8 failed, 71 skipped** of 2990 (2552 s) |
| Full backend, PG16 | full run reached 98% (8 F) before the 2 h tool limit stopped it; uncovered tail (last 91 collected tests, from 97%) re-run: **91/91 passed**; the 8 SQLite failure IDs on PG16: same 8 |
| Full backend, PG17.12 | **2961 passed, 8 failed, 21 skipped** of 2990 (3392 s) — the same 8 identities |
| Protected + new tests, PG17 | 94/94, 0 skipped |
| Detector witness, PG17 | 21 × `APPLIED · MATCH · history UNKNOWN · INELIGIBLE` (`evidence/detect-local-witness-pg17.json`) |
| FreeVideoForge suite | pass (1 documented NOT_APPLICABLE: no local generative backend) |

**Failure identities (the same set on SQLite and PG16).** None is a product defect introduced here.

| Test | Class | Evidence |
|---|---|---|
| `test_abc_v6::test_t11_browser_executes_shaders…` | ENVIRONMENT (WebGL) | The stand-in Chromium has no WebGL context. This is the skill's documented limit. It fails identically on base `eb53be1` with renderers built. |
| `test_rendering_media_remote` × 6 `[…react_three_fiber]` | ENVIRONMENT (WebGL) | `WebGLRenderer: Error creating WebGL context`. These were skipped in v14.1 (no Chromium) and run now. They fail identically on base. |
| `test_vnexus_directions_parity_fixture::test_fixture_matches_python` | ENVIRONMENT (dependency set) | The fixture embeds pydantic's versioned URL (`2.14`). This combined venv has pydantic 2.12.5 from `constraints-council.txt`, needed for the MCP tests. It passes 2/2 in a clean `[dev]` venv (pydantic 2.14.4), which mirrors CI's backend job, and fails identically on base. |

**Before → after (v14.1 → v14.3, SQLite):** 38 failed → 8 failed.
- **Recovered by environment fixes:** 30 tests across UCPO, AVIC, foundry, brand book, directions, production, layout, visual security and video.
- **Recovered by the ffprobe code fix:** 2.
- **Remaining 8:** WebGL ×7 and the dependency-set artifact ×1.
- **PG16 roundtrip failure:** fixed by a full-history clone.

## 7. Environment remediation (container only; nothing in the repo depends on it)

| Item | Action | Status |
|---|---|---|
| Chromium `headless_shell-1255` | The CDN is blocked (Playwright `Download failure`), so `scripts/qa/provision-qa-chromium.sh` installed a stand-in (@sparticuz 153). Its libraries are laid out in the runner's native convention (`<dir>/lib`, real binary as `chrome`), so the isolation sandbox can load them. | WORKING (no WebGL) |
| Pillow | `[rendering]` extra | WORKING |
| ffprobe / libblas.so.3 | `libblas.so.3`/`liblapack.so.3` pointed straight at their real files, bypassing `/etc/alternatives`, which the encode sandbox does not mount. Originals recorded. | WORKING |
| Playwright `ffmpeg-1013` (E2E video) | Stand-in copy of `ffmpeg-1011` | WORKING |
| Shallow clone | `git fetch --unshallow` | WORKING (roundtrip 14/14) |
| PostgreSQL 17 | A new personal environment `agent-mission-control-os` allows `apt.postgresql.org` (owner-approved; this session moved to it). Installed PGDG `postgresql-17` 17.12, with a disposable cluster on `:55433`. | WORKING |
| MCP / council extra | Installed with CI's constraints | WORKING; causes the parity artifact above |

These are stand-ins for local verification only. They are not CI evidence, and CI must keep using its own browsers.

## 8. Production identity (P5) — UNRESOLVED_IDENTITY

| Evidence | Observation |
|---|---|
| Vercel team | 0 projects (re-checked) |
| Supabase | 2 projects, both `INACTIVE`, PG17 (re-checked) |
| README "production project restored and healthy" | Introduced in `054bf30` (2026-08-21) and names no project. Only project A (created 2025-08-01) existed on that date; project B was created 2026-10-25. This narrows the candidates **by inference only**. |
| Deployment binding, redacted DB host, owner confirmation | absent |

**Blocker P-1**
- **Missing:** a deployment → binding → host chain, and a written owner confirmation.
- **Owner:** repository owner.
- **Minimum action:** answer the questions below.
- **Unlocks:** read-only access, detector run, backup, approval packet.

**Questions** (minimum set supported by the evidence):
1. Is AMCOS deployed anywhere today? (`no` → hand off to `docs/production-activation.md`)
2. Was the database README.md:61-66 refers to Supabase project A (`<supabase-ref-A>`, us-east-1), another project, or none?
3. Should README.md:61-66 be corrected to "not activated"? This is docs only; I can do it on approval.

**Migration governance is unchanged.**
- Catalog signature is not history, and a definition match is not replay authority.
- Every later file after an unmet one stays `INELIGIBLE / EARLIER_MIGRATION_NOT_APPLIED`.
- The detector can now be run against a PG17 target with a same-major scratch server (verified locally only).

## 9. SOP adoption (P6) — PENDING_HUMAN

- **Runbook:** Step 3 now states the per-request run rule and expects `requester = ‹REQUESTER_UUID›`. The v14.1 human checklist still applies.
- **Preserved:** F01–F08 `NEWLY_AUTHORED`, F09–F60 `SOURCE_UNAVAILABLE`, `AMC_DB_RLS_MODE=off`, and publish/spend/send fail closed.
- **Prerequisites:** genuine adoption needs P-1 resolved, the migrations applied, and a backend at or after `a622040` (the D-01 fix).
- **Separation:** a real requester and a different real approver, each in their own session. The agent never acts as either.

## 10. Blockers and owner actions

| ID | Reason | Minimum exact action | Unlocks |
|---|---|---|---|
| B-1 F-001 | Shared halt/JTI need tables with RLS | Approve migration #22: `amc.asi10_halts`, plus `amc.capability_jtis` with `amc_tenant_isolation`, the matching `sqlite_db` migration, removal of the lazy DDL, then the gateway wiring (`check_any_halt` before `admit`; a DB-backed JTI registry composed with the local one); playbook update | multi-worker halt/replay |
| B-2 deletions | Superseded code | Approve or decline deleting `agency/reliability/api.py`; and `graph/build.py` after chain analysis | removes duplicate surfaces |
| B-3 calendar | `adaptive_reschedule` semantics | Define what "blocked slot" means and which transition follows | wiring |
| B-4 publish | No push, PR or CI | Authorize a push of `claude/upbeat-ramanujan-bkqmzx` and a draft PR | hosted CI on the candidate |
| P-1 | Production identity | The questions in §8 | G04–G12 |
| H-1 | Genuine SOP decision | Real requester and approver per the runbook | adoption |
| E-1 | WebGL in the stand-in browser | A Chromium with WebGL (CI provides it) | 7 WebGL tests locally |

## 11. Checkpoint

```json
{"run_id":"uicpc-v14.3","base_sha":"eb53be177132abe9e4e77535827edd2943ad464e","branch":"claude/upbeat-ramanujan-bkqmzx",
 "completed":["evidence preserved","D-01","F-002","F-003","F-004","F-005..F-008","runbook step 3","130-candidate assessment","F-009/F-010 accounting","ffprobe defect","env remediation","PG17"],
 "remaining":["F-001 wiring (B-1)","deletions (B-2)","calendar wiring (B-3)","push/PR/CI (B-4)","P-1","H-1"],
 "pending_approvals":["B-1","B-2","B-3","B-4","P-1 answers"],
 "resource_usage":{"spend":0,"production_reads":0,"external_writes":0,"environment_changes":["new personal environment allowing apt.postgresql.org (owner-approved)"]},
 "resume_conditions":"re-fetch origin/master; if it moved past eb53be1, rebase nothing - merge only on instruction, re-run D-01 tests and gates"}
```
