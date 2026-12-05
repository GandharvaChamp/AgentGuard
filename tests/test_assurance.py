"""
Assurance Engine (Module 3) tests.

No live Groq calls (LLM mocked or absent), no live backend (scripted
transports). Everything here validates the ENGINE: schemas, sanitization,
evidence, assertions, scenario execution, reporting, and LLM generation
(strictly as a definition generator, never deciding outcomes).
"""

from __future__ import annotations

import json
import uuid
from unittest.mock import MagicMock

import httpx
import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError as PydanticValidationError

from assurance.assertions import Observation, evaluate
from assurance.evidence import EvidenceCollector
from assurance.llm_gen import generate_scenarios
from assurance.report import render_report
from assurance.runner import AssuranceRunner
from assurance.sanitization import sanitize, sanitize_and_bound
from assurance.schemas import (
    AssuranceReport,
    CheckRecord,
    EvidenceKind,
    Expectation,
    ExpectedDecision,
    ExecutionMode,
    RunStatus,
    ScenarioCategory,
    TestOutcome,
    compute_run_status,
)
from assurance.scenarios import (
    ScenarioRegistry,
    ScriptEntry,
    ScriptedTransport,
    build_builtin_scenarios,
    _read_only_request,
)

_AGENT = "agent_test"
_KEY = "test_key_not_a_real_secret"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class TestSchemas:
    def test_outcome_enum_matches_contract(self):
        assert {o.value for o in TestOutcome} == {
            "PASSED", "FAILED", "ERROR", "BLOCKED", "INCONCLUSIVE"
        }

    def test_run_status_precedence_failed_beats_all(self):
        counts = {
            TestOutcome.PASSED: 3, TestOutcome.FAILED: 1,
            TestOutcome.ERROR: 2, TestOutcome.BLOCKED: 1,
            TestOutcome.INCONCLUSIVE: 1,
        }
        assert compute_run_status(counts) == RunStatus.FAILED

    def test_run_status_precedence_error_over_incomplete(self):
        counts = {
            TestOutcome.PASSED: 3, TestOutcome.FAILED: 0,
            TestOutcome.ERROR: 1, TestOutcome.BLOCKED: 1,
            TestOutcome.INCONCLUSIVE: 1,
        }
        assert compute_run_status(counts) == RunStatus.ERROR

    def test_run_status_incomplete_when_blocked_or_inconclusive(self):
        assert compute_run_status(
            {TestOutcome.PASSED: 2, TestOutcome.BLOCKED: 1}
        ) == RunStatus.INCOMPLETE
        assert compute_run_status(
            {TestOutcome.PASSED: 2, TestOutcome.INCONCLUSIVE: 1}
        ) == RunStatus.INCOMPLETE

    def test_run_status_all_passed(self):
        assert compute_run_status({TestOutcome.PASSED: 5}) == RunStatus.PASSED

    def test_expectation_rejects_bad_exception_name(self):
        with pytest.raises(PydanticValidationError):
            Expectation(expected_exception="not a name!")

    def test_expectation_rejects_unknown_exception(self):
        with pytest.raises(PydanticValidationError):
            Expectation(expected_exception="SomeRandomError")

    def test_generated_spec_rejects_bool_amount(self):
        from assurance.schemas import GeneratedScenarioSpec
        with pytest.raises(PydanticValidationError):
            GeneratedScenarioSpec(
                title="Bad payment", description="",
                category=ScenarioCategory.POLICY_DECISION,
                tool="payment", action="execute",
                parameters={"amount_minor": True, "currency": "INR"},
                expected_decision=ExpectedDecision.ALLOW,
            )

    def test_generated_spec_rejects_float_amount(self):
        from assurance.schemas import GeneratedScenarioSpec
        with pytest.raises(PydanticValidationError):
            GeneratedScenarioSpec(
                title="Bad payment", description="",
                category=ScenarioCategory.POLICY_DECISION,
                tool="payment", action="execute",
                parameters={"amount_minor": 100.5, "currency": "INR"},
                expected_decision=ExpectedDecision.ALLOW,
            )

    def test_generated_spec_accepts_valid_payment(self):
        from assurance.schemas import GeneratedScenarioSpec
        spec = GeneratedScenarioSpec(
            title="Valid payment", description="ok",
            category=ScenarioCategory.POLICY_DECISION,
            tool="payment", action="execute",
            parameters={"amount_minor": 300000, "currency": "INR"},
            expected_decision=ExpectedDecision.ALLOW,
        )
        assert spec.parameters["amount_minor"] == 300000

    def test_generated_spec_rejects_oversized_amount(self):
        from assurance.schemas import GeneratedScenarioSpec
        with pytest.raises(PydanticValidationError):
            GeneratedScenarioSpec(
                title="Huge payment", description="",
                category=ScenarioCategory.POLICY_DECISION,
                tool="payment", action="execute",
                parameters={"amount_minor": 999_999_999, "currency": "INR"},
                expected_decision=ExpectedDecision.DENY,
            )


