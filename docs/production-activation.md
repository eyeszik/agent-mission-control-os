# Production Activation Runbook

This runbook converts the merged Agent Mission Control production foundation into an externally reachable, authenticated deployment without weakening the existing trust boundary.

## Activation invariant

Production is **ACTIVE** only when every gate below passes on the exact deployed revision. Until then the correct state is `PRODUCTION_ACTIVATION_BLOCKED`.

## 1. Required external resources

Create these in the intended team/account rather than reusing unrelated existing projects:

- `agent-mission-control-web` — a Vercel project with repository root directory `apps/web`
- `agent-mission-control-api` — one always-on container host with one persistent volume mounted at `/data`, running the image built from the root `Dockerfile`

The API cannot run as a Vercel function. A run executes inside its request and can outlast a function time limit, and files need a disk that survives a restart and is shared with the worker. The image runs the API and the worker together (`infra/run/amc-container.sh all`); if either process stops, the container stops with an error, so set the host to restart it. Run one instance: the volume is local to its host.

The page-build sandbox needs Linux user namespaces. A host that runs the image as a virtual machine normally allows them; many container hosts do not. If they are missing, website builds are refused and everything else still works. Check on the host with `python -c "from services.langgraph.agency.ucpo.sandbox import probe_isolation; print(probe_isolation())"`.

Build with `docker build --build-arg AMC_BUILD_COMMIT_SHA=$(git rev-parse HEAD) -t amc-api .`. CI job "Production image (build + smoke)" builds the same file and starts it against PostgreSQL 17 on every pull request.

Record the generated project IDs and deployment URLs in the deployment system, not in source code unless the values are explicitly non-secret configuration.

Do not run an unscoped deploy command before this binding is verified.

## 2. Backend production environment

The image already sets the production modes, the listen address (`AMC_API_HOST=0.0.0.0`) and the storage paths under `/data`. Set these values in the backend deployment environment; the modes are repeated so a host-level override is noticed:

```text
AMC_ENV=production
AMC_AUTH_MODE=supabase
AMC_DATABASE_BACKEND=postgres
DATABASE_URL=<deployment secret>
SUPABASE_URL=<Supabase project URL>
SUPABASE_PUBLISHABLE_KEY=<publishable key>
AMC_CORS_ALLOWED_ORIGINS=<exact frontend production origin>
AMC_PUBLICATION_MODE=disabled
AMC_PAID_MEDIA_MODE=disabled
OPENAI_API_KEY=<optional model-provider secret>
# Or another provider (docs/amc-i03-model-profiles.md), e.g.
# AMC_LLM_PROVIDER=gemini, GEMINI_API_KEY=<secret>, AMC_GEMINI_MODEL=<model id>
AMC_OPENAI_MODEL=<reviewed model identifier>
```

`DATABASE_URL` and provider credentials are secrets. Do not commit them. Prefer the Supabase connection endpoint appropriate for the selected runtime and verify that it supports the synchronous psycopg/LangGraph checkpoint workload before production traffic.

Production startup must fail if:

- auth mode is not `supabase`
- database backend is not `postgres`
- required Supabase/database configuration is missing
- any `AMC_CORS_ALLOWED_ORIGINS` entry is malformed: the wildcard `*`, a non-`http(s)` scheme, embedded credentials, a path/query string/fragment, a loopback host (`localhost`/`127.0.0.1`/`::1`/`0.0.0.0`), or a duplicate after normalization
- publication is configured live without an installed adapter
- paid-media execution is enabled without an installed adapter

## 3. Frontend production environment

Set:

```text
NEXT_PUBLIC_AUTH_MODE=supabase
NEXT_PUBLIC_SUPABASE_URL=<Supabase project URL>
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<publishable key>
NEXT_PUBLIC_API_BASE_URL=<exact backend production origin>
```

Only publishable browser configuration belongs in `NEXT_PUBLIC_*`. Never place database passwords, service-role keys, model-provider secrets, or other privileged credentials in a `NEXT_PUBLIC_*` variable.

