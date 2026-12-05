"""
Persistence service layer for Assurance runs, results, and sanitized evidence.

Enforces contract v0.2.4 invariants:
  - total == passed + failed + errored + blocked + inconclusive + pending
  - pending initialized to total; decremented once per scenario completion
  - pending == 0 for any non-RUNNING status
  - final status precedence: FAILED > ERROR > INCOMPLETE > PASSED
  - duplicate scenario_id within the same run is rejected
  - evidence is recursively sanitized and bounded to 262,144 UTF-8 bytes
    (never silently discarded)
  - results and their evidence are persisted atomically
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any, Sequence

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from assurance.api_schemas import (
    AssuranceRunDetailSchema,
    AssuranceRunPageSchema,
    AssuranceRunSchema,
    PageInfo,
    TestEvidenceSchema,
    TestResultDetailSchema,
    TestResultSchema,
)
from assurance.db import ensure_utc, utc_now
from assurance.db_models import AssuranceRunORM, TestEvidenceORM, TestResultORM
from assurance.repository import AssuranceRepository
from assurance.sanitization import MAX_EVIDENCE_BYTES, sanitize_and_bound
from assurance.schemas import (
    AssuranceReport,
    EvidenceKind,
    EvidenceRecord,
    RunStatus,
    ScenarioResult,
    TestOutcome,
    compute_run_status,
)


class DuplicateScenarioResultError(ValueError):
    """Raised when the same scenario_id is recorded twice in one run."""


class RunStateError(ValueError):
    """Raised when recording against a missing or already-completed run."""


_OUTCOME_FIELD = {
    TestOutcome.PASSED: "passed",
    TestOutcome.FAILED: "failed",
    TestOutcome.ERROR: "errored",
    TestOutcome.BLOCKED: "blocked",
    TestOutcome.INCONCLUSIVE: "inconclusive",
}


def prepare_evidence_for_storage(
    raw_data: dict[str, Any],
) -> tuple[dict[str, Any], str, bool]:
    """Sanitize and bound an evidence payload to <= 262,144 UTF-8 bytes.

    Returns ``(bounded_data, data_sha256, was_truncated)``.
    If progressive string shrinking still exceeds the 256 KiB limit (e.g., an
    adversarial payload with thousands of short items), summarizes the payload
    instead of silently discarding the evidence record.
    """
    raw_serialized = json.dumps(raw_data, ensure_ascii=False, default=str).encode("utf-8")
    raw_sha256 = hashlib.sha256(raw_serialized).hexdigest()

    bounded = sanitize_and_bound(dict(raw_data))
    bounded_bytes = json.dumps(bounded, ensure_ascii=False, default=str).encode("utf-8")
    was_truncated = bool(bounded.get("_truncated", False))

    if len(bounded_bytes) > MAX_EVIDENCE_BYTES:
        was_truncated = True
        bounded = {
            "_truncated": True,
            "_original_sha256": bounded.get("_original_sha256", raw_sha256),
            "_original_size_bytes": bounded.get(
                "_original_size_bytes", len(raw_serialized)
            ),
            "_summary": (
                "Evidence exceeded 262144 UTF-8 bytes after string truncation "
                "and was summarized to preserve contract size limits."
            ),
            "top_level_keys": [str(k)[:64] for k in list(bounded.keys())[:25]],
        }
        bounded_bytes = json.dumps(
            bounded, ensure_ascii=False, default=str
        ).encode("utf-8")

    data_sha256 = str(
        bounded.get("_original_sha256")
        or hashlib.sha256(bounded_bytes).hexdigest()
    )
    return bounded, data_sha256, was_truncated


def _orm_to_run_schema(orm: AssuranceRunORM) -> AssuranceRunSchema:
    return AssuranceRunSchema(
        run_id=orm.run_id,
        agent_id=orm.agent_id,
        status=RunStatus(orm.status),
        suite=orm.suite,
        policy_id=orm.policy_id,
        policy_version=orm.policy_version,
        started_at=ensure_utc(orm.started_at),
        finished_at=ensure_utc(orm.finished_at),
        total=orm.total,
        passed=orm.passed,
        failed=orm.failed,
        errored=orm.errored,
        blocked=orm.blocked,
        inconclusive=orm.inconclusive,
        pending=orm.pending,
    )


def _orm_to_result_schema(orm: TestResultORM) -> TestResultSchema:
    return TestResultSchema(
        result_id=orm.result_id,
        run_id=orm.run_id,
        scenario_id=orm.scenario_id,
        title=orm.title,
        expected_decision=orm.expected_decision,
        actual_decision=orm.actual_decision,
        outcome=TestOutcome(orm.outcome),
        agent_id=orm.agent_id,
        request_id=orm.request_id,
        workflow_id=orm.workflow_id,
        failure_reason=orm.failure_reason,
        duration_ms=orm.duration_ms,
        created_at=ensure_utc(orm.created_at),
    )


def _orm_to_evidence_schema(orm: TestEvidenceORM) -> TestEvidenceSchema:
    return TestEvidenceSchema(
        evidence_id=orm.evidence_id,
        result_id=orm.result_id,
        kind=EvidenceKind(orm.kind),
        request_id=orm.request_id,
        data=orm.data,
        created_at=ensure_utc(orm.created_at),
    )


class AssurancePersistenceService:
    """Transactional service for persisting and querying assurance data."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._repo = AssuranceRepository(session)

    # ------------------------------------------------------------------
    # Write operations
    # ------------------------------------------------------------------

    def start_run(
        self,
        *,
        run_id: str | None = None,
        agent_id: str,
        suite: str = "mvp-security",
        total: int,
        policy_id: str | None = None,
        policy_version: int | None = None,
        started_at: datetime | None = None,
    ) -> AssuranceRunSchema:
        """Create a new AssuranceRun with ``pending == total``."""
        if total < 0:
            raise ValueError("total planned scenarios must be >= 0")

        now = ensure_utc(started_at) or utc_now()
        rid = run_id or f"run_{uuid.uuid4().hex[:12]}"
        status = RunStatus.PASSED.value if total == 0 else RunStatus.RUNNING.value
        finished_at = now if total == 0 else None

        orm = AssuranceRunORM(
            run_id=rid,
            agent_id=agent_id,
            status=status,
            suite=suite,
            policy_id=policy_id,
            policy_version=policy_version,
            started_at=now,
            finished_at=finished_at,
            total=total,
            passed=0,
            failed=0,
            errored=0,
            blocked=0,
            inconclusive=0,
            pending=total,
        )
        self._repo.add_run(orm)
        return _orm_to_run_schema(orm)

    def record_scenario_result(
        self,
        *,
        run_id: str,
        result: ScenarioResult | TestResultSchema,
        evidence_items: Sequence[EvidenceRecord | dict[str, Any]] = (),
        finished_at: datetime | None = None,
    ) -> TestResultSchema:
        """Atomically persist one scenario result, its sanitized evidence, and
        update the parent run's pending/outcome counters and status."""
        run = self._repo.get_run(run_id)
        if run is None:
            raise RunStateError(f"Assurance run not found: {run_id!r}")
        if run.pending <= 0:
            raise RunStateError(
                f"Assurance run {run_id!r} has no pending scenarios remaining."
            )

        existing = self._repo.get_result_by_run_and_scenario(run_id, result.scenario_id)
        if existing is not None:
            raise DuplicateScenarioResultError(
                f"Duplicate scenario_id {result.scenario_id!r} in run {run_id!r}"
            )

        expected_dec = (
            result.expected_decision.value
            if getattr(result, "expected_decision", None) is not None
            else None
        )
        actual_dec = (
            result.actual_decision.value
            if getattr(result, "actual_decision", None) is not None
            else None
        )
        outcome = (
            result.outcome
            if isinstance(result.outcome, TestOutcome)
            else TestOutcome(result.outcome)
        )
        failure_reason = result.failure_reason
        if outcome != TestOutcome.PASSED and not failure_reason:
            failure_reason = f"Scenario ended with outcome {outcome.value}."

        result_orm = TestResultORM(
            result_id=result.result_id,
            run_id=run_id,
            scenario_id=result.scenario_id,
            title=result.title,
            expected_decision=expected_dec,
            actual_decision=actual_dec,
            outcome=outcome.value,
            agent_id=getattr(result, "agent_id", None) or run.agent_id,
            request_id=result.request_id,
            workflow_id=getattr(result, "workflow_id", None),
            failure_reason=failure_reason,
            duration_ms=result.duration_ms,
            created_at=ensure_utc(result.created_at) or utc_now(),
        )

        evidence_orms: list[TestEvidenceORM] = []
        for item in evidence_items:
            if isinstance(item, EvidenceRecord):
                ev_id = item.evidence_id
                kind = item.kind.value
                req_id = item.request_id
                raw_data = item.data
                created_at = ensure_utc(item.created_at) or utc_now()
            else:
                ev_id = str(item.get("evidence_id") or f"ev_{uuid.uuid4().hex[:12]}")
                kind_val = item["kind"]
                kind = (
                    kind_val.value
                    if isinstance(kind_val, EvidenceKind)
                    else str(kind_val)
                )
                req_id = item.get("request_id")
                raw_data = dict(item.get("data") or {})
                raw_created = item.get("created_at")
                created_at = (
                    ensure_utc(raw_created)
                    if isinstance(raw_created, datetime)
                    else utc_now()
                )

            bounded_data, data_sha256, was_truncated = prepare_evidence_for_storage(
                raw_data
            )
            evidence_orms.append(
                TestEvidenceORM(
                    evidence_id=ev_id,
                    result_id=result_orm.result_id,
                    kind=kind,
                    request_id=req_id,
                    data=bounded_data,
                    created_at=created_at,
                    data_sha256=data_sha256,
                    was_truncated=was_truncated,
                )
            )

        # Atomic savepoint ensures result, evidence, and run counter update
        # succeed or roll back together.
        try:
            with self._session.begin_nested():
                self._repo.add_result(result_orm)
                self._repo.add_evidence_batch(evidence_orms)

                counter_col = _OUTCOME_FIELD[outcome]
                setattr(run, counter_col, getattr(run, counter_col) + 1)
                run.pending -= 1

                if run.pending == 0:
                    counts = {
                        TestOutcome.PASSED: run.passed,
                        TestOutcome.FAILED: run.failed,
                        TestOutcome.ERROR: run.errored,
                        TestOutcome.BLOCKED: run.blocked,
                        TestOutcome.INCONCLUSIVE: run.inconclusive,
                    }
                    run.status = compute_run_status(counts).value
                    run.finished_at = ensure_utc(finished_at) or utc_now()

                self._session.flush()
        except IntegrityError as exc:
            raise DuplicateScenarioResultError(
                f"Constraint violation recording scenario {result.scenario_id!r} "
                f"in run {run_id!r}"
            ) from exc

        return _orm_to_result_schema(result_orm)

    def persist_report(self, report: AssuranceReport) -> AssuranceRunDetailSchema:
        """Atomically persist a completed ``AssuranceReport`` and all its results
        and evidence records."""
        if len(report.results) != report.total:
            raise ValueError(
                f"Report total ({report.total}) does not match results count "
                f"({len(report.results)})"
            )

        evidence_by_result: dict[str, list[EvidenceRecord]] = {}
        for ev in report.evidence:
            evidence_by_result.setdefault(ev.result_id, []).append(ev)

        with self._session.begin_nested():
            self.start_run(
                run_id=report.run_id,
                agent_id=report.agent_id,
                suite=report.suite,
                total=report.total,
                policy_id=report.policy_id,
                policy_version=report.policy_version,
                started_at=report.started_at,
            )
            for res in report.results:
                self.record_scenario_result(
                    run_id=report.run_id,
                    result=res,
                    evidence_items=evidence_by_result.get(res.result_id, []),
                    finished_at=report.finished_at,
                )

            run = self._repo.get_run(report.run_id)
            if run is not None:
                run.finished_at = ensure_utc(report.finished_at) or run.finished_at
                self._session.flush()

        detail = self.get_run_detail(report.run_id)
        assert detail is not None
        return detail

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    def list_runs(
        self,
        *,
        agent_id: str | None = None,
        status: RunStatus | str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AssuranceRunPageSchema:
        status_str = status.value if isinstance(status, RunStatus) else status
        items, total = self._repo.list_runs(
            agent_id=agent_id,
            status=status_str,
            since=ensure_utc(since),
            until=ensure_utc(until),
            limit=limit,
            offset=offset,
        )
        return AssuranceRunPageSchema(
            items=[_orm_to_run_schema(r) for r in items],
            page=PageInfo(limit=limit, offset=offset, total=total),
        )

    def get_run_detail(self, run_id: str) -> AssuranceRunDetailSchema | None:
        orm = self._repo.get_run_with_results(run_id)
        if orm is None:
            return None
        base = _orm_to_run_schema(orm)
        return AssuranceRunDetailSchema(
            **base.model_dump(),
            results=[_orm_to_result_schema(r) for r in orm.results],
        )

    def get_result_detail(
        self,
        result_id: str,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> TestResultDetailSchema | None:
        orm = self._repo.get_result(result_id)
        if orm is None:
            return None
        capped_limit = min(max(1, limit), 100)
        safe_offset = max(0, offset)
        ev_items, total_ev = self._repo.list_evidence_for_result(
            result_id, limit=capped_limit, offset=safe_offset
        )
        base = _orm_to_result_schema(orm)
        return TestResultDetailSchema(
            **base.model_dump(),
            evidence=[_orm_to_evidence_schema(e) for e in ev_items],
            evidence_page=PageInfo(
                limit=capped_limit, offset=safe_offset, total=total_ev
            ),
        )
