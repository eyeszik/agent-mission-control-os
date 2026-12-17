"""INGEST stage: probes that collect facts from where the code actually runs.

Host-level checks are not enough: FFmpeg can report its version on the host and
still fail to start inside the UCPO sandbox, which is where renders run. So the
media and browser probes execute inside the same boundary the application uses.
No probe writes to the repository, the database or the network beyond a loopback
HTTP GET when ``--backend``/``--frontend`` are given; secrets are reported only
as presence.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Optional

from scripts.doctor.graph import CheckSpec, ProbeOutcome


@dataclass(frozen=True)
class Proc:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[..., Proc]


def run_command(argv: list[str], cwd: Optional[Path] = None, timeout: int = 120,
                env: Optional[Mapping[str, str]] = None) -> Proc:
    try:
        done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              env=dict(env) if env is not None else None)
    except FileNotFoundError:
        return Proc(127, "", f"{argv[0]}: command not found")
    except subprocess.TimeoutExpired:
        return Proc(124, "", f"{argv[0]}: timed out after {timeout}s")
    return Proc(done.returncode, done.stdout, done.stderr)


def http_get(url: str, timeout: int = 10) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - loopback URL given by the operator
            return response.status, response.read(4096).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(4096).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        return 0, f"unreachable: {exc}"


@dataclass
class Context:
    root: Path
    env: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    run: Runner = run_command
    get: Callable[[str], tuple[int, str]] = http_get
    backend_url: Optional[str] = None
    frontend_url: Optional[str] = None
    cache: dict = field(default_factory=dict)


def _version(text: str) -> tuple[int, ...]:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return tuple(int(p) for p in match.groups()) if match else ()


def _package_json(ctx: Context) -> dict:
    return json.loads((ctx.root / "package.json").read_text(encoding="utf-8"))


def probe_node(ctx: Context) -> ProbeOutcome:
    want = _version(_package_json(ctx).get("engines", {}).get("node", ""))
    proc = ctx.run(["node", "--version"])
    have = _version(proc.stdout)
    facts = {"node": proc.stdout.strip() or "absent", "required": ">=" + ".".join(map(str, want))}
    if proc.returncode != 0 or not have:
        return ProbeOutcome("FAIL", proc.stderr or "node not found", facts, "ENVIRONMENTAL")
    if want and have < want:
        return ProbeOutcome("FAIL", f"node {proc.stdout.strip()} is older than {facts['required']}", facts,
                            "ENVIRONMENTAL")
    return ProbeOutcome("PASS", facts=facts)


def probe_pnpm(ctx: Context) -> ProbeOutcome:
    pinned = _package_json(ctx).get("packageManager", "").split("+")[0]
    want = pinned.split("@")[-1] if pinned.startswith("pnpm@") else ""
    proc = ctx.run(["pnpm", "--version"])
    have = proc.stdout.strip()
    facts = {"pnpm": have or "absent", "pinned": want or "unpinned"}
    if proc.returncode != 0:
        return ProbeOutcome("FAIL", proc.stderr or "pnpm not found", facts, "ENVIRONMENTAL")
    if want and have != want:
        return ProbeOutcome("FAIL", f"pnpm {have} differs from packageManager pnpm@{want} (corepack enable)",
                            facts, "ENVIRONMENTAL")
    return ProbeOutcome("PASS", facts=facts)


def probe_python(ctx: Context) -> ProbeOutcome:
    have = sys.version_info[:3]
    facts = {"python": ".".join(map(str, have)), "ci": "3.11", "matches_ci": str(have[:2] == (3, 11)).lower()}
    if have < (3, 10, 0):
        return ProbeOutcome("FAIL", "requires-python is >=3.10", facts, "ENVIRONMENTAL")
    return ProbeOutcome("PASS", facts=facts)


def probe_node_modules(ctx: Context) -> ProbeOutcome:
    marker = ctx.root / "apps" / "web" / "node_modules" / "next" / "package.json"
    if marker.is_file():
        return ProbeOutcome("PASS", facts={"marker": "apps/web/node_modules/next"})
    return ProbeOutcome("FAIL", "apps/web/node_modules is not installed", classification="ENVIRONMENTAL")


def probe_shared_dist(ctx: Context) -> ProbeOutcome:
    dist = ctx.root / "packages" / "shared" / "dist"
    if dist.is_dir() and any(dist.glob("index.*")):
        return ProbeOutcome("PASS", facts={"dist": "packages/shared/dist"})
    return ProbeOutcome("FAIL", "packages/shared/dist is missing", classification="ENVIRONMENTAL")


_LAUNCH = ("require('@playwright/test').chromium.launch()"
           ".then(b => { console.log(b.version()); return b.close(); })"
           ".catch(e => { console.error(String(e.message)); process.exit(1); })")


def probe_browser(ctx: Context) -> ProbeOutcome:
    proc = ctx.run(["node", "-e", _LAUNCH], cwd=ctx.root / "apps" / "web", timeout=90)
    if proc.returncode == 0:
        return ProbeOutcome("PASS", facts={"chromium": proc.stdout.strip()})
    return ProbeOutcome("FAIL", proc.stderr.strip()[:600])


def probe_git_history(ctx: Context) -> ProbeOutcome:
    proc = ctx.run(["git", "-C", str(ctx.root), "rev-parse", "--is-shallow-repository"])
    if proc.returncode != 0:
        return ProbeOutcome("NOT_RUN", "not a git checkout: " + proc.stderr.strip())
    if proc.stdout.strip() == "true":
        return ProbeOutcome("FAIL", "is-shallow-repository: true", {"shallow": "true"})
    return ProbeOutcome("PASS", facts={"shallow": "false"})


def probe_ffmpeg_host(ctx: Context) -> ProbeOutcome:
    proc = ctx.run(["ffmpeg", "-hide_banner", "-version"])
    if proc.returncode == 0:
        return ProbeOutcome("PASS", facts={"ffmpeg": proc.stdout.splitlines()[0] if proc.stdout else "?"})
    return ProbeOutcome("FAIL", proc.stderr.strip() or "ffmpeg did not start")


def probe_isolation(ctx: Context) -> ProbeOutcome:
    from services.langgraph.agency.ucpo.sandbox import probe_isolation as ucpo_probe

    isolation = ucpo_probe()
    ctx.cache["isolation"] = isolation
    if isolation.available:
        return ProbeOutcome("PASS", facts={"sandbox": "unshare -rmnpf + chroot + prlimit"})
    return ProbeOutcome("NOT_RUN", "sandbox unavailable on this host: " + "; ".join(isolation.reasons))


def probe_sandbox_ffmpeg(ctx: Context) -> ProbeOutcome:
    from services.langgraph.agency.ucpo.sandbox import wrap

    ffmpeg = shutil.which("ffmpeg", path=ctx.env.get("PATH")) or "ffmpeg"
    node = getattr(ctx.cache.get("isolation"), "node", None) or "/usr/bin/true"
    with tempfile.TemporaryDirectory(prefix="amc-doctor-") as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        argv = wrap([ffmpeg, "-hide_banner", "-version"], cwd=Path(tmp), home=home, node=node, timeout_s=30)
        proc = ctx.run(argv, timeout=90)
    if proc.returncode == 0 and "ffmpeg version" in proc.stdout:
        return ProbeOutcome("PASS", facts={"context": "inside the UCPO sandbox"})
    return ProbeOutcome("FAIL", proc.stderr.strip()[-600:] or f"exit {proc.returncode}")


def _backend(ctx: Context) -> str:
    return (ctx.env.get("AMC_DATABASE_BACKEND") or "sqlite").strip().lower()


def probe_database(ctx: Context) -> ProbeOutcome:
    if _backend(ctx) == "postgres":
        return _ping_postgres()
    raw = Path(ctx.env.get("AMC_DB_PATH") or "amc_local.db")
    path = raw if raw.is_absolute() else ctx.root / raw
    if not path.exists():
        writable = os.access(path.parent, os.W_OK)
        status = "PASS" if writable else "FAIL"
        return ProbeOutcome(status, "" if writable else f"{path.parent} is not writable",
                            {"backend": "sqlite", "file": "created on first start"})
    facts = {"backend": "sqlite", "file": "present"}
    try:  # SELECT 1 never reads the file; the schema header does, so a corrupt file fails here
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
            db.execute("PRAGMA schema_version").fetchone()
    except sqlite3.DatabaseError as exc:
        return ProbeOutcome("FAIL", f"{path.name}: {exc}", facts, "ENVIRONMENTAL")
    return ProbeOutcome("PASS", facts=facts)


def _ping_postgres() -> ProbeOutcome:
    from services.langgraph.persistence.database import ping_database

    try:
        ok = ping_database()
    except Exception as exc:  # noqa: BLE001 - the driver's error text is the evidence
        return ProbeOutcome("FAIL", f"{type(exc).__name__}: {exc}")
    return ProbeOutcome("PASS" if ok else "FAIL", facts={"backend": "postgres"})


def probe_migrations(ctx: Context) -> ProbeOutcome:
    if _backend(ctx) != "postgres":
        return ProbeOutcome("NOT_RUN", "sqlite schema is created in-process; nothing to verify")
    from services.langgraph.persistence.database import transaction

    with transaction() as db:
        row = db.execute("SELECT to_regclass('amc.project_workspaces') IS NOT NULL AS present").fetchone()
    if row and row["present"]:
        return ProbeOutcome("PASS", facts={"sentinel": "amc.project_workspaces"})
    return ProbeOutcome("FAIL", "amc schema absent: amc.project_workspaces does not exist")


def probe_provider(ctx: Context) -> ProbeOutcome:
    from services.langgraph.agency.model_profiles import CREDENTIAL_ENV, PROVIDERS, credential

    provider = (ctx.env.get("AMC_LLM_PROVIDER") or "openai").strip().lower()
    facts = {"provider": provider}
    if provider not in PROVIDERS:  # the router refuses it, so generation would silently degrade
        return ProbeOutcome("FAIL", f"INVALID_PROVIDER_SELECTION: unknown provider {provider!r}; "
                            f"expected one of {', '.join(PROVIDERS)}", facts, "ENVIRONMENTAL")
    if not CREDENTIAL_ENV.get(provider):
        return ProbeOutcome("PASS", facts={**facts, "credential": "not required"})
    present = credential(provider, ctx.env) is not None
    facts["credential"] = "present" if present else "absent"
    if present:
        return ProbeOutcome("PASS", facts=facts)
    return ProbeOutcome("NOT_RUN", f"FALLBACK_DEGRADED: no credential for {provider}", facts, "EXPECTED_DEGRADED")


def probe_manifest(ctx: Context) -> ProbeOutcome:
    proc = ctx.run([sys.executable, str(ctx.root / "scripts" / "verify_manifest.py")], cwd=ctx.root)
    if proc.returncode == 0:
        return ProbeOutcome("PASS", facts={"manifest": proc.stdout.strip()})
    return ProbeOutcome("FAIL", (proc.stderr or proc.stdout).strip())


def probe_backend(ctx: Context) -> ProbeOutcome:
    if not ctx.backend_url:
        return ProbeOutcome("NOT_RUN", "pass --backend URL to probe a running backend")
    base = ctx.backend_url.rstrip("/")
    health, _ = ctx.get(base + "/health")
    ready, body = ctx.get(base + "/ready")
    facts = {"health": str(health), "ready": str(ready)}
    if health == 200 and ready == 200:
        return ProbeOutcome("PASS", facts=facts)
    return ProbeOutcome("FAIL", f"/health {health}, /ready {ready}: {body[:400]}", facts)


def probe_frontend(ctx: Context) -> ProbeOutcome:
    if not ctx.frontend_url:
        return ProbeOutcome("NOT_RUN", "pass --frontend URL to probe a running frontend")
    status, body = ctx.get(ctx.frontend_url)
    if status == 200:
        return ProbeOutcome("PASS", facts={"status": "200"})
    return ProbeOutcome("FAIL", f"HTTP {status}: {body[:200]}", {"status": str(status)})


def default_checks() -> list[CheckSpec]:
    """The graph. ``required`` marks what a working dev environment cannot do without."""
    return [
        CheckSpec("toolchain.node", "Node meets package.json engines", probe_node),
        CheckSpec("toolchain.pnpm", "pnpm matches packageManager", probe_pnpm),
        CheckSpec("toolchain.python", "Python satisfies requires-python", probe_python),
        CheckSpec("deps.node_modules", "Workspace Node dependencies installed", probe_node_modules,
                  ("toolchain.node", "toolchain.pnpm")),
        CheckSpec("build.shared_dist", "@amc/shared built", probe_shared_dist, ("deps.node_modules",)),
        CheckSpec("integrity.manifest", "Integrity manifest matches tracked files", probe_manifest,
                  ("toolchain.python",)),
        CheckSpec("db.ping", "Configured database answers", probe_database, ("toolchain.python",)),
        CheckSpec("db.migrations", "PostgreSQL shim and migrations applied", probe_migrations, ("db.ping",),
                  required=False),
        CheckSpec("browser.pinned_chromium", "Pinned Playwright Chromium launches", probe_browser,
                  ("deps.node_modules",), required=False),
        CheckSpec("git.history", "Full git history (migration round-trip baseline)", probe_git_history,
                  required=False),
        CheckSpec("media.ffmpeg_host", "FFmpeg starts on the host", probe_ffmpeg_host, required=False),
        CheckSpec("sandbox.isolation", "UCPO sandbox isolation demonstrated", probe_isolation,
                  ("deps.node_modules",), required=False),
        CheckSpec("sandbox.ffmpeg", "FFmpeg starts inside the UCPO sandbox", probe_sandbox_ffmpeg,
                  ("media.ffmpeg_host", "sandbox.isolation"), required=False),
        CheckSpec("provider.credential", "Model provider credential present", probe_provider, required=False),
        CheckSpec("live.backend", "Running backend: /health and /ready", probe_backend, required=False),
        CheckSpec("live.frontend", "Running frontend responds", probe_frontend, required=False),
    ]