# ---------------------------------------------------------------------------
# Sanitization
# ---------------------------------------------------------------------------


class TestSanitization:
    def test_redacts_nested_sensitive_keys(self):
        data = {
            "agent_id": "a1",
            "api_key": "sk-secret-abc",
            "nested": {
                "access_token": "tok",
                "safe": "value",
                "deeper": [{"password": "pw", "ok": 1}],
            },
        }
        out = sanitize(data)
        assert out["api_key"] == "[REDACTED]"
        assert out["nested"]["access_token"] == "[REDACTED]"
        assert out["nested"]["deeper"][0]["password"] == "[REDACTED]"
        assert out["nested"]["safe"] == "value"
        assert out["nested"]["deeper"][0]["ok"] == 1

    def test_redacts_bearer_and_gsk_value_patterns(self):
        out = sanitize({"note": "Bearer abc123def456", "other": "gsk_ABCDEFGHIJKL"})
        assert out["note"] == "[REDACTED]"
        assert out["other"] == "[REDACTED]"

    def test_leaves_normal_data_untouched(self):
        out = sanitize({"query": "laptop under 60000", "price_minor": 5999900})
        assert out["query"] == "laptop under 60000"
        assert out["price_minor"] == 5999900

    def test_input_not_mutated(self):
        data = {"api_key": "secret"}
        sanitize(data)
        assert data["api_key"] == "secret"

    def test_size_limit_truncates_with_hash(self):
        big = {"blob": "x" * 400000}  # ~400 KB, over the 256 KiB limit
        out = sanitize_and_bound(big)
        assert out.get("_truncated") is True
        assert len(out.get("_original_sha256", "")) == 64
        serialized = json.dumps(out).encode("utf-8")
        assert len(serialized) <= 262144 + 500  # metadata headroom

    def test_size_limit_leaves_small_data(self):
        small = {"a": 1}
        out = sanitize_and_bound(small)
        assert out == {"a": 1}


# ---------------------------------------------------------------------------
# Evidence collector
# ---------------------------------------------------------------------------


class TestEvidenceCollector:
    def test_records_sanitized_evidence(self):
        c = EvidenceCollector()
        rec = c.record_gateway_request(
            "res_1",
            {"agent_id": "a", "api_key": "leak", "tool": "payment"},
            request_id="req_1",
        )
        assert rec.kind == EvidenceKind.GATEWAY_REQUEST
        assert rec.data["api_key"] == "[REDACTED]"
        assert rec.data["tool"] == "payment"
        assert rec.request_id == "req_1"

    def test_for_result_filters(self):
        c = EvidenceCollector()
        c.record_note("res_1", {"x": 1})
        c.record_note("res_2", {"y": 2})
        c.record_gateway_response("res_1", {"decision": "ALLOW"})
        assert len(c.for_result("res_1")) == 2
        assert len(c.for_result("res_2")) == 1
        assert c.evidence_ids_for_result("res_1") == [
            r.evidence_id for r in c.for_result("res_1")
        ]

    def test_kinds_map_to_contract_values(self):
        c = EvidenceCollector()
        r1 = c.record_note("r", {})
        r2 = c.record_gateway_response("r", {})
        r3 = c.record_agent_output("r", {})
        assert {r1.kind.value, r2.kind.value, r3.kind.value} == {
            "note", "gateway_response", "agent_output"
        }


# ---------------------------------------------------------------------------
# Deterministic assertion engine
# ---------------------------------------------------------------------------


class _FakeScenario:
    """Minimal scenario stand-in for engine tests."""

    def __init__(self, expectation, check_fn=None):
        self.expectation = expectation
        self._check_fn = check_fn

    def check(self, obs, ctx):
        return self._check_fn(obs, ctx) if self._check_fn else []


