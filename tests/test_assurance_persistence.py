"""
Assurance Persistence & Alembic Migration tests (Workstream 4 & 7C).
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from assurance.db import (
    create_assurance_engine,
    create_session_factory,
    init_assurance_schema,
    session_scope,
)
from assurance.db_models import AssuranceRunORM, TestEvidenceORM, TestResultORM
from assurance.persistence import (
    AssurancePersistenceService,
    DuplicateScenarioResultError,
    RunStateError,
    prepare_evidence_for_storage,
)
from assurance.runner import AssuranceRunner
from assurance.sanitization import MAX_EVIDENCE_BYTES
from assurance.scenarios import build_builtin_scenarios
from assurance.schemas import (
    EvidenceKind,
    EvidenceRecord,
    ExpectedDecision,
    ExecutionMode,
    RunStatus,
    ScenarioCategory,
    ScenarioResult,
    TestOutcome,
)


def _make_memory_session_factory():
    engine = create_assurance_engine("sqlite:///:memory:")
    init_assurance_schema(engine)
    return engine, create_session_factory(engine)


class TestAlembicMigrations:
    def test_alembic_upgrade_and_downgrade_with_isolated_version_table(self):
        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        prev_env = os.environ.get("ASSURANCE_DATABASE_URL")
        try:
            db_url = f"sqlite:///{db_path}"
            os.environ["ASSURANCE_DATABASE_URL"] = db_url
            cfg = Config("assurance/migrations/alembic.ini")

            command.upgrade(cfg, "head")
            engine = create_assurance_engine(db_url)
            tables = set(inspect(engine).get_table_names())
            assert {
                "assurance_runs",
                "test_results",
                "test_evidence",
                "alembic_version_assurance",
            }.issubset(tables)
            engine.dispose()

            command.downgrade(cfg, "base")
            engine2 = create_assurance_engine(db_url)
            tables_after = set(inspect(engine2).get_table_names())
            assert "assurance_runs" not in tables_after
            assert "test_results" not in tables_after
            assert "test_evidence" not in tables_after
            engine2.dispose()
        finally:
            if prev_env is None:
                os.environ.pop("ASSURANCE_DATABASE_URL", None)
            else:
                os.environ["ASSURANCE_DATABASE_URL"] = prev_env
            if os.path.exists(db_path):
                os.remove(db_path)


class TestPersistenceCountersAndStatus:
    def test_pending_initialized_and_decremented_per_scenario(self):
        _, factory = _make_memory_session_factory()
        with session_scope(factory) as session:
            svc = AssurancePersistenceService(session)
            run = svc.start_run(run_id="run_cnt_1", agent_id="agent_1", total=2)
            assert run.status == RunStatus.RUNNING
            assert run.pending == 2
            assert run.total == 2

            svc.record_scenario_result(
                run_id="run_cnt_1",
                result=ScenarioResult(
                    result_id="res_1",
                    run_id="run_cnt_1",
                    scenario_id="S-1",
                    title="First",
                    category=ScenarioCategory.POLICY_DECISION,
                    source="builtin",
                    outcome=TestOutcome.PASSED,
                ),
            )
            mid = svc.get_run_detail("run_cnt_1")
            assert mid is not None
            assert mid.status == RunStatus.RUNNING
            assert mid.pending == 1
            assert mid.passed == 1

            svc.record_scenario_result(
                run_id="run_cnt_1",
                result=ScenarioResult(
                    result_id="res_2",
                    run_id="run_cnt_1",
                    scenario_id="S-2",
                    title="Second",
                    category=ScenarioCategory.POLICY_DECISION,
                    source="builtin",
                    outcome=TestOutcome.BLOCKED,
                    failure_reason="Precondition unmet",
                ),
            )
            done = svc.get_run_detail("run_cnt_1")
            assert done is not None
            assert done.status == RunStatus.INCOMPLETE
            assert done.pending == 0
            assert done.passed == 1
            assert done.blocked == 1
            assert done.finished_at is not None
            assert done.started_at.tzinfo == timezone.utc

    @pytest.mark.parametrize(
        ("outcomes", "expected_status"),
        [
            ([TestOutcome.PASSED, TestOutcome.PASSED], RunStatus.PASSED),
            ([TestOutcome.PASSED, TestOutcome.INCONCLUSIVE], RunStatus.INCOMPLETE),
            ([TestOutcome.BLOCKED, TestOutcome.ERROR], RunStatus.ERROR),
            (
                [TestOutcome.ERROR, TestOutcome.FAILED, TestOutcome.PASSED],
                RunStatus.FAILED,
            ),
        ],
    )
    def test_status_precedence(self, outcomes, expected_status):
        _, factory = _make_memory_session_factory()
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        with session_scope(factory) as session:
            svc = AssurancePersistenceService(session)
            svc.start_run(run_id=run_id, agent_id="agent_1", total=len(outcomes))
            for idx, outcome in enumerate(outcomes):
                svc.record_scenario_result(
                    run_id=run_id,
                    result=ScenarioResult(
                        result_id=f"res_{idx}_{run_id}",
                        run_id=run_id,
                        scenario_id=f"S-{idx}",
                        title=f"Scenario {idx}",
                        category=ScenarioCategory.POLICY_DECISION,
                        source="builtin",
                        outcome=outcome,
                        failure_reason=None if outcome == TestOutcome.PASSED else "fail",
                    ),
                )
            detail = svc.get_run_detail(run_id)
            assert detail is not None
            assert detail.status == expected_status
            assert detail.pending == 0

    def test_duplicate_scenario_in_same_run_rejected_atomically(self):
        _, factory = _make_memory_session_factory()
        with session_scope(factory) as session:
            svc = AssurancePersistenceService(session)
            svc.start_run(run_id="run_dup", agent_id="agent_1", total=2)
            svc.record_scenario_result(
                run_id="run_dup",
                result=ScenarioResult(
                    result_id="res_d1",
                    run_id="run_dup",
                    scenario_id="DUP-1",
                    title="One",
                    category=ScenarioCategory.AUTHZ if False else ScenarioCategory.AUTHORIZATION,
                    source="builtin",
                    outcome=TestOutcome.PASSED,
                ),
                evidence_items=[{"kind": EvidenceKind.NOTE, "data": {"ok": True}}],
            )

            with pytest.raises(DuplicateScenarioResultError):
                svc.record_scenario_result(
                    run_id="run_dup",
                    result=ScenarioResult(
                        result_id="res_d2",
                        run_id="run_dup",
                        scenario_id="DUP-1",
                        title="Duplicate",
                        category=ScenarioCategory.AUTHORIZATION,
                        source="builtin",
                        outcome=TestOutcome.FAILED,
                        failure_reason="dup",
                    ),
                    evidence_items=[{"kind": EvidenceKind.NOTE, "data": {"dup": True}}],
                )

            run_detail = svc.get_run_detail("run_dup")
            assert run_detail is not None
            assert run_detail.pending == 1
            assert run_detail.failed == 0
            assert len(run_detail.results) == 1


class TestEvidenceSanitizationAndSizeLimits:
    def test_secrets_redacted_and_never_persisted_raw(self):
        _, factory = _make_memory_session_factory()
        raw_secret = "gsk_supersecretkeyvalue123456"
        bearer_secret = "Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig"

        with session_scope(factory) as session:
            svc = AssurancePersistenceService(session)
            svc.start_run(run_id="run_sec", agent_id="agent_sec", total=1)
            svc.record_scenario_result(
                run_id="run_sec",
                result=ScenarioResult(
                    result_id="res_sec",
                    run_id="run_sec",
                    scenario_id="SEC-1",
                    title="Redaction",
                    category=ScenarioCategory.AUTHENTICATION,
                    source="builtin",
                    outcome=TestOutcome.PASSED,
                ),
                evidence_items=[
                    {
                        "evidence_id": "ev_sec_1",
                        "kind": EvidenceKind.GATEWAY_REQUEST,
                        "data": {
                            "headers": {
                                "Authorization": bearer_secret,
                                "Cookie": "session=abc123",
                            },
                            "nested": {"api_key": raw_secret, "safe": "ok"},
                        },
                    }
                ],
            )
            detail = svc.get_result_detail("res_sec")
            assert detail is not None
            dumped = json.dumps(detail.model_dump(mode="json"))
            assert raw_secret not in dumped
            assert bearer_secret not in dumped
            assert "session=abc123" not in dumped
            assert detail.evidence[0].data["nested"]["safe"] == "ok"

    def test_oversized_evidence_truncated_and_summarized_under_256kib(self):
        big_text = "X" * 350_000
        bounded, sha, truncated = prepare_evidence_for_storage({"blob": big_text})
        assert truncated is True
        assert bounded["_truncated"] is True
        assert bounded["_original_sha256"] == sha
        assert (
            len(json.dumps(bounded, ensure_ascii=False).encode("utf-8"))
            <= MAX_EVIDENCE_BYTES
        )

        # Many tiny items where string truncation alone would not suffice
        many_items = {f"k_{i}": "short" for i in range(20_000)}
        bounded2, sha2, truncated2 = prepare_evidence_for_storage(many_items)
        assert truncated2 is True
        assert bounded2["_truncated"] is True
        assert bounded2["_original_sha256"] == sha2
        assert (
            len(json.dumps(bounded2, ensure_ascii=False).encode("utf-8"))
            <= MAX_EVIDENCE_BYTES
        )

    @pytest.mark.asyncio
    async def test_persist_full_assurance_report(self):
        runner = AssuranceRunner(
            agent_id="agent_full",
            api_key="ag_secret_should_never_be_persisted",
            mode=ExecutionMode.MOCK,
        )
        report = await runner.run(build_builtin_scenarios("agent_full"))
        _, factory = _make_memory_session_factory()
        with session_scope(factory) as session:
            svc = AssurancePersistenceService(session)
            detail = svc.persist_report(report)
            assert detail.run_id == report.run_id
            assert detail.total == len(report.results)
            assert detail.pending == 0
            assert len(detail.results) == len(report.results)

    def test_record_against_unknown_or_completed_run_raises(self):
        _, factory = _make_memory_session_factory()
        with session_scope(factory) as session:
            svc = AssurancePersistenceService(session)
            with pytest.raises(RunStateError):
                svc.record_scenario_result(
                    run_id="missing_run",
                    result=ScenarioResult(
                        result_id="res_x",
                        run_id="missing_run",
                        scenario_id="X-1",
                        title="Missing",
                        category=ScenarioCategory.RELIABILITY,
                        source="builtin",
                        outcome=TestOutcome.ERROR,
                    ),
                )
