"""API-visible shapes of the marketing methods. Zod twin: ``packages/shared/src/schemas/marketingMethods.ts``."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from services.langgraph.agency.skills.marketing.router import MAX_METHODS

BRIEF_SCHEMA = "amc-marketing-method-brief/v1"
Phase = Literal["DISCOVERY", "STRATEGY", "PRODUCTION", "DISTRIBUTION", "MEASUREMENT", "OPTIMIZATION"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RouteRequest(_Model):
    objective: str = Field(min_length=1, max_length=4000)
    role_id: str | None = Field(default=None, max_length=80)
    phase: Phase | None = None
    brand_id: str | None = Field(default=None, max_length=120)
    available_inputs: list[str] | None = Field(default=None, max_length=40)


class BriefRequest(RouteRequest):
    role_id: str = Field(min_length=1, max_length=80)
    method_ids: list[str] = Field(default_factory=list, max_length=MAX_METHODS)  # empty: route the objective


class MethodView(_Model):
    method_id: str
    category: str
    capability: str
    allowed_phases: list[str]
    required_inputs: list[str]
    identity_required: bool
    roles: list[str]


class CatalogView(_Model):
    methods: list[MethodView]
    source_configured: bool
    # Roles whose briefs a campaign run can use: those with a generating pipeline stage.
    guidable_roles: list[str] = Field(default_factory=list)


class IdentityView(_Model):
    brand_id: str | None
    approved: bool
    resolution_hash: str | None
    gap: str | None


class SelectionView(_Model):
    method_id: str
    score: float
    readiness: str
    capability: str


class RouteView(_Model):
    status: str
    selected: list[SelectionView]
    identity: IdentityView


class BriefMethod(_Model):
    method_id: str
    capability: str
    artifact_type: str
    required_inputs: list[str]
    procedure_status: str
    procedure_sha256: str | None


class BriefDocument(_Model):
    # not "schema": that name belongs to BaseModel
    brief_schema: str
    objective: str
    role_id: str
    methods: list[BriefMethod] = Field(max_length=MAX_METHODS)  # a stored brief may be hand written
    identity: IdentityView
    authority: str


class BriefView(_Model):
    artifact_id: str
    version: int
    content_hash: str
    action: str
    brief: BriefDocument


class BriefDetail(_Model):
    artifact_id: str
    version: int
    content_hash: str
    identity_current: bool | None  # None: the reader may not resolve that brand
    brief: BriefDocument


class BriefSummary(_Model):
    artifact_id: str
    version: int
    content_hash: str
    status: str
    role_id: str
    objective: str
    method_ids: list[str]


class BriefList(_Model):
    briefs: list[BriefSummary]
