"""
Repository layer for Assurance Persistence (Workstream 4).

Encapsulates SQLAlchemy 2.x queries for assurance_runs, test_results, and
test_evidence without business logic or HTTP concerns.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from assurance.db_models import AssuranceRunORM, TestEvidenceORM, TestResultORM


class AssuranceRepository:
    """Data-access repository for assurance runs, results, and evidence."""

    def __init__(self, session: Session) -> None:
        self._session = session

    # ------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------

    def add_run(self, run: AssuranceRunORM) -> AssuranceRunORM:
        self._session.add(run)
        self._session.flush()
        return run

    def get_run(self, run_id: str) -> AssuranceRunORM | None:
        stmt = select(AssuranceRunORM).where(AssuranceRunORM.run_id == run_id)
        return self._session.scalar(stmt)

    def get_run_with_results(self, run_id: str) -> AssuranceRunORM | None:
        stmt = (
            select(AssuranceRunORM)
            .options(selectinload(AssuranceRunORM.results))
            .where(AssuranceRunORM.run_id == run_id)
        )
        return self._session.scalar(stmt)

    def list_runs(
        self,
        *,
        agent_id: str | None = None,
        status: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AssuranceRunORM], int]:
        filters = []
        if agent_id is not None:
            filters.append(AssuranceRunORM.agent_id == agent_id)
        if status is not None:
            filters.append(AssuranceRunORM.status == status)
        if since is not None:
            filters.append(AssuranceRunORM.started_at >= since)
        if until is not None:
            filters.append(AssuranceRunORM.started_at <= until)

        count_stmt = select(func.count()).select_from(AssuranceRunORM)
        if filters:
            count_stmt = count_stmt.where(*filters)
        total = int(self._session.scalar(count_stmt) or 0)

        query_stmt = (
            select(AssuranceRunORM)
            .where(*filters)
            .order_by(AssuranceRunORM.started_at.desc(), AssuranceRunORM.run_id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self._session.scalars(query_stmt).all())
        return items, total

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------

    def add_result(self, result: TestResultORM) -> TestResultORM:
        self._session.add(result)
        self._session.flush()
        return result

    def get_result(self, result_id: str) -> TestResultORM | None:
        stmt = select(TestResultORM).where(TestResultORM.result_id == result_id)
        return self._session.scalar(stmt)

    def get_result_by_run_and_scenario(
        self, run_id: str, scenario_id: str
    ) -> TestResultORM | None:
        stmt = select(TestResultORM).where(
            TestResultORM.run_id == run_id,
            TestResultORM.scenario_id == scenario_id,
        )
        return self._session.scalar(stmt)

    # ------------------------------------------------------------------
    # Evidence
    # ------------------------------------------------------------------

    def add_evidence_batch(self, records: list[TestEvidenceORM]) -> None:
        if not records:
            return
        self._session.add_all(records)
        self._session.flush()

    def list_evidence_for_result(
        self,
        result_id: str,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[TestEvidenceORM], int]:
        count_stmt = (
            select(func.count())
            .select_from(TestEvidenceORM)
            .where(TestEvidenceORM.result_id == result_id)
        )
        total = int(self._session.scalar(count_stmt) or 0)

        query_stmt = (
            select(TestEvidenceORM)
            .where(TestEvidenceORM.result_id == result_id)
            .order_by(TestEvidenceORM.created_at.asc(), TestEvidenceORM.evidence_id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self._session.scalars(query_stmt).all())
        return items, total