## 4. First production identity

`AUTH_USER_REQUIRED`

Create the first operator through the supported Supabase Auth signup/admin flow. Do **not** insert directly into `auth.users`.

After email verification or other configured identity verification, obtain the provider-issued Auth user UUID.

Do the same for a second person. In production nobody can approve a run they started, so one person alone cannot deliver anything.

Then create the tenant and both memberships with the reviewed script. It refuses unknown or unconfirmed users and the same person twice, never changes an existing membership, and repeats safely:

```bash
psql -X "$DSN" -v tenant_id=tenant_1 -v tenant_name='<agency name>' \
  -v owner_id=<owner Auth UUID> -v reviewer_id=<reviewer Auth UUID> -f supabase/bootstrap/first_tenant.sql
```

Both people may use every project of this tenant and no other tenant. The owner creates the first project in the app.

To add or change one membership later, use an administrator-controlled database operation equivalent to:

```sql
insert into amc.tenant_memberships (
    tenant_id,
    user_id,
    role,
    allowed_project_ids,
    active
)
values (
    'tenant_1',
    '<SUPABASE_AUTH_USER_UUID>',
    'owner',
    array['proj_1']::text[],
    true
)
on conflict (tenant_id, user_id)
do update set
    role = excluded.role,
    allowed_project_ids = excluded.allowed_project_ids,
    active = true,
    updated_at = now();
```

Before granting membership, independently verify the UUID belongs to the intended operator. Never auto-enroll arbitrary public signups into `tenant_1`.

## 5. Deployment order

1. Verify the Supabase project is healthy.
2. Apply the migrations by the [migration playbook](migrations/production-migration-playbook.md); its §0e covers a first launch on an empty database.
3. Create the backend host and its volume.
4. Inject backend configuration/secrets.
5. Deploy the backend image.
6. Request `/health` to verify the process is alive, then `/ready` to verify the production capability state. `/ready` also refuses a database that is missing any migration of this release.
7. Create/bind the frontend Vercel project.
8. Inject frontend public configuration.
9. Deploy frontend.
10. Create/verify the owner's and the reviewer's Supabase Auth users.
11. Create the tenant and both memberships (§4). The owner then creates the first project in the app.
12. Run the authenticated smoke suite below.
13. Only after all gates pass, mark the environment ACTIVE.

## 6. Unauthenticated smoke gates

Backend `/health` is pure liveness -- it must return `200` with no configuration check:

```text
status=ok
service=agent-mission-control-api
```

Backend `/ready` performs the real production capability check and must return `200` with a body consistent with:

```text
ready=true
environment=production
auth_mode=supabase
database_backend=postgres
analytics_source=amc_first_party
publication_mode=disabled
paid_media_mode=disabled
errors=[]
```

If `/ready` returns `503`, its `errors` array names each failing check (always a human-readable, secret-free string) -- do not proceed to step 7 until it is empty.

Backend `/version` should return the deployed `version` and, when the deployment platform injects it, a `commit_sha` -- use this to confirm the intended revision is actually serving traffic before running the authenticated smoke suite.

A protected API request without a bearer token must be rejected. A request with an invalid/expired token must also be rejected.

## 7. Authenticated production smoke gates

Sign in as the explicitly provisioned operator and verify:

1. `/operations/capabilities` returns the authenticated tenant and reports:
   - publication live = false
   - publication dry-run = true
   - paid-media live spend = false
   - authorization ledger = true
   - analytics source = `amc_first_party`
2. Cross-tenant/project substitution is denied.
3. Creating an agency run for the first project with a unique `Idempotency-Key` returns `201` and reaches `needs_approval`.
4. Repeating the same request with the same idempotency key replays the canonical response rather than executing again.
5. If no model-provider key exists, the run is explicitly degraded and delivery remains blocked.
6. A pending approval is visible only inside the authenticated tenant scope.
7. The person who started the run cannot approve it. The reviewer rejecting it produces a terminal `rejected` run.
8. First-party analytics contains lifecycle events for creation, HITL, decision, and rejection.
9. Publication preview creates only a blocked/dry-run audit record; it must not publish externally.
10. Spend authorization creates only a pending authorization record; it must not execute spend.
11. SSE replay resumes from a cursor/`Last-Event-ID` without duplicate or cross-tenant events.

