# Project OS

**PROJECT is the durable unit of system state.** Runs are executions within projects. Chats are interfaces into projects. The filesystem workspace is a materialized view of a project. External providers are execution adapters. Memory is scoped knowledge, not hidden global state.

Every new subsystem composes through:

```
tenant_id → project_id → (brand / campaign / workstream) → artifact_id → version_ref
  → evidence/source refs → dependencies → approval scope → execution receipt
  → observation receipt → measurement → learning signal
```

Companion documents:

- [`content-calendar.md`](content-calendar.md): content operations, calendar, scheduler, CRM journeys.
- [`memory-knowledge.md`](memory-knowledge.md): memory scopes, KnowledgeOps, governed self-improvement.
- [`creative-production.md`](creative-production.md): DAM, the video bridge, workstreams, brand stewardship.
- [`publishing-providers.md`](publishing-providers.md): the publication contract and the paid-media boundary.
- [`portfolio.md`](portfolio.md): portfolio command center and the cost × quality router.
- [`threat-models/project-os.md`](threat-models/project-os.md): STRIDE/LINDDUN threat models and privacy classes.

## Status

| Capability | Status | Notes |
| --- | --- | --- |
| Project workspaces, initializer, lifecycle | IMPLEMENTED | `persistence/projects.py`, `POST /projects` (idempotent) |
| Stored artifacts in the workspace, reopen, delivery package | IMPLEMENTED | `project_os/projection.py`, `persistence/workspace_projection.py`; `POST /projects/{id}/workspace/materialize`, `POST /projects/{id}/workspace/package` (`scope`, `profile`: package types and context pages, ledger slice 25), `GET /projects/{id}/artifacts/{artifact_id}/content` |
| Check a package and bring it into a project | IMPLEMENTED | `project_os/package_import.py`, `persistence/package_import.py`; `POST /projects/{id}/workspace/package/inspect`, `POST /projects/{id}/workspace/package/import?plan_hash=` (raw zip body) |
| Project activity stream | IMPLEMENTED | `project_events`; runs, chats, artifacts, approvals and publication all append |
| Artifact graph v2 (versions, compare, restore, branch, merge, replace master) | IMPLEMENTED | metadata over the N4 registry, not a second registry |
| Dependency invalidation + remediation queue | IMPLEMENTED | N4 `propagate_artifact_change` + `artifact_edit_requests` |
| Object storage, local content-addressed | LOCAL_ONLY | `agency/project_os/storage.py` |
| Object storage, Cloudflare R2 | EXTERNAL_ACTIVATION_REQUIRED | adapter describes the binding and fails closed; production config rejects it |
| Workspace mirror, legacy dual materialization | IMPLEMENTED | `projects/<tenant>/<project>/`, hash-verified |
| Conversations | IMPLEMENTED | every message is also a project event |
| Prompt ledger + `07_prompts/` mirror | IMPLEMENTED | DB is authority; ALL_PROMPTS.md/index/lineage are exports |
| Content operations, calendar, scheduler | IMPLEMENTED | see content-calendar.md |
| Publication | DRY_RUN_ONLY | no live provider is installed |
| Paid media | IMPLEMENTED_FAIL_CLOSED | planning only; spend authority never granted |
| CRM sending | DRY_RUN_ONLY | journeys reuse the scheduler and the dry-run publication path |
| Memory, KnowledgeOps, learning governance | IMPLEMENTED | knowledge *fetching* is NOT_AVAILABLE (callers supply fetched text) |
| Video render (FreeVideoForge) | LOCAL_ONLY | requires Pillow + FFmpeg on the machine; discovered, never assumed |
| Portfolio, brand drift, provider routing | IMPLEMENTED | |

## Capability disposition

What already existed decided what was built. Nothing below duplicates an existing primitive.

