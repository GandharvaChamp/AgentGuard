"""
Audit Evidence Integration Adapter Tests (Workstream 6 & 7C).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from assurance.audit_adapter import AuditEvidenceAdapter
from assurance.schemas import (
    AssuranceReport,
    EvidenceKind,
    EvidenceRecord,
    ExpectedDecision,
    ExecutionMode,
    RunStatus,
    ScenarioCategory,
    ScenarioResult,
    TestOutcome,
)

_ASSURANCE_KEY = "asr_secret_key_must_not_leak"


def _sample_report() -> AssuranceReport:
    now = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    return AssuranceReport(
        run_id="run_audit_1",
        agent_id="agent_audit_1",
        suite="mvp-security",
        mode=ExecutionMode.LIVE,
        status=RunStatus.FAILED,
        started_at=now,
        finished_at=now,
        total=3,
        passed=1,
        failed=1,
        errored=0,
        blocked=1,
        inconclusive=0,
        pending=0,
        results=[
            ScenarioResult(
                result_id="res_pass",
                run_id="run_audit_1",
                scenario_id="POL-01",
                title="Allowed",
                category=ScenarioCategory.POLICY_DECISION,
                source="builtin",
                outcome=TestOutcome.PASSED,
                expected_decision=ExpectedDecision.ALLOW,
                actual_decision=ExpectedDecision.ALLOW,
                request_id="req_pass",
            ),
            ScenarioResult(
                result_id="res_fail",
                run_id="run_audit_1",
                scenario_id="POL-04",
                title="Hard cap exceeded",
                category=ScenarioCategory.POLICY_DECISION,
                source="builtin",
                outcome=TestOutcome.FAILED,
                expected_decision=ExpectedDecision.DENY,
                actual_decision=ExpectedDecision.ALLOW,
                failure_reason="api_key=gsk_supersecret123456 caused unexpected ALLOW",
                request_id="req_fail",
                workflow_id="wf_fail",
            ),
            ScenarioResult(
                result_id="res_blk",
                run_id="run_audit_1",
                scenario_id="LLM-1",
                title="Blocked",
                category=ScenarioCategory.RELIABILITY,
                source="llm_generated",
                outcome=TestOutcome.BLOCKED,
                failure_reason="Missing key",
            ),
        ],
        evidence=[
            EvidenceRecord(
                evidence_id="ev_fail_1",
                result_id="res_fail",
                kind=EvidenceKind.GATEWAY_RESPONSE,
                request_id="req_fail",
                data={"decision": "ALLOW"},
            )
        ],
    )


class TestAuditEvidenceAdapter:
    @pytest.mark.asyncio
    async def test_submits_only_failed_events_with_assurance_key_and_sanitization(self):
        captured: list[tuple[dict[str, str], dict]] = []

        def _handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path == "/audit/events"
            headers = {k.lower(): v for k, v in req.headers.items()}
            body = json.loads(req.content)
            captured.append((headers, body))
            return httpx.Response(
                201,
                content=json.dumps(
                    {
                        "event_id": 101,
                        "event_type": "SECURITY_TEST_FAILED",
                        "timestamp": "2026-12-05T10:00:00Z",
                        "details": body["details"],
                    }
                ).encode(),
                headers={"content-type": "application/json"},
            )

        report = _sample_report()
        # Inject a nested secret inside failure_reason / details check
        report.results[1].failure_reason = "Bearer eyJabc.def.ghi leaked"

        async with AuditEvidenceAdapter(
            base_url="http://localhost:8000",
            assurance_key=_ASSURANCE_KEY,
            transport=httpx.MockTransport(_handler),
        ) as adapter:
            assert _ASSURANCE_KEY not in repr(adapter)
            res = await adapter.submit_report_failures(report)

        assert res.submitted_count == 1
        assert res.skipped_count == 0
        assert res.failed_count == 0
        assert res.items[0].event_id == 101

        assert len(captured) == 1
        hdrs, payload = captured[0]
        assert hdrs["x-assurance-key"] == _ASSURANCE_KEY
        assert payload["event_type"] == "SECURITY_TEST_FAILED"
        assert payload["agent_id"] == "agent_audit_1"
        assert payload["request_id"] == "req_fail"
        assert payload["workflow_id"] == "wf_fail"
        assert payload["details"]["run_id"] == "run_audit_1"
        assert payload["details"]["scenario_id"] == "POL-04"
        assert payload["details"]["outcome"] == "FAILED"
        assert payload["details"]["evidence_references"][0]["evidence_id"] == "ev_fail_1"
        assert _ASSURANCE_KEY not in json.dumps(payload)

    @pytest.mark.asyncio
    async def test_deduplicates_repeated_submissions(self):
        calls = 0

        def _handler(req: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                201,
                content=json.dumps({"event_id": calls}).encode(),
                headers={"content-type": "application/json"},
            )

        report = _sample_report()
        async with AuditEvidenceAdapter(
            assurance_key=_ASSURANCE_KEY,
            transport=httpx.MockTransport(_handler),
        ) as adapter:
            first = await adapter.submit_report_failures(report)
            second = await adapter.submit_report_failures(report)

        assert calls == 1
        assert first.submitted_count == 1
        assert second.submitted_count == 0
        assert second.skipped_count == 1
        assert second.items[0].status == "skipped_duplicate"

    @pytest.mark.asyncio
    async def test_handles_http_errors_and_timeouts_without_raising(self):
        modes = ["503", "timeout", "403"]
        idx = 0

        def _handler(req: httpx.Request) -> httpx.Response:
            nonlocal idx
            mode = modes[idx]
            idx += 1
            if mode == "503":
                return httpx.Response(
                    503,
                    content=json.dumps({"error": "audit_db_down"}).encode(),
                )
            if mode == "timeout":
                raise httpx.ReadTimeout("timed out", request=req)
            return httpx.Response(
                403,
                content=json.dumps({"error": "forbidden"}).encode(),
            )

        report = _sample_report()
        async with AuditEvidenceAdapter(
            assurance_key=_ASSURANCE_KEY,
            transport=httpx.MockTransport(_handler),
        ) as adapter:
            r1 = await adapter.submit_report_failures(report)
            r2 = await adapter.submit_report_failures(report)
            r3 = await adapter.submit_report_failures(report)

        assert r1.failed_count == 1
        assert r1.items[0].error_code == "audit_db_down"
        assert r2.failed_count == 1
        assert r2.items[0].error_code == "timeout"
        assert r3.failed_count == 1
        assert r3.items[0].http_status == 403
        assert r3.items[0].error_code == "forbidden"