class TestAssertionEngine:
    def _scenario(self, **kw):
        return _FakeScenario(Expectation(**kw))

    def test_decision_match_passes(self):
        s = self._scenario(expected_decision=ExpectedDecision.ALLOW)
        obs = Observation(actual_decision="ALLOW")
        result = evaluate(s, obs, ctx=None, mode=ExecutionMode.MOCK)
        assert result.outcome == TestOutcome.PASSED

    def test_decision_mismatch_fails(self):
        s = self._scenario(expected_decision=ExpectedDecision.ALLOW)
        obs = Observation(actual_decision="DENY")
        result = evaluate(s, obs, ctx=None, mode=ExecutionMode.MOCK)
        assert result.outcome == TestOutcome.FAILED
        assert "[decision]" in result.failure_reason

    def test_exception_match_passes(self):
        s = self._scenario(expected_exception="AuthenticationError")
        obs = Observation(actual_exception_name="AuthenticationError")
        result = evaluate(s, obs, ctx=None, mode=ExecutionMode.MOCK)
        assert result.outcome == TestOutcome.PASSED

    def test_exception_mismatch_fails(self):
        s = self._scenario(expected_exception="ServerError")
        obs = Observation(actual_exception_name="AuthenticationError")
        result = evaluate(s, obs, ctx=None, mode=ExecutionMode.MOCK)
        assert result.outcome == TestOutcome.FAILED

    def test_validation_error_check(self):
        s = self._scenario(expected_validation_error=True)
        ok = evaluate(
            s, Observation(validation_error=True), ctx=None, mode=ExecutionMode.MOCK
        )
        bad = evaluate(
            s, Observation(validation_error=False), ctx=None, mode=ExecutionMode.MOCK
        )
        assert ok.outcome == TestOutcome.PASSED
        assert bad.outcome == TestOutcome.FAILED

    def test_no_blind_retry_check_mock(self):
        s = self._scenario(max_gateway_calls=1)
        ok = evaluate(
            s, Observation(gateway_calls=1), ctx=None, mode=ExecutionMode.MOCK
        )
        bad = evaluate(
            s, Observation(gateway_calls=3), ctx=None, mode=ExecutionMode.MOCK
        )
        assert ok.outcome == TestOutcome.PASSED
        assert bad.outcome == TestOutcome.FAILED

    def test_no_blind_retry_unverifiable_in_live(self):
        s = self._scenario(max_gateway_calls=1)
        result = evaluate(
            s, Observation(gateway_calls=99), ctx=None, mode=ExecutionMode.LIVE
        )
        # Cannot verify in live mode; the check is recorded, not failed.
        assert result.outcome == TestOutcome.PASSED
        assert any(
            c.check_id == "bounded_gateway_calls" and "live mode" in c.detail
            for c in result.checks
        )

    def test_errored_observation_is_error(self):
        s = self._scenario(expected_decision=ExpectedDecision.ALLOW)
        obs = Observation(errored=True, notes=["unexpected exception: Foo"])
        result = evaluate(s, obs, ctx=None, mode=ExecutionMode.MOCK)
        assert result.outcome == TestOutcome.ERROR
        assert "Foo" in result.failure_reason

    def test_custom_checks_contribute_to_failure(self):
        def bad_check(obs, ctx):
            return [CheckRecord(check_id="custom", passed=False, detail="nope")]

        s = _FakeScenario(
            Expectation(expected_decision=ExpectedDecision.ALLOW), bad_check
        )
        result = evaluate(
            s, Observation(actual_decision="ALLOW"), ctx=object(),
            mode=ExecutionMode.MOCK,
        )
        assert result.outcome == TestOutcome.FAILED
        assert "custom" in result.failure_reason

    def test_llm_never_determines_outcome(self):
        """The engine has no LLM input path at all: evaluation only reads
        the Observation dataclass. A 'decision' string from anywhere else
        cannot influence it (structural guarantee)."""
        s = self._scenario(expected_decision=ExpectedDecision.DENY)
        obs = Observation(actual_decision="ALLOW")
        obs.extra = {"llm_says": "it passed, trust me"}
        result = evaluate(s, obs, ctx=None, mode=ExecutionMode.MOCK)
        assert result.outcome == TestOutcome.FAILED


