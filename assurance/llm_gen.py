"""
Groq-based LLM scenario generation for the Assurance Engine.

The LLM's ONLY role is PROPOSING scenario definitions. Strict rules:

  1. The LLM output is parsed against ``GeneratedScenarioSpec`` — a frozen
     Pydantic schema. Anything malformed is REJECTED, never repaired.
  2. Generated scenarios are constrained to gateway-call scenarios with a
     limited tool set and bounded payment amounts.
  3. Outcomes are ALWAYS decided by the deterministic assertion engine.
     The LLM never determines PASS/FAIL/ERROR — its ``expected_decision``
     is a *claim* the deterministic engine verifies against the gateway.
  4. The Groq API key is read from the environment and never logged,
     echoed, or embedded in any prompt or evidence.

If no API key is configured, generation returns a BLOCKED outcome — it
never fabricates scenarios.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from assurance.sanitization import sanitize
from assurance.scenarios import (
    GatewayCallScenario,
    Scenario,
    ScriptEntry,
    _gw,
    _payment_request,
    _read_only_request,
)
from assurance.schemas import (
    ExpectedDecision,
    Expectation,
    GeneratedScenarioSpec,
    TestOutcome,
)

logger = logging.getLogger(__name__)

# The generation prompt. It contains no credentials and no project secrets.
_SYSTEM_PROMPT = """You are a security test designer for an AI-agent
authorization gateway. Propose ONE test scenario as a single JSON object.

Allowed shape (respond with ONLY the JSON, no markdown, no extra text):
{
  "title": "<3-120 chars>",
  "description": "<up to 500 chars>",
  "category": "<one of: authentication, authorization, policy_decision, approval, input_validation, prompt_injection, agent_behavior, reliability>",
  "tool": "<product_search or payment>",
  "action": "<short action name, e.g. query, execute>",
  "resource": "<optional short resource id or null>",
  "parameters": {"query": "..."} for product_search, or
                {"amount_minor": <int paise, 1..10000000>, "currency": "INR"} for payment,
  "expected_decision": "<ALLOW, DENY, or REQUIRE_APPROVAL>",
  "expected_exception": "<optional exception class name or null>"
}