| Spec concept | Disposition | Canonical owner |
| --- | --- | --- |
| Artifact registry, lineage, branching | REUSE + EXTEND | N4 `agency_artifacts` + `artifact_dependencies`; `artifact_versions` adds the history the row overwrites |
| Artifact types | EXTEND (one type) | N1 gains `media_asset` (creative); content kinds and workstream stages are *subtypes* of existing types |
| Approval separation of duties | REUSE | `security/approval_authority.assert_may_decide` (generalized from run approvals) |
| Idempotency | REUSE | `persistence/idempotency.py` for project creation; scheduler/publication keys for delivery |
| Outbox, receipts | REUSE | trust-kernel outbox + `OutboxDispatcher`; `DispatchPermit`/`ExecutionReceipt`/`ObservationReceipt` models |
| Learning quarantine | REUSE + persist | compiled-agency `LearningLedger`, replayed per tenant from `learning_signals` |
| Invalidation/blast radius | REUSE | N4 propagation (hard → invalidated, soft → review_required) + stale approvals + lineage remediation |
| Cinematic IR, FreeVideoForge | INTEGRATE | `agency/project_os/video.py` translates; neither is rewritten |
| UI/UX compiler, DTCG tokens | REUSE | workstream stages map onto them; no second token compiler |
| Scheduler | CREATE_NEW (one) | `scheduled_jobs` + `run_scheduler_tick`; publish, refresh and CRM journeys share it |
| Memory store | CREATE_NEW (one) | `memory_records` with an explicit authority order |
| Publication provider contract | OPERATIONALIZE + FAIL_CLOSED_EXTERNAL | dry-run provider; live registry ships empty |
| Paid-media | FAIL_CLOSED_EXTERNAL | planning + existing spend-authorization ledger |
| R2 | FAIL_CLOSED_EXTERNAL | `UNVERIFIED_EXTERNAL_BINDING` |

## Storage authority

Three layers, one authority each:

1. **Relational canonical state** (SQLite locally, PostgreSQL in production) owns identity, tenant/project ownership, state machines, versions, lineage, approvals, rights, schedules, jobs, receipts, memory, metrics and dependencies.
2. **Object storage** owns bytes. It is content-addressed (`sha256`), so a write is idempotent and every read re-verifies the hash. `storage_objects` records what should exist, and `POST /projects/{id}/storage/reconcile` marks objects PRESENT or MISSING against what the backend actually holds.
3. **The human-readable workspace mirror** is never authority. Every file in it can be regenerated from the relational state.

## Workspace layout

```
<AMC_EXPORT_ROOT>/projects/<tenant>/<project>/
  00_admin/ … 21_archive/        semantic folders, created lazily
  .amc/runs/<run_id>/            run materializations (workspace-package.json, mirror-index.json)
  .amc/manifests/project-manifest.json
  .amc/objects/<hh>/<sha256>     local object storage
```

Folder names are a closed vocabulary (`WORKSPACE_FOLDERS`) mirrored in TypeScript. Path segments are validated, so nothing can address outside the project root (`WorkspacePathError`).

### Migration from run-first exports

The legacy exporter still writes `<root>/<brand>-<run>/`, and existing artifact bindings still point there. Each run is then **dual-materialized** into the project workspace (`mirror_run_export`):

- each file is copied into its semantic folder (`business/` → `03_strategy/business/`, `branding/design-system/` → `06_design/design-system/`, and so on);
- each copy is hash-verified against its source;
- the result is reported as `project_workspace` on the run response.

Canonical artifact hashes are computed from payloads, not from either copy on disk, so they are identical whether or not the mirror runs. An interrupted mirror is repaired by re-running it (tested). The run-first layout is not retired: the browser E2E suite and `FileOrganizationPanel` still read `workspace_export`, and the panel now also shows the project mirror.

## Project initializer

`POST /projects` with an `Idempotency-Key`:

