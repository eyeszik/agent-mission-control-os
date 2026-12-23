"""Publish one dry-run post into the browser stack's own database, as a second process.

The browser signs in as one operator, and publishing needs a writer and a separate reviewer. This drives the same HTTP
routes in-process as those two people, then runs one scheduler tick. The mode is always ``dry_run``: nothing leaves the
machine. ``AMC_DB_PATH`` and ``AMC_EXPORT_ROOT`` must be the ones the backend was started with.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT), str(ROOT / "services" / "langgraph")]


def _as(user: str, role: str, project: str) -> None:
    os.environ.update(AMC_LOCAL_USER_ID=user, AMC_LOCAL_ROLE=role, AMC_LOCAL_PROJECT_IDS=project)


def _post(client, path: str, body: dict) -> dict:
    response = client.post(path, json=body)
    if response.status_code not in {200, 201}:
        raise SystemExit(f"{path}: {response.status_code} {response.text}")
    return response.json()


def _approved_item(client, project: str, title: str) -> str:
    base = f"/projects/{project}/content"
    claim = {"claim_id": "c1", "text": "We roast every morning.", "verification": "VERIFIED", "evidence_refs": ["src:e2e"]}
    atom = _post(client, f"{base}/atoms", {"title": title, "claims": [claim], "source_refs": ["src:e2e"]})["atom"]
    item = _post(client, f"{base}/items", {"atom_id": atom["atom_id"], "kind": "social_post", "channel": "linkedin"})["item"]
    ref = f"{base}/items/{item['content_item_id']}"
    _post(client, f"{ref}/revise", {"expected_version": 1, "body_patch": {"hook": "Roasted this morning."}})
    for user, role, target in (("e2e-writer", "operator", "IN_PRODUCTION"), ("e2e-writer", "operator", "REVIEW"),
                               ("e2e-reviewer", "reviewer", "APPROVED"), ("e2e-writer", "operator", "READY")):
        _as(user, role, project)
        _post(client, f"{ref}/transition", {"target": target})
    return ref


def main(project: str, title: str) -> None:
    os.environ.update(AMC_ENV="local", AMC_AUTH_MODE="local", AMC_LOCAL_TENANT_ID="tenant_1", AMC_PUBLICATION_MODE="dry_run")
    _as("e2e-writer", "operator", project)
    from fastapi.testclient import TestClient

    from services.langgraph.app.main import app
    from services.langgraph.persistence.project_ops import run_scheduler_tick

    client = TestClient(app)
    ref = _approved_item(client, project, title)
    now = datetime.now(timezone.utc)
    _post(client, f"{ref}/schedule", {"scheduled_for": (now - timedelta(minutes=1)).isoformat()})
    results = run_scheduler_tick(now=now, worker_id="e2e", project_id=project)["results"]
    if [result["status"] for result in results] != ["DELIVERED"]:
        raise SystemExit(f"not published: {results}")


if __name__ == "__main__":
    for name in ("AMC_DB_PATH", "AMC_EXPORT_ROOT"):
        if not os.environ.get(name):
            raise SystemExit(f"{name} must match the running backend")
    main(sys.argv[1], sys.argv[2])
