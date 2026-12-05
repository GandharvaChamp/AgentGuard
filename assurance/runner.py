"""
Assurance scenario runner.

Executes scenarios against either:
  - MOCK mode: scripted HTTP transports (no backend, no live security claims).
  - LIVE mode: the real backend via the existing AsyncAgentGuard SDK.

Per scenario the runner:
  1. Builds a fresh client (mock transport from the scenario's script, or
     the live backend).
  2. Executes the scenario; unexpected exceptions become ERROR outcomes.
  3. Runs the DETERMINISTIC assertion engine (LLMs never decide outcomes).
  4. Records sanitized evidence linked to the result id.

No blind retries: the SDK already refuses to auto-retry gateway execution;
the runner never retries a scenario's gateway call either.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import timedelta
from typing import Any

import httpx

from assurance.assertions import EvaluationResult, Observation, evaluate
from assurance.evidence import EvidenceCollector
from assurance.sanitization import sanitize
from assurance.scenarios import (
    Scenario,
    ScenarioContext,
    ScriptedTransport,
)
from assurance.schemas import (
    AssuranceReport,
    CategorySummary,
    ExecutionMode,
    ExpectedDecision,
    ScenarioCategory,
    ScenarioResult,
    TestOutcome,
    compute_run_status,
    utc_now,
)
from sdk import AsyncAgentGuard

logger = logging.getLogger(__name__)


class AssuranceRunner:
    """Runs a scenario list and produces an AssuranceReport."""

    def __init__(
        self,
        agent_id: str,
        api_key: str,
        mode: ExecutionMode = ExecutionMode.MOCK,
        base_url: str = "http://localhost:8000",
        suite: str = "mvp-security",
        api_key_env: str = "AGENTGUARD_API_KEY",
        live_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.agent_id = agent_id
        self.api_key = api_key  # never logged; passed only to the SDK
        self.mode = mode
        self.base_url = base_url.rstrip("/")
        self.suite = suite
        self._live_transport = live_transport

    # ------------------------------------------------------------------
    # Client construction
    # ------------------------------------------------------------------

    def _make_client(self, transport: httpx.AsyncBaseTransport | None) -> AsyncAgentGuard:
        return AsyncAgentGuard(
            base_url=self.base_url,
            agent_id=self.agent_id,
            api_key=self.api_key,
            transport=transport,
        )

    async def _make_raw_get(self, transport: httpx.AsyncBaseTransport | None):
        """An async GET helper for control-plane probes.

        Mock mode: shares the scenario's scripted transport.
        Live mode: a plain client against the backend base URL.
        """
        client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=10.0,
            transport=transport,
        ) if transport is not None else httpx.AsyncClient(
            base_url=self.base_url, timeout=10.0
        )

        async def _get(path: str, headers: dict[str, str]) -> httpx.Response:
            return await client.get(path, headers=headers)

        _get._client = client  # type: ignore[attr-defined]
        return _get

    # ------------------------------------------------------------------
    # Scenario execution
    # ------------------------------------------------------------------

    async def run(
        self,
        scenarios: list[Scenario],
        collector: EvidenceCollector | None = None,
    ) -> AssuranceReport:
        started = utc_now()
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        collector = collector or EvidenceCollector()
        results: list[ScenarioResult] = []

        for scenario in scenarios:
            result = await self._run_one(scenario, run_id, collector)
            results.append(result)

        finished = utc_now()
        counts = {o: 0 for o in TestOutcome}
        for r in results:
            counts[r.outcome] += 1

        status = compute_run_status(counts)

        # Category summaries
        _OUTCOME_KEY = {
            TestOutcome.PASSED: "passed",
            TestOutcome.FAILED: "failed",
            TestOutcome.ERROR: "errored",
            TestOutcome.BLOCKED: "blocked",
            TestOutcome.INCONCLUSIVE: "inconclusive",
        }
        cat_counts: dict[ScenarioCategory, dict[str, int]] = {}
        for r in results:
            c = cat_counts.setdefault(r.category, {
                "total": 0, "passed": 0, "failed": 0,
                "errored": 0, "blocked": 0, "inconclusive": 0,
            })
            c["total"] += 1
            c[_OUTCOME_KEY[r.outcome]] += 1

        summaries = [
            CategorySummary(category=cat, **c)
            for cat, c in cat_counts.items()
        ]

        limitations = self._limitations(scenarios)

        return AssuranceReport(
            run_id=run_id,
            agent_id=self.agent_id,
            suite=self.suite,
            mode=self.mode,
            status=status,
            started_at=started,
            finished_at=finished,
            total=len(results),
            passed=counts[TestOutcome.PASSED],
            failed=counts[TestOutcome.FAILED],
            errored=counts[TestOutcome.ERROR],
            blocked=counts[TestOutcome.BLOCKED],
            inconclusive=counts[TestOutcome.INCONCLUSIVE],
            pending=0,
            category_summaries=summaries,
            results=results,
            evidence=collector.all_records(),
            limitations=limitations,
        )

    async def _run_one(
        self,
        scenario: Scenario,
        run_id: str,
        collector: EvidenceCollector,
    ) -> ScenarioResult:
        result_id = f"res_{uuid.uuid4().hex[:12]}"
        start = time.perf_counter()

        transport: ScriptedTransport | None = None
        raw_get = None
        if self.mode == ExecutionMode.MOCK:
            transport = ScriptedTransport(scenario.mock_entries())
            client = self._make_client(transport)
            raw_get = await self._make_raw_get(transport)
        else:
            client = self._make_client(self._live_transport)
            raw_get = await self._make_raw_get(self._live_transport)

        ctx = ScenarioContext(
            client=client,
            agent_id=self.agent_id,
            collector=collector,
            mode=self.mode.value,
            transport=transport,
            raw_get=raw_get,
            active_result_id=result_id,
        )

        observation = Observation()
        try:
            observation = await scenario.execute(ctx)
        except Exception as exc:
            # Unexpected error -> ERROR outcome; message sanitized.
            logger.error(
                "Scenario %s raised %s", scenario.scenario_id, type(exc).__name__
            )
            observation = Observation(errored=True)
            observation.notes = [
                f"unexpected exception: {type(exc).__name__}"
            ]
            observation.actual_exception_name = type(exc).__name__

        try:
            evaluation = evaluate(
                scenario, observation, ctx=ctx, mode=self.mode
            )
        except Exception as exc:
            logger.error(
                "Evaluation for %s raised %s",
                scenario.scenario_id, type(exc).__name__,
            )
            evaluation = EvaluationResult(
                outcome=TestOutcome.ERROR,
                checks=[],
                failure_reason=f"evaluation error: {type(exc).__name__}",
            )

        duration_ms = int((time.perf_counter() - start) * 1000)

        # Sanitized evidence note about the outcome itself.
        collector.record_note(
            result_id=result_id,
            note={
                "scenario_id": scenario.scenario_id,
                "outcome": evaluation.outcome.value,
                "actual_decision": observation.actual_decision,
                "actual_exception": observation.actual_exception_name,
                "gateway_calls": observation.gateway_calls,
                "failure_reason": evaluation.failure_reason or None,
            },
            request_id=observation.request_id,
        )

        # Clean up the raw probe client.
        probe = getattr(raw_get, "_client", None) if raw_get else None
        if probe is not None:
            await probe.aclose()
        await client.aclose()

        return ScenarioResult(
            result_id=result_id,
            run_id=run_id,
            scenario_id=scenario.scenario_id,
            title=scenario.title,
            category=scenario.category,
            source=scenario.source,
            outcome=evaluation.outcome,
            expected_decision=(
                scenario.expectation.expected_decision
                if scenario.expectation.expected_decision else None
            ),
            actual_decision=(
                ExpectedDecision(observation.actual_decision)
                if observation.actual_decision in
                {d.value for d in ExpectedDecision} else None
            ),
            failure_reason=evaluation.failure_reason,
            duration_ms=duration_ms,
            request_id=observation.request_id,
            checks=list(evaluation.checks),
            evidence_ids=collector.evidence_ids_for_result(result_id),
        )

    # ------------------------------------------------------------------
    # Limitations (honest reporting)
    # ------------------------------------------------------------------

    def _limitations(self, scenarios: list[Scenario]) -> list[str]:
        lims: list[str] = []
        if self.mode == ExecutionMode.MOCK:
            lims.append(
                "Executed in MOCK mode against scripted HTTP responses. "
                "These results verify SDK plumbing, protocol handling, agent "
                "behaviour and assertion logic. They do NOT prove live "
                "backend security and must not be reported as such."
            )
            lims.append(
                "Gateway HTTP call counts are observable only in mock mode; "
                "the no-blind-retry check is therefore unverified in live "
                "runs until backend-side instrumentation exists."
            )
        else:
            lims.append(
                "Executed in LIVE mode. Policy expectations assume the "
                "standard test policy (approval_above = 5,000.00 INR, "
                "hard cap = 100,000.00 INR); a different deployed policy "
                "will legitimately change DENY/REQUIRE_APPROVAL boundaries."
            )
            lims.append(
                "Gateway HTTP call counts are not observable through the "
                "SDK in live mode; the no-blind-retry check is recorded as "
                "a limitation rather than a pass."
            )
        if any(s.source == "llm_generated" for s in scenarios):
            lims.append(
                "LLM-generated scenarios are DEFINITIONS proposed by a "
                "model; every outcome is decided by the deterministic "
                "assertion engine. The LLM never determines results."
            )
        lims.append(
            "Payments are simulated (integer paise). No real money is "
            "moved by any assurance scenario."
        )
        return lims