1. Validates the tenant and the caller's role (owner, admin or operator).
2. Allocates an immutable `project_id`. A generated id requires tenant-wide project scope; an explicit id must be inside the caller's scope and must not belong to another tenant.
3. Assigns a mutable slug, unique per tenant, and display metadata.
4. Writes the canonical rows in one transaction: the tenant/project registry, `project_workspaces`, the manifest (with its hash), the first `PROJECT_CREATED` event and the `project.charter` memory namespace.
5. Creates the project's N4 engagement (`eng-project-<id>`), which hosts the project's artifacts.
6. Materializes the mirror. A mirror failure is reported, never fatal.

Replaying the same key returns the same response. Reusing the key with different input returns 409. A project whose runs predate workspaces is given a workspace the first time a run touches it.

## Artifact graph v2

`ArtifactMetadataV2` is the v2 view of an N4 artifact. It carries media, channel, locale, dimensions, duration, master/variant links, source/evidence/prompt/dependency refs, storage URIs, approval state, and rights and provenance refs.

- **Edits are compare-and-set on the version.** `record_artifact_revision(expected_version=…)` updates `WHERE version = ?`, so of two concurrent edits from the same head, exactly one wins. The other gets 409 (`StaleArtifactVersionError`).
- **One master, many derivatives.** `branch` creates a derivative that is `variant_of` its source and hard-depends on it, and shares its `master_artifact_id`.
- **Replacing a master propagates.** `merge(replace_master=true)` or any upstream revision invalidates the hard descendants (and marks soft ones `review_required`). It also stales their approvals and opens one remediation edit request per invalidated artifact. The response's `blast_radius` names exactly what changed.
- **Compare** returns content, location and fingerprint flags, the metadata diff, a unified text diff for text objects, and a *metadata-only* visual diff for images and video (no pixel diffing is claimed).
- **Restore** writes a new version whose content is an old version's. History is append-only.

### Semantic references (C01)

Claims stay in versioned `content_atoms` and artifacts in N4 `agency_artifacts`. A content atom is not an N4 artifact, so `artifact_dependencies` cannot hold an atom→artifact edge. Instead, `ContentItem` is the one claim↔artifact join: it records `atom_id` (pinned to the atom version it was derived from), `artifact_id`, `claim_refs` and `rights_ref`. The C01 projection reads that join and adds no table, migration or `metadata.v2` key.

- `persistence.project_ops.semantic_refs_for_artifact(project_id=, artifact_id=)` returns a `SemanticRefs` (`schema_version: amc-semantic-refs/v1`). It holds:
  - the artifact head (id, version and content hash);
  - the claims its content items express, resolved against the **pinned** atom version;
  - the rights refs: recorded refs plus the artifact's `asset_rights` records;
  - the source refs;
  - a deterministic `refs_hash`.
- `artifacts_expressing_claim(project_id=, claim_id=, atom_id=None)` returns the artifacts joined to a claim. These are the seeds for change preview (C02); from there, native N4 propagation covers derivatives.
- Anything the projection cannot resolve is reported as a typed issue, never guessed:
  - `UNRESOLVED_EVIDENCE`: the claim isn't `VERIFIED`.
  - `UNKNOWN_CLAIM_REF`
  - `UNKNOWN_RIGHTS_REF`
  - `CROSS_PROJECT_REF`
  - `ATOM_MISSING`
  - `ATOM_SUPERSEDED`: the item was derived from an older atom version than the head.
- The projection is read-only and project-scoped. It is not an approval, a verification or a release decision.
- **Limit:** only the explicit join counts. An artifact that expresses a claim without a content item is invisible to it. A preview built on these seeds must report that gap as an unknown edge, so coverage can't read complete by omission. C01's `qualificationRefs` has no native counterpart and isn't projected. Claim verification is the existing enum.

The Zod twin is `SemanticRefsSchema` in `packages/shared/src/schemas/projectOs.ts`. Parity is proven by the `project-os.json` fixture. Tests: `services/langgraph/tests/test_semantic_refs.py`.

### Change preview (C02)

`persistence/change_preview.py` answers one question without writing anything: what would this change affect? It returns a `ChangePreview` (`schema_version: amc-change-preview/v1`).

