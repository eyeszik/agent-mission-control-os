"""Approve one request in the browser stack's own database, as a second person.

The browser signs in as one operator, who can't approve their own work. This sends the reviewer's decision through the
same HTTP route in-process. ``AMC_DB_PATH`` and ``AMC_EXPORT_ROOT`` must be the ones the backend was started with.

Usage: python approve.py <project_id> <approval_id>
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT), str(ROOT / "services" / "langgraph")]


def main(project: str, approval_id: str) -> None:
    os.environ.update(AMC_ENV="local", AMC_AUTH_MODE="local", AMC_LOCAL_TENANT_ID="tenant_1", AMC_LOCAL_USER_ID="e2e-reviewer",
                      AMC_LOCAL_ROLE="reviewer", AMC_LOCAL_PROJECT_IDS=project)
    from fastapi.testclient import TestClient

    from services.langgraph.app.main import app

    response = TestClient(app).post(f"/approvals/{approval_id}/decide", json={"decision": "approve"},
                                    headers={"Idempotency-Key": f"e2e-approve-{approval_id}"})
    if response.status_code != 200:
        raise SystemExit(f"not approved: {response.status_code} {response.text}")


if __name__ == "__main__":
    for name in ("AMC_DB_PATH", "AMC_EXPORT_ROOT"):
        if not os.environ.get(name):
            raise SystemExit(f"{name} must match the running backend")
    main(sys.argv[1], sys.argv[2])
