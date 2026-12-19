# Development environment bootstrap

`scripts/dev_bootstrap.py` provisions a checkout's declared development dependencies. Use it on a laptop, in CI-like containers, and as the Claude Code cloud **Setup script**. It installs; it does not judge readiness. Readiness is the verdict of [`scripts/amc_doctor.py`](amc-doctor.md), which the bootstrap runs when given `--doctor`.

```bash
python3 scripts/dev_bootstrap.py                          # frontend + backend + workspace packages
python3 scripts/dev_bootstrap.py --with-browser --doctor  # plus pinned Chromium, then the doctor's verdict
python3 scripts/dev_bootstrap.py --plan                   # print the exact commands; change nothing
make bootstrap ARGS="--with-browser --doctor"             # same, through make
```

After bootstrapping, run `source .venv/bin/activate`. `make doctor`, `make gates` and the verifier scripts call `python3`, and outside the venv that interpreter lacks the backend's dependencies.

## What each phase does

| Phase | Source of truth | Command | Never |
|---|---|---|---|
| `locate` | `package.json` name, `services/langgraph/pyproject.toml`, git top level | read-only `git` calls | proceed in an unrelated or partial checkout (`BLOCKED`) |
| `preflight` | `engines.node` (>=22.12), `packageManager`, disk | `node --version`, `which` | install a toolchain |
| `frontend` | `packageManager` (`pnpm@10.29.3+sha512…`), `pnpm-lock.yaml` | `corepack enable` + `corepack prepare <exact spec> --activate` only when `pnpm --version` differs, then `pnpm install --frozen-lockfile` | `npm install`, lockfile regeneration, version upgrades |
| `backend` | `services/langgraph/pyproject.toml`, CI's Python 3.11 | `uv venv --python 3.11 .venv` if absent (else `python3.11 -m venv`), then `uv pip install -e "./services/langgraph[dev,rendering]"` | delete or recreate an existing `.venv`, relax a constraint |
| `packages` | CI's build order | `pnpm --filter @amc/shared build`, then `pnpm --filter "./packages/*" --filter "!@amc/shared" build` | |
| `browser` (opt-in) | `apps/web`'s pinned `@playwright/test` | `pnpm --filter @amc/web exec playwright install chromium` | install system packages (`--with-deps` needs root and is left to you) |
| `doctor` (opt-in) | `scripts/amc_doctor.py run --json` | runs it with `.venv/bin/python` | count its verdict as the bootstrap's own status |

Frontend and backend run concurrently (disjoint trees) and are reported separately. Each command runs without a shell in its own process group, with `--timeout` seconds (default 300). On timeout the group gets SIGTERM, a 20 s grace period, then SIGKILL, so a stuck installer's children cannot linger. Reruns are cheap: `pnpm` and `uv` are no-ops when the lockfile and extras are already satisfied, so the script installs every time instead of trusting a cache marker.

Not provisioned, deliberately: the `council`, `visual` (Blender `bpy`), `eval` and `drive-export` extras, FreeVideoForge, PostgreSQL, GPU tooling and system libraries. Install them per their own docs when a task needs them; the doctor reports what is missing.

## Status contract

Two statuses are reported, and they are independent:

- **`bootstrap_status`** (install phases only): `READY` (every phase PASS or SKIPPED), `PARTIAL` (some passed, some did not), `FAILED` (none passed), `BLOCKED` (wrong checkout or unusable toolchain), `NOT_RUN` (`--plan`).
- **`environment_status`**: the doctor's `READY | DEGRADED | BLOCKED`, or `UNVERIFIED` when the doctor did not run. `DEGRADED` is normal in a cloud session: the clone is shallow and no provider key is set (generation is `FALLBACK_DEGRADED` by design).

Exit codes: `0` READY (or `--plan`), `1` PARTIAL/FAILED, `2` BLOCKED. `--cloud` always exits `0` so the session can start, and the first line still says the real status.

Evidence goes to `.amc-bootstrap/` (gitignored): `status.json` (`amc-bootstrap/v1`: per-phase status, argv, exit codes, durations, sha256 of `package.json`, `pnpm-lock.yaml` and `pyproject.toml`), one log per phase, and the doctor's `amc-doctor.json`/`.md`. Logs and details are masked with the doctor's redactor, including the value of any secret-named environment variable.

## Recovery

| Symptom | Cause | Do |
|---|---|---|
| `locate BLOCKED` | not an AMCOS checkout, or run from a subdirectory of another repository | `cd` to the AMCOS root |
| `frontend BLOCKED: Node … does not satisfy` | Node < 22.12 | install Node 22.12+ (CI uses 22.12.0) |
| `frontend FAIL: corepack …` | corepack cannot write its shims or reach the registry | check `registry.npmjs.org` access; run the printed command by hand |
| `backend FAIL: .venv is Python 3.x` | an older virtualenv | `mv .venv .venv.old` and rerun; the script never deletes it |
| `… timed out and was stopped` | slow or blocked download | confirm no `pnpm`/`uv` process remains (`ps -eo pid=,args=`), then rerun |
| `packages BLOCKED` / `browser BLOCKED` | the frontend phase did not pass | fix the frontend first |
| doctor `PLAYWRIGHT_REVISION_MISSING` | pinned Chromium absent | rerun with `--with-browser` |
| doctor `SHALLOW_CLONE` | cloud checkouts are shallow | `git fetch --unshallow origin` when you need the migration round-trip test |

