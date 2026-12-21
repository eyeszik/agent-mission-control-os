# Unified agency lifecycle (UALO v2.0) — implementation ledger

**Base:** `master` @ `696a91c` · **Branch:** `claude/wonderful-cannon-m0276o` · **Overall: PARTIAL.** Local/sandbox only; nothing deployed, published, sent or spent.

This is the single checkpoint for the UALO contract. "Unified lifecycle" is behaviour across existing owners, not a new service. Rows marked *not re-verified* name the owner the repository already documents; this session did not re-execute or audit them, so they are not claimed as VERIFIED here.

States: VERIFIED (executed here) · IMPLEMENTED_UNVERIFIED · PARTIAL · PROVIDER_GAP · BLOCKED · HUMAN_REQUIRED · NOT_RUN.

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
| A01 intake → persistent project | `agency/intake`, Project OS | PARTIAL (slice 4): a real mission bound to a project opens its deliverable family's research questions there through `define_question`; the project binding, context and approval path were already owned by intake | Intake still routes only the four media/token families; briefs for strategy, campaigns or sites do not enter through intake yet |
| A02 research acquisition | this slice | PARTIAL: fixture-broker VERIFIED; live public fetch BLOCKED here | Run the acquisition test on a host whose egress admits IP-pinned CONNECT; add a search/discovery provider (none is approved: PROVIDER_GAP) |
| A03 research → strategy → genome | `agency/vnexus/evidence.py`, `service.readiness`, `intelligence_service.plan_campaign` | VERIFIED (slice 2): a genome version citing `knowledge:` / `strategy.decision:` in provenance cannot be submitted or settled as APPROVED unless each resolves in its project; a decision invalidated during review returns the version to DRAFT; RESEARCHED segments and proof points citing research must resolve | Carry genome-property → derivative lineage into production outputs; feed research revisions into the invalidation closure (A13) |
| A04 qualified skill execution | `agency/operating_framework/execution.py` over the fabric skills in `agency/skills` | PARTIAL (slices 6 and 10): a framework task with a task-level qualified local method (six AGM-11 tasks: indexability, canonical inventory, on-page SEO, mobile usability, structured data, static-DOM accessibility) is executed through `dispatch_skill` under its module's N3 role; the validated report is stored through `foundry.studio.store` with `depends_on` its inputs and feeds the unchanged second-person `/verify` | Qualify more tasks only where a local method answers them; most catalog tasks have no local executor (authored content is PROVIDER_GAP:llm_drafting) |
| A05/A06 identity, brand book, design system | Foundry, AVIC, VNEXUS brandbook, `ui_ux` DTCG compiler | not re-verified | — |
| A07 workspace / deliverables | Project OS `workspace.py`, `foundry.studio.store` | not re-verified | — |
| A08 digital / marketing production | UCPO (browser QA historically BLOCKED on pinned Chromium) | not re-verified | — |
| A09 calendar | `project_os/calendar.py` | not re-verified | — |
| A10 durable workers | `agency/durable` (`RuntimeActive` false; no deployed worker) | not re-verified | — |
| A11 governed distribution | ACE gateway, outbox; publication dry-run only | PROVIDER_GAP by design | — |
| A12 measurements → learning | `LearningLedger`, `NOT_MEASURED` stance | not re-verified | — |
| A13 selective regeneration | Foundry genome invalidation; VNEXUS brand graph `impact`; Project OS dependency invalidation | VERIFIED locally (slices 3, 5, 7, 8 + 9): a research revision reaches the approved genome that cites it, refuses new production (brand book production builds included), marks the brand book `RESEARCH_STALE` (approval and release refused) and, on request, invalidates the stored outputs derived from that genome and their `depends_on` descendants (the stored brand book included, since slice 9), per brand or for every brand of the tenant in one sweep; regenerating from a revised genome clears the invalidation. A decision revised through the normal route (still APPROVED under the same subject) is detected by the substance pinned at genome approval (`REVISED`) | Regeneration stays a human-started run; outputs produced before slice 3 have no `SUPPORTED_BY` path; genome versions approved before slice 8 carry no decision pin, so a later revision of their decisions is not detected until they are re-approved; invalidation (and the sweep) is applied on request, not by a background worker (no durable worker is deployed, A10) |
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
| Honest about legacy data | `creative_service._revised` | An edge without `decision_pin` (approved before this slice) is never reported revised: there is nothing to compare, and inferring one would invent a finding | `::test_only_a_pinned_edge_whose_substance_changed_counts_as_revised` | VERIFIED |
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

## Completion levels (this slice)

IMPLEMENTED: yes. VERIFIED: yes (local SQLite; fixture broker). INTEGRATED: research → evidence → decision, yes; decision → genome and onward, no. OPERATIONAL: no — live acquisition needs an egress path that admits IP-pinned CONNECT and an owner decision to set `AMC_OBSCURA_PUBLIC_ENABLED=1`.
