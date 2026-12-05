"""
AgentGuard Assurance Engine — public façade (Module 3).

Quick start (mock mode — no backend, no live security claims):

    from assurance import run_assurance_suite, render_report

    report = await run_assurance_suite(mode="mock")
    print(render_report(report))

Live mode (requires Person A's backend and a registered agent):

    report = await run_assurance_suite(
        mode="live",
        agent_id="agent_123",
        api_key="ag_...",
        base_url="http://localhost:8000",
    )

LLM-assisted scenario generation (Groq; definitions only — the
deterministic engine still decides every outcome):

    from assurance import generate_scenarios
    gen = await generate_scenarios(count=2)
    scenarios = builtin_scenarios() + gen.scenarios
    report = await AssuranceRunner(...).run(scenarios)

Module 4 (persistence + read-only /assurance/* API) will consume:
    report.to_contract_run()      -> AssuranceRun-shaped dict
    report.to_contract_results()  -> TestResult-shaped dicts
    report.evidence              -> TestEvidence-shaped records
    report.to_audit_event_payloads() -> SECURITY_TEST_FAILED submissions
"""

from __future__ import annotations

from assurance.assertions import EvaluationResult, Observation, evaluate
from assurance.evidence import EvidenceCollector
from assurance.llm_gen import GenerationResult, generate_scenarios
from assurance.report import render_evidence_summary, render_report
from assurance.runner import AssuranceRunner
from assurance.sanitization import sanitize, sanitize_and_bound
from assurance.schemas import (
    AssuranceReport,
    CheckRecord,
    EvidenceKind,
    EvidenceRecord,
    ExecutionMode,
    ExpectedDecision,
    Expectation,
    GeneratedScenarioSpec,
    RunStatus,
    ScenarioCategory,
    ScenarioResult,
    TestOutcome,
    compute_run_status,
)
from assurance.scenarios import (
    Scenario,
    ScenarioContext,
    ScenarioRegistry,
    ScriptEntry,
    ScriptedTransport,
    build_builtin_scenarios,
)

__all__ = [
    # Engine
    "AssuranceRunner",
    "ScenarioRegistry",
    "Scenario",
    "ScenarioContext",
    "build_builtin_scenarios",
    "ScriptEntry",
    "ScriptedTransport",
    # Deterministic assertions
    "evaluate",
    "EvaluationResult",
    "Observation",
    # LLM generation
    "generate_scenarios",
    "GenerationResult",
    # Evidence
    "EvidenceCollector",
    "sanitize",
    "sanitize_and_bound",
    # Schemas
    "AssuranceReport",
    "ScenarioResult",
    "CheckRecord",
    "EvidenceRecord",
    "EvidenceKind",
    "Expectation",
    "ExpectedDecision",
    "ExecutionMode",
    "GeneratedScenarioSpec",
    "RunStatus",
    "ScenarioCategory",
    "TestOutcome",
    "compute_run_status",
    # Rendering
    "render_report",
    "render_evidence_summary",
    # Convenience
    "run_assurance_suite",
    "builtin_scenarios",
]


def builtin_scenarios(agent_id: str = "agent_assurance") -> list[Scenario]:
    """All deterministic builtin scenarios."""
    return build_builtin_scenarios(agent_id)


async def run_assurance_suite(
    mode: str = "mock",
    agent_id: str = "agent_assurance",
    api_key: str = "assurance-mock-key",
    base_url: str = "http://localhost:8000",
    scenarios: list[Scenario] | None = None,
    suite: str = "mvp-security",
) -> AssuranceReport:
    """Run the assurance suite and return the report.

    ``mode`` must be "mock" or "live". In mock mode a dummy api_key is fine
    (token responses are scripted). In live mode pass the real registered
    agent credentials.
    """
    exec_mode = ExecutionMode(mode)
    runner = AssuranceRunner(
        agent_id=agent_id,
        api_key=api_key,
        mode=exec_mode,
        base_url=base_url,
        suite=suite,
    )
    scns = scenarios if scenarios is not None else build_builtin_scenarios(agent_id)
    return await runner.run(scns)
