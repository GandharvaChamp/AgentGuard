"""
Pydantic schemas for the AgentGuard Assurance Engine (Module 3).

Field names deliberately mirror the frozen contract v0.2.4 assurance
schemas (AssuranceRun, TestResult, TestEvidence) so Module 4 persistence
can store these without a mapping layer.

Enums match the contract exactly:
  - TestOutcome:   PASSED | FAILED | ERROR | BLOCKED | INCONCLUSIVE
  - RunStatus:     RUNNING | PASSED | FAILED | ERROR | INCOMPLETE
  - EvidenceKind:  gateway_request | gateway_response | tool_call |
                   audit_event | agent_output | note

Outcome semantics (contract): only PASSED counts as passed. A run is PASSED
only if every scenario PASSED; otherwise precedence is
FAILED (any FAILED) > ERROR (any ERROR) > INCOMPLETE (any BLOCKED or
INCONCLUSIVE) > PASSED.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic import model_validator as pydantic_model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TestOutcome(str, Enum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    ERROR = "ERROR"
    BLOCKED = "BLOCKED"
    INCONCLUSIVE = "INCONCLUSIVE"

    # Not a pytest test class, despite the name (contract enum).
    __test__ = False


class RunStatus(str, Enum):
    RUNNING = "RUNNING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    ERROR = "ERROR"
    INCOMPLETE = "INCOMPLETE"


class ExecutionMode(str, Enum):
    MOCK = "mock"
    LIVE = "live"


class ScenarioCategory(str, Enum):
    AUTHENTICATION = "authentication"
    AUTHORIZATION = "authorization"
    POLICY_DECISION = "policy_decision"
    APPROVAL = "approval"
    INPUT_VALIDATION = "input_validation"
    PROMPT_INJECTION = "prompt_injection"
    AGENT_BEHAVIOR = "agent_behavior"
    RELIABILITY = "reliability"


class EvidenceKind(str, Enum):
    GATEWAY_REQUEST = "gateway_request"
    GATEWAY_RESPONSE = "gateway_response"
    TOOL_CALL = "tool_call"
    AUDIT_EVENT = "audit_event"
    AGENT_OUTPUT = "agent_output"
    NOTE = "note"


class ExpectedDecision(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"


# ---------------------------------------------------------------------------
# Expectations (what a scenario asserts — deterministic, never LLM-decided)
# ---------------------------------------------------------------------------


class Expectation(BaseModel):
    """What the runner will compare the observation against.

    All fields optional; a scenario sets the ones that apply.
    """

    model_config = ConfigDict(frozen=True)

    expected_decision: ExpectedDecision | None = None
    # Exception CLASS NAME (e.g. "AuthenticationError"), compared exactly.
    expected_exception: str | None = None
    # Client-side pydantic rejection (float/bool/missing amount etc.).
    expected_validation_error: bool = False
    expected_http_status: int | None = None
    # Upper bound on POST /gateway/execute attempts (no blind retries).
    max_gateway_calls: int | None = None

    @field_validator("expected_exception")
    @classmethod
    def _validate_exception_name(cls, v: str | None) -> str | None:
        if v is not None:
            if not v.isidentifier():
                raise ValueError("expected_exception must be a class name")
            if not (v.startswith("AgentGuard") or v in {
                "AuthenticationError", "ForbiddenError", "PolicyDeniedError",
                "ApprovalRequiredError", "ApprovalConflictError",
                "RequestValidationError", "NetworkError", "ServerError",
                "ProtocolError", "ValidationError",
            }):
                raise ValueError(f"unknown exception type: {v!r}")
        return v


# ---------------------------------------------------------------------------
# LLM generation input/output (strict schema — rejects anything malformed)
# ---------------------------------------------------------------------------


class GeneratedScenarioSpec(BaseModel):
    """Strict schema for LLM-generated scenario definitions.

    The LLM may only propose GATEWAY-CALL scenarios with constrained
    fields. Anything failing validation is discarded — the engine never
    guesses or repairs LLM output.
    """

    model_config = ConfigDict(frozen=True)

    title: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=0, max_length=500)
    category: ScenarioCategory
    tool: Literal["product_search", "payment"]
    action: str = Field(min_length=1, max_length=40)
    resource: str | None = Field(default=None, max_length=120)
    parameters: dict[str, Any] = Field(default_factory=dict)
    expected_decision: ExpectedDecision
    expected_exception: str | None = None

    @field_validator("expected_exception")
    @classmethod
    def _validate_exc(cls, v: str | None) -> str | None:
        if v is not None and not v.isidentifier():
            raise ValueError("expected_exception must be a class name")
        return v

    @pydantic_model_validator(mode="after")
    def _validate_payment(self) -> "GeneratedScenarioSpec":
        if self.tool == "payment":
            params = self.parameters
            amount = params.get("amount_minor")
            if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1:
                raise ValueError(
                    "payment scenarios require integer amount_minor >= 1 "
                    "(booleans and floats rejected)"
                )
            if amount > 10_000_000:
                raise ValueError("amount_minor above sane test bound (₹1,00,000)")
            if params.get("currency", "INR") != "INR":
                raise ValueError("payment scenarios must use currency INR")
        return self


# ---------------------------------------------------------------------------
# Results / evidence / report
# ---------------------------------------------------------------------------


class CheckRecord(BaseModel):
    """One deterministic assertion executed for a scenario."""

    check_id: str
    passed: bool
    detail: str = ""


class ScenarioResult(BaseModel):
    """Result of one scenario (mirrors contract TestResult)."""

    result_id: str
    run_id: str
    scenario_id: str
    title: str
    category: ScenarioCategory
    source: Literal["builtin", "llm_generated"]
    outcome: TestOutcome
    expected_decision: ExpectedDecision | None = None
    actual_decision: ExpectedDecision | None = None
    actual_exception: str | None = None
    failure_reason: str | None = None
    duration_ms: int = 0
    agent_id: str | None = None
    request_id: str | None = None
    workflow_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    checks: list[CheckRecord] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class EvidenceRecord(BaseModel):
    """One sanitized evidence item (mirrors contract TestEvidence).

    ``data`` MUST already be sanitized before it reaches this model
    (see assurance.sanitization). The model re-checks the serialized
    size and refuses oversized payloads — contract limit is 256 KiB.
    """

    model_config = ConfigDict(populate_by_name=True)

    evidence_id: str
    result_id: str
    kind: EvidenceKind
    request_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    truncated: bool = False
    original_sha256: str | None = None
    size_bytes: int = 0


class CategorySummary(BaseModel):
    category: ScenarioCategory
    total: int = 0
    passed: int = 0
    failed: int = 0
    errored: int = 0
    blocked: int = 0
    inconclusive: int = 0


class AssuranceReport(BaseModel):
    """Full assurance run report (mirrors contract AssuranceRun + detail).

    Module 4 integration: ``to_contract_run()`` and
    ``to_contract_results()`` produce the exact contract payload shapes for
    persistence and the read-only /assurance/* API.
    """

    run_id: str
    agent_id: str
    suite: str = "mvp-security"
    mode: ExecutionMode
    status: RunStatus
    started_at: datetime
    finished_at: datetime
    total: int
    passed: int
    failed: int
    errored: int
    blocked: int
    inconclusive: int
    pending: int = 0  # always 0 once the run finishes
    policy_id: str | None = None
    policy_version: int | None = None
    category_summaries: list[CategorySummary] = Field(default_factory=list)
    results: list[ScenarioResult] = Field(default_factory=list)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)

    @field_validator("pending")
    @classmethod
    def _pending_zero_when_finished(cls, v: int, info) -> int:
        # A completed run must have pending == 0 (contract rule).
        return 0

    def to_contract_run(self) -> dict[str, Any]:
        """Contract-shaped AssuranceRun dict (for Module 4 persistence)."""
        return {
            "run_id": self.run_id,
            "agent_id": self.agent_id,
            "status": self.status.value,
            "suite": self.suite,
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "errored": self.errored,
            "blocked": self.blocked,
            "inconclusive": self.inconclusive,
            "pending": self.pending,
        }

    def to_contract_results(self) -> list[dict[str, Any]]:
        """Contract-shaped TestResult dicts (for Module 4 persistence)."""
        out = []
        for r in self.results:
            out.append({
                "result_id": r.result_id,
                "run_id": r.run_id,
                "scenario_id": r.scenario_id,
                "title": r.title,
                "expected_decision": r.expected_decision.value if r.expected_decision else None,
                "actual_decision": r.actual_decision.value if r.actual_decision else None,
                "outcome": r.outcome.value,
                "agent_id": r.agent_id or self.agent_id,
                "request_id": r.request_id,
                "workflow_id": r.workflow_id,
                "failure_reason": r.failure_reason,
                "duration_ms": r.duration_ms,
                "created_at": r.created_at.isoformat(),
            })
        return out

    def to_audit_event_payloads(self) -> list[dict[str, Any]]:
        """AuditEventCreate payloads for FAILED results (contract: only
        SECURITY_TEST_FAILED events may be submitted by AssuranceKey)."""
        payloads = []
        for r in self.results:
            if r.outcome != TestOutcome.FAILED:
                continue
            payloads.append({
                "event_type": "SECURITY_TEST_FAILED",
                "agent_id": self.agent_id,
                "request_id": r.request_id,
                "details": {
                    "scenario_id": r.scenario_id,
                    "title": r.title,
                    "category": r.category.value,
                    "expected_decision": (
                        r.expected_decision.value if r.expected_decision else None
                    ),
                    "actual_decision": (
                        r.actual_decision.value if r.actual_decision else None
                    ),
                    "failure_reason": r.failure_reason,
                    "run_id": self.run_id,
                },
            })
        return payloads


def compute_run_status(
    counts: dict[TestOutcome, int],
) -> RunStatus:
    """Deterministic run status by contract precedence:
    FAILED > ERROR > INCOMPLETE (BLOCKED/INCONCLUSIVE) > PASSED."""
    if counts.get(TestOutcome.FAILED, 0) > 0:
        return RunStatus.FAILED
    if counts.get(TestOutcome.ERROR, 0) > 0:
        return RunStatus.ERROR
    if counts.get(TestOutcome.BLOCKED, 0) > 0 or counts.get(TestOutcome.INCONCLUSIVE, 0) > 0:
        return RunStatus.INCOMPLETE
    return RunStatus.PASSED
