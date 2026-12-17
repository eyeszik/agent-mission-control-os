# AMC doctor

`scripts/amc_doctor.py` answers three questions that otherwise take an engineer an hour each:

1. **Is this checkout able to run the system, and if not, why?** (`run`)
2. **Is this failing log a known problem, and what fixes it?** (`explain`)
3. **Is a CI step's `timeout-minutes` still a bound on hangs, or has ordinary runtime grown into it?** (`budget`)

It encodes failures that were actually diagnosed in this repository, so the second occurrence of each costs seconds.

```bash
make doctor                                   # same as: python scripts/amc_doctor.py run
python scripts/amc_doctor.py run --apply      # also run LOCAL_SAFE fixes, then re-probe
python scripts/amc_doctor.py run --backend http://127.0.0.1:8000 --frontend http://127.0.0.1:3000/mission-control
python scripts/amc_doctor.py run --only sandbox.ffmpeg          # one check and its prerequisites
python scripts/amc_doctor.py run --json --out reports/          # amc-doctor/v1 JSON + Markdown
python scripts/amc_doctor.py run --baseline reports/amc-doctor.json   # what changed since then
python scripts/amc_doctor.py explain ci.log   # or: gh run view <id> --log-failed | ... explain -
python scripts/amc_doctor.py budget --job "Backend on PostgreSQL" \
    --step "Run backend tests against PostgreSQL" --from-gh 15
```

| Command | Exit 0 | Exit 1 | Exit 2 | Exit 3 |
|---|---|---|---|---|
| `run` | READY | DEGRADED | BLOCKED | the report failed its own validation, or deps missing |
| `explain` | a root cause matched | nothing matched (UNKNOWN) | | |
| `budget` | OK | AT_RISK or NO_DATA | EXCEEDED | |

## Pipeline

`INGEST → GRAPH → RETRIEVE/REASON → MUTATE → VALIDATE → COMPILE`, one module per stage under `scripts/doctor/`.

| Stage | Module | What it does | What it never does |
|---|---|---|---|
| INGEST | `probes.py` | Collects facts where the code runs: toolchain versions against `package.json` engines and `packageManager`, `node_modules`, `@amc/shared` dist, a real Chromium launch from `apps/web`, git history depth, FFmpeg on the host **and inside the UCPO sandbox**, the database (`ping_database()` or a read-only SQLite open), the `amc` schema sentinel, the provider credential (presence only), the integrity manifest, and optionally `/health`, `/ready` and the frontend. | Write to the repository, database or network (beyond loopback GETs you asked for); read a secret's value. |
| GRAPH | `graph.py` | Orders checks with Kahn's algorithm, with ties broken by declaration order so output is stable. Rejects duplicates, unknown dependencies and cycles. A check whose prerequisite did not PASS is `BLOCKED` with `waiting on: …`, and its probe is not run. A probe that raises becomes `FAIL`/`UNKNOWN`. | Treat `NOT_RUN` or `BLOCKED` as a pass. |
| RETRIEVE/REASON | `knowledge.py` | Matches evidence against a closed table of signatures, each with a classification and a remediation. Specific signatures shadow generic fallbacks. A FAIL nothing explains is `UNKNOWN`, never `NONE`. A probe's own classification (e.g. `EXPECTED_DEGRADED`) wins. | Guess. |
| MUTATE | `pipeline.plan/apply` | Plans one remediation per root cause, deduplicated. With `--apply`, runs only `LOCAL_SAFE` remediations, which are fixed argv tuples (no shell) from the table. It stops a remediation at its first non-zero exit, then **re-ingests** so the report shows the state after the fix. | Run `NEEDS_APPROVAL` or `REPOSITORY_CHANGE` remediations; interpolate evidence into a command. |
| VALIDATE | `pipeline.validate` | Checks the invariants below. A violation raises `ReportInvalid` and nothing is emitted. | Emit an inconsistent report. |
| COMPILE | `pipeline.compile_report`, `render_markdown` | Derives the verdict and a sha256 digest of the canonical report (minus the timestamp, so equal states give equal digests). Emits JSON and Markdown, plus drift against a baseline. | |

