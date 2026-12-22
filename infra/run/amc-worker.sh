#!/usr/bin/env bash
# Durable worker: agency jobs plus the project scheduler. Run it beside amc-api.sh against the same database.
# Publication stays disabled unless AMC_PUBLICATION_MODE says otherwise; running a worker grants no authority to publish.
# A process supervisor should restart it when it exits non-zero; SIGTERM stops it after the work in hand.
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
python_bin="${AMC_PYTHON_BIN:-$project_root/.venv/bin/python}"
if [[ ! -x "$python_bin" ]]; then
  if [[ -n "${AMC_PYTHON_BIN:-}" ]]; then echo "AMC_PYTHON_BIN is not executable" >&2; exit 1; fi
  python_bin="$(command -v python3)"
fi
export AMC_ENV="${AMC_ENV:-local}"
export AMC_AUTH_MODE="${AMC_AUTH_MODE:-local}"
export AMC_DATABASE_BACKEND="${AMC_DATABASE_BACKEND:-sqlite}"
export AMC_DB_PATH="${AMC_DB_PATH:-$project_root/amc_local.db}"
export AMC_EXPORT_ROOT="${AMC_EXPORT_ROOT:-$project_root/amc_artifacts}"
export AMC_PUBLICATION_MODE="${AMC_PUBLICATION_MODE:-disabled}"
export AMC_PAID_MEDIA_MODE="${AMC_PAID_MEDIA_MODE:-disabled}"
cd "$project_root"
exec "$python_bin" -m services.langgraph.runtime.worker --scheduler "$@"
