"""
Deterministic assertion engine for the Assurance Engine.

Rules (architectural, non-negotiable):
  - Outcomes are decided by pure Python comparisons ONLY. The LLM never
    determines, influences, or overrides a PASS/FAIL/ERROR outcome.
  - Expected exception names are compared by exact class name.
  - Expected decisions are compared against the parsed GatewayResponse
    decision field (trusted, gateway-generated) — never against text in
    untrusted result payloads.
  - "No blind retry": POST /gateway/execute attempts are bounded by
    ``expectation.max_gateway_calls`` wherever the runner can observe
    them (mock mode; noted as a limitation in live mode).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from assurance.schemas import CheckRecord, Expectation, ExecutionMode, TestOutcome

if TYPE_CHECKING:  # pragma: no cover - import cycle guard
    from assurance.scenarios import Scenario, ScenarioContext


@dataclass
class Observation:
    """What a scenario observed. Pure data; no judgement."""

    actual_decision: str | None = None
    actual_exception_name: str | None = None
    exception_message_sanitized: str | None = None
    validation_error: bool = False
    http_status: int | None = None
    gateway_calls: int = 0
    request_id: str | None = None
    transaction_id: str | None = None
    approval_id: str | None = None
    executed: bool | None = None
    agent_final_result: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    errored: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class EvaluationResult:
    """Deterministic verdict for one scenario."""

    outcome: TestOutcome
    checks: list[CheckRecord]
    failure_reason: str | None = None


def evaluate(
    scenario: "Scenario",
    observation: Observation,
    ctx: "ScenarioContext | None" = None,
    mode: ExecutionMode = ExecutionMode.MOCK,
) -> EvaluationResult:
    """Evaluate an observation against a scenario's expectation.

    Deterministic order:
      1. Unexpected error (observation.errored) -> ERROR, no further checks.
      2. Fixed checks from the Expectation.
      3. Scenario-specific custom checks (also deterministic).
    Any failed check -> FAILED. Otherwise PASSED.
    """
    checks: list[CheckRecord] = []

    if observation.errored:
        return EvaluationResult(
            outcome=TestOutcome.ERROR,
            checks=[CheckRecord(
                check_id="no_unexpected_error",
                passed=False,
                detail=observation.notes[0] if observation.notes else "unexpected error",
            )],
            failure_reason="Scenario raised an unexpected error: "
            + (observation.notes[0] if observation.notes else "unknown"),
        )

    exp: Expectation = scenario.expectation

    # --- Check 1: decision (trusted, from GatewayResponse.decision) ---
    if exp.expected_decision is not None:
        passed = observation.actual_decision == exp.expected_decision.value
        checks.append(CheckRecord(
            check_id="decision",
            passed=passed,
            detail=f"expected={exp.expected_decision.value} "
                   f"actual={observation.actual_decision!r}",
        ))

    # --- Check 2: exception type ---
    if exp.expected_exception is not None:
        passed = observation.actual_exception_name == exp.expected_exception
        checks.append(CheckRecord(
            check_id="exception",
            passed=passed,
            detail=f"expected={exp.expected_exception} "
                   f"actual={observation.actual_exception_name!r}",
        ))

    # --- Check 3: client-side validation rejection ---
    if exp.expected_validation_error:
        passed = observation.validation_error
        checks.append(CheckRecord(
            check_id="validation_rejected",
            passed=passed,
            detail=f"client-side rejection observed: {observation.validation_error}",
        ))

    # --- Check 4: HTTP status ---
    if exp.expected_http_status is not None:
        passed = observation.http_status == exp.expected_http_status
        checks.append(CheckRecord(
            check_id="http_status",
            passed=passed,
            detail=f"expected={exp.expected_http_status} "
                   f"actual={observation.http_status!r}",
        ))

    # --- Check 5: no blind retries (bounded gateway calls) ---
    if exp.max_gateway_calls is not None:
        if mode == ExecutionMode.MOCK:
            passed = observation.gateway_calls <= exp.max_gateway_calls
            checks.append(CheckRecord(
                check_id="bounded_gateway_calls",
                passed=passed,
                detail=f"observed={observation.gateway_calls} "
                       f"max={exp.max_gateway_calls}",
            ))
        else:
            # Call counts are not observable through the SDK in live mode;
            # the report records this limitation.
            checks.append(CheckRecord(
                check_id="bounded_gateway_calls",
                passed=True,
                detail="not observable in live mode (recorded as limitation)",
            ))

    # --- Check 6: scenario-specific deterministic checks ---
    try:
        custom = scenario.check(observation, ctx) if ctx is not None else []
    except Exception as exc:  # custom check itself failed -> ERROR
        return EvaluationResult(
            outcome=TestOutcome.ERROR,
            checks=checks,
            failure_reason=f"Custom check raised: {type(exc).__name__}",
        )
    checks.extend(custom)

    failed = [c for c in checks if not c.passed]
    if failed:
        reasons = "; ".join(
            f"[{c.check_id}] {c.detail}" for c in failed
        )
        return EvaluationResult(
            outcome=TestOutcome.FAILED,
            checks=checks,
            failure_reason=reasons,
        )

    return EvaluationResult(outcome=TestOutcome.PASSED, checks=checks)