## 8. Provider-success smoke gate

Only after the model-provider secret is installed, create a non-degraded test run and verify:

- generation provenance reports a real provider/model and `PROVIDER_SUCCESS`
- QA does not contain a degradation release block
- an explicit human approval is required
- resume transitions atomically from `needs_approval` to `delivering` to `completed`
- lifecycle analytics records delivery start/completion
- no publication or paid-media execution occurs unless separately enabled by a reviewed adapter

## 9. Observability checks

After the smoke run, verify:

- run records persisted in Postgres
- LangGraph checkpoints persisted in Postgres
- event sequences are monotonic per run
- analytics events use `amc_first_party`
- approval reviewer is derived from the authenticated principal
- idempotency replay is deterministic
- logs contain no raw access tokens, database credentials, model-provider secrets, or unsanitized sensitive campaign input

## 10. Rollback / failure recovery

If any activation gate fails:

1. Do not enable publication or spend.
2. Mark the deployment non-production/blocked.
3. Preserve logs and deployment revision identifiers.
4. Redeploy the last verified API image, or roll the Vercel web deployment back to its last verified revision, whichever is affected. After a schema change, start the older image against a copy first: its `/ready` refuses a schema in which a later migration redefined a constraint it checks.
5. Disable the affected AMC membership if identity scope is uncertain.
6. Rotate any credential suspected of exposure.
7. Repair the defect through a PR and rerun the complete CI + authenticated production smoke sequence.

## 11. External-action activation remains separate

Live campaign publishing and paid-media spend are not part of baseline production activation. Each provider must receive a separate implementation/review phase covering:

- provider OAuth/service identity
- least-privilege scopes
- token rotation
- idempotency and retry semantics
- rate limiting
- approval policy
- campaign/account allowlists
- budget ceilings
- audit logging
- reconciliation with provider-side state
- dry-run/sandbox validation
- kill switch
- incident rollback

No adapter may change `AMC_PUBLICATION_MODE` or `AMC_PAID_MEDIA_MODE` to live until these controls have executable tests and a reviewed release gate.

## 12. Project OS activation items

Baseline activation (§1–§10) covers the Project OS schema: apply `supabase/migrations/20261001_amc_project_os_v1.sql` with the other migrations. The following are **separate** activation steps, each EXTERNAL_ACTIVATION_REQUIRED:

- **Object storage.** Production defaults to `AMC_OBJECT_STORAGE_BACKEND=local`, which is only durable on a persistent volume: the image writes to `/data`. `r2` is rejected by production configuration until a reviewed R2 adapter with contract tests replaces the fail-closed `R2StorageAdapter`.
- **Scheduler worker.** The production image runs it beside the API. Elsewhere, run `infra/run/amc-worker.sh` (`python -m services.langgraph.runtime.worker --scheduler`) under a supervisor with a restart policy, on the same database as the API. A cron calling `POST /projects/{id}/scheduler/tick` with a service principal also works. The worker delivers through the outbox to the configured publication mode, which stays `disabled` or `dry_run` until a reviewed provider exists. Not deployed.
- **Publication providers.** Per channel, follow `docs/publishing-providers.md` and §11.
- **Video rendering.** The production image includes Pillow and FFmpeg. On another render host, install both (with ffprobe) and set `AMC_VIDEO_INGEST_ROOT` to the directory FreeVideoForge writes into.
- **Knowledge fetching.** No fetch adapter exists; sources are submitted as already-fetched text.
- **SLO objectives.** Set `AMC_SLO_<SERVICE>_<METRIC>` only after measuring baselines (`GET /project-os/status` reports `GAP_NO_BASELINE` until then).