### MUTATE in detail

Remediation kinds:

- **`LOCAL_SAFE`** is idempotent, touches only the checkout or user caches, and is reversible by deleting what it created. Examples are `pnpm install --frozen-lockfile`, building `@amc/shared`, `playwright install chromium` and `git fetch --unshallow origin`. These are the only ones `--apply` runs.
- **`NEEDS_APPROVAL`** affects shared state or secrets: starting PostgreSQL, applying migrations (disposable databases only), reinstalling a host library, or saving a provider network secret. It is printed, never run.
- **`REPOSITORY_CHANGE`** is a code fix that must go through review. Examples are the sandbox `/etc/alternatives` bind, regenerating `manifest.json` after a deliberate edit, raising a CI timeout, or merging the base branch. It is printed, never run.

Lockfiles and dependency versions are never changed: `pnpm install` is `--frozen-lockfile`.

### VALIDATE invariants

1. A `PASS` check has every dependency `PASS`.
2. A `BLOCKED` check has at least one dependency that did not pass.
3. A `FAIL` check carries a classification (`NONE` is refused).
4. Only `LOCAL_SAFE` remediations can be marked `applied`.
5. The verdict equals `derive_verdict(checks)`. Any required FAIL gives BLOCKED. Any FAIL, or a required check that is not PASS, gives DEGRADED. Otherwise the verdict is READY.
6. The digest matches the content.
7. No secret material survives. Values of secret-named environment variables (8+ characters; `*_FILE`/`*_PATH`/`*_DIR` and `GIT_CONFIG_KEY_n` excluded), URL credentials, and `sk-`/`AIza`/`gh?_`/`xox?-`/bearer tokens are masked in evidence and facts. The whole report is then re-scanned.

## Schema (`amc-doctor/v1`, locked)

Every model forbids unknown fields and is frozen (`scripts/doctor/schema.py`).

```text
Report        schema_id="amc-doctor/v1", generated_at, repository{head,branch,shallow},
              order[check_id], checks[CheckResult], remediations[Remediation], drift[DriftEntry],
              verdict READY|DEGRADED|BLOCKED, digest sha256
CheckResult   id, title, required, depends_on[], status PASS|FAIL|NOT_RUN|BLOCKED,
              classification NONE|ENVIRONMENTAL|REPOSITORY_DEFECT|EXPECTED_DEGRADED|UNKNOWN,
              evidence (redacted, last 1200 chars), root_causes[RootCause], facts{str:str}
RootCause     id, summary, classification, remediation_id
Remediation   id, check_id, kind LOCAL_SAFE|NEEDS_APPROVAL|REPOSITORY_CHANGE, description,
              commands[[argv]], applied, exit_codes[]
DriftEntry    check_id, before, after
BudgetFinding job, step, cap_minutes, samples, max_success_minutes, p50_success_minutes,
              timed_out_runs[], headroom_ratio, verdict OK|AT_RISK|EXCEEDED|NO_DATA,
              recommended_cap_minutes
```

## Checks

The required checks decide BLOCKED. The optional ones can only degrade.

| Check | Required | Depends on |
|---|---|---|
| `toolchain.node`, `toolchain.pnpm`, `toolchain.python` | yes | |
| `deps.node_modules` | yes | node, pnpm |
| `build.shared_dist` | yes | node_modules |
| `integrity.manifest` | yes | python |
| `db.ping` | yes | python |
| `db.migrations` | no (PostgreSQL only) | db.ping |
| `browser.pinned_chromium` | no | node_modules |
| `git.history` | no | |
| `media.ffmpeg_host` | no | |
| `sandbox.isolation` | no | node_modules |
| `sandbox.ffmpeg` | no | ffmpeg_host, isolation |
| `provider.credential` | no | |
| `live.backend`, `live.frontend` | no (only with the URL flags) | |

