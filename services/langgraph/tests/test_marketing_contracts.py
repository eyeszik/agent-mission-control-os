"""Marketing method API <-> Zod parity.

Real responses are recorded in packages/shared/tests/fixtures/marketing-methods.json
(regenerate with AMC_REGENERATE_FIXTURES=1) after replacing run-specific ids and
hashes, so each run must reproduce the recording exactly. The Zod twin,
packages/shared/src/schemas/marketingMethods.ts, parses the same file.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from services.langgraph.agency.skills.marketing import context
from services.langgraph.tests._project_os_support import client, headers
from services.langgraph.tests._vnexus_support import BRAND_DOC, _approve, _draft, make_world

FIXTURE = Path(__file__).resolve().parents[3] / "packages/shared/tests/fixtures/marketing-methods.json"
COPY = "Write the homepage copy for our new product. The headline and the call to action feel weak and vague."


def _capture(w) -> dict:
    base = f"/projects/{w['owner']}/marketing"
    preview = {"objective": COPY, "role_id": "copywriter", "brand_id": w["brand"]}
    post = lambda tail, body: client.post(f"{base}/{tail}", json=body, headers=headers()).json()  # noqa: E731
    blocked = post("briefs", {**preview, "method_ids": ["copywriting"]})
    _approve(w, _draft(w, "brand", w["brand"], BRAND_DOC))
    created = post("briefs", preview)
    return {"catalog": client.get(f"{base}/methods").json(), "route": post("route", preview), "blocked": blocked,
            "created": created, "list": client.get(f"{base}/briefs").json(),
            "detail": client.get(f"{base}/briefs/{created['artifact_id']}").json()}


def _scrubbed(w, value: dict) -> dict:
    text = json.dumps(value, sort_keys=True)
    for key in ("owner", "brand"):
        text = text.replace(w[key], f"example-{key}")
    text = re.sub(r"\b[0-9a-f]{64}\b", "0" * 64, text)
    text = re.sub(r"mktg-[0-9a-f]{24}", "mktg-" + "0" * 24, text)
    return json.loads(text)


def test_recorded_fixture_matches_live_responses(monkeypatch, tmp_path):
    monkeypatch.delenv(context.SOURCE_ENV, raising=False)
    w = make_world(monkeypatch, tmp_path)
    live = _scrubbed(w, _capture(w))
    if os.environ.get("AMC_REGENERATE_FIXTURES") == "1":
        FIXTURE.write_text(json.dumps(live, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert live == json.loads(FIXTURE.read_text(encoding="utf-8"))
