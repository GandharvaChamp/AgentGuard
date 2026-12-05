"""
Audit Evidence Integration Adapter (Workstream 6).

Submits ``SECURITY_TEST_FAILED`` events to ``POST /audit/events`` using
``AssuranceKey`` authentication (``X-Assurance-Key`` header).

Design rules:
  - Independent of the Assurance Engine runner; consumes reports or persisted
    run details without coupling execution/persistence to audit availability.
  - Never submits non-FAILED outcomes or raw secrets/credentials.
  - Deduplicates submissions per ``(run_id, scenario_id)`` so retries or
    repeated calls do not emit duplicate audit events.
  - Handles HTTP and transport failures gracefully so audit-service outages
    never lose assurance results.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from assurance.api_schemas import AssuranceRunDetailSchema, TestResultDetailSchema
from assurance.sanitization import sanitize
from assurance.schemas import AssuranceReport, TestOutcome

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuditSubmissionItem:
    """Result of submitting (or skipping) one failed scenario audit event."""

    run_id: str
    scenario_id: str
    result_id: str
    status: str  # "submitted" | "skipped_duplicate" | "failed"
    http_status: int | None = None
    event_id: int | None = None
    error_code: str | None = None


@dataclass
class AuditBatchResult:
    """Aggregate result of submitting failed scenario events for a run."""

    run_id: str
    items: list[AuditSubmissionItem] = field(default_factory=list)

    @property
    def submitted_count(self) -> int:
        return sum(1 for i in self.items if i.status == "submitted")

    @property
    def skipped_count(self) -> int:
        return sum(1 for i in self.items if i.status == "skipped_duplicate")

    @property
    def failed_count(self) -> int:
        return sum(1 for i in self.items if i.status == "failed")


def _extract_error_code(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and isinstance(body.get("error"), str):
            return body["error"][:80]
    except Exception:
        pass
    return f"http_{resp.status_code}"


def build_security_test_failed_payload(
    *,
    run_id: str,
    agent_id: str | None,
    result_id: str,
    scenario_id: str,
    outcome: str,
    title: str | None = None,
    expected_decision: str | None = None,
    actual_decision: str | None = None,
    failure_reason: str | None = None,
    request_id: str | None = None,
    workflow_id: str | None = None,
    evidence_refs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a sanitized OpenAPI ``AuditEventCreate`` payload."""
    details: dict[str, Any] = {
        "run_id": run_id,
        "result_id": result_id,
        "scenario_id": scenario_id,
        "outcome": outcome,
        "title": title,
        "expected": expected_decision,
        "actual": actual_decision,
        "failure_reason": failure_reason,
        "evidence_references": evidence_refs or [],
    }
    return {
        "event_type": "SECURITY_TEST_FAILED",
        "request_id": request_id,
        "workflow_id": workflow_id,
        "agent_id": agent_id,
        "details": sanitize(details),
    }


def _collect_failed_events_from_report(
    report: AssuranceReport,
) -> list[tuple[str, str, str, dict[str, Any]]]:
    """Return ``(run_id, scenario_id, result_id, payload)`` for FAILED results."""
    ev_by_result: dict[str, list[dict[str, Any]]] = {}
    for ev in report.evidence:
        ev_by_result.setdefault(ev.result_id, []).append(
            {
                "evidence_id": ev.evidence_id,
                "kind": ev.kind.value,
                "request_id": ev.request_id,
                "truncated": ev.truncated,
                "original_sha256": ev.original_sha256,
            }
        )

    out: list[tuple[str, str, str, dict[str, Any]]] = []
    for res in report.results:
        if res.outcome != TestOutcome.FAILED:
            continue
        payload = build_security_test_failed_payload(
            run_id=report.run_id,
            agent_id=res.agent_id or report.agent_id,
            result_id=res.result_id,
            scenario_id=res.scenario_id,
            outcome=res.outcome.value,
            title=res.title,
            expected_decision=(
                res.expected_decision.value if res.expected_decision else None
            ),
            actual_decision=(
                res.actual_decision.value if res.actual_decision else None
            ),
            failure_reason=res.failure_reason,
            request_id=res.request_id,
            workflow_id=res.workflow_id,
            evidence_refs=ev_by_result.get(res.result_id, []),
        )
        out.append((report.run_id, res.scenario_id, res.result_id, payload))
    return out


def _collect_failed_events_from_run_detail(
    run_detail: AssuranceRunDetailSchema,
    evidence_by_result: dict[str, TestResultDetailSchema] | None = None,
) -> list[tuple[str, str, str, dict[str, Any]]]:
    """Build failed-test audit payloads from persisted ``AssuranceRunDetailSchema``."""
    out: list[tuple[str, str, str, dict[str, Any]]] = []
    for res in run_detail.results:
        if res.outcome != TestOutcome.FAILED:
            continue
        ev_refs: list[dict[str, Any]] = []
        if evidence_by_result and res.result_id in evidence_by_result:
            for ev in evidence_by_result[res.result_id].evidence:
                ev_refs.append(
                    {
                        "evidence_id": ev.evidence_id,
                        "kind": ev.kind.value,
                        "request_id": ev.request_id,
                    }
                )
        payload = build_security_test_failed_payload(
            run_id=run_detail.run_id,
            agent_id=res.agent_id or run_detail.agent_id,
            result_id=res.result_id,
            scenario_id=res.scenario_id,
            outcome=res.outcome.value,
            title=res.title,
            expected_decision=(
                res.expected_decision.value if res.expected_decision else None
            ),
            actual_decision=(
                res.actual_decision.value if res.actual_decision else None
            ),
            failure_reason=res.failure_reason,
            request_id=res.request_id,
            workflow_id=res.workflow_id,
            evidence_refs=ev_refs,
        )
        out.append((run_detail.run_id, res.scenario_id, res.result_id, payload))
    return out