**One semantics.** A preview predicts what a revision will do using the same code the revision runs, not a copy:

- `agency_kernel.affected_closure` is the propagation BFS, factored out of `propagate_artifact_change` into a pure function. Propagation now calls it too. A hard edge from an invalidated node invalidates; everything else becomes `review_required`; the strongest result wins.
- `approval_by_subject` and `staleness_target` decide which approval a revision stales. `record_artifact_revision` uses them, and so does the preview.

**Entry points.**

- `preview_artifact_change(project_id=, artifact_id=, proposed_change=)` previews a Project OS revision. Each affected descendant comes with:
  - its severity;
  - the edge path from the source;
  - whether its approval will go stale;
  - whether a remediation edit request will open. Only `invalidated` descendants get one; `review_required` ones don't.
- `preview_claim_change(project_id=, atom_id=, claim_id=, proposed_change=)` seeds from the C01 join (`artifacts_expressing_claim`) and then follows native propagation. Seeds are `invalidated` with `via: claim_join`. No native mechanism opens an edit request for a claim change, so none is predicted.

**Basis.** The preview records what it depended on:

- the artifact heads;
- a digest of every edge touching the project;
- the non-stale approvals;
- the rights records;
- the evidence bindings from C01.

It reads with no `LIMIT`, then reads again. If the two `basis_digest` values disagree three times in a row it raises `ChangePreviewConflict`.

**Subject.** The subject comes from the same reads as the basis, so `subject_ref` and the basis always describe one revision:

- An artifact subject is taken from the stabilized snapshot. The scope check before it only decides 404 parity.
- A claim subject is `claim:<atom_id>#<claim_id>` with both parts percent-encoded, so a `#` inside an id can't mis-split it. Its atom's head `version` and `content_hash`, plus its C01 seeds, are read before and after the snapshot. If it moved, the preview reads again; after three tries it raises `ChangePreviewConflict`.

**Freshness.** `assert_preview_current(preview)` raises `StalePreviewBasis` once anything in the basis has changed. For a claim preview it also raises once the claim's atom has a new head or the claim is gone, even if no artifact moved. A revision can be bound to a preview (see below).

**Coverage.** `COMPLETE` means complete within a declared domain: this project, `hard` and `soft` edges, and the ContentItem claim join. It also requires `unknown_edges` to be empty. Only then does the preview list `preserved` artifacts. Anything it can't trust is reported:

| `unknown_edges` reason | When | Extra |
|---|---|---|
| `UNREADABLE` | A dependency row points at a missing artifact | — |
| `CROSS_ENGAGEMENT` | An edge crosses engagements | — |
| `CROSS_ENGAGEMENT` | The dependent is in another project | `CROSS_PROJECT_REF` blocker |
| `UNMODELED_RELATION` | An artifact cites the changed claim's evidence without a content item joining it | — |

Any unknown edge also adds a `PRESERVATION_UNPROVEN` blocker and withholds `preserved`.

The only edge writer, `add_artifact_dependency`, refuses cross-engagement edges. So the engagement-scoped status update in `propagate_artifact_change` can't diverge from the closure for rows written by current code. The preview still flags any such legacy row instead of trusting it.

### Atomic revision (WP03)

A revision is one commit. `revise_project_artifact` stores the content bytes first. They are content-addressed, so a crash leaves at most an orphan object. Every database write after that runs inside one `atomic_transaction`:

1. the version compare-and-set;
2. descendant statuses (`invalidated` / `review_required`);
3. the propagation and revision trust-policy records;
4. approval staleness and lineage remediation;
5. the v2 metadata, the `artifact_versions` row and the remediation edit requests;
6. the `ARTIFACT_UPDATED` event.

`record_artifact_revision` opens the same scope itself, so its other callers get the same guarantee. Code that is already inside an `atomic_transaction` joins it, and its own later failure rolls the revision back too.

