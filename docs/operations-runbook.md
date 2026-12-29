# Agent Mission Control — Production Operations Runbook

> Audience: on-call operator. Last validated against the repository tests on
> 2026-11-04 (100 backend tests + 5 verifiers green). Anything untested in a
> live environment is labeled as a procedure to execute, not a verified fact.

## 1. Runtime environment variables (project contract)

Base contract lives in `/env` example files; authoritative list:

| Variable | Required | Meaning |
|---|---|---|
| `AMC_ENV` | prod: `production` | selects fail-closed config enforcement |
| `AMC_AUTH_MODE` | prod: `supabase` | `local` (dev, loopback only), `supabase`, `disabled` |
| `AMC_DATABASE_BACKEND` | prod: `postgres` | `sqlite` (local/CI), `postgres` |
| `DATABASE_URL` | yes for postgres | Postgres (Supabase) pooler DSN |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` | yes for supabase auth | Supabase project coordinates |
| `AMC_CORS_ALLOWED_ORIGINS` | prod: canonical origins | comma list; loopback/`*` rejected in production |
| `AMC_EXECUTION_MODE` | prod: `background` | `inline` (request-lifetime execution), `background` (durable jobs) |
| `AMC_JOB_MAX_ATTEMPTS` | optional | retry budget per job (default 3, max 20) |
| `AMC_JOB_LEASE_SECONDS` | optional | worker lease duration (default 900) |
| `AMC_WORKER_INPROCESS` | optional | `1` runs worker threads inside the API (single-node only) |
| `AMC_DB_POOL_MIN`/`AMC_DB_POOL_MAX`/`AMC_DB_POOL_TIMEOUT` | optional | psycopg_pool sizing (max > 0 enables pooling) |
| `AMC_ARTIFACT_BACKEND` | optional (`local` default) | `local` or `r2` |
| `AMC_ARTIFACT_ROOT` | for local | persistent volume path for artifact bytes |
| `R2_ACCOUNT_ID/R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY/R2_BUCKET` | for r2 | Cloudflare R2 credentials |
| `AMC_LOG_FORMAT`, `AMC_LOG_LEVEL` | optional | `json` for structured logs |
| `AMC_DEPLOYED_REVISION` | optional | git revision surfaced by `/health` for deploy verification |
| `OPENAI_API_KEY` | for real generation | unset ⇒ runs degrade (release-blocked) by design |
| `AMC_PUBLICATION_MODE`, `AMC_PAID_MEDIA_MODE` | keep `disabled` | live modes fail closed until provider adapters exist |

## 2. Start / verify

**Production (one container, API and worker together):** build the root `Dockerfile` and mount a volume at `/data`.
```bash
docker build --build-arg AMC_BUILD_COMMIT_SHA=$(git rev-parse HEAD) -t amc-api .
python scripts/container_smoke.py --image amc-api     # local proof on a throwaway database
```
`/ready` must return 200 before traffic; it also refuses a database that is missing a migration. Record `/version`
`commit_sha` in the deploy evidence. The container stops when either process stops, so the host must restart it.
SIGTERM stops both; give the host at least 30 seconds before it kills the container.

**Worker as its own process:** only on the same host and volume as the API while storage is local.
```bash
python -m services.langgraph.runtime.worker --poll-interval 2
```
(Add `--once` to drain and exit; use a supervisor/restart policy. Workers
recover correctness after abrupt termination via lease expiry — see §5.)

**Worker with the project scheduler (calendar, refresh and journey jobs, and closing lapsed actions):**
```bash
infra/run/amc-worker.sh                      # agency jobs + scheduler pass every 30 s
infra/run/amc-worker.sh --once               # one drain and one scheduler pass, then exit
```
The scheduler is off unless `--scheduler` is given (the script gives it); `--scheduler-interval` sets the pace.
Each pass also closes actions whose permission ran out, in every tenant, and prints `expired_actions` when it closed any.
Each worker handles one job at a time: run more processes for more throughput. SIGTERM stops it after the work
in hand. After a crash, start it again: abandoned jobs are taken over once `AMC_JOB_LEASE_SECONDS` has passed.
`FAILED` jobs with `RETRIES_EXHAUSTED:EFFECT_UNCERTAIN` or `:COMMITTED_WITHOUT_RECEIPT` need a person to check the
provider; nothing resends them. Publication mode and approvals apply unchanged.

**Cancel one job (operator, same database credentials as the worker):**
```bash
python -m services.langgraph.runtime.worker --cancel job_<id>
```
It prints one JSON line and exits 0 only on `"outcome": "CANCELLED"`.
- **From `queued`:** no worker ever runs the job.
- **From `running`:** the lease holder's result is refused by the claim-token fence. Work it already did is **not** rolled back (`completed_effects_rolled_back: false`).
- **Already terminal:** `NOT_CANCELLABLE`, and the job is unchanged.
- **Unknown id:** `NOT_FOUND`.

**Frontend:** `next start` behind TLS; `NEXT_PUBLIC_API_BASE_URL` must point at the
API host, `NEXT_PUBLIC_*_SUPABASE_*` at the same Supabase project as the backend.

## 3. Deployment (procedure — unverified until owner executes)

1. CI must be green on the exact commit (`gh run list --branch master`).
2. Apply the Supabase migration ledger in filename order (apply #4 once #2 in
   the gap register is unblocked): v1 → v2 → agency kernel → jobs/artifacts.
3. Deploy the API, then the worker, then set frontend env to the API origin.
4. Smoke test: sign in → create run (degraded) → approve → resume → artifact
   upload → SSE `/runs/{id}/events?follow=true` shows node events.
5. Record: deploy URL, commit, `/health` snapshot, smoke result — deploy is
   not "done" without this evidence.

## 4. Rollback

- Frontend: redeploy previous immutable Vercel deployment (dashboard).
- API and worker: redeploy the previous image.
- Schema: **forward-only policy.** Migrations are additive (`create if not exists`);
  emergency use: restore from backup (§6) instead of downward DDL.
- Execution mode fallback: `AMC_EXECUTION_MODE=inline` only for emergency,
  single-instance maintenance windows; configuration still passes production
  validation but durability is reduced while inline (documented risk, never
  disable auth or weaken guards).

## 5. Worker recovery & duplicate protection (procedure — unit-tested)

 Guarantees (all maintained by design and covered by `test_durable_execution.py`):
- Job claim is a compare-and-swap; two workers can never hold one job.
- `fail_job` requeues until `AMC_JOB_MAX_ATTEMPTS`, then dead-letters; a
  dead-lettered job stops being picked automatically.
- complete/fail are fenced by the claim token: zombies that lost their leases
  cannot finish someone else's job.
- If a worker dies mid-run: lease expires → `expire_stale_leases()` requeues →
  a fresh claim resumes run execution from the persisted checkpointer.

Procedure:
1. `GET /operations/capabilities` (auth) — service surface alive.
2. Inspect jobs: `select job_id, kind, status, attempt_count, error from amc.amc_jobs order by queued_at desc limit 20;`
3. Stuck `running` rows older than the lease: they self-recover on the next
   worker poll; to force it, run `select service.expire...` is not required —
   simply restart a worker.
4. Dead-letter triage: fix the root cause, then set
   `update amc.amc_jobs set status='queued', attempt_count=0 where job_id='...'`
   — a conscious operator action, never automatic.

## 6. Backup / restore (procedure — needs live database)

- Supabase managed backups: verify daily snapshot exists; set retention per plan.
- Logical dump: `pg_dump --schema=amc --data-only --format=c` at least daily,
  off-cluster storage, 30-day retention.
- Restore drill (quarterly): restore dump into scratch DB; `ping_database()` on a
  scratch app boot; verify a known `run_id` + its events + one artifact row.
  Record the drill result in CHANGELOG.

## 7. Secret rotation

1. Supabase publishable key: rotate in dashboard → update both processes at
   next restart (frontend env values too).
2. `DATABASE_URL` password: update DB password → deploy env change → rolling
   restart API/worker (pool caps stall but drain; workers retry via job queue).
3. `OPENAI_API_KEY`/provider keys: rotate in provider; update secret store.
4. Sessions live in sessionStorage client-side and are short-lived by policy —
   no server-side token store to scrub; users re-login on next navigation.

## 8. Alerts worth wiring (requires alert receiver — deferred work)

- `/ready` not 200 ⇒ page.
- `amc.amc_jobs` dead_letter count > 0 in 5 minutes ⇒ investigate.
- p95 `/agency/runs` latency + 5xx rate via access logs (`amc.request`).
- Artifact integrity failures (`ArtifactIntegrityError`) ⇒ treat as data-loss
  incident, check storage backend volume/credentials.

## 9. Operational domains: owners, the recovery view and the migration manifest

Each operational concern has one owner in this repository. Use the owner; do not add a parallel engine. "Local" means proven by tests on SQLite and PostgreSQL 16; nothing here was exercised against production.

| Domain | Owner (where it lives) | What is proven locally | Not proven / not active |
| --- | --- | --- | --- |
| Database lifecycle and migrations | `scripts/db_migrations.py` (`detect`, `manifest`, `verify-manifest`, `apply`, `rollback`, `backfill`); [production migration playbook](migrations/production-migration-playbook.md) | Read-only detection, approval-bound manifest, scratch rehearsal with rollback round trip, invalidation on any change | No production migration has been run through it; backups are declared, not verified by the tool |
| Engineering execution | `agency/engineering/` (handoff contract, sandbox policy), CI and the verifier gates | Handoff schema, gates, CI matrix | No autonomous execution outside the sandbox |
| Infrastructure preparation | `app/config.py` (`production_config_errors`), `/ready`, `scripts/verify_production_readiness.py`, [production activation](production-activation.md) | Fail-closed config and readiness checks | No hosting is provisioned (no deployment target exists) |
| Recovery (jobs, durable runs, intents, approvals) | Worker lease reclaim (`runtime/worker.py`), the durable run FSM (`agency/durable/fsm.py`, `persistence/durable_runs.py`), intent reconciliation, `GET /operations/recovery` | Interrupted-lease reclaim, `RECONCILING` re-entry, unknown outcomes kept `UNCONFIRMED` | Recoverability of a real outage is unverified |
| Security and incidents | `security/auth.py`, tenant RLS (off by default), the action plane's uncertainty debt and freeze (`agency/actions/`), the repair engine (`agency/frre/`, inactive) | Authorization, tenant isolation, route-security sweeps | No incident tooling is wired to an alert receiver (§8) |
| Performance and observability | First-party analytics events, `/version`, the [SLO contract](production-slo-contract.md), `docs/benchmarks/` | Benchmarks recorded in `docs/benchmarks/` | No production latency or error data exists |
| Release preparation | Release guards (`agency/kernel/lifecycle.py`), delivery contracts (`agency/delivery/`), `scripts/collect_release_evidence.py` | Release is blocked without approval and evidence | Deployment is outside this repository |

### Recovery view

`GET /operations/recovery` (optionally `?project_id=`) lists, for the caller's tenant and only the projects the caller can access, what needs recovery attention. It only reads. Each signal carries the owner's next step:

| Signal | Source | Next step (by its owner) |
| --- | --- | --- |
| `interrupted_jobs` | `amc_jobs` running with an expired lease | The worker re-claims it on its next poll. Check that a worker is running. |
| `dead_letter_jobs` | `amc_jobs` dead-lettered | Fix the recorded error before enqueuing a new job. |
| `interrupted_durable_jobs` | `durable_jobs` in flight with an expired lease | Claimable only into `RECONCILING`. |
| `stuck_durable_jobs` | `durable_jobs` blocked, dead-lettered or inconclusive | Resolve the recorded reason. |
| `unconfirmed_intents` | `durable_intents` `UNCONFIRMED` | Reconcile against a provider receipt before any retry. Never assume it failed. |
| `failed_outbox` | `outbox_messages` `FAILED` | Inspect, then redeliver deliberately. |
| `pending_approvals` | `approvals` pending | Decide on `/approvals/{approval_id}/decide`. |
| `unresolved_actions` | Action plane requests in an unresolved state | Work them in `GET /actions/recovery`. |

`evidence` is always `OBSERVED_STATE_ONLY`. A listed item needs attention; an empty list does not prove that every past failure was recovered, only that none is in one of these states now.

### Pre-migration routine

1. Take the backup and record its id (playbook §0c).
2. Run `db_migrations.py manifest`. It must report `READY_FOR_APPROVAL_REVIEW`.
3. Get approval for that `manifest_sha256`.
4. Immediately before applying, run `verify-manifest --approved-sha256`. It must report `CURRENT`.
5. Apply under the separate production approval.
6. If the apply is interrupted, do not retry. Run `detect` again and build a new manifest.
