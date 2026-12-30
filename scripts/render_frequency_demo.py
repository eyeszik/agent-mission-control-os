"""Build the FREQUENCY pilot into runtime/avic/frequency/ through the real /avic routes, on a throwaway database.

It compiles the 6-cycle poster, saves the 9- and 12-cycle alternatives as single-parameter changes, compares them,
reconstructs all three in separate processes and writes the verified package. Nothing is approved, released or sent.
Exit codes: 0 every step passed, 1 a step failed. Run from the repository root:

    python scripts/render_frequency_demo.py
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "runtime" / "avic" / "frequency"
PROJECT, BASE_ASSET, VARIANTS = "signal-and-silence", "frequency", (9, 12)


def _isolate(tmp: Path) -> None:
    """A local principal and a database of its own, whatever the shell has set."""
    os.environ.update({
        "AMC_ENV": "local", "AMC_AUTH_MODE": "local", "AMC_DATABASE_BACKEND": "sqlite", "AMC_OBJECT_STORAGE_BACKEND": "local",
        "AMC_DB_PATH": str(tmp / "demo.db"), "AMC_EXPORT_ROOT": str(tmp / "exports"), "AMC_LOCAL_USER_ID": "demo-operator",
        "AMC_LOCAL_TENANT_ID": "demo", "AMC_LOCAL_PROJECT_IDS": "*", "AMC_LOCAL_ROLE": "operator"})


class Studio:
    def __init__(self) -> None:
        from fastapi.testclient import TestClient

        from services.langgraph.app.main import app

        self.client, self.base = TestClient(app), f"/avic/projects/{PROJECT}/assets"

    def post(self, path: str, body: dict | None = None):
        r = self.client.post(path, json=body or {}, headers={"Idempotency-Key": str(uuid4())})
        if r.status_code >= 300:
            raise SystemExit(f"{path}: HTTP {r.status_code} {r.text[:400]}")
        return r

    def expect(self, path: str, body: dict, field: str, value: str) -> dict:
        got = self.post(path, body).json()
        if got[field] != value:
            raise SystemExit(f"{path}: {field} is {got[field]}, not {value}: {got.get('reasons')}")
        return got


def _versions(s: Studio) -> list[str]:
    s.post("/projects", {"display_name": "SIGNAL AND SILENCE", "project_id": PROJECT, "slug": PROJECT})
    s.expect(s.base, json.loads((ROOT / "sample_frequency_request.json").read_text()), "status", "EVALUATED")
    sha = s.client.get(f"{s.base}/{BASE_ASSET}").json()["svg_sha256"]
    names = [f"{BASE_ASSET}-{c}" for c in VARIANTS]
    for cycles, name in zip(VARIANTS, names):
        s.expect(f"{s.base}/{BASE_ASSET}/adjust", {"axis": "cycles", "value": cycles, "base_svg_sha256": sha, "save_as": name},
                 "status", "EVALUATED")
    return names


def _summary(s: Studio, names: list[str], receipts: dict[str, dict], package: bytes) -> dict:
    comparisons = {n: s.expect(f"{s.base}/{BASE_ASSET}/compare", {"other_asset_id": n}, "verdict", "CONTROLLED") for n in names}
    rows = {}
    for asset, receipt in receipts.items():
        view = s.client.get(f"{s.base}/{asset}").json()
        rows[asset] = {"svg_sha256": view["svg_sha256"], "png_sha256": view["evaluation"]["png_sha256"],
                       "checks": {c["check"]: c["result"] for c in view["evaluation"]["checks"]},
                       "reconstruction": {k: receipt[k] for k in ("status", "svg_class", "preview_class", "levels", "rendered")}}
    return {"assets": rows, "comparisons": comparisons, "approval": "NOT_REQUESTED", "external_effects": "none",
            "package": {"file": "frequency.zip", "sha256": hashlib.sha256(package).hexdigest(), "bytes": len(package), "problems": []}}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="amc-frequency-") as tmp:
        _isolate(Path(tmp))
        from services.langgraph.agency.avic import package as packaging

        s = Studio()
        names = _versions(s)
        assets = [BASE_ASSET, *names]
        with ThreadPoolExecutor(2) as pool:
            done = pool.map(lambda a: s.expect(f"{s.base}/{a}/reconstruct", {}, "status", "VERIFIED"), assets)
            receipts = dict(zip(assets, done))
        data = s.post(f"{s.base}/{BASE_ASSET}/package", {"include": names}).content
        problems = packaging.verify(data, project_id=PROJECT)
        if problems:
            raise SystemExit(f"package: {problems}")
        summary = _summary(s, names, receipts, data)
        shutil.rmtree(OUT, ignore_errors=True)
        OUT.mkdir(parents=True)
        (OUT / "frequency.zip").write_bytes(data)
        for a in assets:
            (OUT / f"{a}.png").write_bytes(s.client.get(f"{s.base}/{a}/preview.png").content)
        (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps({a: r["reconstruction"]["status"] for a, r in summary["assets"].items()} | summary["package"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