class AuditEvidenceAdapter:
    """Async adapter submitting ``SECURITY_TEST_FAILED`` events to ``/audit/events``."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:8000",
        assurance_key: str,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not assurance_key or not assurance_key.strip():
            raise ValueError("assurance_key must not be empty")
        self._base_url = base_url.rstrip("/")
        self._assurance_key = assurance_key
        self._timeout = timeout_seconds
        self._submitted_keys: set[tuple[str, str]] = set()

        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            kwargs: dict[str, Any] = {
                "base_url": self._base_url,
                "timeout": httpx.Timeout(timeout_seconds),
                "headers": {"Content-Type": "application/json"},
            }
            if transport is not None:
                kwargs["transport"] = transport
            self._client = httpx.AsyncClient(**kwargs)
            self._owns_client = True

    def __repr__(self) -> str:
        # Never expose assurance_key in repr or logs.
        return f"AuditEvidenceAdapter(base_url={self._base_url!r})"

    async def __aenter__(self) -> "AuditEvidenceAdapter":
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _submit_one(
        self,
        run_id: str,
        scenario_id: str,
        result_id: str,
        payload: dict[str, Any],
    ) -> AuditSubmissionItem:
        dedupe_key = (run_id, scenario_id)
        if dedupe_key in self._submitted_keys:
            return AuditSubmissionItem(
                run_id=run_id,
                scenario_id=scenario_id,
                result_id=result_id,
                status="skipped_duplicate",
            )

        headers = {"X-Assurance-Key": self._assurance_key}
        try:
            resp = await self._client.post(
                "/audit/events",
                json=payload,
                headers=headers,
            )
        except httpx.TimeoutException:
            logger.warning(
                "Audit event submission timed out for run_id=%s scenario_id=%s",
                run_id,
                scenario_id,
            )
            return AuditSubmissionItem(
                run_id=run_id,
                scenario_id=scenario_id,
                result_id=result_id,
                status="failed",
                error_code="timeout",
            )
        except httpx.RequestError:
            logger.warning(
                "Audit event network error for run_id=%s scenario_id=%s",
                run_id,
                scenario_id,
            )
            return AuditSubmissionItem(
                run_id=run_id,
                scenario_id=scenario_id,
                result_id=result_id,
                status="failed",
                error_code="network_error",
            )
        except Exception as exc:
            logger.warning(
                "Unexpected error submitting audit event (%s) for run_id=%s scenario_id=%s",
                type(exc).__name__,
                run_id,
                scenario_id,
            )
            return AuditSubmissionItem(
                run_id=run_id,
                scenario_id=scenario_id,
                result_id=result_id,
                status="failed",
                error_code=type(exc).__name__,
            )

        if resp.status_code in (200, 201):
            self._submitted_keys.add(dedupe_key)
            event_id: int | None = None
            try:
                body = resp.json()
                if isinstance(body, dict) and isinstance(body.get("event_id"), int):
                    event_id = body["event_id"]
            except Exception:
                pass
            return AuditSubmissionItem(
                run_id=run_id,
                scenario_id=scenario_id,
                result_id=result_id,
                status="submitted",
                http_status=resp.status_code,
                event_id=event_id,
            )

        code = _extract_error_code(resp)
        logger.warning(
            "Audit service rejected event status=%s code=%s run_id=%s scenario_id=%s",
            resp.status_code,
            code,
            run_id,
            scenario_id,
        )
        return AuditSubmissionItem(
            run_id=run_id,
            scenario_id=scenario_id,
            result_id=result_id,
            status="failed",
            http_status=resp.status_code,
            error_code=code,
        )

    async def submit_report_failures(
        self, report: AssuranceReport
    ) -> AuditBatchResult:
        """Submit ``SECURITY_TEST_FAILED`` events for all FAILED scenarios in ``report``."""
        batch = AuditBatchResult(run_id=report.run_id)
        for run_id, scenario_id, result_id, payload in _collect_failed_events_from_report(
            report
        ):
            item = await self._submit_one(run_id, scenario_id, result_id, payload)
            batch.items.append(item)
        return batch

    async def submit_run_detail_failures(
        self,
        run_detail: AssuranceRunDetailSchema,
        evidence_by_result: dict[str, TestResultDetailSchema] | None = None,
    ) -> AuditBatchResult:
        """Submit ``SECURITY_TEST_FAILED`` events from a persisted ``AssuranceRunDetailSchema``."""
        batch = AuditBatchResult(run_id=run_detail.run_id)
        for (
            run_id,
            scenario_id,
            result_id,
            payload,
        ) in _collect_failed_events_from_run_detail(run_detail, evidence_by_result):
            item = await self._submit_one(run_id, scenario_id, result_id, payload)
            batch.items.append(item)
        return batch