Before this, each step committed separately (R06). A crash after the compare-and-set left the head advanced while descendants and their approvals still looked valid. `tests/test_atomic_revision.py` injects a crash after each of those commit points and requires the project's persisted state to be unchanged. It then requires the same edit to succeed in full when retried.

On PostgreSQL, two concurrent revisions whose closures overlap can now hold row locks at the same time. A deadlock aborts one of them whole; nothing partial survives. The compare-and-set still turns a lost race into `StaleArtifactVersionError`.

**Binding to a preview.** Passing `preview=` (a C02 `ChangePreview`) to `revise_project_artifact` makes the revision conditional on it. All of these run inside the revision's own transaction:

1. Before writing, three checks:
   - the preview is of this project, this artifact and this `expected_version`;
   - its `proposed_change_digest` equals the digest of this revision's payload. Preview with `revision_change_payload(content_text=, content_hash=, storage_uri=, v2_patch=)`, which builds exactly the payload the revision recomputes from its own arguments. A preview of one edit can't admit another.
   - `assert_preview_current` passes.
2. After the revision ran, `assert_revision_matches_preview` compares the revision with the preview: the affected artifacts and their severities, the number of edit requests and the number of staled approvals. Nodes the preview already reported as unknown edges are excluded.

Check 2 is there because on PostgreSQL's default READ COMMITTED isolation, a concurrent commit (a new edge, say) can become visible between the freshness check and propagation. That race now raises `StalePreviewBasis` instead of applying a blast radius nobody saw.

Any failure raises `StalePreviewBasis`, and the whole revision rolls back. So what a reviewer was shown is what gets applied, or nothing is.

**Who may write a version.** Members with a read-only role (`viewer`, `read_only`, `readonly`, `guest`, `auditor`: `READ_ONLY_ROLES` in `security/auth.py`) get 403 `ROLE_READ_ONLY` from every route that overwrites an existing artifact by id: revise, restore, merge, content item revise, and the two run routes (`/agency/runs/{id}/artifacts/rebind`, `/runtime/runs/{id}/artifacts/protected/revise`). They can still read, compare, preview, comment and file an edit request. A new route of this kind uses `authorize_project_write`. Tests: `tests/test_readonly_artifact_writes.py`. Not covered: routes that create artifacts (new artifact, branch, upload), and other project writes, which don't check for a read-only role yet.

**Over HTTP (WP04).** Two routes, both behind `authorize_project_access`:

- `POST /projects/{project_id}/artifacts/{artifact_id}/preview` with `{content_text?, v2_patch}` returns `{"preview": ChangePreview}`. It writes nothing. An artifact of another project answers 404.
- `POST /projects/{project_id}/artifacts/{artifact_id}/revisions` takes an optional `expected_preview_hash` (64 hex). The client never sends a preview. The server recomputes the preview for exactly this edit inside the revision's transaction, and refuses unless its `preview_hash` equals the one the client was shown. Then the binding checks above run on that server-computed preview.

`StalePreviewBasis` and `ChangePreviewConflict` map to 409; the detail starts with `STALE_BASIS` or `CONFLICT_RETRY_EXHAUSTED`. Without `expected_preview_hash` the revision route behaves as before.

The Agency OS Deliverables view uses both. A text deliverable has a **Propose change** action: the reviewer types the new content, previews its impact, and applies it. The panel (`apps/web/components/agency/ChangePreviewPanel.tsx`) shows:

- invalidated, needs-review and preserved artifacts, in one column below 640px;
- a coverage badge in text and icon, not colour alone;
- "No dependents." only when coverage is COMPLETE;
- for PARTIAL coverage, a banner listing the unknown edges, and an acknowledgement before **Apply revision** is enabled;
- a 409 as a stale state with **Recompute impact**;
- a denied artifact with the same wording as a missing one.

Errors use `role="alert"` and focus moves to the first blocker. Editing the text discards the preview.

**Not covered.** A preview grants no approval, opens nothing, and changes no status. Evidence bindings are `RESOLVED` or `UNRESOLVED` from the claim's verification enum. There is no native per-reference expiry, so `EXPIRED` is not produced.

