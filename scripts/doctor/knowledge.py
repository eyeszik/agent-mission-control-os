"""RETRIEVE/REASON stage: root-cause signatures and the remediation catalogue.

Every signature below was diagnosed on a real run of this repository; the
evidence text it matches is what the failing tool actually printed. The same
table drives live probes (``run``) and log triage (``explain``), so a CI log and
a local probe reach the same root cause and the same fix.

Remediation commands are fixed argv tuples, never built from evidence text, so
nothing a log or a probe prints can change what ``--apply`` executes. Only
``LOCAL_SAFE`` entries are ever executed, and only with ``--apply``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from scripts.doctor.schema import Classification, RemediationKind, RootCause


@dataclass(frozen=True)
class RemediationTemplate:
    id: str
    kind: RemediationKind
    description: str
    commands: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class Signature:
    id: str
    pattern: re.Pattern[str]
    classification: Classification
    summary: str
    remediation_id: str
    fallback: bool = False  # used only when no specific signature matched


def _sig(id_: str, pattern: str, classification: Classification, summary: str, remediation: str,
         fallback: bool = False) -> Signature:
    return Signature(id_, re.compile(pattern, re.I), classification, summary, remediation, fallback)


REMEDIATIONS: dict[str, RemediationTemplate] = {r.id: r for r in (
    RemediationTemplate("PNPM_INSTALL", "LOCAL_SAFE", "Install workspace dependencies from the lockfile.",
                        (("pnpm", "install", "--frozen-lockfile"),)),
    RemediationTemplate("BUILD_SHARED", "LOCAL_SAFE", "Build @amc/shared, which apps/web imports from dist.",
                        (("pnpm", "--filter", "@amc/shared", "build"),)),
    RemediationTemplate("PLAYWRIGHT_INSTALL", "LOCAL_SAFE",
                        "Install the Chromium revision pinned by apps/web's @playwright/test.",
                        (("pnpm", "--filter", "@amc/web", "exec", "playwright", "install", "chromium"),)),
    RemediationTemplate("GIT_UNSHALLOW", "LOCAL_SAFE",
                        "Fetch full history; the migration round-trip test needs the prior baseline commit.",
                        (("git", "fetch", "--unshallow", "origin"),)),
    RemediationTemplate("START_POSTGRES", "NEEDS_APPROVAL",
                        "Start the local PostgreSQL service (pg_lsclusters lists it; pg_ctlcluster <ver> main start)."),
    RemediationTemplate("START_LOCAL_STACK", "NEEDS_APPROVAL",
                        "Start the backend and frontend on loopback (README, Local setup steps 3 and 4) and re-run "
                        "with --backend/--frontend; long-running servers are never started by --apply."),
    RemediationTemplate("APPLY_MIGRATIONS", "NEEDS_APPROVAL",
                        "Apply supabase/ci/supabase_shim.sql, then every supabase/migrations/*.sql in order, "
                        "to a disposable database only (the CI backend-postgres job's loop)."),
    RemediationTemplate("SANDBOX_ALTERNATIVES_FIX", "REPOSITORY_CHANGE",
                        "Bind /etc/alternatives read-only in services/langgraph/agency/ucpo/sandbox.py "
                        "(_SYSTEM_DIRS) and regenerate manifest.json."),
    RemediationTemplate("HOST_LIBRARY", "NEEDS_APPROVAL",
                        "Reinstall the package that owns the missing shared library (dpkg -S <lib>)."),
    RemediationTemplate("CI_BUDGET", "REPOSITORY_CHANGE",
                        "Measure the step with `amc_doctor.py budget` and raise its timeout-minutes to the "
                        "recommended cap, recording the samples in the step comment."),
    RemediationTemplate("SYNC_WITH_BASE", "REPOSITORY_CHANGE",
                        "Merge the base branch: the dependency pins were fixed there (constraints-council.txt)."),
    RemediationTemplate("REGENERATE_MANIFEST", "REPOSITORY_CHANGE",
                        "Regenerate manifest.json with the CLAUDE.md snippet after a deliberate edit to a pinned "
                        "file; never copy a printed hash by hand."),
    RemediationTemplate("PROVIDER_SECRET", "NEEDS_APPROVAL",
                        "Save a network secret for the provider host (Gemini: generativelanguage.googleapis.com, "
                        "header x-goog-api-key) and run with a placeholder key; degraded mode is otherwise expected."),
)}

SIGNATURES: tuple[Signature, ...] = (
    _sig("SANDBOX_ALTERNATIVES_MOUNT", r"lib(?:blas|lapack)\.so\.3: cannot open shared object file",
         "REPOSITORY_DEFECT", "Sandbox chroot lacks /etc/alternatives, so Debian alternatives symlinks dangle.",
         "SANDBOX_ALTERNATIVES_FIX"),
    _sig("PLAYWRIGHT_REVISION_MISSING", r"Executable doesn't exist at \S*(?:chromium|headless)",
         "ENVIRONMENTAL", "The Chromium build pinned by @playwright/test is not installed.", "PLAYWRIGHT_INSTALL"),
    _sig("SHALLOW_CLONE", r"is not in this clone|shallow clone|is-shallow-repository: true",
         "ENVIRONMENTAL", "The clone is shallow; history-dependent tests cannot reach their baseline.",
         "GIT_UNSHALLOW"),
    _sig("MIGRATIONS_NOT_APPLIED", r'relation "amc\.\w+" does not exist|UndefinedTable|amc schema absent',
         "ENVIRONMENTAL", "The PostgreSQL database has not had the shim and migrations applied.",
         "APPLY_MIGRATIONS"),
    # Only PostgreSQL-shaped refusals: a bare "Connection refused" from a stopped app server is LIVE_SERVER_DOWN.
    _sig("POSTGRES_UNREACHABLE",
         r"connection to server .* failed|could not connect to server|(?:port 5432|postgres\S*)[^\n]{0,120}Connection refused",
         "ENVIRONMENTAL", "PostgreSQL is not accepting connections.", "START_POSTGRES"),
    _sig("LIVE_SERVER_DOWN", r"unreachable: <urlopen error \[Errno 111\]|unreachable: [^\n]*Connection refused",
         "ENVIRONMENTAL", "Nothing is listening at the URL given; the server is stopped, not broken.",
         "START_LOCAL_STACK"),
    _sig("CI_STEP_TIMEOUT", r"has timed out after \d+ minutes", "ENVIRONMENTAL",
         "A CI step hit its timeout-minutes cap; runtime has reached the budget.", "CI_BUDGET"),
    _sig("COUNCIL_EXTRA_UNRESOLVABLE", r"No solution found when resolving dependencies[\s\S]{0,800}\[council\]",
         "REPOSITORY_DEFECT", "The council extra cannot resolve against its constraints on this branch.",
         "SYNC_WITH_BASE"),
    _sig("SANDBOX_MOUNT_MISSING", r"sandbox mount path is missing or not absolute", "ENVIRONMENTAL",
         "A path the sandbox binds (usually node_modules) does not exist in this checkout.", "PNPM_INSTALL"),
    _sig("NODE_MODULES_MISSING", r"node_modules is not installed|Cannot find module|ERR_MODULE_NOT_FOUND",
         "ENVIRONMENTAL", "Workspace Node dependencies are not installed.", "PNPM_INSTALL"),
    _sig("SHARED_DIST_MISSING", r"packages/shared/dist", "ENVIRONMENTAL",
         "@amc/shared has not been built.", "BUILD_SHARED"),
    _sig("MANIFEST_DRIFT", r"manifest drift for \S+", "REPOSITORY_DEFECT",
         "A hash-pinned file changed without regenerating manifest.json.", "REGENERATE_MANIFEST"),
    _sig("PROVIDER_CREDENTIAL_ABSENT", r"FALLBACK_DEGRADED|provider credentials unavailable",
         "EXPECTED_DEGRADED", "No provider credential; generation is degraded by design.", "PROVIDER_SECRET"),
    _sig("HOST_SHARED_LIBRARY_MISSING", r"error while loading shared libraries: \S+", "ENVIRONMENTAL",
         "A shared library is missing on the host.", "HOST_LIBRARY", fallback=True),
)


def classify(text: str) -> tuple[RootCause, ...]:
    """Specific matches in table order; fallbacks only when nothing specific matched."""
    hits = [s for s in SIGNATURES if s.pattern.search(text)]
    specific = [s for s in hits if not s.fallback]
    chosen = specific or hits
    return tuple(RootCause(id=s.id, summary=s.summary, classification=s.classification,
                           remediation_id=s.remediation_id) for s in chosen)