## Known root causes

Each one was seen in this repository and is tested against the real evidence string in `services/langgraph/tests/test_amc_doctor.py`.

| Id | Class | Evidence | Fix |
|---|---|---|---|
| `SANDBOX_ALTERNATIVES_MOUNT` | repository defect | `libblas.so.3: cannot open shared object file` from ffmpeg inside the sandbox; the host ffmpeg works | bind `/etc/alternatives` read-only in `ucpo/sandbox.py` |
| `PLAYWRIGHT_REVISION_MISSING` | environmental | `Executable doesn't exist at …chromium…` | `playwright install chromium` (LOCAL_SAFE) |
| `SHALLOW_CLONE` | environmental | `is-shallow-repository: true`; migration round-trip baseline missing | `git fetch --unshallow origin` (LOCAL_SAFE) |
| `MIGRATIONS_NOT_APPLIED` | environmental | `relation "amc.…" does not exist` | shim + migrations, disposable DB only |
| `POSTGRES_UNREACHABLE` | environmental | `connection to server … failed` (PostgreSQL-shaped only) | start the cluster |
| `LIVE_SERVER_DOWN` | environmental | `unreachable: … Connection refused` from `--backend`/`--frontend` | start the local stack (never started by `--apply`) |
| `CI_STEP_TIMEOUT` | environmental | `has timed out after N minutes` | `budget`, then raise the cap |
| `COUNCIL_EXTRA_UNRESOLVABLE` | repository defect | `No solution found …[council]` | merge the base branch |
| `SANDBOX_MOUNT_MISSING`, `NODE_MODULES_MISSING` | environmental | sandbox mount missing / `Cannot find module` | `pnpm install --frozen-lockfile` (LOCAL_SAFE) |
| `SHARED_DIST_MISSING` | environmental | `packages/shared/dist` | build `@amc/shared` (LOCAL_SAFE) |
| `MANIFEST_DRIFT` | repository defect | `manifest drift for <path>` | regenerate with the CLAUDE.md snippet |
| `PROVIDER_CREDENTIAL_ABSENT` | expected degraded | `FALLBACK_DEGRADED` | a network secret for the provider host; otherwise degraded is correct |
| `HOST_SHARED_LIBRARY_MISSING` | environmental (fallback) | `error while loading shared libraries` | reinstall the owning package |

To add one, put a `_sig(...)` in `SIGNATURES` and, if new, a `RemediationTemplate` in `REMEDIATIONS`. Add the real evidence string to `REAL_EVIDENCE` in the test. `test_knowledge_base_is_closed` fails if a signature points at a remediation that does not exist, or if a `LOCAL_SAFE` remediation has no command.

## CI budget

`budget` reads the step's `timeout-minutes` from the workflow (the step block only) and step durations from `gh api` (read-only, every attempt). It then reports:

- **EXCEEDED**: a run hit the cap, or the slowest passing run is over it.
- **AT_RISK**: the cap is under 1.25× the slowest passing run, or there is no cap (GitHub's 360-minute default).
- **OK**: neither of the above.
- **NO_DATA**: no passing samples.

The recommended cap is `ceil(slowest × 1.5 / 5) × 5`. For the PostgreSQL step this gives 59.4 → 90, which is what PR #442 applied.

## Boundaries

- Read-only by default. `--apply` runs the fixed `LOCAL_SAFE` argv only, in the checkout, with a 900-second limit per command.
- Secrets are presence-only. The provider check uses `model_profiles.credential()` and reports `present`/`absent`.
- No provider calls, no billable generation, no publish, spend or send.
- It is a diagnostic, not an authority. A READY verdict does not approve or release anything. The CI verifier gates (`make gates`) stay the gate.
