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
| A04 qualified skill execution | `agency/skills`, `compiled`, `role_os` | not re-verified | — |
| A05/A06 identity, brand book, design system | Foundry, AVIC, VNEXUS brandbook, `ui_ux` DTCG compiler | not re-verified | — |
| A07 workspace / deliverables | Project OS `workspace.py`, `foundry.studio.store` | not re-verified | — |
| A08 digital / marketing production | UCPO (browser QA historically BLOCKED on pinned Chromium) | not re-verified | — |
| A09 calendar | `project_os/calendar.py` | not re-verified | — |
| A10 durable workers | `agency/durable` (`RuntimeActive` false; no deployed worker) | not re-verified | — |
| A11 governed distribution | ACE gateway, outbox; publication dry-run only | PROVIDER_GAP by design | — |
| A12 measurements → learning | `LearningLedger`, `NOT_MEASURED` stance | not re-verified | — |
| A13 selective regeneration | Foundry genome invalidation; VNEXUS brand graph `impact` | PARTIAL (slice 3): a research revision reaches the approved VNEXUS genome that cites it and the graph-linked outputs derived from it; new production from that genome is refused | Brand-book freshness and Foundry artifact invalidation do not yet consume research revisions; regeneration itself stays a human-started run |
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

Not covered yet: brand-book `freshness` and Foundry `depends_on` invalidation do not consume research revisions, and outputs produced before this slice have no `SUPPORTED_BY` path (their genome versions predate it).

## Slice 4 — A01: intake → research questions

| Requirement | Owner / path | Implementation | Evidence | Status |
|---|---|---|---|---|
| Intake opens research on the project | `agency/intake/research.py`, called from `runner.run_mission` | Once the project is BOUND and the deliverable is named, each family's fixed questions are written through `persistence.project_research.define_question` (M2 WORKING_CONTEXT, `research.question:intake-<family>-<area>`). They open with no evidence and stay UNRESOLVED until a person links verified evidence; nothing is answered or sourced by intake | `test_intake_research_questions.py::test_a_real_mission_records_open_questions_on_its_project` | VERIFIED |
| Idempotent, fail closed | same | Stable ids plus `write_memory` duplicate detection: a replay writes nothing. SIMULATION, an unbound project or an unnamed deliverable opens nothing. The mission identity and capsule hash are unchanged (questions are outside the capsule's subjects) | `::test_replaying_a_mission_does_not_duplicate_questions`, `::test_simulation_and_unbound_missions_write_no_questions`, existing `test_intake_mission.py` | VERIFIED |
| Receipt | `MissionOutcome.research_questions`; `research_question_ids` on the existing `WORK_STARTED` payload | No new event type, table, route or migration; intake stays Python-only, so no Zod twin | same | VERIFIED |

## Completion levels (this slice)

IMPLEMENTED: yes. VERIFIED: yes (local SQLite; fixture broker). INTEGRATED: research → evidence → decision, yes; decision → genome and onward, no. OPERATIONAL: no — live acquisition needs an egress path that admits IP-pinned CONNECT and an owner decision to set `AMC_OBSCURA_PUBLIC_ENABLED=1`.