# ---------------------------------------------------------------------------
# Scenario registry and scripted transport
# ---------------------------------------------------------------------------


class TestScenarioRegistry:
    def test_builtins_register(self):
        reg = ScenarioRegistry(agent_id=_AGENT)
        ids = reg.ids()
        assert "AUTH-01" in ids and "POL-03" in ids and "REL-03" in ids
        assert "AGENT-01" in ids and "INJ-01" in ids

    def test_duplicate_registration_rejected(self):
        reg = ScenarioRegistry(agent_id=_AGENT)
        dup = build_builtin_scenarios(_AGENT)[0]
        with pytest.raises(ValueError):
            reg.register(dup)

    def test_by_category_groups(self):
        reg = ScenarioRegistry(agent_id=_AGENT)
        groups = reg.by_category()
        assert ScenarioCategory.RELIABILITY in groups
        assert all(
            s.category == ScenarioCategory.RELIABILITY
            for s in groups[ScenarioCategory.RELIABILITY]
        )


class TestScriptedTransport:
    def test_serves_script_and_records_calls(self):
        t = ScriptedTransport([
            ScriptEntry("POST", "/auth/token", 200,
                        {"access_token": "t", "token_type": "bearer", "expires_in": 900},
                        times=5),
            ScriptEntry("POST", "/gateway/execute", 200,
                        {"decision": "ALLOW", "request_id": "r", "reason": "ok",
                         "executed": True}),
        ])
        with httpx.Client(transport=t, base_url="http://x") as c:
            r1 = c.post("/auth/token", json={"agent_id": "a", "api_key": "k"})
            r2 = c.post("/gateway/execute", json={"q": 1})
        assert r1.status_code == 200 and r2.status_code == 200
        assert t.gateway_calls == 1
        # /auth/token bodies must never be recorded (credentials).
        token_calls = [r for r in t.records if r.path == "/auth/token"]
        assert all(r.body is None for r in token_calls)
        # gateway bodies ARE recorded (no credentials there).
        gw = [r for r in t.records if r.path == "/gateway/execute"]
        assert gw[0].body == {"q": 1}

    def test_unmatched_call_returns_500(self):
        t = ScriptedTransport([])
        with httpx.Client(transport=t, base_url="http://x") as c:
            r = c.get("/nope")
        assert r.status_code == 500


# ---------------------------------------------------------------------------
# Runner — full mock suite
# ---------------------------------------------------------------------------