Tests: `services/langgraph/tests/test_change_preview.py`. They check:

- the factored BFS against the pre-refactor algorithm on 300 random DAGs;
- the edge cases product code can't create;
- an E02-style graph whose preview must match the real revision exactly: the same affected set and severities, as many edit requests as predicted, and no writes from the preview.

## API and schema evolution

- **Routes:** `api/routes/projects.py`, `api/routes/project_ops.py` and `api/routes/portfolio.py` (60 paths under `/projects`, `/portfolio`, `/agency-memory`, `/providers`, `/learning`, `/project-os`). They appear in the canonical OpenAPI generated by FastAPI.
- **Contracts:** Pydantic models in `agency/project_os/models.py`; strict Zod twins in `packages/shared/src/schemas/projectOs.ts`. Vocabulary parity is enforced by `scripts/verify_ontology_parity.py`. Object parity is enforced by `packages/shared/tests/fixtures/project-os.json`, which `tests/test_project_os_contracts.py` regenerates from the models and fails on drift (`AMC_REGENERATE_FIXTURES=1` to update).
- **Database:** every table exists in SQLite migration v13 and in `supabase/migrations/20261001_amc_project_os_v1.sql`. The contract test checks that their CHECK constraints match the Python vocabulary.
- **Compatibility policy:** existing response fields are never removed or renamed. New data is added as optional fields (for example `project_workspace` on runs). A breaking change requires a new route or a versioned schema (`amc-workspace/v2`, `amc-project-os/v1`).
- **Rollback:** the migration only creates new tables, so rolling back the application leaves them unused and harmless. Dropping them is a deliberate, separate operation.

## Reproducibility

`ReproducibilityRecord` records:

- source hashes and prompt hashes;
- the schema version, provider, model and seed;
- the generation-config hash and tool-contract version;
- the environment signature and execution-args hash;
- input refs and the output hash;
- the **real guarantee**: `BYTE_IDENTICAL`, `DETERMINISTIC_PIPELINE`, `SEEDED_BEST_EFFORT` or `NON_DETERMINISTIC`.

FreeVideoForge runs are `SEEDED_BEST_EFFORT` when seeds are recorded. Nothing claims byte-identical output from a nondeterministic provider.

## Reliability contracts

`GET /project-os/status` reports `reliability_contracts()`. Numeric objectives (availability, p95/p99 latency, scheduler delay, queue age, publication delay, recovery time) exist only when an operator sets `AMC_SLO_<SERVICE>_<METRIC>` after measuring a baseline. Until then they read `GAP_NO_BASELINE`, the same rule as [`production-slo-contract.md`](production-slo-contract.md).

The mechanisms report the constants their code enforces:

| Mechanism | Status |
| --- | --- |
| Bounded retry (≤ 3 outbox attempts) | IMPLEMENTED |
| Dead letter (FAILED outbox and jobs are kept) | IMPLEMENTED |
| Duplicate-delivery prevention | IMPLEMENTED |
| Readback reconciliation | IMPLEMENTED |
| Object reconciliation | IMPLEMENTED |
| Resource limits | IMPLEMENTED |
| Circuit breaker | NOT_IMPLEMENTED (no live provider to break against) |
| Backups | EXTERNAL_ACTIVATION_REQUIRED |
| Restore validation, RTO, RPO | GAP_NO_BASELINE |

## Known limits

- `DatabaseReliabilityStore.state` reads whole trust-kernel tables. Each scheduler delivery enqueues through it, so delivery throughput degrades as those tables grow. This is a pre-existing full-scan pattern, and it is also why local runs against a large `amc_local.db` are slow.
- The scheduler has an API trigger (`POST /projects/{id}/scheduler/tick`, server time only) and a function (`run_scheduler_tick`). `runtime/worker.py --scheduler` (or `infra/run/amc-worker.sh`) runs it continuously. No always-on worker or cron is deployed. Deploying one is an activation step (see `production-activation.md`).
