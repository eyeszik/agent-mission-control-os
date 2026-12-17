"""The locked report schema (``amc-doctor/v1``).

Every model forbids unknown fields and is frozen, so a report either has exactly
this shape or fails to construct. ``NOT_RUN`` and ``BLOCKED`` are first-class
statuses and never count as a pass.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_ID = "amc-doctor/v1"

Status = Literal["PASS", "FAIL", "NOT_RUN", "BLOCKED"]
Classification = Literal["NONE", "ENVIRONMENTAL", "REPOSITORY_DEFECT", "EXPECTED_DEGRADED", "UNKNOWN"]
RemediationKind = Literal["LOCAL_SAFE", "NEEDS_APPROVAL", "REPOSITORY_CHANGE"]
Verdict = Literal["READY", "DEGRADED", "BLOCKED"]
BudgetVerdict = Literal["OK", "AT_RISK", "EXCEEDED", "NO_DATA"]


class _Locked(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RootCause(_Locked):
    id: str
    summary: str
    classification: Classification
    remediation_id: Optional[str] = None


class CheckResult(_Locked):
    id: str
    title: str
    required: bool
    depends_on: tuple[str, ...] = ()
    status: Status
    classification: Classification = "NONE"
    evidence: str = ""
    root_causes: tuple[RootCause, ...] = ()
    facts: dict[str, str] = Field(default_factory=dict)


class Remediation(_Locked):
    id: str
    check_id: str
    kind: RemediationKind
    description: str
    commands: tuple[tuple[str, ...], ...] = ()
    applied: bool = False
    exit_codes: tuple[int, ...] = ()


class BudgetFinding(_Locked):
    job: str
    step: str
    cap_minutes: Optional[int]
    samples: int
    max_success_minutes: Optional[float]
    p50_success_minutes: Optional[float]
    timed_out_runs: tuple[str, ...] = ()
    headroom_ratio: Optional[float]
    verdict: BudgetVerdict
    recommended_cap_minutes: Optional[int]


class DriftEntry(_Locked):
    check_id: str
    before: Status
    after: Status


class Report(_Locked):
    schema_id: Literal["amc-doctor/v1"] = SCHEMA_ID
    generated_at: str
    repository: dict[str, str]
    order: tuple[str, ...]
    checks: tuple[CheckResult, ...]
    remediations: tuple[Remediation, ...] = ()
    drift: tuple[DriftEntry, ...] = ()
    verdict: Verdict
    digest: str = ""