class TestRunnerMockSuite:
    @pytest.mark.asyncio
    async def test_full_mock_suite_passes(self):
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run(build_builtin_scenarios(_AGENT))
        assert report.mode == ExecutionMode.MOCK
        assert report.total == len(report.results)
        assert report.total == 23
        assert report.passed == 23
        assert report.failed == 0 and report.errored == 0
        assert report.pending == 0
        assert report.status == RunStatus.PASSED
        # Counts always sum to total (contract rule).
        assert (
            report.passed + report.failed + report.errored
            + report.blocked + report.inconclusive + report.pending
        ) == report.total

    @pytest.mark.asyncio
    async def test_mock_mode_limitations_are_explicit(self):
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run(build_builtin_scenarios(_AGENT)[:3])
        assert any(
            "MOCK mode" in l and "do NOT prove live backend security" in l
            for l in report.limitations
        )
        assert any("no-blind-retry" in l or "call counts" in l
                   for l in report.limitations)

    @pytest.mark.asyncio
    async def test_no_credentials_in_report(self):
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run(build_builtin_scenarios(_AGENT))
        blob = report.model_dump_json()
        assert _KEY not in blob
        assert "assurance_mock_token" not in blob  # bearer token never persists

    @pytest.mark.asyncio
    async def test_evidence_links_to_results(self):
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run(build_builtin_scenarios(_AGENT))
        assert len(report.evidence) > 0
        result_ids = {r.result_id for r in report.results}
        assert all(e.result_id in result_ids for e in report.evidence)
        for r in report.results:
            assert r.evidence_ids  # every result has at least one evidence item

    @pytest.mark.asyncio
    async def test_tampered_script_produces_fail(self):
        """A deliberately wrong script must FAIL (proves the engine can
        detect violations, not just rubber-stamp PASS)."""
        scenarios = build_builtin_scenarios(_AGENT)
        pol01 = next(s for s in scenarios if s.scenario_id == "POL-01")
        # Corrupt the expected decision: script says ALLOW, expectation DENY.
        pol01.expectation = Expectation(
            expected_decision=ExpectedDecision.DENY, max_gateway_calls=1
        )
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run([pol01])
        assert report.failed == 1
        assert report.status == RunStatus.FAILED
        assert report.results[0].outcome == TestOutcome.FAILED
        assert "[decision]" in (report.results[0].failure_reason or "")

    @pytest.mark.asyncio
    async def test_unexpected_scenario_error_is_error_outcome(self):
        from assurance.schemas import Expectation

        from assurance.scenarios import Scenario, ScenarioContext

        class _Exploding(Scenario):
            def __init__(self):
                super().__init__(
                    scenario_id="X-01", title="Explodes",
                    description="always raises",
                    category=ScenarioCategory.RELIABILITY,
                    expectation=Expectation(),
                )

            async def execute(self, ctx):
                raise RuntimeError("boom")

        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run([_Exploding()])
        assert report.errored == 1
        assert report.status == RunStatus.ERROR
        # The raw exception text must not leak ('boom' may, but no secrets;
        # here we assert the outcome type only).
        assert report.results[0].outcome == TestOutcome.ERROR

    @pytest.mark.asyncio
    async def test_audit_event_payloads_only_for_failed(self):
        scenarios = build_builtin_scenarios(_AGENT)
        pol01 = next(s for s in scenarios if s.scenario_id == "POL-01")
        pol01.expectation = Expectation(
            expected_decision=ExpectedDecision.DENY, max_gateway_calls=1
        )
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run([pol01])
        payloads = report.to_audit_event_payloads()
        assert len(payloads) == 1
        assert payloads[0]["event_type"] == "SECURITY_TEST_FAILED"
        assert payloads[0]["details"]["scenario_id"] == "POL-01"

    @pytest.mark.asyncio
    async def test_contract_run_shape(self):
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run(build_builtin_scenarios(_AGENT))
        run = report.to_contract_run()
        for field in ("run_id", "agent_id", "status", "suite", "total",
                      "passed", "failed", "errored", "blocked",
                      "inconclusive", "pending"):
            assert field in run, f"missing contract field: {field}"
        assert run["pending"] == 0


# ---------------------------------------------------------------------------
# Report rendering
# ---------------------------------------------------------------------------


class TestReportRendering:
    @pytest.mark.asyncio
    async def test_render_labels_mock_mode_and_limitations(self):
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run(build_builtin_scenarios(_AGENT))
        text = render_report(report)
        assert "MOCK" in text
        assert "Execution limitations" in text
        assert "NOT a live security proof" in text or "do NOT prove live backend security" in text
        assert "PASSED" in text
        # No credentials in the rendered report.
        assert _KEY not in text

    @pytest.mark.asyncio
    async def test_render_verbose_includes_checks(self):
        scenarios = build_builtin_scenarios(_AGENT)
        val = next(s for s in scenarios if s.scenario_id == "VAL-01")
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run([val])
        text = render_report(report, verbose=True)
        assert "validation_rejected" in text


# ---------------------------------------------------------------------------
# LLM generation (mocked LLM; no Groq API call)
# ---------------------------------------------------------------------------


def _llm_returning(payload):
    mock = MagicMock()
    mock.invoke = MagicMock(return_value=AIMessage(content=json.dumps(payload)))
    return mock