## Claude Code cloud environment

These settings live in the cloud environment (session title bar → environment menu → Edit), not in the repository. A commit cannot change them, and this file does not prove they were saved.

**Name:** `AMCOS — Full-Stack Development & Verification` · **Repository:** `eyeszik/agent-mission-control-os`

**Network access:** Limited, with package managers allowed (the npm and PyPI registries). Additional allowed hosts: `cdn.playwright.dev` and `playwright.azureedge.net` (Playwright browser downloads), and `generativelanguage.googleapis.com` only if you will run authenticated Gemini checks. Don't switch to Full network as a workaround.

**Setup script.** Once this file's branch is on the default branch, use it as the Setup script. Until then, the default-branch checkout has no `scripts/dev_bootstrap.py` and the script prints `[BLOCKED]` and does nothing.

```bash
#!/bin/bash
# AMCOS: delegate to the repository's maintained bootstrap (docs/dev-environment.md).
set -uo pipefail
for dir in "$PWD" "$PWD/agent-mission-control-os"; do
  if [ -f "$dir/scripts/dev_bootstrap.py" ] && [ -f "$dir/services/langgraph/pyproject.toml" ]; then
    cd "$dir" && exec python3 scripts/dev_bootstrap.py --cloud --with-browser --doctor
  fi
done
echo "[BLOCKED] scripts/dev_bootstrap.py not found: no AMCOS checkout here, or the branch predates it."
exit 0
```

**Environment variables** (non-secret; each is read by the code and listed in `.env.example`):

```dotenv
AMC_ENV=local
AMC_AUTH_MODE=local
AMC_DATABASE_BACKEND=sqlite
AMC_DB_PATH=amc_local.db
NEXT_PUBLIC_AUTH_MODE=local
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
AMC_CORS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
AMC_PUBLICATION_MODE=disabled
AMC_PAID_MEDIA_MODE=disabled
AMC_ZO_MODE=disabled
AMC_VNEXUS_SPEND_MODE=zero
AMC_ARTIFACT_BACKEND=local
AMC_ARTIFACT_ROOT=amc_artifacts
AMC_OBJECT_STORAGE_BACKEND=local
```

`AMC_LLM_PROVIDER=gemini` and `AMC_GEMINI_MODEL=<id>` are optional. Without a credential they only change which provider is reported as degraded. Verify a model id against Google's current model list before a live run, because the router accepts any well-formed id and only the API can reject it. `BASH_DEFAULT_TIMEOUT_MS`/`BASH_MAX_TIMEOUT_MS` tune Claude Code's own shell, not AMCOS.

Local auth mode is for loopback only. Bind both servers to `127.0.0.1` and never expose them.

**Network secrets:** none by default. AMCOS development and the full test suite are providerless.

### Optional: authenticated Gemini through a network secret

The router (`agency/model_router.py`) sends `x-goog-api-key: <credential>` to `generativelanguage.googleapis.com` and degrades unless `GOOGLE_API_KEY` or `GEMINI_API_KEY` is non-empty (`agency/model_profiles.py`). A cloud network secret is injected by the proxy into outbound requests. It is never an environment variable, so the code needs a non-empty placeholder to attempt the call:

1. Revoke any key that has appeared in a screenshot, chat or file (Google AI Studio → API keys), review its usage, and create a replacement.
2. Save the replacement as a network secret: host `generativelanguage.googleapis.com`, header `x-goog-api-key`, no prefix. Enter the value only in that form.
3. Run one command at a time with a placeholder, never exported and never saved as an environment variable, so the providerless default and the degraded-mode tests stay intact: `GEMINI_API_KEY=placeholder AMC_LLM_PROVIDER=gemini AMC_GEMINI_MODEL=<verified id> .venv/bin/python …`.

The platform documents that its proxy replaces the placeholder header value. This repository has not verified that end to end. Treat live Gemini as `UNVERIFIED` until one authorized, cost-bounded call returns a real response, and never infer it from transport tests.

## Starting a session on a bootstrapped environment

Paste this as the first message of a new session:

```text
Read .amc-bootstrap/status.json and .amc-bootstrap/amc-doctor.md from the setup script.
1. Confirm repository, branch and HEAD, and that bootstrap_status is READY; if not, read the
   failing phase's log, fix the cause and rerun `python3 scripts/dev_bootstrap.py --with-browser --doctor`.
2. Treat doctor DEGRADED from SHALLOW_CLONE / PROVIDER_CREDENTIAL_ABSENT as expected; fix anything else.
3. Run `make gates` and the relevant test suites to record a baseline before changing code.
4. Then start the separately approved task. Do not commit, push or deploy without being asked.
```