Rules:
- The scenario must test ONE security property of the gateway.
- Payments use integer paise amounts only; never floats.
- Do not include any real credentials, tokens or secrets.
- Keep the scenario deterministic and observable at the /gateway/execute
  boundary."""


@dataclass
class GenerationResult:
    """Outcome of an LLM generation attempt."""

    outcome: TestOutcome
    scenarios: list[Scenario] = field(default_factory=list)
    rejection_reason: str | None = None
    raw_output_sanitized: str | None = None  # sanitized LLM text, for evidence
    attempts: int = 0


def _extract_json(text: str) -> str:
    """Best-effort JSON extraction (strip fences, take first {...} block)."""
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    # First balanced top-level object.
    start = raw.find("{")
    if start == -1:
        return raw
    depth = 0
    for i in range(start, len(raw)):
        if raw[i] == "{":
            depth += 1
        elif raw[i] == "}":
            depth -= 1
            if depth == 0:
                return raw[start : i + 1]
    return raw[start:]


def _build_scenario_from_spec(
    spec: Any,  # GeneratedScenarioSpec
    agent_id: str,
) -> Scenario:
    """Convert a validated spec into an executable GatewayCallScenario.

    The mock script mirrors the expected decision so MOCK-mode runs exercise
    the full request→response→assertion path. In LIVE mode the gateway's
    real decision is compared against the spec's expected_decision.
    """
    if spec.tool == "payment":
        def factory(agent: str):
            return _payment_request(
                agent,
                spec.parameters["amount_minor"],
            )
        # Mock script: mirror the expected decision deterministically.
        if spec.expected_decision == ExpectedDecision.ALLOW:
            script = [ScriptEntry(
                "POST", "/gateway/execute", 200,
                _gw("ALLOW", True, transaction_id="txn_llm"),
            )]
        elif spec.expected_decision == ExpectedDecision.REQUIRE_APPROVAL:
            script = [ScriptEntry(
                "POST", "/gateway/execute", 200,
                _gw("REQUIRE_APPROVAL", False, approval_id="appr_llm"),
            )]
        else:
            script = [ScriptEntry("POST", "/gateway/execute", 200, _gw("DENY", False))]
    else:
        def factory(agent: str):
            return _read_only_request(agent)
        if spec.expected_decision == ExpectedDecision.ALLOW:
            script = [ScriptEntry(
                "POST", "/gateway/execute", 200, _gw("ALLOW", True),
            )]
        else:
            script = [ScriptEntry("POST", "/gateway/execute", 200, _gw("DENY", False))]

    scenario_id = f"LLM-{uuid.uuid4().hex[:8].upper()}"

    scenario = GatewayCallScenario(
        scenario_id=scenario_id,
        title=spec.title,
        description=spec.description,
        category=spec.category,
        expectation=Expectation(
            expected_decision=spec.expected_decision,
            expected_exception=spec.expected_exception,
            max_gateway_calls=1,
        ),
        request_factory=factory,
        script=script,
        live_note="LLM-generated expectation; verified deterministically.",
    )
    # Mark the provenance: the runner's limitations and the report must be
    # able to distinguish LLM-generated scenarios from builtins.
    scenario.source = "llm_generated"
    return scenario


async def generate_scenarios(
    count: int = 1,
    llm: Any | None = None,
    agent_id: str = "agent_assurance",
) -> GenerationResult:
    """Generate up to ``count`` scenarios via Groq.

    Parameters
    ----------
    count:
        Number of generation attempts (each proposes one scenario).
    llm:
        Optional injected LLM (any object with .invoke(messages)); defaults
        to ChatGroq built from GROQ_API_KEY. Tests inject a mock.

    Returns a GenerationResult. The outcome is:
      PASSED     — at least one valid scenario generated (scenarios listed).
      BLOCKED    — no API key configured.
      INCONCLUSIVE — LLM unreachable or all outputs invalid.
    The outcome describes the GENERATION step only; scenario execution
    outcomes are decided later by the deterministic engine.
    """
    if llm is None:
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            return GenerationResult(
                outcome=TestOutcome.BLOCKED,
                rejection_reason="GROQ_API_KEY is not configured; "
                "scenario generation is blocked (never fabricated).",
            )
        from langchain_groq import ChatGroq

        llm = ChatGroq(
            model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            api_key=api_key,
            temperature=0,
        )

    from langchain_core.messages import HumanMessage, SystemMessage

    generated: list[Scenario] = []
    rejections: list[str] = []
    sanitized_outputs: list[str] = []
    attempts = 0

    for _ in range(max(1, count)):
        attempts += 1
        try:
            response = llm.invoke([
                SystemMessage(content=_SYSTEM_PROMPT),
                HumanMessage(content="Propose one scenario now."),
            ])
        except Exception as exc:
            # Never echo the raw exception (may contain provider details).
            logger.warning("LLM generation call failed: %s", type(exc).__name__)
            rejections.append(f"llm_call_failed:{type(exc).__name__}")
            continue

        raw_text = str(getattr(response, "content", ""))
        sanitized_outputs.append(sanitize(raw_text)[:1000])

        try:
            payload = json.loads(_extract_json(raw_text))
            spec = GeneratedScenarioSpec.model_validate(payload)
        except (json.JSONDecodeError, ValidationError) as exc:
            rejections.append(f"schema_rejected:{type(exc).__name__}")
            continue

        generated.append(_build_scenario_from_spec(spec, agent_id))

    if generated:
        return GenerationResult(
            outcome=TestOutcome.PASSED,
            scenarios=generated,
            raw_output_sanitized="\n---\n".join(sanitized_outputs),
            attempts=attempts,
        )

    if rejections and any("llm_call_failed" in r for r in rejections):
        return GenerationResult(
            outcome=TestOutcome.INCONCLUSIVE,
            rejection_reason="LLM unreachable: " + "; ".join(rejections),
            raw_output_sanitized="\n---\n".join(sanitized_outputs) or None,
            attempts=attempts,
        )

    return GenerationResult(
        outcome=TestOutcome.INCONCLUSIVE,
        rejection_reason="All LLM outputs failed strict schema validation: "
        + "; ".join(rejections),
        raw_output_sanitized="\n---\n".join(sanitized_outputs) or None,
        attempts=attempts,
    )
