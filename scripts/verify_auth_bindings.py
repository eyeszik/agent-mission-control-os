#!/usr/bin/env python3
"""Deterministic auth/hosting binding verifier (task node: auth-bind-check).

This validator answers one question only: *are the Supabase authentication and
hosting binding contracts (web app and API image) structurally complete and fail-closed?*

It deliberately does NOT contact Supabase or Vercel and does NOT accept live
credentials. A verifier that needed real secrets could not run in CI, and
importing secrets into the repository is precisely the failure this gate
exists to prevent. Live binding remains an operator action performed in the
Supabase and Vercel dashboards; this gate proves the code is ready to receive
those values and refuses to let credentials be committed alongside it.

Failure semantics are BLOCK: any violation exits non-zero with the specific
contract that was broken.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Environment keys that must be *declared* in .env.example so an operator can
# see the full binding surface, and must be declared *empty* so no credential
# is ever carried in the repository.
SUPABASE_SECRET_KEYS = (
    "SUPABASE_URL",
    "SUPABASE_PUBLISHABLE_KEY",
    "NEXT_PUBLIC_SUPABASE_URL",
    "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY",
)

# Credential shapes that must never appear in a tracked configuration file.
CREDENTIAL_PATTERNS = (
    (re.compile(r"\beyJ[A-Za-z0-9_-]{20,}\."), "JWT-shaped literal"),
    (re.compile(r"\bsb[ps]_[A-Za-z0-9_-]{20,}"), "Supabase key literal"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), "OpenAI-style key literal"),
    (re.compile(r"\bpostgres(?:ql)?://[^\s\"']*:[^\s\"'@]+@"), "database URL with inline password"),
)


class BindingError(SystemExit):
    def __init__(self, message: str) -> None:
        super().__init__(f"auth-bind-check BLOCK: {message}")


def _read(relative: str) -> str:
    path = ROOT / relative
    if not path.is_file():
        raise BindingError(f"required binding file is missing: {relative}")
    return path.read_text(encoding="utf-8")


def _env_declarations(text: str) -> dict[str, str]:
    declarations: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        declarations[key.strip()] = value.strip()
    return declarations


def check_env_contract() -> None:
    """.env.example must declare the full Supabase surface and hold no values."""
    declarations = _env_declarations(_read(".env.example"))

    for key in SUPABASE_SECRET_KEYS:
        if key not in declarations:
            raise BindingError(f".env.example does not declare {key}")
        if declarations[key]:
            raise BindingError(
                f".env.example assigns a value to {key}; credential values belong in the "
                "Vercel/Supabase dashboards, never in the repository"
            )

    # The auth mode selector must be present and must default to the safe mode.
    if declarations.get("AMC_AUTH_MODE") != "local":
        raise BindingError(".env.example must default AMC_AUTH_MODE to local")
    if declarations.get("AMC_ENV") != "local":
        raise BindingError(".env.example must default AMC_ENV to local")


def check_production_config_gate() -> None:
    """Production runtime must refuse to boot outside the supabase/postgres pair."""
    config = _read("services/langgraph/app/config.py")
    required_clauses = (
        ("AMC_AUTH_MODE must be supabase", "production must reject non-supabase auth modes"),
        ("AMC_DATABASE_BACKEND must be postgres", "production must reject non-postgres persistence"),
        ("SUPABASE_URL", "production must require SUPABASE_URL"),
        ("SUPABASE_PUBLISHABLE_KEY", "production must require SUPABASE_PUBLISHABLE_KEY"),
    )
    for token, explanation in required_clauses:
        if token not in config:
            raise BindingError(f"app/config.py missing production gate: {explanation}")


def check_tenant_binding_is_server_derived() -> None:
    """EC-001: tenant scope must come from the verified token, not client headers."""
    auth = _read("services/langgraph/security/auth.py")
    if "list_active_memberships" not in auth:
        raise BindingError(
            "auth.py must resolve tenant scope through server-side memberships, "
            "not through client-supplied identity"
        )
    if "_verify_supabase_user" not in auth:
        raise BindingError("auth.py must verify the bearer token against Supabase before trusting it")
    # A requested tenant may be *named* by a header, but it must be checked
    # against the membership set rather than accepted.
    if "outside authenticated membership scope" not in auth:
        raise BindingError(
            "auth.py must reject a requested tenant that falls outside the authenticated "
            "membership set (EC-001 tenant substitution)"
        )


def check_web_manifest() -> None:
    """The web app deploys to Vercel as a Next.js project."""
    web = json.loads(_read("apps/web/vercel.json"))
    if web.get("framework") != "nextjs":
        raise BindingError("apps/web/vercel.json must declare the nextjs framework")


def check_api_image() -> None:
    """The API runs as a container: production settings by default, and never as a request-limited function.

    EC-006: a run executes inside its request, so a function time limit would cut it off half way. The image
    also refuses to be reachable from other hosts unless bearer-token authentication is on.
    """
    image = _read("Dockerfile")
    for token in ("AMC_ENV=production", "AMC_AUTH_MODE=supabase", "AMC_DATABASE_BACKEND=postgres",
                  "AMC_PUBLICATION_MODE=disabled", "AMC_PAID_MEDIA_MODE=disabled", "infra/run/amc-container.sh"):
        if token not in image:
            raise BindingError(f"Dockerfile must set {token}")
    if "setpriv --reuid amc" not in _read("infra/run/amc-container.sh"):
        raise BindingError("infra/run/amc-container.sh must drop root before starting a service")
    if '"$AMC_AUTH_MODE" != supabase' not in _read("infra/run/amc-api.sh"):
        raise BindingError("infra/run/amc-api.sh must refuse a non-loopback address without Supabase authentication")
    if (ROOT / "services/langgraph/vercel.json").exists():
        raise BindingError("services/langgraph/vercel.json must not return: the API cannot run as a Vercel function")


def check_no_committed_credentials() -> None:
    """Stop rule: no credential-shaped literal in any tracked config surface."""
    surfaces = [
        ".env.example",
        "apps/web/vercel.json",
        "Dockerfile",
        "infra/cloudflare/wrangler.example.toml",
    ]
    for relative in surfaces:
        path = ROOT / relative
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for pattern, description in CREDENTIAL_PATTERNS:
            if pattern.search(text):
                raise BindingError(f"{relative} appears to contain a {description}")


def main() -> None:
    check_env_contract()
    check_production_config_gate()
    check_tenant_binding_is_server_derived()
    check_web_manifest()
    check_api_image()
    check_no_committed_credentials()
    print("auth-bind-check: Supabase, web and API image binding contracts verified (no live credentials required)")


if __name__ == "__main__":
    try:
        main()
    except BindingError as exc:
        print(str(exc), file=sys.stderr)
        raise
