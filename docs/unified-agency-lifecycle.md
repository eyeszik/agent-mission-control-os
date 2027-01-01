# Unified agency lifecycle (UALO v2.0) — implementation ledger

**Base:** `master` @ `696a91c` · **Branch:** `claude/wonderful-cannon-m0276o` · **Overall: PARTIAL.** Local/sandbox only; nothing deployed, published, sent or spent.

This is the single checkpoint for the UALO contract. "Unified lifecycle" is behaviour across existing owners, not a new service. Rows marked *not re-verified* name the owner the repository already documents; this session did not re-execute or audit them, so they are not claimed as VERIFIED here.

States: VERIFIED (executed here) · IMPLEMENTED_UNVERIFIED · PARTIAL · PROVIDER_GAP · BLOCKED · HUMAN_REQUIRED · NOT_RUN.

## Reconciliation with the v9.0-C convergence contract

Baseline: `master` @ `816266d` (2026-12-24). Moved onto `133404e` (#509) before the commit; the full local suite ran on `816266d` and the affected checks were repeated on `133404e`. This section maps the v9.0-C contract onto the owners below. It adds no second ledger. A state here is the strongest one the slices in this file or the code support; unless a row names slice 21, its tests were run as part of the full suite and not audited again one by one. **Full unification (U) is FALSE**: mandatory requirements, invariants and journeys are still open.

| Invariant | Owner | State | Still open |
|---|---|---|---|
| U01 identity | N1/N4 kernel, Project OS | PARTIAL | No organization entity above the project; a tenant stands in for it |
| U02 context | M2/M4/M6 memory, `vnexus` projection | PARTIAL | No single task-context resolver, portable context pages exist per package (slice 25), not as a live resolver |
| U03 state | Relational store, version checks | VERIFIED locally | Asked for, allowed, done and checked are shown side by side per piece of work (slice 26) |
| U04 lifecycle | Intake, Operating Framework | PARTIAL | No intake family for mobile apps or server work; automation and research are slice 23 |
| U05 execution | Skill dispatcher, execution fabric | PARTIAL | Six framework tasks have a qualified local method (slices 6, 10) |
| U06 intelligence | Research, decisions, genome, artifacts | PARTIAL | Recipes (slice 24) exist only for the six tasks with a local check; lineage stops before measured outcomes |
| U07 authority | `security/`, `/approvals/{id}/decide` | VERIFIED locally | Hosted verification has not been run |
| U08 assurance | Framework verify, UCPO QA, CI | VERIFIED locally | — |
| U09 continuity | Scheduler claims, durable runs | VERIFIED locally | No worker is deployed; no hosted restore rehearsal |
| U10 portability | Slices 18, 21, 22, 24 and 25 | PARTIAL | No native source-tree package (PK04): sites are stored as separate files; packages are not signed |
| U11 experience | Mission Control, Agency shell | PARTIAL | One mission view and history (slice 26). Files, usage rights and the calendar still open in Mission Control, a separate page |
| U12 evolution | Improvement and promotion (slice 16) | VERIFIED locally | A promoted heuristic is applied by hand |

No planned local slice is left; slice 26 was the last on this list. The PARTIAL rows above say what is still open.

Needs a person or an outside party: live research egress, any live publishing or analytics account, a deployed worker, hosted PostgreSQL migrations and restore, and hosted generation providers. All default to off and cost nothing.

Not available to reconcile: the original BAIOS, PACI and UOEK texts and the archive `PACI_Portable_Project_Template_v1.0(1).zip` are not in this repository. Their requirements are taken from the v9.0-C contract only, and exhaustive historical closure is not claimed.

## Slice delivered this session — P1/P2: research execution → evidence → strategy lineage

The repository reported `knowledge_fetching: NOT_AVAILABLE`: a restricted fetch broker (`agency/obscura_egress.py`) and KnowledgeOps (`agency/project_os/knowledge.py`) both existed and were never connected, and no strategy decision could resolve its evidence. Connected now, over native owners (M2/M4 memory, `knowledge_items`); no table, migration, scheduler or approval path added. Details: `docs/memory-knowledge.md` § Research execution.

| Requirement | Owner / path | Observed gap | Implementation | Acceptance | Evidence | Status |
|---|---|---|---|---|---|---|
| Research questions, applicability, sufficiency | `agency/project_os/research.py`, `persistence/project_research.py` | No question model; release could not see research gaps | Questions as M2 memory; per-question status; `release_blocked` for consequential gaps or an empty plan | A02 | `test_project_research.py::test_sufficiency_*`, `::test_public_acquisition_*` | VERIFIED |
| Public acquisition | existing broker `obscura_egress.retrieve` | Broker not reachable from KnowledgeOps | `POST /research/acquire`, gated by `AMC_OBSCURA_PUBLIC_ENABLED`; digest read-back; stdlib extraction; receipt | A02 | fixture-broker tests (8 refusal/acceptance cases) | VERIFIED (fixture broker) |
| Public acquisition against the real internet | same | — | — | A02 | Real `retrieve()` against `nodejs.org`, `pypi.org`: `BROKER_FETCH_FAILED`; the sandbox proxy rejects CONNECT to the pinned IP (allowlist is by hostname) | **BLOCKED (environment)** — the broker's IP pinning is a DNS-rebinding defence and was not weakened |
| Imported / synthetic evidence | `POST /research/sources` | No method label; fixtures indistinguishable from evidence | `IMPORTED` (user-reported) / `FIXTURE` (SYNTHETIC, never supports) | A02, D | `::test_fixture_evidence_is_synthetic_and_never_supports` | VERIFIED |
| Research → strategy decision lineage | `write_memory` guard in `persistence/project_knowledge.py` | Decisions could cite anything, or nothing | Proposal endpoint; APPROVED_PROJECT_DECISION refused unless every ref is VERIFIED in this project; lineage endpoint | A03 | `::test_decision_approval_requires_verified_corroborated_evidence`, `::test_direct_memory_write_cannot_approve_*` | VERIFIED |
| Security: forged receipts, cross-project/tenant evidence, injection in scripts | same | — | Reserved `research.acquisition:*` subject; project-scoped resolution | A14, E, H | `::test_receipts_cannot_be_forged_*`, `::test_evidence_never_crosses_projects`, `::test_extraction_drops_scripts_*` | VERIFIED |
| Contract twin | `packages/shared/src/schemas/research.ts` | — | Zod twin; fixture recorded from the real API flow | A15 | `test_project_research_contracts.py` (vocabulary parity + fixture), `packages/shared/tests/research.test.ts` | VERIFIED |

## Rest of the lifecycle (A01–A15) — owner map and honest state

| Acceptance | Existing owner (per repo docs) | State after this session | Next dependency-ordered work |
|---|---|---|---|
| A01 intake → persistent project | `agency/intake`, `agency_os/briefs.py`, Project OS | PARTIAL (slices 4 and 20). VERIFIED locally: website, campaign and brand-strategy briefs enter through intake, are saved to the project and resume from its current state; media briefs open their research as before | Saved details are not filled into the owner's screen. No family for mobile or server applications. Among media families, the fixed matching order still decides |
| A02 research acquisition | this slice | PARTIAL: fixture-broker VERIFIED; live public fetch BLOCKED here | Run the acquisition test on a host whose egress admits IP-pinned CONNECT; add a search/discovery provider (none is approved: PROVIDER_GAP) |
| A03 research → strategy → genome | `agency/vnexus/evidence.py`, `service.readiness`, `intelligence_service.plan_campaign` | VERIFIED (slice 2): a genome version citing `knowledge:` / `strategy.decision:` in provenance cannot be submitted or settled as APPROVED unless each resolves in its project; a decision invalidated during review returns the version to DRAFT; RESEARCHED segments and proof points citing research must resolve | Carry genome-property → derivative lineage into production outputs; feed research revisions into the invalidation closure (A13) |
| A04 qualified skill execution | `agency/operating_framework/execution.py` over the fabric skills in `agency/skills` | PARTIAL (slices 6 and 10): a framework task with a task-level qualified local method (six AGM-11 tasks: indexability, canonical inventory, on-page SEO, mobile usability, structured data, static-DOM accessibility) is executed through `dispatch_skill` under its module's N3 role; the validated report is stored through `foundry.studio.store` with `depends_on` its inputs and feeds the unchanged second-person `/verify` | Qualify more tasks only where a local method answers them; most catalog tasks have no local executor (authored content is PROVIDER_GAP:llm_drafting) |
| A05/A06 identity, brand book, design system | Foundry, AVIC, VNEXUS brandbook, `ui_ux` DTCG compiler | A06 PARTIAL (slice 11): a production brand book ships DTCG tokens + CSS compiled from its own approved values by the one token compiler, stored `depends_on` the book; disagreement with the book, missing tokens or later token drift block approval and release. A05 VERIFIED locally for logo directions (slice 17): the selected direction's approved master is what identity files, landing pages and the video reveal are drawn from, or they are refused | Only the logo master is frozen from a direction; type, colour and layout decisions still enter the genome as ordinary reviewed drafts. Hosted image generation is DISABLED, so alternatives are locally composed marks or operator imports. Moodboards, patterns, illustration, stationery, packaging and signage have no producer (PROVIDER_GAP). Components and page composition (`design_system_spec`) are not compiled from the genome yet |
| A07 workspace / deliverables | `project_os/projection.py`, `persistence/workspace_projection.py`; Project OS `workspace.py`, `foundry.studio.store` | VERIFIED locally (slice 18): every stored artifact appears in its workspace folder as a hash-checked copy with its version, lineage, approval and rights, can be reopened from the app, and leaves only in a package of files approved at exactly that version | Files kept outside project storage (older run exports) are listed but not served or packaged. A generated website is one bundle artifact here; unpacked source and build delivery belongs to A08. R2 storage stays unavailable. A package is downloaded by a person; nothing is sent. The person can record which version was handed over, and to whom (slice 33). It can be brought back in (slice 21) |
| A08 digital / marketing production | `agency/ucpo/` (website, application page), VNEXUS `production.py` (media), `ucpo/inheritance.py` | PARTIAL (slice 19). VERIFIED locally: a brand's website, a working application page and logo/colour media follow one approved genome, and each is checked independently | Applications have no server. Stationery, packaging, signage, brochures, email, decks, proposals and case studies have no brand-governed producer. No Lighthouse measurement, manual accessibility review or comparison with a visual target |
| A09 calendar | `project_os/calendar.py`, `persistence/project_ops.py`, `persistence/project_calendar.py` | VERIFIED locally (slice 13), dry-run only: entries carry content, approval, dependencies and the scheduler's own readiness decision; work that has not started can be moved or cancelled; invalidated dependencies block it | Slots cannot be added or removed one by one; planning horizons are a fixed set (direct scheduling has none); content must declare its `depends_on`; ticks run from the local worker when it is started; none is deployed (A10) |
| A10 durable workers | `runtime/worker.py --scheduler`, `persistence/scheduled_claims.py`, `project_ops.run_scheduler_tick`; `agency/durable` | VERIFIED locally (slice 14) for scheduled publication work: leases, fencing, heartbeat, backoff, terminal failure and recovery at every commit boundary, including a killed process; local worker entry point | No worker is deployed (`RuntimeActive` false). One job at a time per process. `agency/durable` jobs (renders, site builds) have their own tested recovery but are still started per kind, not by this worker; genome invalidation sweeps still run on request |
| A11 governed distribution | `project_os/distribution.py`, `project_os/publishing.py`, `persistence/publication_sandbox.py`; the one scheduler and outbox | VERIFIED locally (slice 15) for sandbox distribution: freeze, channel limits and provider rules gate the calendar and the tick alike, and the read-back comes from durable storage. **Live: not eligible on any channel**, reported separately with every missing requirement | No live provider, account or credentials exist (PROVIDER_GAP). No consent records, so direct messages stay blocked. Withdrawing a post (15c) is proven on the sandbox and a test stand-in only. The older inert `integrations/publishers` Meta adapter uses another contract and is not qualified |
| A12 measurements → learning | `persistence/project_measurement.py`, `project_os/improvement.py`, `persistence/learning_evidence.py`; the existing N4 evidence, M6 memory, learning ledger and promotion flow | VERIFIED locally (slice 16): recorded results and operational telemetry are reported apart, worse results become reviewable candidates that name their evidence, and a signal cannot be promoted without held-out cases and a second person | Results are typed in from a report; no analytics, search, ads or CRM source is connected (PROVIDER_GAP). Production cost is `NOT_MEASURED`. No statistical significance is calculated. A promoted heuristic is still applied by hand |
| A13 selective regeneration | Foundry genome invalidation; VNEXUS brand graph `impact`; Project OS dependency invalidation | VERIFIED locally (slices 3, 5, 7, 8, 9 + 12): a research revision reaches the approved genome that cites it, refuses new production (brand book production builds included), marks the brand book `RESEARCH_STALE` (approval and release refused) and, on request, invalidates the stored outputs derived from that genome and their `depends_on` descendants (the stored brand book included, since slice 9), per brand or for every brand of the tenant in one sweep; regenerating from a revised genome clears the invalidation. A decision revised through the normal route (still APPROVED under the same subject) is detected by the substance the reviewer decided against, pinned from decision history (`REVISED`), also for genome versions approved before pins existed (slice 12) | Regeneration stays a human-started run; outputs produced before slice 3 have no `SUPPORTED_BY` path; invalidation (and the sweep) is applied on request, not by a background worker (no durable worker is deployed, A10) |
| A14 security | this slice adds E/H tests above | PARTIAL | — |
| A15 CI evidence | GitHub Actions on the PR head | see PR | — |

## Slice 2 — research → strategy → VNEXUS genome

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Genome properties cite research | `agency/vnexus/evidence.py` (pure), `service._evidence_findings` | Provenance `source_ref` of `knowledge:<id>` must be VERIFIED and of `strategy.decision:<key>` must be an APPROVED decision whose evidence still verifies, both in the version's own project. Reported as `readiness.evidence_findings`; `ready` requires none. No genome schema change. | `test_vnexus_research_evidence.py` (7) | VERIFIED |
| Drift during review | `settle_version` (unchanged path, readiness re-run) | Approval of a version whose cited decision was invalidated is refused to DRAFT with reason "cited research evidence no longer resolves" | `::test_decision_invalidated_during_review_sends_the_version_back` | VERIFIED |
| Campaign research claims | `intelligence_service._require_research` | RESEARCHED segments / proof points citing project research must resolve (422 otherwise); other citations unchanged | `::test_researched_segments_must_resolve` | VERIFIED |
| Contract + UI | `ReadinessSchema.evidence_findings`, `EvidenceFindingSchema`, VNEXUS Studio readiness list | Fixture gains one key | `test_vnexus_contracts.py`, `@amc/shared` vitest, `@amc/web` typecheck, `verify:ui` | VERIFIED |

## Slice 3 — A13: research revision → genome → derived outputs

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Approved genome records its research | `creative_service.record_genome_decision` → `_link_research` | On approval, `GenomeVersion -SUPPORTED_BY-> Evidence` for each cited `knowledge:` / `strategy.decision:` ref; the Evidence node keeps the ref and the version's project. Existing edge kinds and node kinds only; no migration | `test_vnexus_research_regeneration.py::test_approved_genome_records_the_research_it_cites` | VERIFIED |
| Regeneration plan | `creative_service.research_regeneration`, `GET /vnexus/brands/{id}/research/regeneration` | Re-resolves every current research citation in its own project; anything not VERIFIED/APPROVED is listed with the genome version and keys, and the existing `Graph.impact` names every output derived from that version. Read-only: nothing approved, revoked or regenerated | `::test_research_revision_plans_regeneration_and_blocks_new_production`, `::test_a_revised_genome_clears_the_plan` | VERIFIED |
| Fail closed on stale research | `production._require_current_research` (inside `approved_projection`) | Identity, experience, video, art direction, campaigns and directions that start from an approved genome whose cited research no longer resolves get `VNEXUS_BLOCKED`; the approved version itself is not revoked | same | VERIFIED |
| Contract + security | `ResearchRegenerationSchema`, `StaleResearchSchema`; route sweep | Fixture gains one key, captured from the real route | `test_vnexus_contracts.py`, `test_vnexus_security.py`, `@amc/shared` vitest | VERIFIED |

Slice 5 closes the brand-book and stored-output gaps. Outputs produced before slice 3 still have no `SUPPORTED_BY` path (their genome versions predate it).

## Slice 4 — A01: intake → research questions

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Intake opens research on the project | `agency/intake/research.py`, called from `runner.run_mission` | Once the project is BOUND and the deliverable is named, each family's fixed questions are written through `persistence.project_research.define_question` (M2 WORKING_CONTEXT, `research.question:intake-<family>-<area>`). They open with no evidence and stay UNRESOLVED until a person links verified evidence; nothing is answered or sourced by intake | `test_intake_research_questions.py::test_a_real_mission_records_open_questions_on_its_project` | VERIFIED |
| Idempotent, fail closed | same | Stable ids plus `write_memory` duplicate detection: a replay writes nothing. SIMULATION, an unbound project or an unnamed deliverable opens nothing. The mission identity and capsule hash are unchanged (questions are outside the capsule's subjects) | `::test_replaying_a_mission_does_not_duplicate_questions`, `::test_simulation_and_unbound_missions_write_no_questions`, existing `test_intake_mission.py` | VERIFIED |
| Receipt | `MissionOutcome.research_questions`; `research_question_ids` on the existing `WORK_STARTED` payload | No new event type, table, route or migration; intake stays Python-only, so no Zod twin | same | VERIFIED |

## Slice 5 — A13: research revision → brand book and stored (Foundry) outputs

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Brand-book freshness consumes research | `brandbook.service.freshness` → `production.research_findings` | Freshness re-resolves the research the genome layers cite on every read. Anything not VERIFIED/APPROVED adds `RESEARCH_STALE` and `RESEARCH_STALE:<ref>` to the existing `reasons` list. `request_approval` and `release` already refuse on any freshness reason, so no approval or release code changed. The Zod contract is unchanged (reasons stay strings) | `test_vnexus_research_invalidation.py::test_brand_book_goes_stale_when_its_genome_research_stops_resolving` | VERIFIED |
| Stored outputs are invalidated | `creative_service.apply_research_invalidation`, `POST /vnexus/brands/{id}/research/invalidate` | Turns the read-only plan into a write: the graph nodes the plan names are resolved to Project OS artifacts. Every touched project must allow writing, or nothing is written | `::test_stale_research_invalidates_derived_outputs_and_their_descendants` | VERIFIED |
| One invalidation semantics | `persistence.projects.invalidate_project_artifacts` | Reuses `affected_closure` + `dependents_reader` (the revision blast-radius rules: hard → `invalidated`, soft → `review_required`) and `_open_remediation` (one edit request per newly invalidated artifact), plus one `ARTIFACT_UPDATED` event (`change_kind: upstream_invalidated`). Runs in one `atomic_transaction`, with a per-project advisory lock on PostgreSQL. Roots must belong to the project | `::test_soft_dependents_are_flagged_for_review_not_invalidated`, `::test_persistence_refuses_roots_from_another_project` | VERIFIED |
| Release fails closed | existing `intake.release.artifact_release_verdict` | An invalidated head is refused; no release code changed | `::test_stale_research_invalidates_derived_outputs_and_their_descendants` | VERIFIED |
| Idempotent, authorized, honest | same | A repeat call writes nothing; a CURRENT plan writes nothing; viewers get 403; the route-security sweep covers the new route. A regenerated output (new genome) is a new artifact and is clean, while the stale one stays invalidated | `::test_a_current_plan_writes_nothing_and_viewers_cannot_invalidate`, `::test_regeneration_after_a_genome_revision_is_clean_and_the_stale_output_stays_invalidated`, `test_vnexus_security.py` | VERIFIED |
| Contract | `packages/shared/src/schemas/vnexus.ts` | `ResearchInvalidationSchema`; fixture key `research_invalidation` captured from the real route | `test_vnexus_contracts.py`, `@amc/shared` vitest | VERIFIED |

## Slice 6 — A04: framework task → qualified local execution → verification

The framework ledger recorded and verified evidence for all 295 tasks, but no task could be executed: "LOCAL_AVAILABLE" in a module binding was a description, and the fabric's local skills were unreachable from a task. Connected now; no table, migration, approval path or second store.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Registration ≠ qualification | `operating_framework/execution.py` `LOCAL_METHODS` | Keyed by task, not module: slice 6 qualified AGM-11-004 (`seo_audit`) and AGM-11-010 (`uiux_dom_audit`); slice 10 adds four (below), each with a stated scope. Other tasks are refused with `NOT_LOCALLY_EXECUTABLE` or `NO_QUALIFIED_METHOD`, storing nothing | `test_agency_framework_execution.py::test_registration_is_not_qualification_and_refusals_store_nothing` | VERIFIED |
| Actual execution under N3 authority | `skills.dispatcher.dispatch_skill`, fabric `VALIDATORS` | The module's bound role must hold the skill's capability (checked before the handler runs); handler or validator failure stores nothing and leaves the task unchanged | `::test_a_role_without_the_capability_or_a_failing_handler_changes_nothing` | VERIFIED |
| Inputs are this project's stored artifacts | `refs.resolve_ref` + byte read-back | Pinned to the current version, hash-checked, size-bounded, UTF-8; another project's artifact or a stale version is `INPUT_REJECTED` | `::test_inputs_must_be_current_readable_artifacts_of_this_project` | VERIFIED |
| Persisted output feeds verification | `foundry.studio.store` / `observe`; unchanged `/verify` | `qa_report` stored with `depends_on` its inputs, read back, attached as an artifact ref with an `agency_framework.executed` event; the task stays ACTIVE, the submitter cannot verify, a second approver verifies | `::test_a_qualified_task_runs_its_local_method_and_the_stored_report_passes_a_second_persons_verify` | VERIFIED |
| Idempotent re-runs, targeted revision | same | Report name is stable per task, method and input ids: unchanged inputs reuse the report, a revised input revises the same report and replaces the task's ref | `::test_rerun_reuses_unchanged_output_and_revised_input_revises_the_same_report` | VERIFIED |
| Authority and contract | route `POST /agency-framework/plans/{plan}/tasks/{task}/execute`; `AfTaskExecutionSchema` | Only an ACTIVE task at its current version; viewers refused; Idempotency-Key required; fixture key `task_execution` recorded from the real route | `::test_only_an_active_task_runs_and_a_viewer_cannot_execute`, `test_agency_framework_contracts.py`, `@amc/shared` vitest | VERIFIED |

## Slice 7 — A13: tenant-wide research sweep

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| One call reaches every brand | `creative_service.research_sweep`, `POST /vnexus/research/sweep` | Runs `apply_research_invalidation` unchanged for every brand of the caller's tenant (`service.list_brands`). `results` lists only brands that went `REGENERATION_REQUIRED`; current brands are counted in `checked_brands` and untouched | `test_vnexus_research_sweep.py::test_sweep_invalidates_every_stale_brand_and_leaves_current_ones_alone`, `::test_a_current_tenant_sweeps_clean_and_writes_nothing` | VERIFIED |
| Idempotent, no new store | same | A repeat sweep writes nothing new (the per-brand invalidation is idempotent). No table, migration, approval path or invalidation semantics added | `::test_sweep_invalidates_every_stale_brand_and_leaves_current_ones_alone` | VERIFIED |
| Authorized | `creative_service._require_tenant_writer` | Tenant-wide writers only: `*` project access and a non-read-only role, the same access every brand graph needs. Viewers and project-scoped editors get 403; another tenant sweeps zero brands. The route is classified with the tenant-scoped listings in the route-security sweep, whose leak check still applies | `::test_only_tenant_wide_writers_may_sweep`, `::test_another_tenant_sees_and_touches_nothing`, `test_vnexus_security.py` | VERIFIED |
| Partial failure is reported, not hidden | same | A brand raising `PermissionError`, `VnexusNotFound` or `GenomeBlocked` is listed in `skipped` with a fixed reason code (`FORBIDDEN` / `NOT_FOUND` / `BLOCKED`, never exception text) and the sweep reports `PARTIAL`; the other brands still run. Any other error stops the sweep | `::test_a_brand_that_cannot_be_processed_is_skipped_and_the_rest_still_run`, `::test_an_unexpected_error_stops_the_sweep_instead_of_being_reported_as_skipped` | VERIFIED |
| Contract | `packages/shared/src/schemas/vnexus.ts` | `ResearchSweepSchema` (nests `ResearchInvalidationSchema`); fixture key `research_sweep` captured from the real route; vitest also parses a populated sweep built from the recorded invalidation | `test_vnexus_contracts.py`, `@amc/shared` vitest | VERIFIED |
| Scheduling | — | Not added: no durable worker is deployed (A10), so the sweep runs on request. A CLI target was not added because the agency CLI has no authenticated principal; the route is the entry point | — | NOT_RUN |

## Slice 8 — A13: a revised decision reaches the genome that cited it

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Gap closed | `creative_service._link_research`, `persistence.project_research.decision_heads` | A decision is cited by subject, so a revision through `POST /projects/{id}/strategy/decisions` + promotion left it APPROVED and the genome looked current. Approval now pins the cited decision's substance on each `SUPPORTED_BY` edge (`decision_pin`: memory id + substance hash). The pin is read before the graph lock. No table, migration or route added | `test_vnexus_research_revision.py::test_approval_pins_the_decision_it_was_approved_against` | VERIFIED |
| Every consumer reacts | `research_regeneration` (`_support_status`), `production.research_findings` (`revision_findings`) | A pinned decision whose current approved substance differs is `REVISED` (not in `OK_STATUSES`): the plan, `research/invalidate`, the sweep, production refusal (`VNEXUS_BLOCKED`) and brand-book freshness (`RESEARCH_STALE:<ref>`) all act on it | `::test_a_revised_decision_makes_the_plan_regenerate_and_invalidates_derived_outputs`, `::test_a_revised_decision_refuses_production_and_stales_the_brand_book` | VERIFIED |
| No false positives | `decision_substance_hash` | Promotion bookkeeping (`promoted_from`, `promoted_by`) is excluded, so re-approving the identical statement is not a revision; a pending proposal leaves the approved decision unchanged; a genome re-approved against the revised decision records a new pin | `::test_a_pending_proposal_is_not_a_revision`, `::test_re_approving_the_identical_statement_is_not_a_revision`, `::test_re_approving_the_genome_against_the_revised_decision_is_current_again`, `::test_promotion_bookkeeping_is_not_substance` | VERIFIED |
| Honest about legacy data | `creative_service._revised` | An edge without `decision_pin` (approved before this slice) is never reported revised on its own: there is nothing to compare, and inferring one would invent a finding. Slice 12 rebuilds that pin from decision history instead of guessing | `::test_only_a_pinned_edge_whose_substance_changed_counts_as_revised` | VERIFIED (superseded by slice 12) |
| Counterexample | — | With `_revised` forced to `False`, the four reaction tests fail and the four no-reaction tests still pass | local run | VERIFIED |
| Contract | — | Unchanged: `status` on stale evidence and findings is already a string; `REVISED` is a new value of it | `test_vnexus_contracts.py` | VERIFIED |

## Slice 9 — A13: research revision → the stored brand book

Slice 5 made brand-book *freshness* react, but the book was never linked into the brand graph: the plan named no book, so `research/invalidate` and the sweep returned `invalidated: []` for it and its Project OS artifacts (book, package, PDF, build record, release) stayed current. Closed without a new store, route, table or invalidation path.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| The book is reachable | `brandbook.service._link_book` → `production.link_output` | A production build adds `Asset -DERIVED_FROM-> GenomeVersion` for every approved layer it read (research cited by a broader layer reaches a narrower-scope book). Idempotent per (book, version); previews are not linked | `test_vnexus_research_brandbook.py::test_research_invalidation_reaches_the_stored_book_and_its_descendants`, `::test_research_cited_by_a_broader_layer_reaches_a_narrower_scope_book`, `::test_rebuilding_from_the_same_genome_links_once`, `::test_previews_are_not_linked` | VERIFIED |
| Invalidation reaches it | unchanged `apply_research_invalidation` / `research_sweep` | The plan's `impact` names the book; the stored book, package and build record (and PDF, release) become `invalidated` with one edit request each; release refuses; repeat writes nothing | same, `::test_the_tenant_sweep_reaches_the_book_too` | VERIFIED |
| Freshness reads the artifact | `brandbook.service.freshness` | A book head marked `invalidated` / `review_required` adds `BOOK_INVALIDATED` / `BOOK_REVIEW_REQUIRED`; approval and release already refuse any reason. Contract unchanged (reasons are strings) | same, `::test_a_measured_book_pdf_is_invalidated_and_regenerated_not_reused` | VERIFIED (measured test with a local stand-in Chromium) |
| Production refuses stale research | `brandbook.service._require_current_research` (in `context`, PRODUCTION only) | 409 `VNEXUS_BRANDBOOK_BLOCKED` with `evidence_findings`, the rule every other production path applies; a refused rebuild clears nothing; PREVIEW still builds | `::test_a_production_book_is_not_rebuilt_from_stale_research_but_preview_still_works` | VERIFIED |
| Regeneration clears it | `foundry.studio.store(refresh_stale=True)`, opt-in, used by `brandbook._put` | A regenerated output whose bytes are unchanged no longer reuses an `invalidated` / `review_required` head forever: it is an ordinary `revise` (new version, same hash; old approvals go stale; hard dependents re-invalidated then re-put). A current head is never re-versioned. A stale PDF is re-rendered, not reused | `::test_regenerating_after_a_genome_revision_clears_the_invalidated_book`, `::test_store_refresh_is_opt_in_and_only_for_stale_heads` | VERIFIED |
| Counterexamples | — | Linking disabled: 6 tests fail. Refresh disabled: the regeneration test fails. Gate removed: the refusal test fails | local run | VERIFIED |
| Not changed | — | Page records and previews are per-page caches keyed by dependency hash and are not invalidated. Books built before this slice have no link until rebuilt (freshness still reports `RESEARCH_STALE` for them). Invalidation stays on request (no durable worker, A10) | — | LIMITATION |

## Slice 10 — A04: more tasks qualified, each by a check that answers it

Slice 6 connected execution; slice 10 widens it without weakening "registration ≠ qualification". Three new local fabric skills answer three AGM-11 tasks that no existing check did, and an existing check is mapped to the one further task it does answer. No route, table, migration or contract changed.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Crawlability and robots (AGM-11-001) | `execution_fabric/adapters/seo_site.py` `seo_indexability_audit` | Robots meta, a supplied `robots.txt` (`urllib.robotparser`, never fetched; at most one), canonicals pointing away, orphan pages. Index coverage is `NOT_MEASURED`, enforced by `seo_index_status_not_claimed` | `test_execution_fabric_seo_site.py::test_indexability_reads_robots_meta_a_supplied_robots_txt_canonicals_and_orphans`, `test_agency_framework_execution.py::test_indexability_task_reads_a_robots_txt_input_and_never_claims_index_coverage` | VERIFIED |
| Canonicals and duplicates (AGM-11-002) | `seo_canonical_inventory` | Per-page canonical inventory; missing or conflicting canonicals; cross-page duplicate title, description, h1 and visible text, downgraded to information when all copies canonicalize to one URL. Redirects are listed as not verified | `::test_canonical_inventory_lists_each_canonical_and_flags_conflicts_and_duplicates`, `::test_duplicates_consolidated_by_one_canonical_are_information_not_errors`, `::test_canonical_and_structured_data_tasks_run_their_own_checks` | VERIFIED |
| Structured data vs visible content (AGM-11-006) | `structured_data_audit` | JSON-LD parse, `@graph`, `@type`, schema.org context; checked values (e.g. a rating or price only in markup) must appear in the visible text, where script, style and head never count | `::test_structured_data_values_must_appear_in_the_visible_text`, `::test_structured_data_reads_graphs_and_script_text_is_not_visible_text` | VERIFIED |
| Mobile usability (AGM-11-005) | existing `uiux_dom_audit` | Mapped with its own scope (viewport, target size, reflow); Core Web Vitals and field data are out of scope, stated in the receipt | `::test_mobile_usability_task_uses_the_dom_audit_with_its_own_scope` | VERIFIED |
| Honest limits | `report_declares_limits` validator | A report that does not list what it did not verify fails validation and stores nothing | `::test_a_report_without_declared_limits_or_with_a_claimed_index_status_fails_its_validators` | VERIFIED |
| No drift | `LOCAL_METHODS` | Every qualified task resolves to a registered, provider-free skill with validators, in a `LOCAL_AVAILABLE` module whose N3 role holds the skill's capability; AGM-11-003 (search intent) stays refused | `::test_every_qualified_task_maps_to_a_registered_skill_its_module_role_may_run`, `::test_registration_is_not_qualification_and_refusals_store_nothing` | VERIFIED |

Still unqualified: the other 289 tasks. Most produce authored content (PROVIDER_GAP:llm_drafting) or need measurement, HTTP access or human judgment. A04 stays PARTIAL.

## Slice 11 — A06: the brand book ships its design system, from the same genome

The handoff page (p23) promised tokens, but none were produced or stored with the book, and the DTCG tokens the experience and website lines compile from a genome were never bound to it. Nothing showed that the book and the design system came from the same approved values. Closed without a new compiler, store, route, table, migration or approval path.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| One authority, one compiler | `brandbook/design_system.py` → `foundry.tokens.compile_tokens` → `design_tokens.compile_css` | A production build compiles DTCG tokens and CSS from the book's own approved values only (`bridge.creative_genome`). They equal what the website/experience path derives from the same values | `test_vnexus_brandbook_design_system.py::test_a_production_book_stores_tokens_compiled_from_its_own_approved_genome`, `::test_the_tokens_are_what_the_website_line_compiles_from_the_same_genome` | VERIFIED |
| Stored with the book | `brandbook.service._store_design_system`, `foundry.studio.store` | `design_token_set` artifacts produced by `design_lead` (N3 checked), `depends_on` the book, re-read and hash-checked; recorded as `design_system` in the build record, so the approval's build hash covers them. Unchanged rebuild reuses; a revised genome revises the same artifacts | `::test_rebuilding_unchanged_reuses_the_tokens_and_a_revised_genome_revises_them`, `::test_preview_builds_ship_no_design_system` | VERIFIED |
| Agreement is checked | `design_system.agreement` | Every approved colour role must be the token's sRGB value and the CSS value; approved display/body families must lead their font stacks. A failure is a blocking check (no READY_FOR_APPROVAL) | `::test_tokens_that_disagree_with_the_book_block_production`, `::test_a_display_family_that_does_not_lead_the_tokens_blocks_production` | VERIFIED |
| No invented palette | `design_system.compile_for` | An incomplete or non-hex palette produces no tokens (`PALETTE_INCOMPLETE`) instead of the foundry's seeded palette; contrast below the floor is `TOKENS_REFUSED`; either blocks production | `::test_no_tokens_without_a_complete_hex_palette_and_never_a_seeded_substitute`, `::test_a_palette_below_the_text_contrast_floor_is_refused_not_compiled`, `::test_a_book_whose_tokens_were_not_produced_is_blocked_and_stores_none` | VERIFIED |
| Stays bound | `brandbook.service._design_system_drift` (in `freshness`) | Replaced token bytes (`DESIGN_SYSTEM_BYTES_CHANGED`) or tokens invalidated through Project OS (`DESIGN_SYSTEM_INVALIDATED`, reached through the book's `depends_on`) make the book stale; approval and release refuse. Records from before this slice are not flagged | `::test_changed_token_bytes_make_the_book_stale`, `::test_invalidating_the_book_reaches_its_tokens_and_blocks_approval`, `::test_records_from_before_this_slice_have_no_design_system_and_are_not_flagged`, `::test_a_measured_production_book_is_ready_with_its_design_system_and_approval_binds_it` | VERIFIED (measured test with local Chromium) |
| Contract | `packages/shared/src/schemas/vnexusBrandbook.ts` | `BrandBookDesignSystemSchema` (nullable; optional only for records stored before this slice); the fixture now also records a real production build | `test_vnexus_brandbook_contracts.py`, `@amc/shared` vitest | VERIFIED |
| Not changed | — | Components and page composition (`design_system_spec`) are not compiled from the genome; the Studio UI does not show the token set; font files and licences are still not verified | — | LIMITATION |

## Slice 12 — A13: the pin comes from decision history

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| History lookup | `persistence.project_research.decision_heads(..., as_of=)` | Decision memory is append-only (a revision or promotion is a new row with its own `created_at`), and a genome is approved only while its cited decision resolves APPROVED. So the decision in force at `as_of` is the latest `APPROVED_PROJECT_DECISION` row for the subject created by then. Timestamps are compared as instants (`+00:00` memory rows, `Z` VNEXUS rows, driver `datetime`s) | `test_vnexus_research_pin_history.py::test_the_head_as_of_a_moment_is_the_decision_then_in_force`, `::test_timestamps_in_either_format_compare_as_instants` | VERIFIED |
| Pin what the reviewer decided against | `creative_service._decision_pins` | Pins were read when the approval was *recorded*; versions settle lazily, so a decision revised after the reviewer decided and before settlement was pinned as reviewed and never reported. The pin is now read as of the version's `decided_at` (current head only when there is no decision time) | `::test_approval_pins_the_decision_in_force_when_the_reviewer_decided` | VERIFIED |
| Legacy edges react | `creative_service._effective_pins`, used by `research_regeneration` and `revision_findings` | A stored `decision_pin` always wins. An edge recorded before pins existed gets its pin rebuilt as of its version's `decided_at`, so the plan, `research/invalidate`, the sweep, production refusal and brand-book freshness all see a later revision. Read-only: no edge is rewritten, no backfill, no table, migration or route | `::test_a_legacy_edge_detects_a_later_revision_through_every_consumer`, `::test_a_stored_pin_always_wins_over_reconstruction` | VERIFIED |
| No guessing | same | No version, no `decided_at`, or no approved decision in force at that time: no pin, no finding. Re-approving identical words is not a revision | `::test_a_legacy_edge_with_no_decision_in_force_at_approval_is_never_reported`, `::test_a_legacy_edge_re_approved_with_identical_words_is_not_a_revision` | VERIFIED |
| Counterexample | — | Reading the approval pin "now" fails the reviewer test; disabling reconstruction fails both legacy-revision tests; the no-guess tests pass either way | local run | VERIFIED |
| Contract | — | Unchanged: no new field or status value | `test_vnexus_contracts.py` | VERIFIED |

Remaining: genome versions approved before slice 3 have no `SUPPORTED_BY` edge at all, so neither the pin nor the output-invalidation path exists for them (their cited research is still re-resolved by production and freshness on every read); invalidation is still applied on request, not by a background worker (A10).

## Slice 13 — A09: a validated, editable content calendar

The calendar and scheduler existed, but the audit found defects that made scheduled work silently wrong, no way to edit work before it blocked, and no view of whether an entry could run. Closed in the existing scheduler and artifact graph: no table, migration, scheduler or approval path added.

| Requirement | Owner / path | Implementation | Evidence (`test_project_calendar_edit.py`) | Status |
|---|---|---|---|---|
| Rescheduling at a cancelled time is live work | `project_ops._place_publish_job` | **Defect:** the idempotency key (item, version, time) returned the CANCELLED row, so the item said SCHEDULED and never ran. The row is revived; a time that already ran is refused (409) | `::test_scheduling_again_at_a_cancelled_time_produces_live_work`, `::test_a_time_that_already_ran_is_refused_instead_of_silently_reused` | VERIFIED |
| Times are instants | `project_ops.utc_iso` | **Defect:** offsets were stored as given and SQLite compared them as text, so work ran hours early or late. Every write and window bound is UTC; plans use the UTC hour; zones must be IANA names | `::test_a_time_with_an_offset_is_due_at_its_instant`, `::test_a_plan_started_with_an_offset_still_uses_the_utc_hour`, `::test_calendar_timezone_must_be_a_real_zone` | VERIFIED |
| Slots hold matching content, once | `project_ops.available_slot`, `fill_slot`, `release_slot` | **Defects:** any channel's content could take a slot, and a freed slot was lost for good. Channel is checked, filling is compare-and-set, released slots are reusable | `::test_a_slot_only_takes_content_for_its_own_channel`, `::test_moving_between_slots_frees_the_old_one_for_reuse` | VERIFIED |
| Move and cancel | `project_calendar.move_job`, `cancel_job` | Bound to the due time the operator saw; future times with an offset only; approval kept because the version is unchanged; the tick's claim is pinned to the due time it read | `::test_moving_a_pending_job_changes_when_it_runs_and_keeps_its_approval`, `::test_a_move_is_refused_when_it_is_stale_ambiguous_or_in_the_past`, `::test_a_tick_that_read_the_old_time_cannot_deliver_a_moved_job`, `::test_cancelling_returns_approved_content_to_ready_and_never_runs`, `::test_delivered_work_cannot_be_moved_or_cancelled` | VERIFIED |
| Readiness is the scheduler's decision | `project_ops._delivery_reasons`, `project_calendar.calendar_entries` | The view and the tick share one function, evaluated at the due time; the publication mode is always shown | `::test_readiness_is_what_the_tick_decides`, `::test_readiness_is_judged_at_the_due_time_not_now`, `::test_an_entry_carries_everything_needed_to_judge_the_work` | VERIFIED |
| Stale dependencies block | `create_content_item_from_atom(depends_on=)`, `_gate_for` | Content links to the artifacts it was built from in the existing graph; invalidating one blocks the entry and the tick | `::test_invalidating_what_content_was_built_from_blocks_its_calendar_entry`, `::test_content_cannot_depend_on_another_projects_artifact` | VERIFIED |
| Isolation | project routes | Other projects get 404, other tenants 403 | `::test_edits_and_entries_stay_inside_the_project_and_tenant` | VERIFIED |
| Contract and UI | `CalendarEntrySchema`, `ScheduledWorkList.tsx` | Zod twin and fixture; the calendar panel lists work with its reasons, and moves or cancels it | `test_project_os_contracts.py`, `calendar-entries.test.tsx` | VERIFIED |

Remaining: rows written with an offset before this slice are not rewritten; a journey step that was cancelled stays cancelled when the same journey is posted again; no live provider exists (A11).

## Slice 14 — A10: scheduled work survives a dead worker

The audit found one worker (`runtime/worker.py`) that never ran the project scheduler, and a scheduler whose claimed jobs had no way back: a crash after the claim left the job `ENQUEUED` for good. Closed in the existing scheduler, worker, outbox and tables; no scheduler, table or migration added.

| Requirement | Owner / path | Implementation | Evidence (`test_scheduler_recovery.py`) | Status |
|---|---|---|---|---|
| Restart at every commit boundary | `project_ops._recover_delivery` | **Defect:** a job claimed by a dead worker was never picked up. The tick now takes it over and finishes it; one publish call, one attempt | `::test_a_restart_finishes_the_work_and_publishes_once` (5 boundaries), `::test_a_killed_worker_process_is_recovered_by_a_new_one` (SIGKILL) | VERIFIED |
| Reconcile before retry | `project_ops.execute_publication`, `_reconcile` | **Defect:** an attempt left `EXECUTING` or `READBACK`, or already `FAILED`, would have been published again. Work that may have been sent is only read back | `::test_a_call_that_landed_before_the_crash_is_adopted_by_read_back`, `::test_a_call_that_never_landed_is_failed_not_resent`, `::test_a_failed_attempt_is_never_published_again_on_recovery`, `::test_an_uncertain_live_call_is_not_replaced_by_a_dry_run` | VERIFIED |
| Whole commits | `project_ops._Delivery.record` | **Defect:** attempt, receipt, content state and events were separate transactions. Each step is now one | same boundary tests | VERIFIED |
| Leases, fencing, heartbeat | `persistence/scheduled_claims.py` | `attempts` is the token, `updated_at` the clock; every write checks both | `::test_work_under_a_live_lease_is_left_alone`, `::test_a_worker_that_lost_its_lease_cannot_send_or_overwrite`, `::test_a_takeover_is_pinned_to_the_row_that_was_read`, `::test_only_one_of_several_workers_recovers_a_job`, `::test_a_long_provider_call_keeps_its_lease` | VERIFIED |
| Backoff and terminal failure | `project_ops._settle`, `_give_up` | **Defect:** a failed read-back ended the job as `FAILED` although the outcome was unknown. Three claims, then `RETRIES_EXHAUSTED`; an unknown effect opens a recovery case | `::test_an_unreadable_outcome_is_retried_with_backoff_by_reading_only`, `::test_an_outcome_that_stays_unknown_ends_with_a_recovery_case`, `::test_a_worker_that_keeps_dying_stops_being_retried`, `::test_a_known_outcome_is_closed_however_often_the_worker_died` | VERIFIED |
| Gates on recovery | `project_ops._refuse` | Unsent work passes the same gates again | `::test_unsent_work_must_pass_the_gates_again` | VERIFIED |
| Continuous operation | `project_ops._due_jobs`, `_run_job` | **Defects:** one raising job ended the tick, and old blocked jobs could fill every batch. Faults are contained; new work goes first | `::test_one_broken_job_does_not_stop_the_others`, `::test_blocked_jobs_do_not_starve_new_work` | VERIFIED |
| Local worker entry point | `runtime/worker.py`, `infra/run/amc-worker.sh` | Opt-in `--scheduler`; clean stop on SIGTERM | `::test_the_worker_runs_the_scheduler_only_when_asked`, `::test_the_running_worker_picks_up_due_work_and_stops_cleanly_on_sigterm` | VERIFIED locally; not deployed |

Remaining: live behaviour is proven only against a test stand-in (no provider exists, A11); a provider that reports "not found" for something it did accept would be recorded as failed; a late dry-run crash repeats the dry run.

## Slice 15 — A11: governed distribution in a sandbox

The path from calendar to provider existed, but the audit found controls that were missing or only looked present. Closed in the existing scheduler, provider contract and sandbox table; no table, migration, route or approval path added.

| Requirement | Owner / path | Implementation | Evidence (`test_governed_distribution.py`) | Status |
|---|---|---|---|---|
| An incident freeze stops publishing | `project_ops._delivery_reasons` | **Defect:** system, tenant and project freezes stopped the action gateway but not the publication scheduler. Both now obey them; reading back sent work continues | `::test_a_freeze_stops_scheduled_publication_until_it_is_lifted`, `::test_the_system_freeze_stops_scheduled_publication`, `::test_a_freeze_does_not_stop_reading_back_what_was_already_sent` | VERIFIED |
| Content fits its channel | `distribution.content_problems` | **Defect:** limits such as 280 characters on X were advisory text, so an oversized post was "ready". They now block on the calendar and in the tick | `::test_text_over_a_channel_limit_is_reported`, `::test_an_oversized_post_is_blocked_on_the_calendar_and_by_the_tick` | VERIFIED |
| Independent read-back | `publication_sandbox.SandboxLedger` | **Defect:** the dry run read back its own process memory. It now reads a stored record, per tenant, from any process | `::test_the_sandbox_is_read_back_by_another_process`, `::test_the_sandbox_is_private_to_a_tenant` | VERIFIED |
| Compensation | `DryRunProvider.remove` | **Defect:** withdrawal reported success and removed nothing. It removes the record, and the read-back proves it | `::test_withdrawing_from_the_dry_run_really_removes_it` | VERIFIED |
| Provider qualification | `distribution.qualify_provider` | Seven contract checks against a sandbox; a check that did not run counts as failed; never runs against a live provider | `::test_the_durable_sandbox_passes_provider_qualification`, `::test_a_provider_that_breaks_the_contract_does_not_qualify`, `::test_qualification_never_runs_against_a_live_provider` | VERIFIED |
| Live stays blocked until established | `publishing.resolve_provider`, `distribution.live_requirements` | **Defect:** in live mode a registered provider was used with nothing known about its account, scopes, limits or consent. Each missing requirement now blocks; the daily limit is enforced | `::test_each_missing_requirement_keeps_live_blocked`, `::test_a_registered_provider_alone_cannot_publish`, `::test_email_cannot_go_live_without_consent_records`, `::test_live_respects_the_reviewed_daily_limit`, `::test_live_refuses_an_unwritten_draft_and_paid_placements` | VERIFIED against a test stand-in |
| Eligibility reported separately | `/publications`, `LiveEligibilityList.tsx` | Every channel in the project with what is missing; the permit names the destination | `::test_live_eligibility_is_reported_apart_from_the_dry_run`, `::test_the_permit_names_the_live_destination`, `live-eligibility.test.tsx`, `test_project_os_contracts.py` | VERIFIED |

Remaining: the X length rule counts joined emoji high, so it can block a post X would accept; channels without a known limit are not checked; a dry run may still pass for content whose text nobody has written, which live refuses.

### Follow-up 15a — the daily limit holds across workers

| Requirement | Owner / path | Implementation | Evidence (`test_publication_daily_limit.py`) | Status |
|---|---|---|---|---|
| Never more than `max_per_day` sends per account in 24 hours | `project_ops._reserve_place`, migration `20261222_amc_publication_account_window_v1` | **Defect:** the limit was counted before the claim, so workers could each see the last place. A place is now taken in the transaction that commits `EXECUTING`, under one lock per provider and destination, before the provider is called | `::test_parallel_workers_never_exceed_the_limit` (8 workers; fails when the lock is removed), `::test_accounts_are_counted_apart_and_tenants_together` | VERIFIED on SQLite and PostgreSQL |
| The window runs from the send | `publication_attempts.sent_at` | Anything that may have been sent counts, including failed and unknown outcomes | `::test_the_window_runs_from_the_send_not_from_the_attempt`, `::test_a_worker_that_dies_while_sending_keeps_its_place`, `::test_a_send_that_failed_still_used_a_place` | VERIFIED |
| Waiting is not failing | `project_ops._put_back`, `ProductionTrustKernel.defer_outbox` | The job returns to `BLOCKED`; no claim, outbox attempt or recovery case is used | `::test_waiting_for_a_place_never_uses_up_a_retry` | VERIFIED |
| No count from partial data | `project_ops._account_window_reasons` | With `AMC_DB_RLS_MODE=scoped` other tenants' sends are hidden, so live is refused (`RATE_LIMIT_UNVERIFIABLE`) | `::test_live_is_refused_when_other_tenants_sends_are_hidden` | VERIFIED |

The migration is not applied to any hosted database.

### Follow-up 15b — every channel has a known rule status

| Requirement | Owner / path | Implementation | Evidence (`test_channel_rules.py`) | Status |
|---|---|---|---|---|
| One registry with sources | `project_os/channel_rules.py` | Replaces the numbers in `distribution.py` and the separate advice text in `content.py`; each limit has a URL and the day it was read | `::test_every_platform_limit_names_its_source_and_when_it_was_read`, `::test_each_limit_passes_at_the_limit_and_fails_one_over`, `::test_every_content_channel_named_in_the_repo_has_a_status` | VERIFIED |
| Unknown is not "no limit" | `distribution.content_problems`, `content_warnings`, `CHANNEL_RULES` requirement | **Defect:** an unlisted or misspelled channel was not checked at all. Live is now refused; a dry run runs with a visible warning | `::test_an_unknown_channel_blocks_live_and_warns_in_a_dry_run`, `::test_live_eligibility_and_the_tick_refuse_an_unknown_channel`, `::test_the_calendar_warns_and_the_dry_run_still_runs` | VERIFIED |
| X counts as X does | `channel_rules.x_weighted` | All 24 published cases for the current configuration | `::test_x_counts_as_its_published_cases_do` | VERIFIED |

Still unknown: facebook, sms, whatsapp, push, and content kinds no page covers. No platform was asked to accept a post.

### Follow-up 15c — a published post can be withdrawn

| Requirement | Owner / path | Implementation | Evidence (`test_publication_withdrawal.py`) | Status |
|---|---|---|---|---|
| Only a read-back says it is gone | `persistence/publication_withdrawal.py` | What `remove` returned is recorded and decides nothing. Still found: reported as still public. Cannot tell: `WITHDRAWAL_UNCERTAIN` and a recovery case | `::test_a_provider_that_says_true_but_leaves_the_post_up_is_reported_as_still_public`, `::test_an_unanswered_read_back_is_unknown_and_settled_later`, `::test_a_dry_run_post_is_withdrawn_and_another_process_agrees` | VERIFIED |
| One request, one effect; a crash loses nothing | the one scheduler, claims and outbox; migration `20261222_amc_publication_withdrawal_v1` | `WITHDRAWING` and its job commit before the call; later claims look before removing | `::test_two_simultaneous_requests_make_one_withdrawal`, `::test_a_crash_after_the_intent_is_recovered`, `::test_a_timeout_after_the_post_went_down_ends_correctly_without_a_second_removal`, `::test_when_tries_run_out_it_stays_unknown_until_a_person_asks_again` | VERIFIED |
| Authority | `POST /projects/{id}/publications/{attempt_id}/withdraw` | Tenant, project and role from the server. The roles are those that may declare a freeze; it works during one | `::test_other_tenants_projects_and_roles_are_refused_and_learn_nothing`, `::test_a_freeze_allows_withdrawing_and_still_blocks_publishing` | VERIFIED |
| Going out again needs a new version | `project_ops.version_withdrawn` | The withdrawn version is refused at scheduling and at dispatch | `::test_publishing_again_needs_a_new_version_and_a_new_approval` | VERIFIED |
| The operator sees what is true | `PublishedPostsList.tsx` | In progress, withdrawn, still public and unknown read differently; a dry run says nothing was public | `published-posts.test.tsx`, `e2e/withdraw-post.spec.ts` | VERIFIED |

No live provider exists, so no real post has been withdrawn.

## Slice 16 — A12: measurements to governed learning

| Requirement | Owner / path | Implementation | Evidence (`test_measured_improvement.py`) | Status |
|---|---|---|---|---|
| A result keeps its source, time, definition, scope and limits | `POST/GET /projects/{id}/measurements` → N4 `agency_evidence` | Different windows or scopes are never combined. Nothing recorded: `NOT_MEASURED` with the reason, never 0 | `::test_a_reading_keeps_its_source_definition_scope_time_and_limits`, `::test_inputs_from_different_windows_are_never_combined`, `::test_unrecorded_marketing_results_are_not_measured` | VERIFIED |
| Telemetry is not a marketing outcome | `project_measurement.operational_readings` | Scheduler, publication, review and revision numbers are counted from their own rows and labelled `OPERATIONAL` | `::test_operational_telemetry_is_kept_apart_from_marketing_outcomes` | VERIFIED |
| Only a confirmed number is a result | `operating_framework/metrics.py` | **Defect:** an operator's unconfirmed entry was reported as `MEASURED` in the framework's KPI view. It now waits for an approver; synthetic numbers are labelled and never replace real ones | `test_agency_framework.py::test_an_unconfirmed_measurement_is_not_reported_as_measured`, `::test_an_unattested_entry_does_not_replace_a_confirmed_one`, `::test_synthetic_results_are_labelled_and_never_replace_real_ones` | VERIFIED |
| Measurements produce traceable candidates | `project_os/improvement.py`, `…/improvements/derive` | A later like-for-like window that is worse, a concluded experiment, failing work or research that no longer holds. Each names its evidence and says no cause is shown | `::test_a_worse_result_becomes_a_candidate_that_names_its_evidence`, `::test_windows_of_different_length_are_not_compared`, `::test_research_that_stopped_holding_proposes_a_refresh` | VERIFIED |
| Accepting changes nothing by itself | `…/improvements/{id}/review` | Approver role, not the proposer, bound to the evidence shown. The change itself still goes through its own approval | `::test_accepting_a_candidate_changes_no_approved_decision`, `::test_a_person_cannot_accept_their_own_proposal`, `::test_a_candidate_cannot_be_reviewed_after_its_evidence_stops_holding` | VERIFIED |
| Experiments are decided on recorded results | `project_knowledge.conclude_experiment` | **Defect:** any text as `evidence_ref` gave `ADOPT`, and a result could be overwritten | `::test_an_experiment_is_not_adopted_on_a_reference_nobody_can_check`, `::test_an_experiment_claim_must_match_the_recorded_result`, `::test_a_concluded_experiment_cannot_be_concluded_again` | VERIFIED |
| Learning cannot promote itself | `project_knowledge.start_promotion`, `advance_promotion` | **Defects:** a test stage with no outcome passed, evidence was not looked up, the person who ran the tests could approve, and anyone could promote or roll back. A comparison now needs two held-out cases, one from another project | `::test_a_test_stage_without_a_result_does_not_pass`, `::test_one_project_is_not_proof_that_a_pattern_generalises`, `::test_whoever_ran_the_tests_cannot_approve_the_promotion`, `::test_only_an_approver_promotes_or_revokes` | VERIFIED |
| Private data stays in its project | `persistence/learning_evidence.py` | **Defect:** the shared ledger and agency memory accepted personal data and client names, and an experiment's own words were copied into the ledger | `::test_private_customer_data_never_enters_the_shared_ledger`, `::test_private_customer_data_never_enters_agency_memory`, `::test_an_experiments_own_words_never_reach_the_shared_ledger` | VERIFIED |
| The operator sees it | `ResultsPanel.tsx` | Results, our own work and proposals read apart; missing results are words, not numbers | `results-panel.test.tsx`, `e2e/results-improvements.spec.ts` | VERIFIED |

No real marketing result has been recorded. Name matching finds the exact project or brand name only; a nickname or a paraphrase of private information is not detected, so the approver still has to read what is promoted.

## Slice 17 — A05: the selected direction governs production

**Gap found.** Freezing a direction pinned its master in the genome, but only the brand book used it. `logo-mark`, the
lockup, the landing page and the video reveal still drew the built-in mark, and the report said `VERIFIED`.

| Requirement | Owner / path | Implementation | Evidence (`test_vnexus_master_production.py`, `test_vnexus_directions.py`) | Status |
|---|---|---|---|---|
| Selected direction governs outputs | `vnexus/master.py`, `production.bound_master` | Every output that shows the logo is drawn from the approved master | `…is_the_approved_master_byte_for_byte`, `…landing_page_shows…`, `…video_reveal_draws…`, end-to-end from brief to produced logo | VERIFIED locally |
| No silent substitute | `production.bound_master` | Changed, unreadable or non-vector master: 409, in all three producers | `…changed_master_blocks…`, `…raster_master_is_not_replaced…` | VERIFIED locally |
| Variants and masters agree | `identity.variant_specs`, `identity.matches_master` | Exact paint swaps; stored files read back, parsed and compared with a render of the master | `…variants_come_from_the_master…`, `…matches_master_fails_for_another_mark` | VERIFIED locally |
| Traceability | `directions/lineage.py` | Genome provenance names intent and candidate; outputs depend on the master | `…direction_provenance…`, `…revising_the_master_invalidates…` | VERIFIED locally |
| Alternatives are real | `directions.service.request_selection` | The approval states the number of distinct directions, or that there was none | `…told_when_no_alternative_was_considered` | VERIFIED locally |

Not claimed: originality, aesthetic quality, trademark or font clearance, or press readiness. `rights_status` stays
`NOT_MEASURED` and the listed human reviews stay required.

## Slice 18 — A07: stored work reaches the workspace and can leave it

**Gap found.** Everything the app produces is stored as a hashed object plus a database row. Only run exports reached
the workspace folders, so logos, tokens, brand books and sites could not be found there, there was no general way to
open one, and there was no delivery package.

| Requirement | Owner / path | Implementation | Evidence (`test_workspace_projection.py` unless named) | Status |
|---|---|---|---|---|
| Artifacts populate the workspace | `materialize_workspace`, `POST …/workspace/materialize` | A verified copy per artifact in the existing folders; `workspace-index.json` and `PROJECT-STATUS.md` state version, hash, lineage, validation, approval and rights | `…written_into_the_workspace_with_its_facts`, `…every_artifact_type_has_a_known_folder` | VERIFIED locally |
| The database stays the authority | `_disk_state`, `_set_aside` | Files are compared, never read back. An edited file is kept in `21_archive`, not overwritten or imported | `…someone_edited_is_kept_aside…`, `…edited_file_survives_even_when_its_artifact_moved_away` | VERIFIED locally |
| Reopen and reuse | `GET …/artifacts/{id}/content` | Bytes are checked against the recorded hash; pages are sandboxed; reuse is by reference | `…reopened_and_downloaded`, `…reused_by_reference` | VERIFIED locally |
| Delivery package | `build_package`, `POST …/workspace/package` | Only files with a release approval for that exact version and hash, current status and (for media) rights. A working copy says it is not a delivery. An approved file that can't be packed stops the package | `…only_work_approved_at_its_exact_version`, `…approving_something_else…`, `…named_not_dropped` | VERIFIED locally |
| No traversal, leak or cross-project read | `workspace._contained`, `storage.scoped_bytes`, `_exportable` | Symlinks out of the project are refused, suspected secrets are not copied out, viewers can't export | `…symlink…cannot_redirect…`, `…another_project_or_tenant…`, `…viewer_cannot_export…` | VERIFIED locally |
| **Defect fixed:** caller-named storage | `routes/projects.ClientV2` | `v2.storage_uri` from a request was saved as the artifact's location, so a caller who knew a file's hash could point at another project's bytes | `…caller_cannot_name_where_bytes_are_stored`, `…refused_even_if_a_row_points_there` | VERIFIED locally |
| The operator can use it | `WorkspaceFiles.tsx` | Says in words why a file can't be delivered; preview, download, record rights, ask for approval, package | `workspace-files.test.tsx`, `e2e/workspace-files.spec.ts` | VERIFIED locally |

Not claimed: that recorded rights are true (a person states them), or that the secret check finds every secret; it uses
the action plane's existing patterns. A package proves which approved bytes it holds. It is not a release or a receipt.

## Slice 19 — A08: website, application and media follow one approved brand

**Gap found.** A site made from an approved brand used the brand's words but the house colours and no logo; any other
palette was refused. There was no working application: application requests returned a specification only. Nothing could
answer whether the website and the media still followed the same brand.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| The site inherits the approved look | `ucpo/palette.py`, `brand_web.brand_look`, `source.with_mark` | The brand's own five colours, typefaces and exact master logo. A colour is swapped only where it can't be read. The house look is byte-identical | `test_ucpo_brand_palette.py`; `test_ucpo_brand_build.py` (sandboxed build, real Chromium, second-person approval, withdrawn logo makes the proof stale) | VERIFIED locally |
| A functional application | `ucpo/application.py`, `components/AppView.tsx` (generated) | One list: create, edit, filter, delete. Data contract, stated backend boundary, stored data treated as untrusted | `test_ucpo_application.py`; `test_ucpo_application_build.py`: ten journeys in real Chromium, incl. keyboard only, unreadable data and refused storage | VERIFIED locally; `FRONTEND_ONLY` |
| Validation is independent | `qa_runner.cjs`, `qa._journey_checks` | Journeys read the browser's storage, not the page's own message. Not run is never a pass | `…only_looks_finished_is_caught` (a page that says "Saved." without saving, and one that accepts empty input), `…missing_one_is_not_run` | VERIFIED locally |
| Words are approved words | `brand_web._map_application` | A mapping holds references only; missing copy is refused before anything is written | `…words_come_from_approved_brand_values`, `…missing_application_copy…` | VERIFIED locally |
| One answer across surfaces | `ucpo/inheritance.py`, `GET …/inheritance` | Expected look and words are derived again from the genome and compared with stored bytes; media uses the existing drift scan | `test_ucpo_inheritance.py` | VERIFIED locally |
| **Defect fixed:** false contrast alarm | `vnexus/immune._text_grounds` and its TypeScript twin | Labels on colour swatches were measured against the page, so every colour chart was reported as unreadable | `…label_is_measured_against_what_it_is_drawn_on`, parity fixture | VERIFIED locally |
| The operator can use it | `BrandSiteIntake.tsx`, `ApplicationCard.tsx` | A site can be made, or made again, from an approved brand on screen. Each behaviour shows Works, Fails or Not tested; a brand check says what drifted or wasn't checked, and is cleared when the site or project changes | `brand-site.test.tsx`, `website-application.test.tsx`, `e2e/websites.spec.ts` | see PR checks |

Not claimed: WCAG conformance, performance scores, or that an entry survives the visitor clearing their browser. The
media check needs tenant-wide project access; a member limited to one project is told it was not run.

## Slice 20 — A01: briefs for websites, campaigns and brand strategy

**Gap found.** Intake understood only images, video, logos and tokens. "Build a website with our logo" was planned as a
logo, and "a landing page about our video course" as a video. The business name, address, objectives and constraints had
nowhere to go.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| The request decides the work | `intake/handoff.py` | Rules on phrases, no model call. A mention does not decide the family, and a second request is reported. Existing media matching is unchanged | `test_intake_handoff.py` (17 worded briefs) | VERIFIED locally |
| Normalized brief, sources, questions, open points | `agency_os/briefs.py` | One Project OS artifact, versioned per request text; facts that were not stated are listed, not guessed | `…opens_real_project_work` | VERIFIED locally |
| Resumes through native state | `GET /agency-os/projects/{id}/briefs` | Stored bytes are re-read and shown beside live brand, research and framework state; changed bytes are `UNREADABLE` | `…resumes_with_the_projects_current_state` | VERIFIED locally |
| Applicability | Operating Framework (unchanged) | Proposed per module. A person starts the plan and confirms; decided tasks are left alone | `…proposed_never_decided`, `e2e/saved-briefs.spec.ts` | VERIFIED locally |
| Saved details are never replaced unseen | `briefs.py`, `BriefSave.expected_version` | A save based on another version is refused (409) and says how to continue. Typed details are kept in the browser draft | `…never_replaced_unseen`, `e2e/saved-briefs.spec.ts` | VERIFIED locally |
| Nothing is granted by a brief | `intake/runner.py`, `briefs.py` | No approval, no generation, no request to the stated address. Publish and spend wording is listed as not authorized | `…never_authority` | VERIFIED locally |
| The operator can use it | `MissionsView.tsx`, `BriefHandoff.tsx` | Details form, save, saved briefs, link to the owner's screen | `brief-handoff.test.tsx`, `e2e/saved-briefs.spec.ts` | VERIFIED locally |

## Slice 21 — portability: a package can be brought back in

**Gap found.** Slice 18 let approved work leave as a package, but nothing could read one. A project could not be rebuilt
from its package, and a second project could not reuse work without copying files by hand (v9.0-C sections 31 to 33, U10,
J08, J09, AC30 to AC32).

| Requirement | Owner / path | Implementation | Evidence (`test_package_import.py` unless named) | Status |
|---|---|---|---|---|
| Inspect before anything is written | `project_os/package_import.py`, `POST …/workspace/package/inspect` | Size limits on declared sizes, safe paths, no links, no encryption, no duplicates; every file must match its listed hash and nothing may be unlisted | `…unsafe_or_altered_package_is_refused_whole` (11 cases), `…expands_too_far…`, `…not_a_package_says_so`, `…suspected_secret…` | VERIFIED locally |
| Rebuild from the package alone | `persistence/package_import.py`, `POST …/workspace/package/import` | Same bytes, folders and dependency links in another tenant with separate storage; each file names its source version and package | `…rebuilt_from_the_package_alone…` | VERIFIED locally |
| Only the plan that was shown | `plan_hash` | Checked again under the project lock; a changed project or package is a 409. All files or none | `…only_the_plan_that_was_shown…`, `…failure_part_way…` | VERIFIED locally |
| Nothing is trusted or overwritten | `_placement`, `imported_subtype` | Approval and licence are shown as the sender's claims. Files arrive unapproved, marked `imported.`, beside existing work | `…only_after_its_own_approval`, `…never_overwritten`, `…never_taken_for_one_the_app_made` | VERIFIED locally |
| The plan says what counts against a file | `sender_notes`, `_note_changed_sources`, `left_out` | Rejected, outdated, archived or rights-expired at the sender; made from a file changed here; left out by the sender. The notes stay on the imported artifact as `package-note:` source references | `…sender_knew…`, `…really_rejected…`, `…made_from_one_that_changed_here…`, `…sender_left_out…` | VERIFIED locally |
| What the sender finds out later also counts | `_new_warnings`, `_warn`, `add_package_warnings` | Checking a newer package shows it. Adding it records the warning on the file without a new version, and withdraws waiting approval requests that did not show it. A decision already made here stands. Later edits and restores keep the warning | `…rejected_after_it_was_brought_in…`, `…found_out_later`, `…waiting_request_is_withdrawn…`, `…already_made_here_stands`, `…survives_restoring_or_clearing…`, `package-import-truth.test.tsx`, `e2e/package-import.spec.ts` | VERIFIED locally |
| Whoever approves it is told | `import_notes`, `approval_reason`, `studio.request_approval` | The approval request, on every approval screen, and the file list both say what counted against the file when it was brought in, also after it is edited here | `…approver_is_told…`, `…passed_on_twice`, `…only_known_warnings…`, `…stays_in_the_file_list…`, `…same_words`, `import-warnings.test.tsx` | VERIFIED locally |
| A package explains itself | `projection.package_manifest` (`amc-delivery-package/v2`) | Adds artifact key, subtype, licences and restore steps; v1 packages can still be read | `…carries_its_licences_and_restore_steps`, `…before_v2…` | VERIFIED locally |
| The operator can use it | `PackageImport.tsx` | Check, read what will happen and why, then add | `package-import.test.tsx`, `e2e/package-import.spec.ts` | VERIFIED locally |

Not claimed: who made a package. Hashes prove that its files match its own list, and packages are not signed. Recipes
do not travel yet, so AC32 stays PARTIAL; an approved brand does since slice 22. No table, migration, approval path or dependency was added.
When a file is packed again, what an earlier project held against it goes along (`EARLIER_…`), as a claim like the rest of the package. A sender can remove it.
A package made before this slice carries no subtype, so its files are placed by type alone.

**Saving work no longer slows down as history grows.** Each saved artifact, dependency link and policy decision used to
read every trust record of every tenant up to six times. `ProductionTrustKernel` now fetches the one record it needs
(`ReliabilityStore.lookup`) and the newest audit entry (`audit_tip`), the latter in the writing transaction, under the
chain lock. `state` stays for reports and `verify_audit_chain`. Local SQLite, 20-file import with about 5,000 earlier
decisions: median 10.6 s before, 0.15 s after (2 runs each). Not measured on hosted PostgreSQL. `test_trust_lookup_cost.py`
fails if a write reads the history again.

## Completion levels (this slice)

IMPLEMENTED: yes. VERIFIED: yes (local SQLite; fixture broker). INTEGRATED: research → evidence → decision, yes; decision → genome and onward, no. OPERATIONAL: no — live acquisition needs an egress path that admits IP-pinned CONNECT and an owner decision to set `AMC_OBSCURA_PUBLIC_ENABLED=1`.

## Slice 22 — an approved brand can be reused, pinned to its version

**Gap found.** A brand belonged to one project. Another project could only follow its live version, so an approval in the
first project changed the second one's work unseen, and a project in another tenant could not use the brand at all
(v9.0-C AC32, J09).

| Requirement | Owner / path | Implementation | Evidence (`test_brand_reuse.py` unless named) | Status |
|---|---|---|---|---|
| The approved version travels | `vnexus/portable.py` `brand_files`, `workspace_projection.build_package` | Each brand the project owns is one file in the package: the values, rules and hash its reviewer approved, and what the cited decisions said then. Decisions already made are applied before packing | `…pinned_version_in_another_tenant`, `…version_that_was_just_approved` | VERIFIED locally |
| It starts as a draft here | `POST /vnexus/brands/from-package`, `start_brand` | A brand owned by this project, origin `IMPORT`. Production refuses until someone here approves it through the existing genome approval | `…pinned_version_in_another_tenant`, `…starting_twice…`, `…rejected_start_can_be_tried_again` | VERIFIED locally |
| It stays at that version | `local_brand_id`, `_draft` | A later version in the first project changes nothing here. Bringing in a newer package offers a new draft of the same brand; the approved one stays until that is approved | `…keeps_its_version_when_the_first_moves_on` | VERIFIED locally |
| The logo is the same file | `_local_masters` | The genome names this project's copy, matched by hash. Without it the start is refused; no other logo is used | `…without_its_logo_file_is_not_started` | VERIFIED locally |
| Nothing is claimed that was not checked here | `_claim`, `review_note` | Research and decisions of the first project become its statements, not evidence. The approver reads the source, the version, whether it was edited since, and package warnings | `…is_a_statement_here_and_not_evidence`, `…approver_is_told_where_it_came_from…` | VERIFIED locally |
| Outdated research is passed on | `brand_files`, `reopen_reviews` | Such a brand leaves only in a working copy, marked out of date. A waiting review here is withdrawn so it is asked again with the warning | `…whose_research_changed_is_packed_as_out_of_date_only` | VERIFIED locally |
| Altered files and other people are refused | `_brand_head`, `_read`, `_refuse_own` | Hash mismatch, unknown fields, a file edited here, a file of another project, a viewer, another tenant, a copy of the project's own brand | `…tampered_with_is_refused` (4 cases), `…changed_here…`, `…viewer_or_another_tenant…`, `…copy_of_its_own_brand`, `test_vnexus_security.py` | VERIFIED locally |
| The operator can use it | `WorkspaceFiles.tsx` | "Start a brand from this file", then VNEXUS Studio opens on the draft | `workspace-files.test.tsx`, `e2e/package-import.spec.ts` | VERIFIED locally |

Not claimed: that the first project really approved it. Packages are not signed, so that approval is a claim and only the
one given here counts. Only the brand-wide genome travels, not project, page or asset layers. An approved package leaves
out a logo that has no release approval and rights of its own, and says so; a working copy contains it. No table,
migration, approval path or dependency was added.

## Slice 23 — automation-only and research-only work has a way in

**Gap found.** "Just automate this" and "Research our competitors" were not recognised: the brief ended in a question
about which picture or page to make. A phrase such as "Automate our website's replies" was read as a website. Projects
could hold research questions, sources and reviews, but no screen showed them (v9.0-C AC12, J02, U04).

| Requirement | Owner / path | Implementation | Evidence (`test_intake_handoff.py` unless named) | Status |
|---|---|---|---|---|
| Recognised as work of its own | `intake/handoff.py` `_COMMANDS`, `HANDOFF_PATTERNS` | Two handoff families. "Automate" and "research" are verbs, so what follows is their object | `…work_of_their_own` (15 briefs) | VERIFIED locally |
| Mentioning it is not asking for it | `_Sentence`, `_NOT_A_NAME` | "A website with booking automation", "our research institute", "a research poster" keep their earlier reading | `…does_not_ask_for_it` (13 briefs) and every earlier worded brief, unchanged | VERIFIED locally |
| No forced brand or creative work | `HANDOFFS` | No brand is required and no brand or creative module is proposed | `…need_no_brand_and_no_creative_work` | VERIFIED locally |
| Research can be done here | `ResearchCard.tsx` over the existing research and knowledge routes | Questions, sources a person supplies, review by an approver, findings as `research_brief` | `…once_its_source_is_reviewed`, `work-inputs.test.tsx`, `e2e/work-briefs.spec.ts` | VERIFIED locally |
| An automation is written down, not run | `AutomationPlanCard.tsx`, `automation_spec` | Start, steps, approvals, contacts, failure. Unanswered parts are stored as "Not decided yet". A later save is a new version and is refused if someone else saved first | `…never_authorizes_or_schedules_anything`, `e2e/work-briefs.spec.ts` | VERIFIED locally |

Not claimed: an automation runner. No plan is executed, scheduled or connected to an account. Nothing is looked up on the
web. An approver could accept a source they supplied themselves; slice 40 closed that. No table, migration, route, approval path or dependency was added.

## Slice 24 — a verified way of working can be reused

**Gap found.** Work that was run and verified left a report but no reusable record of how it was done, so a second
project started again from nothing (v9.0-C section 15, AC32, AC33, J09). No screen could run a framework task's local
check; only the API could.

| Requirement | Owner / path | Implementation | Evidence (`test_implementation_recipes.py` unless named) | Status |
|---|---|---|---|---|
| Only proven work qualifies | `operating_framework/recipes.py` `_require_proven`, `_proving_run` | The task must be verified by a second person and its report must come from a real run | `…names_its_proof`, `…nothing_unproven…`, `…no_run_is_not_a_recipe` | VERIFIED locally |
| Checked again on reuse | `_problems`, `require_usable` | Proof, method, age, permission, file and sender's warnings; any fault refuses the run before it starts | `…proof_moves_on…`, `…changed_method_or_an_old_proof…`, `…edited_or_hand_written…`, `…own_task_version_and_project` | VERIFIED locally |
| A second project reuses it | ordinary package, `execute` with `recipe_ref` | Brought in as a claim, run here, differences recorded, verified here, then saved as this project's own | `…second_project_reuses…` (same and another tenant), `…kept_to_its_project…` | VERIFIED locally |
| It grants nothing | same | The task stays active after a run; viewers, other tenants and stale clicks are refused | `…viewers_other_tenants…` | VERIFIED locally |
| The operator can use it | `TaskRun.tsx` | Choose pages, choose a recipe, run, read the result, save the recipe | `framework-recipes.test.tsx`, `e2e/framework.spec.ts` | VERIFIED locally |

Also repaired: a page that changed without changing the check's findings left its report out of date for good, so the
task could never be verified (`test_agency_framework_execution.py::…same_findings_over_a_revised_page…`).

Not claimed: recipes for work without a local check. Written, designed and strategic tasks have no executed proof here, so
they cannot be saved as recipes. The proof of a recipe from a package is its sender's claim. The committed browser test
covers running a check; saving and reusing a recipe needs two people and was rehearsed once in a browser, not in CI. No
table, migration, approval path or dependency was added.

## Slice 25 — package types, and context pages an AI tool can use

**Gap found.** A package held either everything approved or everything. A designer could not take only the design system,
and someone opening a package with an AI tool had to work out the brand, its rules and what was not approved from raw
files (v9.0-C sections 13 and 32, AC27, U02).

| Contract profile | Package type | Holds |
|---|---|---|
| PK01 complete brand environment | `brand_environment` | Every file, with context pages |
| PK02 style guide | `style_guide` | Brand guidelines and the logo files the brand is pinned to |
| PK03 design system | `design_system` | Tokens, component specifications, icons, with context pages |
| PK04 native workspace | — | **Not offered.** No source tree is stored, so there is nothing to keep in its original structure |
| PK05 / PK06 delivery and working copy | `everything`, approved or working | As before, byte format unchanged (`v2`) |
| PK07 brand reuse | `brand_reuse` | The approved brand, its logo files, saved recipes, with context pages |

| Requirement | Owner / path | Implementation | Evidence (`test_package_profiles.py` unless named) | Status |
|---|---|---|---|---|
| Only applicable material | `project_os/package_profiles.py` `select` | A type narrows; approval, rights and storage checks are unchanged. A type with nothing to hold is refused | `…holds_only_its_own_kind…`, `…never_loosens_approval`, `…nothing_to_hold…` | VERIFIED locally |
| Context is not a second source | `project_os/context_files.py` | Made only from the packed bytes. `context-manifest.json` names each source file, version and hash. Empty pages are not written | `…names_packed_files_at_their_exact_bytes`, `…something_to_say…`, `…same_package` | VERIFIED locally |
| Brand text is data | `_quoted`, `_AGENT_RULES` | Values are quoted on one line; `AGENTS.md` and `CLAUDE.md` hold fixed wording only | `…can_not_become_an_instruction` | VERIFIED locally |
| Nothing poses as approved | `is_own_brand` | A brand counts only under an id the server gives; an uploaded look-alike is not summarised, and a recipe is never called proved | `…can_not_pose_as_the_approved_brand…`, `…without_vouching_for_it` | VERIFIED locally |
| It can be brought back in | `package_import.py`, `amc-delivery-package/v3` | Context is hash-checked, shown and left out. `v1` and `v2` still read | `…context_stays_out`, `…changed_removed_or_added…`, `…hidden_as_context` | VERIFIED locally |
| The operator can use it | `WorkspaceFiles.tsx`, `PackageImport.tsx` | Choose a type, read what it holds, download, check it again | `package-import.test.tsx`, `e2e/workspace-files.spec.ts` | VERIFIED locally |

`[ASSUMPTION A25-1]` Context pages go only in the types that name them, so existing delivery packages do not change.
Reversal: set `with_context` for that type. `[ASSUMPTION A25-2]` The contract's numbered export folders are called
logical there, so the project's own folders are kept.

Not claimed: a native source-tree package, signed packages, or a context resolver inside the app. No table, migration,
route, approval path or dependency was added.

## Slice 26 — one view of a whole mission

**Gap found.** Every owner showed its own state, so nobody could see in one place what had been asked for, what was
allowed, what was done and what was checked, or what to do next (v9.0-C U03, U11, J17, J20).

| Requirement | Owner / path | Implementation | Evidence (`test_mission_view.py` unless named) | Status |
|---|---|---|---|---|
| Four facts side by side | `agency_os/mission_view.py`, `GET /agency-os/projects/{id}/mission` | One line per file, required task, action, post, council run, saved brief, stopped launch and other waiting decision, read from its owner on each request | `…moves_from_waiting_to_allowed_in_every_column`, `…scheduled_post…` | VERIFIED locally |
| Nothing assumed | `_file_checked`, `_file_asked` | A fact no owner recorded is `NOT_RECORDED`. A check or approval counts only for its exact version | `…not_dressed_up`, `…older_version_does_not_count…` | VERIFIED locally |
| Owners that disagree are shown | `_outdated_file` | A checked task resting on a replaced or outdated file is a problem to fix | `…resting_on_a_replaced_file…` | VERIFIED locally |
| Never says what isn't so | `_State.decision`, `_action_status`, `_post_item` | A decision is read from the approval, because owners apply it in a later step. A dry run is never called posted, and a lapsed action asks nobody to approve it | `test_mission_view_truth.py` (8) | VERIFIED locally |
| One next step | `_next_step` | Unknown outcome, then waiting decision, then fault, then open step, then the first unfinished stage | `…unknown_outcome_comes_before…`, `…what_to_do_first…` | VERIFIED locally |
| Nothing hidden silently | `items_total`, `items_complete`, `history_complete` | Unfinished actions and posts are read apart from old ones. Any cut is stated | `…age_never_hides…`, `…every_waiting_decision…`, `…says_when_it_is_cut` | VERIFIED locally |
| Read-only and scoped | `broker.authorize_scope`, `persistence/mission_view.py` | Every query is held to one tenant and project | `…looking_changes_nothing`, `…another_project_or_tenant` | VERIFIED locally |
| The operator can use it | `MissionStatusView.tsx`, `/mission-control?mode=projects&project=` | "Open" leads to where the work is done, in the same project | `mission-status.test.tsx`, `e2e/mission-status.spec.ts` | VERIFIED locally |

`[ASSUMPTION A26-1]` Only tasks marked as required in the current framework plan are listed; undecided tasks stay in the
Operating Framework. Reversal: the filter in `_load_tasks`. `[ASSUMPTION A26-2]` "Asked for" on a file means a task uses
that version or the intake runner checked it; other files say `NOT_RECORDED`.

Not claimed: finished work is not linked back to its saved brief (added in slice 30), and Mission Council runs have no separate check, so
both say so. Nothing is started, decided or stored here. No table, migration, approval path or dependency was added.

## Slice 27 — nobody is asked to approve what can no longer run

**Gap found.** An action's permission has an end time, but its stored rows catch up only when somebody opens, runs or
sweeps it. Until then the approvals inbox and the project counts still listed the request, the bell counted it twice, and
approving it was recorded as a decision (v9.0-C U03, J17).

| Requirement | Owner / path | Implementation | Evidence (`test_lapsed_approvals.py`) | Status |
|---|---|---|---|---|
| Lists agree | `persistence/approvals.py` `not_lapsed` | One condition used by the inbox, bell, metrics, mission view, project health, snapshot and recovery view | `…inbox_lists_only…`, `…every_count…agrees` | VERIFIED locally |
| The bell counts nothing dead | `agency_os/service.py` `attention` | An action that already ran out is not "expiring soon" either | `…in_any_category` | VERIFIED locally |
| A page left open is safe | `resolve_approval`, `/approvals/{id}/decide` | Refused with 409 in the same transaction that would record it. A decision made in time still replays | `…page_left_open`, `…still_replays…` | VERIFIED locally |
| Losing to another reviewer isn't called a lapse | `_refuse_undecidable` | One read decides whether a request is waiting, lapsed or needs an acknowledgement. The slower reviewer is told it already has a decision | `…another_reviewer…`, `…decided_request…` | VERIFIED locally |
| Looking changes nothing | `not_lapsed` | Read-only. Settle, dispatch and the sweep still own the move to `EXPIRED` | `…does_not_change…` | VERIFIED locally |

The worker sweeps lapsed actions on a schedule since slice 37. No table, migration or approval path was added.

## Slice 28 — the inbox respects project access

**Gap found.** `GET /approvals` returned every waiting request in the tenant, with its title, to people who can open
only some of its projects. Deciding one was already refused (v9.0-C tenant and project isolation).

| Requirement | Owner / path | Implementation | Evidence (`test_project_visibility.py`) | Status |
|---|---|---|---|---|
| Only requests from projects the reader can open | `api/routes/approvals.py` | The same `can_access_project` check the bell uses | `…inbox_shows_only…` | VERIFIED locally |
| No other list has the gap | every published GET without a path parameter | A sweep as a one-project reviewer finds nothing from the other project, and does find it for somebody with access | `…no_list_in_the_api…` | VERIFIED locally |

Not claimed: the sweep does not cover addresses with an id in the path, which have their own route-security tests.

## Slice 29 — a client is archived only when all its work is closed

**Gap found.** The archive check counted only work in projects the person archiving could open, so an admin with access
to one project could archive a client while another project still had open work. No route restores an archived client.

| Requirement | Owner / path | Implementation | Evidence (`test_client_archive_access.py`) | Status |
|---|---|---|---|---|
| Hidden open work blocks the archive | `agency_os/service.py` `offboarding_report`, `_open_work` | Open actions and waiting decisions are read for every project of the client | `…still_stops_the_archive`, `…counts_as_hidden_open_work` | VERIFIED locally |
| Nothing hidden is revealed | same | The report says only that such work exists. It gives no name, id or number | `…without_naming…` | VERIFIED locally |
| Closing the work is enough | same | The same admin can archive afterwards, without wider access | `…once_the_hidden_work_is_closed` | VERIFIED locally |
| The retained count is honest | `ClientsView.tsx` | The count is labelled as covering the projects the reader can open | — | IMPLEMENTED, no test |

Not claimed: restoring an archived client.

## Slice 30 — campaigns respect offboarding

**Gap found.** A campaign could start for a client that was being offboarded or was archived, and a client could be
archived while a campaign was still queued or running.

| Requirement | Owner / path | Implementation | Evidence (`test_client_campaign_gate.py`) | Status |
|---|---|---|---|---|
| No new campaign for an inactive client | `persistence/runs.py` `create_run_record`, `POST /agency/runs` | Checked in the transaction that writes the run, with the client row locked. Refused with 403 | `…leaving_or_gone`, `…in_flight…` | VERIFIED locally |
| A repeated request still answers | `POST /agency/runs` | The stored reply is returned before the check | `…repeat_still_answers…` | VERIFIED locally |
| Unfinished campaigns block the archive | `unfinished_campaign_runs`, `offboarding_report` | Live background job, or queued, running or delivering and updated in the last 15 minutes. Hidden ones are not named | `…stops_the_archive`, `…hidden_campaign…`, `…live_background_job…` | VERIFIED locally |
| A dead run traps nobody | same | Crashed runs and runs of cancelled jobs stop counting | `…never_finish…` | VERIFIED locally |

Not claimed: an approved campaign that nobody has delivered does not block the archive, because no route can close one
whose delivery is refused. Other kinds of work are covered in slice 31.

## Slice 31 — every kind of run respects offboarding

**Gap found.** Website compiles, renders, Mission Council runs, VNEXUS media jobs, Innovation Lab runs and Foundry
missions still started for a client that was being offboarded or was archived. So did Innovation Lab local experiments and
page extractions, which run through the execution fabric. Failed council runs and media jobs could
also be restarted.

| Requirement | Owner / path | Implementation | Evidence (`test_client_work_gate.py`) | Status |
|---|---|---|---|---|
| One rule | `persistence/tenancy.py` `assert_client_active` | Shared by campaigns, missions, briefs and everything below | all | VERIFIED locally |
| No new queued work | `durable_runs.create_job`, `vnexus.create_media_job`, council `dispatch` | Checked in the transaction that records the job or run. Refused with 403, leaving nothing behind | `…nothing_new_starts…` | VERIFIED locally |
| No new execution-fabric run | `execution_fabric/consumer.py` `_ensure_run` | Checked in the transaction that records the run. A finished run still answers | `…local_experiment…`, `…page_extraction…` | VERIFIED locally |
| No new Foundry mission or variant | `api/routes/foundry.py` | Checked before the work, which runs inside the request | `…nothing_new_starts…` | VERIFIED locally |
| Failed work is not restarted | council `retry`, `fabric_service.retry` | Same check | `…not_restarted` | VERIFIED locally |
| Accepted work and repeats still answer | same | A stored job is returned before the check | `…repeat_still_answers…`, `…may_finish` | VERIFIED locally |

Not claimed: direct edits (project files, brand genomes, brand books, art direction, brand experiences, AVIC assets,
content and calendars) do not check the client's status. What blocks the archive is covered in slice 32.

## Slice 30 — finished work is linked back to its brief

**Gap found.** Websites, campaigns, brand strategy, automations and research are made on other screens, and nothing
recorded which file answered which brief. Website briefs also listed the site's own brief as earlier work, not the site.

| Requirement | Owner / path | Implementation | Evidence (`test_brief_work.py`) | Status |
|---|---|---|---|---|
| A person links the work; nothing is guessed | `agency_os/brief_work.py`, `POST …/briefs/{brief_ref}/work` | Only this project's current files of the kind the brief asks for | `…until_a_person_says_so`, `…of_the_right_kind…` | VERIFIED locally |
| One record, never overwritten | `persistence/brief_links.py` | Linked and unlinked are events in the project's log. No new table | `…both_steps_stay_in_the_history`, `…records_one_link`, `…cannot_pass_for_a_link` | VERIFIED locally |
| A link holds for exact versions | `linked_work` | A newer file, a changed brief, an out-of-date or missing file is shown, not assumed to fit | `…newer_file…`, `…changed_brief…`, `…source_changed…` | VERIFIED locally |
| Linking grants nothing | same | Approval and delivery are read from their owners, beside the link | `…approves_and_releases_nothing` | VERIFIED locally |
| Visible from both ends | `mission_view.py`, `BriefHandoff.tsx` | The brief names its work, the file names its brief, the history names who linked it | `…from_the_brief_from_the_file…`, `e2e/saved-briefs.spec.ts` | VERIFIED locally |
| A finished site can be linked | `intake/handoff.py` | Website work is the stored site source | `…offers_the_site…` | VERIFIED locally |

[ASSUMPTION A30-1] A person links work by hand. Rationale: a project can hold older work of the same kind. Reversal:
the owning screen can record the same event when it is opened from a brief.
Not claimed: whether an approved file was handed to the client (added in slice 33). At most 20 unlinked files are offered for each brief.

## Slice 32 — nobody is archived with work still running

**Gap found.** Only actions, approvals and campaigns blocked the archive. A client could be archived while a website build,
render, Mission Council run or media job was still waiting or running, and that work could then carry on.

| Requirement | Owner / path | Implementation | Evidence (`test_client_work_gate.py`) | Status |
|---|---|---|---|---|
| All four kinds block the archive | `agency_os/service.py` `_open_work`, `_BLOCKERS` | Each kind is listed in the report with what to do about it. Hidden work blocks without being named | `…stops_the_archive`, `…hidden_work…` | VERIFIED locally |
| Renders | `durable_runs.unfinished_jobs` | Waiting or taken by a worker | `…cancelling_the_work…`, `…ended_or_cannot_go_on…` | VERIFIED locally |
| Website builds | `ucpo/service.py` `unfinished_builds` | Only the build that the site's current revision can run, and only while its lease is live once started | `…current_build…`, `…running_the_build…`, `…after_a_crash` | VERIFIED locally |
| Council runs | `council.unfinished_missions` | Queued, running, resuming or paused at the gate, however old, because each can be cancelled or recovered | `…every_open_council_state…` | VERIFIED locally |
| Media jobs | `vnexus.unfinished_media_jobs` | Waiting, or running and updated in the last 15 minutes. A crashed one can be neither cancelled nor retried | `…clearly_crashed`, `…ended_media_job…` | VERIFIED locally |
| Leaving at the moment work starts | `actions.insert_request`, `actions.link_project`, council and media `retry` | The client is checked, and its row locked, in the transaction that writes. Offboarding waits for it, or the work is refused | `test_client_archive_race.py` | VERIFIED locally on PostgreSQL |
| Work that ends during the archive check | `_open_work` | Waiting decisions are read last, so a campaign that stops to ask for review is still seen | `…during_the_archive_check…` | VERIFIED locally |

Foundry missions and variants, agency missions and briefs are covered in slice 36.
Not claimed: Innovation Lab runs and engineering handoffs, which use the same queue, do not block the archive. Nor does a
build, render or media job that failed or is blocked. Scheduled posts are covered in slice 35.

## Slice 33 — a handover to the client is recorded

**Gap found.** An approved file could be downloaded or exported, but nothing recorded that the client received it, or which
version they hold. The path from brief to delivery ended one step early.

| Requirement | Owner / path | Implementation | Evidence (`test_handover.py`) | Status |
|---|---|---|---|---|
| A person records it; nothing is sent | `agency_os/handover.py`, `POST …/deliverables/{artifact_id}/handovers` | Exact version and hash, its approval, who received it, who recorded it, when | `…names_the_exact_version…` | VERIFIED locally |
| Only a deliverable version | `workspace_projection.delivery_check`, `artifact_release_verdict` | Approved at this version, rights in order, up to date, stored bytes re-read and matching | `…rights_in_order…`, `…bytes_that_are_not…`, `…out_of_date…` | VERIFIED locally |
| One record, never overwritten | `persistence/handovers.py` | Recorded and taken back are events in the project's log. No new table | `…both_steps_stay…`, `…one_record_per_receiver`, `…cannot_pass_for_a_handover` | VERIFIED locally |
| What the client still has is visible | `mission_view.py`, `HandoverPanel.tsx` | An approved newer version asks to be handed over; an out-of-date file the client holds is a problem | `…what_the_client_still_has`, `…asks_to_be_handed_over`, `e2e/handover.spec.ts` | VERIFIED locally |
| Shown from brief to delivery | `brief_work.py`, `service.lifecycle` | The brief names who received its linked work; the delivery stage counts the record | `…shows_who_received_it` | VERIFIED locally |
| A leaving client still gets its files | `handover.py` | Offboarding stops new work, not this record | `…that_is_leaving…` | VERIFIED locally |

[ASSUMPTION A33-1] The record is a person's statement. Rationale: files leave by download, so the system can't see them arrive.
Reversal: a delivery channel with a receipt can record the same event.
Not claimed: that the client opened or accepted the file. A version replaced before it was recorded can't be recorded later.
An exported manifest still completes the delivery stage by itself, as before.

## Slice 34 — an archived client can be restored

**Gap found.** Archiving a client, or starting to offboard one, could not be undone, and nothing recorded who did it.

| Requirement | Owner / path | Implementation | Evidence (`test_client_restore.py`) | Status |
|---|---|---|---|---|
| An owner or admin restores | `service.restore_client`, `POST /agency-os/clients/{id}/restore` | From the archive, or by cancelling an offboarding. Then new work may start again | `…new_work_can_start_again`, `…owner_or_an_admin`, `e2e-background/client-restore.spec.ts` | VERIFIED locally |
| Restoring starts nothing | same | Only calendar work is held back, and a post that missed its time stays held (slice 35) | `…starts_nothing` | VERIFIED locally |
| It undoes only what the person saw | `set_client_status` | The seen status is part of the update. A later change is refused with 409 | `…someone_else_changed` | VERIFIED locally |
| Who did it is kept | `persistence/actions.py`, `mission_view.py` | Every status change is written to the history of each linked project, in the same transaction | `…every_step…`, `…both_or_neither` | VERIFIED locally |

Not claimed: a client with no linked project has no history, and changes made before this slice were not recorded.
Scheduled posts are covered in slice 35.
In hosted CI the background browser job signs in as an owner and restores on screen. The other browser job signs in as an
operator and proves the refusal (`e2e/client-restore-refused.spec.ts`).

## Slice 35 — scheduled work respects offboarding

**Gap found.** The scheduler never looked at the client's status. A post scheduled earlier would still go out for a client
that was leaving or archived, new posts could be scheduled, and the archive ignored both.

| Requirement | Owner / path | Implementation | Evidence (`test_client_schedule.py`) | Status |
|---|---|---|---|---|
| Nothing goes out | `persistence/client_schedule.py`, `project_ops._delivery_reasons` | Posts, journey steps and refresh reminders are held. The calendar shows the same reason | `…held_while_its_client_is_leaving`, `…refresh_reminder…` | VERIFIED locally |
| Leaving at the moment of sending | `project_ops._reserve_place` | Both rules (client status and missed time) are checked again, with the client locked, in the transaction before the send | `…just_before_the_send…` | VERIFIED locally |
| A missed post does not go out late | `client_schedule.hold_reasons` | Work due before the client was active again waits for a person to choose a new time | `…missed_its_time…`, `…never_left…` | VERIFIED locally |
| Nothing new is scheduled | `schedule_content_item`, `schedule_refresh`, `schedule_journey` | Refused with 403 in the transaction that writes | `…nothing_new_is_scheduled…` | VERIFIED locally |
| Nothing is left behind | `agency_os/service.py` `_open_work` | Scheduled work blocks the archive until it is cancelled. Hidden work is not named | `…stops_the_archive…`, `…hidden_scheduled…` | VERIFIED locally |
| A post can still be taken down | `publication_withdrawal.py` | Not held, and does not block the archive | `…taken_down…` | VERIFIED locally |

[ASSUMPTION A35-1] Work that missed its time is not sent on restore. Rationale: a late post can be wrong or embarrassing.
Reversal: drop `DUE_BEFORE_CLIENT_RESTORED` from `hold_reasons`.
Not claimed: real publishing, which stays off. The live path was tested with a stand-in provider.

## Slice 36 — missions and briefs hold the archive while they run

**Gap found.** A Foundry mission or variant, an agency mission or a brief runs inside one request and was checked only when
it started. A client could be archived in the middle, and the work then stored its files or asked for approval.

| Requirement | Owner / path | Implementation | Evidence (`test_client_mission_gate.py`) | Status |
|---|---|---|---|---|
| Work in progress blocks the archive | `persistence/runs.py` `request_work`, `agency_os/service.py` `_open_work` | A run record exists while the work runs. No new table | `…until_it_ends` | VERIFIED locally |
| Nothing slips in between | `create_run_record` | The client is checked, and its row locked, in the transaction that records the work. Refused with 403 | `test_client_work_gate.py` `…nothing_new_starts…` | VERIFIED locally |
| It is released when the work ends | `request_work` | Whether it succeeded or failed | `…that_fails…` | VERIFIED locally |
| Long work still counts, dead work does not | same | A heartbeat renews the record. Without one it stops counting after 15 minutes | `…long_work…`, `…process_died…` | VERIFIED locally |
| Hidden work is not named | `offboarding_report` | It blocks, and the report says only that such work exists | `…hidden_work…` | VERIFIED locally |
| Run limits are unchanged | `_enforce_run_limits` | These records do not use up a tenant's hourly or active runs | `…run_limits` | VERIFIED locally |

Not claimed: this work has no cancel, so a person waits for it to end. Linking a file to a brief is one short write and is
checked only when it starts. Direct edits still do not check the client's status (slice 31).

## Slice 37 — lapsed actions are closed on a schedule

**Gap found.** An action nobody can approve any more left the inbox (slice 27), but its stored state stayed open until
somebody opened it or ran the recovery sweep. It still counted as open work, so a client could not be archived.

| Requirement | Owner / path | Implementation | Evidence (`test_lapsed_sweep.py`) | Status |
|---|---|---|---|---|
| Lapsed actions close by themselves | `runtime/worker.py`, `gateway.sweep_lapsed` | Each scheduler pass closes up to 200, in every tenant, longest ago first | `…stops_blocking_the_archive`, `…every_tenant…`, `…running_worker…` | VERIFIED locally |
| It starts nothing | `gateway._expire` | An approved action that ran out is closed, never sent. One with time left is untouched | `…approved_action…`, `…time_left…` | VERIFIED locally |
| A rejection stays a rejection | `gateway._expire` | Waiting actions close through `settle`, which reads the decision first | `…rejected_action…` | VERIFIED locally |
| Running work keeps its budget | `gateway._close_unstarted` | The state moves before the budget is released. If a dispatch took the action first, nothing changes. Cancelling, and blocking at dispatch, use the same step | `…keeps_its_budget`, `…releases_its_budget`, `…just_started…` | VERIFIED locally |
| A crash leaves nothing half closed | same | State, budget and approvals are saved in one transaction, so the next pass can finish | `…crash_halfway…` | VERIFIED locally |
| One bad record stops nothing | `gateway.sweep_lapsed` | Logged, skipped and tried again on the next pass | `…bad_record…` | VERIFIED locally |

Not claimed: without a worker running with `--scheduler`, nothing is swept; the manual sweep still works. Under
`AMC_DB_RLS_MODE=scoped` with a non-owner role the sweep sees no tenant's rows, like the scheduler.

## Slice 38 — signing in returns to the page you asked for

**Gap found.** Opening a link while signed out led to a bare sign-in page, which then always opened Mission Control with
its default project. The project, the view and even the page in the link were lost, on all five pages.

| Requirement | Owner / path | Implementation | Evidence (`apps/web/tests/return-to.test.ts`) | Status |
|---|---|---|---|---|
| The page, project and view are kept | `lib/auth/returnTo.ts`, `app/login/page.tsx` | The sign-in address carries the page asked for. Every page with a session check uses the same helper | `signing in returns…`, `every page…` | VERIFIED locally, also in a browser with a stand-in sign-in service |
| A forged link cannot send a person elsewhere | `returnTo.ts` `ownPage` | Only this app's own pages, on its own address, are accepted. Anything else opens Mission Control | `a forged sign-in link…` | VERIFIED locally |
| Signing out forgets the page | `mission-control/page.tsx` | The next person starts at Mission Control | checked in a browser only | VERIFIED locally |

Not claimed: the real sign-in service was not used. Access is still decided by the API, not by the link. Hosted CI has no
sign-in, so its browser tests do not cover this.

## Slice 39 — an archive checks the client it archives

**Gap found.** Archiving checked for open work, then changed the status if the client was still leaving. A client restored
and set to leave again during the check looked the same, so it was archived with work accepted in between.

| Requirement | Owner / path | Implementation | Evidence (`test_client_archive_race.py`) | Status |
|---|---|---|---|---|
| An outdated check archives nobody | `agency_os/service.py` `archive_client`, `persistence/actions.py` `set_client_status` | The archive also requires the client's `updated_at` from the check, which only a status change moves. Refused with 409, and asking again checks again | `…restored_during_the_archive_check…` | VERIFIED locally |

Restoring from an old screen had the same gap; slice 42 closes it.

## Slice 40 — nobody accepts a source they added

**Gap found.** Reviewing a research source checked the person's role but not who added it. One approver could add a source,
accept it and have it count as a verified answer, which a strategy decision may then cite.

| Requirement | Owner / path | Implementation | Evidence (`test_source_review_authority.py`) | Status |
|---|---|---|---|---|
| The person who added a source cannot accept it | `routes/portfolio.py` `knowledge_review` | The existing `assert_may_decide` rule. They may still reject it | `…supplier_cannot_accept…`, `…may_withdraw…` | VERIFIED locally |
| It holds for every way in | `project_research.py` `add_source` | Typed in, fetched, or sent to the plain knowledge route, which now leaves a receipt too | same, `…fetched_page…` | VERIFIED locally |
| Who added it cannot be rewritten | `project_knowledge.py` `knowledge_supplier` | The author of the first receipt counts. Promoting the receipt changes nothing | `…promoting_the_record…` | VERIFIED locally |
| No record means no acceptance | same | It can be rejected and added again | `…no_record…` | VERIFIED locally |

Not claimed: sources accepted earlier are not checked again. A strategy decision could still be approved by the person
who proposed it; slice 41 closed that.

## Slice 41 — a strategy decision takes two people

**Gap found.** Approving a strategy decision checked the person's role and the evidence, but not who proposed it. An
approver could approve their own proposal, or write an approved decision straight into project memory with no proposal.

| Requirement | Owner / path | Implementation | Evidence (`test_strategy_decision_authority.py`) | Status |
|---|---|---|---|---|
| The proposer cannot approve | `routes/portfolio.py` `memory_promote` | The existing `assert_may_decide` rule, against the author of the proposal | `…proposer_cannot_approve…`, `…plain_memory…` | VERIFIED locally |
| No way round the proposal | `routes/portfolio.py` `add_memory` | Writing an approved decision directly is proposing and approving at once, so it is refused | `…without_a_proposal`, `…replaced_by_one_person` | VERIFIED locally |
| Repeating a proposal does not take it over | `write_memory` (unchanged) | An identical proposal returns the first one and its author | `…repeating…` | VERIFIED locally |
| Unverified evidence is still named first | `guard_strategy_decision` | It runs before the new check | `test_project_research.py`, unchanged | VERIFIED locally |

Not claimed: decisions approved earlier are not checked again. Brand canon and other approved project memory could
still be written by one approver; slice 43 closed that.

## Slice 42 — a restore undoes only the offboarding that was on screen

**Gap found.** A restore compared only the status the person saw. If someone else had restored the client and let it leave
again, an old screen looked the same, and restoring from it undid the newer offboarding.

| Requirement | Owner / path | Implementation | Evidence (`test_client_restore.py`) | Status |
|---|---|---|---|---|
| An old screen undoes nothing | `POST /agency-os/clients/{id}/restore`, `service.restore_client` | The request must name the `updated_at` that was on screen (`seen_at`). A later change is refused with 409, and a request without it with 422 | `…old_screen…` | VERIFIED locally |
| A refusal shows the client as it is | `ClientsView.tsx` `stepThenReload` | The list is read again after every step, refused or not, and the buttons wait for it, so a second try acts on what is shown | `client-steps.test.tsx`, `e2e-background/client-restore.spec.ts` | VERIFIED locally |

Not claimed: a Clients page left open across this update must be reloaded before it can restore. Starting an offboarding
and archiving still act on the client as it is now, not as it was on screen; archiving checks for open work again.

## Slice 43 — brand canon and approved facts take two people

**Gap found.** An approver could type a brand name and colours and confirm them in one step, so nobody else saw the brand
that every mission renders from. Any other project fact could be saved as approved, or promoted by its own author, the same way.

| Case | Who may do it now | Implementation | Evidence (`test_approved_memory_authority.py`) | Status |
|---|---|---|---|---|
| Brand canon | One person proposes, another approver confirms that record | `memory_promote` to `BRAND_CANON`; `promote_memory` writes the canon scope | `…confirmed_by_someone_else`, `…replaces_the_old_one…` | VERIFIED locally |
| Other approved project facts | The same rule | `_assert_may_approve_memory` | `…needs_someone_else` | VERIFIED locally |
| Saving either as approved directly | Nobody alone | `add_memory` counts it as proposing and approving at once | `…cannot_write_an_approved_fact_directly` | VERIFIED locally |
| An out-of-date screen | Refused with 409 | Promoting closes that proposal and older ones; a newer one stays open | `…replaces_the_old_one…`, `…newer_proposal_stays_open…` | VERIFIED locally |
| Pausing a render engine, recording a render licence | One approver, unchanged | Their own routes | unchanged suites | Deliberate |

On Projects, "Propose brand canon" replaces the one-step confirm, and the waiting proposal shows its name, colours and author
(`BrandCanon.tsx`, `tests/brand-canon.test.tsx`).

Not claimed: facts approved earlier are not checked again. The canon cites `art:brand_core:v1` as before; the server does not
check that the cited source exists. A project member could still save
`VERIFIED_EVIDENCE` in the evidence scope without review; slice 44 closed that.

## Slice 44 — evidence is verified by a reviewer, not by its author

**Gap found.** Any project member could save evidence already marked verified. An accepted source whose score was too low to be
verified could also be promoted to verified afterwards, even by the person who added it.

| Requirement | Owner / path | Implementation | Evidence (`test_verified_evidence_authority.py`) | Status |
|---|---|---|---|---|
| Nobody saves evidence as verified | `routes/portfolio.py` `add_memory` | It counts as proposing and approving at once | `…already_verified` | VERIFIED locally |
| The author cannot verify it | `memory_promote` | The same two-person rule as slices 41 and 43 | `…author_cannot_verify…` | VERIFIED locally |
| A weak source stays unverified | `assert_not_source_review` | `knowledge:*` records are written only by source review, where the score decides | `…too_weak…`, `…cannot_be_written_as_plain_memory` | VERIFIED locally |
| A strong source is still verified by its review | `review_knowledge` (unchanged) | | `…strong_source…` | VERIFIED locally |

Also fixed here, from a late review of slice 43: two approvers confirming different proposals at the same moment could put the
older one back. `promote_memory` now checks, writes and closes in one transaction under the subject's lock
(`test_approved_memory_authority.py`, `…settled_between_check_and_write…`, `…at_the_same_moment…`).

What this did and did not affect: strategy decisions and research questions read the source itself, not this mark, so neither
gap could approve a decision. The mark did decide which project memory wins for a subject.

Not claimed: evidence marked verified earlier is not checked again. Verified performance memory had to cite a confirmed
measurement, but the figure written beside it was not compared with that measurement; slice 45 closed that.

## Slice 45 — a verified performance figure is the measured one

**Gap found.** Verified performance memory had to cite a confirmed measurement, but could say anything beside it: a real 2%
result could be cited and saved as 20%.

| Requirement | Owner / path | Implementation | Evidence (`test_verified_performance_figures.py`) | Status |
|---|---|---|---|---|
| A figure equals the recorded number, or the KPI worked out from it | `persistence/performance_claims.py` `assert_measured`, called by `write_memory` | Reuses the KPI definitions behind `GET /measurements` | `…recorded_number_and_the_rate…`, `…do_not_show_is_refused` | VERIFIED locally |
| Nothing unmeasured sits beside it | same | Only measured figures, plus a matching `window`, `scope` and `experiment_id` | `…measured_figures_and_nothing_else` | VERIFIED locally |
| Periods, places and experiments are not mixed | same | One window and scope per record | `…another_period_or_place`, `…not_combined`, `…on_its_own` | VERIFIED locally |
| A corrected, unconfirmed, synthetic or foreign number proves nothing | same | The newest confirmed measurement must be the one cited | `…corrected_number…`, `…prove_nothing` | VERIFIED locally |
| Promoting a note runs the same check | `promote_memory` | Goes through `write_memory` | `…checked_when_promoted` | VERIFIED locally |

Changed on purpose: `test_measured_improvement.py` expected `ctr: 0.4` to be accepted on a measurement of 12 engagements. It now
expects a refusal, and acceptance of the measured 12.

Slice 46 closed two gaps left here: figures were not checked again after saving, and `promoted_by` could carry free text.

Not claimed: the unit is not part of the record; it is read from the cited measurement. Operational telemetry is not a performance
figure and cannot be saved as one.

## Slice 46 — a corrected measurement outdates the figure saved from it

**Gaps found.** A verified figure stayed verified after its measurement was corrected. And the check on verified figures skipped
`promoted_by` and `promoted_from`, which anyone could write, so they could carry an unmeasured claim or a false promotion record
(found by the review of slice 45).

| Requirement | Owner / path | Implementation | Evidence (`test_outdated_performance_figures.py`) | Status |
|---|---|---|---|---|
| A figure its measurements no longer show is not verified | `persistence/performance_claims.py` `mark_outdated` | Decided on every read, never stored, so no correction is missed and earlier records are covered | `…corrected_measurement…`, `…no_longer_holds…`, `…before_the_check_existed…`, `…another_period_does_not_keep…` | VERIFIED locally |
| People and later work can see it | `MemoryRecord.outdated`, `resolve` | Listed as stale; the intake context reports `UNRESOLVED_STALE` | `…told_it_is_stale` | VERIFIED locally |
| It can be replaced | `decide_write` | An outdated record protects nothing | `…replaces_the_outdated_one`, `…hold_back_a_working_note`, `…saved_again_on_new_evidence` | VERIFIED locally |
| No false alarms | `mark_outdated` | Compares values in the cited period and scope; unconfirmed corrections do not count | `…same_number_recorded_again…`, `…nobody_has_confirmed…` | VERIFIED locally |
| Only promotion records a promotion | `write_memory(promoted_from=…)` | The two fields are refused in every body | `…own_promotion_record`, `…forged_earlier` | VERIFIED locally |

Slice 47 puts these figures and their `outdated` mark on screen.

Not claimed: promotion records forged on
other kinds of memory before this change are not detected.

## Slice 47 — people can see which saved figures still hold

**Gap found.** The server marked a figure outdated, but no screen showed saved figures, so nobody deciding on a campaign could tell.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Verified figures are visible | `ResultsPanel` → `SavedFigures` | Named and formatted as in the measurements list, with period, scope and who saved them | `tests/saved-figures.test.tsx`, `e2e/results-improvements.spec.ts` | VERIFIED locally |
| An outdated figure is never called verified | `lib/results/savedFigures.ts` | Reads the server's `outdated` mark; a passed `fresh_until` is shown as expired, as resolution treats it | the same | VERIFIED locally |
| Typed claims in older records are not repeated | the same | Only numbers are shown, never text from the body | `tests/saved-figures.test.tsx` | VERIFIED locally |

Not claimed: working notes are not shown. Slice 48 adds saving and replacing.

## Slice 48 — people can save a confirmed result and replace a figure that no longer holds

**Gap found.** Saving or replacing a figure took an API call, so a person who saw `Outdated` could not act on it. Two more: a figure past its end date could not be confirmed again with the same number (the save answered `DUPLICATE` and kept the expired one), and the TypeScript twin of the memory rules never received the `outdated` rule of Slice 46.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Save a confirmed result | `ResultsPanel` → `POST /projects/{id}/memory` | Existing route; the server still checks the figure against the measurements it cites. Test data, missing numbers and our own work are never offered | `tests/saved-figures.test.tsx`, `e2e/results-improvements.spec.ts` | VERIFIED locally |
| Replace an outdated or expired figure | `lib/results/savedFigures.ts` | Same record subject, current number; not offered when it would drop a figure or change its period or scope | the same | VERIFIED locally |
| A number that changed while the page was open is not saved | server check, `ResultsPanel` | Refused with 422; the screen says nothing was saved and shows the current number | `e2e/results-improvements.spec.ts` | VERIFIED locally |
| An expired figure can be confirmed again | `persistence/project_knowledge.py` | Identical content is a duplicate only while the held record is in date | `…past_its_date_can_be_confirmed_again` | VERIFIED locally |
| Both languages apply the same rules | `packages/project-os/src/memory.ts` | `outdated` in resolution and write decisions | `test_project_os_parity_fixture.py`, `parity.test.ts` | VERIFIED locally |

Not claimed: a figure cannot be withdrawn without replacing it (closed by Slice 49). Recorded inputs, experiment lifts and records saved without a period and scope are still replaced through the API.

## Slice 49 — a wrong figure can be withdrawn before a right one exists

**Gap found.** A saved figure could only be replaced. When its number was known to be wrong and no new one had been measured, it stayed `Verified` and in use.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Take a figure out of use | `POST /projects/{id}/memory/{memory_id}/withdraw`, `persistence/figure_withdrawal.py` | Existing `INVALIDATED` status, set only while the figure is in use and under the same subject lock as saving | `tests/test_figure_withdrawal.py` (SQLite and PostgreSQL) | VERIFIED locally |
| Keep who did it and why | `project_events`, mission history | Written in the same transaction, so there is never one without the other | the same | VERIFIED locally |
| Do it on screen | `WithdrawFigureForm.tsx`, `ResultsPanel.tsx` | Asks for a reason first; says so when someone else was faster | `tests/saved-figures.test.tsx`, `e2e/results-improvements.spec.ts` | VERIFIED locally |

Not claimed: withdrawing does not correct the measurement, so the same number can be saved again until a corrected one is recorded, and the Results panel does not warn that it was withdrawn before (closed by Slice 50). Copies already in exported files are not changed.

## Slice 50 — a withdrawn number does not come back unnoticed

**Gap found.** As soon as a figure was withdrawn, its save button returned with no sign that someone had taken the number out of use. One press made it `Verified` again.

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Know what was withdrawn and why | `GET /projects/{id}/memory/withdrawals`, `persistence/figure_withdrawal.py` | Read from the project history; stays listed after the number is saved again | `tests/test_figure_withdrawal.py` | VERIFIED locally |
| Warn before saving or replacing | `lib/results/savedFigures.ts`, `SaveFigureButton.tsx` | Who, when and why beside the result, then a second press. Only for the same number, period and scope | `tests/saved-figures.test.tsx`, `e2e/results-improvements.spec.ts` | VERIFIED locally |
| Notice a withdrawal made while the page was open | `ResultsPanel.tsx` | Read again just before saving; nothing is saved until the reason was shown | the same | VERIFIED locally |

Not claimed: the API accepts the number without a warning, and a withdrawal in the moment between that last read and the save is not noticed.
