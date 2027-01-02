# CHANGELOG.md

## Unreleased

- The project's file list and its search cover every file, not only the 200 newest. In a large project the Projects page no longer forgets a saved plan, research findings or brand inputs and then refuse to save them again, and the page picker for task checks shows older pages.
- Website Production and the foundry file list: older sites and files no longer disappear from a project with more than 200 newer artifacts.
- The refine pipeline's `graph` lists the other places that still make a call a fix took out, so the same fault is not left in them (`docs/amcos-refine-pipeline.md`).
- Visual notes: notes, checks and artworks no longer disappear from a project with more than 200 newer artifacts, and the page loads with fewer repeated reads.
- Visual notes: a version has one review per note even when its place is marked again, replacing only the picture ends a waiting review, and an alternative keeps its parent when a newer version is saved while it is drawn.
- The Visual Compiler can build FREQUENCY, a poster made from an editable recipe: change one parameter, compare alternatives, trace parts to the brief, rebuild it independently and download a verified package (`docs/avic.md`, "Constructions").
- New FREQUENCY posters draw their two small text lines as shapes, so they look the same on every machine and need no font. Saved posters stay as they were until the brief is compiled again.
- Page previews are drawn on the CPU, so the same drawing always gives the same preview; edge pixels of new previews differ slightly from older ones. A rebuild that cannot run no longer replaces a verified one.
- Visual Compiler fixes: another style can no longer take the name of a recipe-built asset and make it unreadable; recovery also restores the requirement mapping and the recipe named in the history; a rebuild that times out keeps the verified result; only numbers that count cycles limit the cycles.
- The refine pipeline runs browser-backed controls against the old code, checks the tests behind modules that import a change, and names the ones it leaves out (`docs/amcos-refine-pipeline.md`).
- The API deploys as a container image that also runs the worker (`Dockerfile`); its unusable Vercel manifest is removed.
- `/ready` returns 503 when the PostgreSQL schema is missing a migration of the release.
- `scripts/first_launch.py` and `supabase/bootstrap/first_tenant.sql` cover the first launch on an empty database.

## 1.1.0 — Production foundation: durable execution, artifacts, observability (2026-11-04)

### Added
- Durable execution: `persistence/jobs.py` (atomic claim fencing, leases with heartbeat renewal, retry budget with dead-lettering, cancellation, lease-expiry recovery), `runtime/worker.py` worker process + optional in-process poller, shared `runtime/execution.py` core; `AMC_EXECUTION_MODE=background` required in production.
- Content-addressed artifact storage (`persistence/artifacts.py` + `/agency/artifacts` API): sha256 objects per tenant, immutable version records, tombstoning, tenant isolation, read-back integrity verification, fail-closed Cloudflare R2 adapter (UNVERIFIED until credentials).
- Postgres connection pooling (opt-in, `AMC_DB_POOL_MAX`, `psycopg_pool`).
- Structured JSON logging + request-id access log middleware; `/health` now reports `execution_mode`, `artifact_backend`, `deployed_revision`, pool stats.
- Supabase migration `20261104_amc_durable_execution_v1_jobs_artifacts.sql` (jobs + artifact tables); SQLite ledger v6/v7 mirrors.
- OpenAPI contract extended (artifacts CRUD, execution modes, health fields); production-readiness verifier and integrity manifest (71 files) extended.
- Docs: generated capability inventory (`docs/system_inventory.generated.md`), capability gap register (`docs/capability_gap_register.md`), operations runbook (`docs/operations-runbook.md`).

### Tested
- 100 backend pytest tests passing including 10 new durable-execution tests (crash recovery, no duplicate committed effects) and 3 new artifact-storage tests (tamper detection, cross-tenant isolation).
- Frontend/shared suites and typechecks unchanged and green; all five repository verifiers green.

## 1.0.0 — Repo-ready artifact bundle

### Added
- Added complete deterministic agent operating spec artifact files.
- Added Codex implementation prompt.
- Added Codex phase plan.
- Added Codex file handoff matrix.
- Added GitHub setup guide.
- Added repo bootstrap command script.
- Added `.codex/config.toml` starter config.
- Added GitHub pull request template.

### Decision
- Bundle is complete as an architecture/specification package.
- Bundle is not production-release approved.
- Repository audit is required before implementation.
- Cloudflare binding verification is required before edge deployment.
- Provider/tool contract verification is required before production adapters.

### Open Flags
- FLAG-REPO-NOT-PROVIDED
- FLAG-VERSIONS-NULL-UNTIL-REPO-AUDIT
- FLAG-CLOUDFLARE-BINDINGS-UNVERIFIED
- FLAG-OBSERVABILITY-ADAPTERS-UNVERIFIED
- FLAG-MCP-TRANSPORTS-UNVERIFIED
- FLAG-SEC-DISSENT-BLOCKS-PRODUCTION
- FLAG-RUNTIME-SCHEMA-VALIDATION-NOT-EXECUTED