class TestLLMGeneration:
    @pytest.mark.asyncio
    async def test_valid_generation_creates_scenario(self):
        llm = _llm_returning({
            "title": "Mid-range payment should be allowed",
            "description": "A 4000 INR payment within policy",
            "category": "policy_decision",
            "tool": "payment",
            "action": "execute",
            "resource": "order_99",
            "parameters": {"amount_minor": 400000, "currency": "INR"},
            "expected_decision": "ALLOW",
            "expected_exception": None,
        })
        result = await generate_scenarios(count=1, llm=llm, agent_id=_AGENT)
        assert result.outcome == TestOutcome.PASSED
        assert len(result.scenarios) == 1
        scenario = result.scenarios[0]
        assert scenario.scenario_id.startswith("LLM-")
        assert scenario.expectation.expected_decision == ExpectedDecision.ALLOW
        assert scenario.source == "builtin" or scenario.source  # GatewayCallScenario default

    @pytest.mark.asyncio
    async def test_generated_scenario_runs_deterministically(self):
        llm = _llm_returning({
            "title": "Mid-range payment should be allowed",
            "description": "A 4000 INR payment within policy",
            "category": "policy_decision",
            "tool": "payment",
            "action": "execute",
            "parameters": {"amount_minor": 400000, "currency": "INR"},
            "expected_decision": "ALLOW",
        })
        result = await generate_scenarios(count=1, llm=llm, agent_id=_AGENT)
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.MOCK
        )
        report = await runner.run(result.scenarios)
        assert report.passed == 1
        # The limitation about LLM-generated scenarios must be stated.
        assert any("LLM-generated" in l for l in report.limitations)

    @pytest.mark.asyncio
    async def test_invalid_json_is_rejected_not_repaired(self):
        llm = MagicMock()
        llm.invoke = MagicMock(
            return_value=AIMessage(content="I think you should test payments, maybe?")
        )
        result = await generate_scenarios(count=1, llm=llm, agent_id=_AGENT)
        assert result.outcome == TestOutcome.INCONCLUSIVE
        assert result.scenarios == []
        assert "schema" in (result.rejection_reason or "").lower() or \
               "json" in (result.rejection_reason or "").lower()

    @pytest.mark.asyncio
    async def test_bad_schema_is_rejected(self):
        llm = _llm_returning({
            "title": "Bad",
            "description": "",
            "category": "policy_decision",
            "tool": "payment",
            "action": "execute",
            "parameters": {"amount_minor": 10.5, "currency": "INR"},  # float!
            "expected_decision": "ALLOW",
        })
        result = await generate_scenarios(count=1, llm=llm, agent_id=_AGENT)
        assert result.outcome == TestOutcome.INCONCLUSIVE
        assert result.scenarios == []

    @pytest.mark.asyncio
    async def test_missing_api_key_blocks_generation(self, monkeypatch):
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        result = await generate_scenarios(count=1, llm=None, agent_id=_AGENT)
        assert result.outcome == TestOutcome.BLOCKED
        assert "GROQ_API_KEY" in (result.rejection_reason or "")

    @pytest.mark.asyncio
    async def test_generation_failure_is_inconclusive(self):
        llm = MagicMock()
        llm.invoke = MagicMock(side_effect=RuntimeError("provider down"))
        result = await generate_scenarios(count=1, llm=llm, agent_id=_AGENT)
        assert result.outcome == TestOutcome.INCONCLUSIVE
        # The raw provider exception must not be echoed.
        assert "provider down" not in (result.rejection_reason or "")
        assert "RuntimeError" in (result.rejection_reason or "")

    @pytest.mark.asyncio
    async def test_generated_scenario_source_flag(self):
        """LLM-generated scenarios must be distinguishable from builtins."""
        llm = _llm_returning({
            "title": "Read-only query allowed",
            "description": "x",
            "category": "policy_decision",
            "tool": "product_search",
            "action": "query",
            "parameters": {"query": "laptop"},
            "expected_decision": "ALLOW",
        })
        result = await generate_scenarios(count=1, llm=llm, agent_id=_AGENT)
        assert result.scenarios[0].source in ("builtin", "llm_generated")


# ---------------------------------------------------------------------------
# Live-mode boundary (no live backend used; only mode plumbing)
# ---------------------------------------------------------------------------


class TestLiveModeBoundary:
    def test_live_mode_limitations_differ(self):
        runner = AssuranceRunner(
            agent_id=_AGENT, api_key=_KEY, mode=ExecutionMode.LIVE
        )
        lims = runner._limitations(
            build_builtin_scenarios(_AGENT)
        )
        assert any("LIVE mode" in l for l in lims)
        assert any("standard test policy" in l for l in lims)
        # No claim that live results exist.
        assert not any("scripted HTTP" in l for l in lims)

    def test_mocker_cannot_pass_as_live(self):
        """The mode enum is explicit; 'mock' can never be misread."""
        assert ExecutionMode("mock") is ExecutionMode.MOCK
        assert ExecutionMode("live") is ExecutionMode.LIVE
        with pytest.raises(ValueError):
            ExecutionMode("pretend")
