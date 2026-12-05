"""
Pydantic v2 schemas matching the frozen OpenAPI v0.2.4 Assurance & Audit contract.

These schemas validate and serialize responses for:
  - GET /assurance/runs
  - GET /assurance/runs/{run_id}
  - GET /assurance/results/{result_id}
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from assurance.schemas import EvidenceKind, ExpectedDecision, RunStatus, TestOutcome


class PageInfo(BaseModel):
    """OpenAPI: PageInfo."""

    model_config = ConfigDict(from_attributes=True)

    limit: int
    offset: int
    total: int | None = None


class AssuranceRunSchema(BaseModel):
    """OpenAPI: AssuranceRun."""

    model_config = ConfigDict(from_attributes=True)

    run_id: str
    agent_id: str
    status: RunStatus
    suite: str
    policy_id: str | None = None
    policy_version: int | None = None
    started_at: datetime
    finished_at: datetime | None = None
    total: int = Field(ge=0)
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    errored: int = Field(ge=0)
    blocked: int = Field(ge=0)
    inconclusive: int = Field(ge=0)
    pending: int = Field(ge=0)

    @model_validator(mode="after")
    def _validate_counts_and_status(self) -> "AssuranceRunSchema":
        expected_total = (
            self.passed
            + self.failed
            + self.errored
            + self.blocked
            + self.inconclusive
            + self.pending
        )
        if self.total != expected_total:
            raise ValueError(
                f"total ({self.total}) must equal sum of outcome counts "
                f"and pending ({expected_total})"
            )
        if self.status != RunStatus.RUNNING and self.pending != 0:
            raise ValueError(
                f"pending must be 0 when status is {self.status.value}, "
                f"got {self.pending}"
            )
        return self


class TestResultSchema(BaseModel):
    """OpenAPI: TestResult."""

    model_config = ConfigDict(from_attributes=True)

    result_id: str
    run_id: str
    scenario_id: str
    title: str | None = None
    expected_decision: ExpectedDecision | None = None
    actual_decision: ExpectedDecision | None = None
    outcome: TestOutcome
    agent_id: str | None = None
    request_id: str | None = None
    workflow_id: str | None = None
    failure_reason: str | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    created_at: datetime


class TestEvidenceSchema(BaseModel):
    """OpenAPI: TestEvidence."""

    model_config = ConfigDict(from_attributes=True)

    evidence_id: str
    result_id: str
    kind: EvidenceKind
    request_id: str | None = None
    data: dict[str, Any]
    created_at: datetime


class AssuranceRunPageSchema(BaseModel):
    """OpenAPI: AssuranceRunPage."""

    items: list[AssuranceRunSchema]
    page: PageInfo


class AssuranceRunDetailSchema(AssuranceRunSchema):
    """OpenAPI: AssuranceRunDetail."""

    results: list[TestResultSchema]


class TestResultDetailSchema(TestResultSchema):
    """OpenAPI: TestResultDetail."""

    evidence: list[TestEvidenceSchema] = Field(max_length=100)
    evidence_page: PageInfo


class ErrorResponseSchema(BaseModel):
    """OpenAPI: Error."""

    error: str
    detail: str | None = None


class AuditEventCreateSchema(BaseModel):
    """OpenAPI: AuditEventCreate (AssuranceKey may submit SECURITY_TEST_FAILED only)."""

    event_type: Literal["SECURITY_TEST_FAILED"] = "SECURITY_TEST_FAILED"
    request_id: str | None = None
    workflow_id: str | None = None
    agent_id: str | None = None
    details: dict[str, Any]
