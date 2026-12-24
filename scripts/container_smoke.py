#!/usr/bin/env python3
"""Start the real production image against a disposable PostgreSQL and prove what a launch depends on.

Everything is local and thrown away: a PostgreSQL container, the image, a volume, and a stand-in for the Supabase
sign-in endpoint that knows two made-up people. No model credential is given, so the run is FALLBACK_DEGRADED on
purpose, and nothing is published, sent or spent.

    docker build -t amc-api:smoke . && python scripts/container_smoke.py --image amc-api:smoke [--site-build]

Needs Docker on Linux (host networking). ``--site-build`` also builds and checks one sample page in the sandbox.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
POSTGRES = "postgres:17@sha256:00bac32e99d4924150fa2a55aa5ae7ef0cea493b04f9484af55219ca20152a57"
OWNER, REVIEWER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
TOKENS = {"owner-token": OWNER, "reviewer-token": REVIEWER}
BRIEF = {"brand_name": "Smoke", "target_audience": "testers", "goals": ["prove the image"]}
RUN = f"amc-smoke-{uuid.uuid4().hex[:8]}"
API_PORT, DB_PORT, AUTH_PORT = 18080, 55418, 18081
API = f"http://127.0.0.1:{API_PORT}"
# The page-build sandbox creates its own namespaces, which Docker's default profile forbids. A host that runs the
# image as a virtual machine needs none of these.
SANDBOX_FLAGS = ["--security-opt", "seccomp=unconfined", "--security-opt", "apparmor=unconfined",
                 "--security-opt", "systempaths=unconfined"]


class SignIn(BaseHTTPRequestHandler):
    """The one Supabase Auth endpoint the API calls: which user does this token belong to?"""

    def do_GET(self) -> None:  # noqa: N802 - name fixed by http.server
        user = TOKENS.get(self.headers.get("Authorization", "").removeprefix("Bearer "))
        body = json.dumps({"id": user} if user else {"msg": "invalid token"}).encode()
        self.send_response(200 if user else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        """Quiet: requests are asserted by the checks, not read from a log."""


def docker(*args: str, check: bool = True, stdin: str | None = None, timeout: int = 300) -> str:
    proc = subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise AssertionError(f"docker {args[0]} exited {proc.returncode}: {(proc.stderr or proc.stdout)[-1500:]}")
    return (proc.stdout + proc.stderr).strip()


def call(method: str, path: str, token: str | None = None, body: dict | None = None) -> tuple[int, Any]:
    headers = {"Content-Type": "application/json", "Idempotency-Key": f"{RUN}-{uuid.uuid4().hex}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def wait_until(what: str, ready: Callable[[], bool], seconds: int = 60) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if ready():
                return
        except (OSError, AssertionError):
            pass  # not up yet; the deadline below turns a lasting failure into an error
        time.sleep(0.5)
    raise AssertionError(f"timed out after {seconds}s waiting for {what}")


def expect(name: str, actual: Any, wanted: Any) -> None:
    if actual != wanted:
        raise AssertionError(f"{name}: expected {wanted!r}, got {actual!r}")
    print(f"PASS  {name}", flush=True)


def psql(text: str, *variables: str) -> str:
    flags = [part for value in variables for part in ("-v", value)]
    return docker("exec", "-i", f"{RUN}-db", "psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-U", "amc", "-d", "amc",
                  *flags, stdin=text)


def start_service(image: str, role: str, *flags: str) -> None:
    env = {"DATABASE_URL": f"postgresql://amc:amc@127.0.0.1:{DB_PORT}/amc", "PORT": str(API_PORT),
           "SUPABASE_URL": f"http://127.0.0.1:{AUTH_PORT}", "SUPABASE_PUBLISHABLE_KEY": "smoke-publishable",
           "AMC_CORS_ALLOWED_ORIGINS": "https://mission.example.com"}
    options = [part for key, value in env.items() for part in ("-e", f"{key}={value}")]
    docker("run", "-d", "--name", f"{RUN}-api", "--network", "host", "-v", f"{RUN}-data:/data", *flags, *options, image, role)
    wait_until("the API to answer /health", lambda: call("GET", "/health")[0] == 200)


def start_database() -> None:
    docker("run", "-d", "--name", f"{RUN}-db", "-e", "POSTGRES_USER=amc", "-e", "POSTGRES_PASSWORD=amc",
           "-p", f"127.0.0.1:{DB_PORT}:5432", POSTGRES)
    # The image restarts the server once while initialising; only the final one listens on TCP.
    wait_until("PostgreSQL", lambda: bool(docker("exec", f"{RUN}-db", "pg_isready", "-h", "127.0.0.1", "-U", "amc")))
    psql((ROOT / "supabase/ci/supabase_shim.sql").read_text(encoding="utf-8")
         + "alter table auth.users add column email_confirmed_at timestamptz;")


def check_empty_database_is_not_ready(image: str) -> None:
    start_service(image, "api")
    status, body = call("GET", "/ready")
    expect("/ready refuses a database without the schema", (status, body["ready"]), (503, False))
    expect("/ready names the reason", "migrations are not applied" in " ".join(body["errors"]), True)


def check_migrated_database_is_ready() -> None:
    for path in sorted((ROOT / "supabase/migrations").glob("*.sql")):
        psql(path.read_text(encoding="utf-8"))
    expect("/ready accepts it once every migration ran", call("GET", "/ready")[0], 200)
    docker("rm", "-f", f"{RUN}-api")


def bootstrap() -> None:
    psql(f"insert into auth.users (id, email_confirmed_at) values ('{OWNER}', now()), ('{REVIEWER}', now());")
    psql((ROOT / "supabase/bootstrap/first_tenant.sql").read_text(encoding="utf-8"), "tenant_id=tenant_1",
         "tenant_name=Smoke", f"owner_id={OWNER}", f"reviewer_id={REVIEWER}")
    psql("insert into amc.tenants (tenant_id, name) values ('other', 'Other');"
         "insert into amc.projects (project_id, tenant_id, name) values ('proj_other', 'other', 'Other');")


def check_access() -> str:
    """Sign-in works and stays inside the tenant. Returns the first project, created the way the web app does it."""
    expect("a request without a token is refused", call("GET", "/operations/capabilities")[0], 401)
    expect("a request with a bad token is refused", call("GET", "/operations/capabilities", "forged")[0], 401)
    expect("the owner is signed in", call("GET", "/operations/capabilities", "owner-token")[0], 200)
    status, created = call("POST", "/projects", "owner-token", {"display_name": "Smoke"})
    expect("the owner creates the first project", status, 201)
    expect("another tenant's project is refused",
           call("POST", "/agency/runs", "owner-token", {"project_id": "proj_other", "brief": BRIEF})[0], 403)
    project = created["project"]["project_id"]
    expect("the reviewer can open it", call("GET", f"/projects/{project}", "reviewer-token")[0], 200)
    return project


def check_two_person_approval(project: str) -> None:
    status, run = call("POST", "/agency/runs", "owner-token", {"project_id": project, "brief": BRIEF})
    expect("a run stops for approval", (status, run.get("status")), (201, "needs_approval"))
    _, listing = call("GET", "/approvals", "reviewer-token")
    items = listing if isinstance(listing, list) else listing["approvals"]
    path = f"/approvals/{next(item for item in items if item['run_id'] == run['run_id'])['approval_id']}/decide"
    expect("the person who started it cannot approve it", call("POST", path, "owner-token", {"decision": "approve"})[0], 403)
    expect("the reviewer can decide it", call("POST", path, "reviewer-token", {"decision": "reject"})[0], 200)


def check_restart_keeps_files(project: str) -> None:
    text = f"kept across restarts {RUN}"
    status, created = call("POST", f"/projects/{project}/artifacts", "owner-token",
                           {"artifact_key": "smoke-note", "artifact_type": "research_brief", "content_text": text})
    expect("a file is stored", status, 201)
    docker("stop", "-t", "60", f"{RUN}-api")
    expect("a stop is clean", docker("inspect", "-f", "{{.State.ExitCode}}", f"{RUN}-api"), "0")
    docker("start", f"{RUN}-api")
    wait_until("the API after a restart", lambda: call("GET", "/health")[0] == 200)
    path = f"/projects/{project}/artifacts/{created['artifact']['artifact_id']}/content"
    request = urllib.request.Request(API + path, headers={"Authorization": "Bearer owner-token"})
    with urllib.request.urlopen(request, timeout=30) as response:
        expect("the file survives a restart", response.read().decode(), text)


def check_unprivileged() -> None:
    rows = [line.split(None, 2)[1:] for line in docker("top", f"{RUN}-api", "-eo", "pid,uid,args").splitlines()[1:]]
    expect("the API and the worker run, and not as root",
           sorted({uid for uid, args in rows if "-m uvicorn" in args or "runtime.worker" in args}), ["10001"])
    expect("the service cannot change its own code",
           docker("exec", "-u", "amc", f"{RUN}-api", "sh", "-c", "touch /app/x 2>/dev/null && echo yes || echo no"), "no")


def check_worker_death_stops_the_container() -> None:
    docker("exec", f"{RUN}-api", "sh", "-c", "for p in /proc/[0-9]*; do tr '\\0' ' ' < $p/cmdline | grep -q "
           "'runtime[.]worker' && kill -9 ${p#/proc/}; done; true")
    wait_until("the container to stop", lambda: docker("inspect", "-f", "{{.State.Running}}", f"{RUN}-api") == "false")
    code = docker("inspect", "-f", "{{.State.ExitCode}}", f"{RUN}-api")
    expect("a dead worker stops the container with an error, so the host restarts it", code != "0", True)


def check_sandbox() -> None:
    probe = ("from services.langgraph.agency.ucpo.sandbox import probe_isolation as p; r = p(); "
             "print('available' if r.available else r.reasons)")
    expect("the page-build sandbox isolates untrusted source",
           docker("exec", "-u", "amc", "-e", "HOME=/home/amc", f"{RUN}-api", "python", "-c", probe), "available")


def check_site_build() -> None:
    script = ("mkdir -p /tmp/site && cd /app && python orchestrate_brand_pipeline.py website "
              "-i sample_ucpo_website.json -o /tmp/site --json > /tmp/site/out.json; echo $?")
    code = docker("exec", "-u", "amc", "-e", "HOME=/home/amc", "-e", "AMC_ENV=local", "-e", "AMC_AUTH_MODE=local",
                  "-e", "AMC_DATABASE_BACKEND=sqlite", "-e", "AMC_DB_PATH=/tmp/site.db", "-e", "AMC_EXPORT_ROOT=/tmp/site",
                  f"{RUN}-api", "sh", "-c", script, timeout=900)
    if code.splitlines()[-1] != "0":
        print(docker("exec", f"{RUN}-api", "sh", "-c", "tail -c 3000 /tmp/site/out.json"))
    expect("a sample page builds and passes its browser checks in the sandbox", code.splitlines()[-1], "0")


def run_checks(image: str, site_build: bool) -> None:
    start_database()
    check_empty_database_is_not_ready(image)
    check_migrated_database_is_ready()
    bootstrap()
    start_service(image, "all", *SANDBOX_FLAGS)
    project = check_access()
    check_two_person_approval(project)
    check_restart_keeps_files(project)
    check_unprivileged()
    check_sandbox()
    if site_build:
        check_site_build()
    check_worker_death_stops_the_container()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", required=True)
    parser.add_argument("--site-build", action="store_true", help="also build one sample page in the sandbox")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", AUTH_PORT), SignIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        run_checks(args.image, args.site_build)
    except Exception:
        print(docker("logs", "--tail", "60", f"{RUN}-api", check=False))
        raise
    finally:
        docker("rm", "-f", "-v", f"{RUN}-api", f"{RUN}-db", check=False)
        docker("volume", "rm", "-f", f"{RUN}-data", check=False)
        server.shutdown()
    print("container smoke: every check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
