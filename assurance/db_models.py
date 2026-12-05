"""
SQLAlchemy 2.x typed ORM models for Assurance Persistence (Workstream 4).

Tables:
  - assurance_runs
  - test_results
  - test_evidence
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from assurance.db import AssuranceBase


class AssuranceRunORM(AssuranceBase):
    """Persisted assurance run matching OpenAPI AssuranceRun."""

    __tablename__ = "assurance_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    suite: Mapped[str] = mapped_column(String(128), nullable=False)
    policy_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    policy_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    total: Mapped[int] = mapped_column(Integer, nullable=False)
    passed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errored: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    blocked: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inconclusive: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pending: Mapped[int] = mapped_column(Integer, nullable=False)

    results: Mapped[list["TestResultORM"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="TestResultORM.created_at",
    )

    __table_args__ = (
        CheckConstraint(
            "total >= 0 AND passed >= 0 AND failed >= 0 AND errored >= 0 "
            "AND blocked >= 0 AND inconclusive >= 0 AND pending >= 0",
            name="ck_assurance_runs_counts_non_negative",
        ),
        CheckConstraint(
            "total = passed + failed + errored + blocked + inconclusive + pending",
            name="ck_assurance_runs_total_equals_sum",
        ),
        CheckConstraint(
            "(status = 'RUNNING' AND pending >= 0) OR (status != 'RUNNING' AND pending = 0)",
            name="ck_assurance_runs_pending_zero_when_finished",
        ),
        Index("ix_assurance_runs_agent_started", "agent_id", "started_at"),
    )


class TestResultORM(AssuranceBase):
    """Persisted per-scenario result matching OpenAPI TestResult."""

    __test__ = False
    __tablename__ = "test_results"

    result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("assurance_runs.run_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    scenario_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    expected_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actual_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    workflow_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )

    run: Mapped[AssuranceRunORM] = relationship(back_populates="results")
    evidence: Mapped[list["TestEvidenceORM"]] = relationship(
        back_populates="result",
        cascade="all, delete-orphan",
        order_by="TestEvidenceORM.created_at",
    )

    __table_args__ = (
        UniqueConstraint(
            "run_id", "scenario_id", name="uq_test_results_run_scenario"
        ),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name="ck_test_results_duration_non_negative",
        ),
    )


class TestEvidenceORM(AssuranceBase):
    """Persisted sanitized evidence record matching OpenAPI TestEvidence."""

    __test__ = False
    __tablename__ = "test_evidence"

    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    result_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("test_results.result_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    request_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )

    # Internal persistence metadata (not exposed on OpenAPI TestEvidence).
    data_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    was_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    result: Mapped[TestResultORM] = relationship(back_populates="evidence")
