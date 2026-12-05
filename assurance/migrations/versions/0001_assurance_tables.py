"""Create assurance_runs, test_results, and test_evidence tables.

Revision ID: 0001_assurance_tables
Revises:
Create Date: 2026-12-05 00:00:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_assurance_tables"
down_revision = None
branch_labels = ("assurance",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assurance_runs",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("agent_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("suite", sa.String(length=128), nullable=False),
        sa.Column("policy_id", sa.String(length=128), nullable=True),
        sa.Column("policy_version", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("passed", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.Column("errored", sa.Integer(), nullable=False),
        sa.Column("blocked", sa.Integer(), nullable=False),
        sa.Column("inconclusive", sa.Integer(), nullable=False),
        sa.Column("pending", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "total >= 0 AND passed >= 0 AND failed >= 0 AND errored >= 0 "
            "AND blocked >= 0 AND inconclusive >= 0 AND pending >= 0",
            name="ck_assurance_runs_counts_non_negative",
        ),
        sa.CheckConstraint(
            "total = passed + failed + errored + blocked + inconclusive + pending",
            name="ck_assurance_runs_total_equals_sum",
        ),
        sa.CheckConstraint(
            "(status = 'RUNNING' AND pending >= 0) OR (status != 'RUNNING' AND pending = 0)",
            name="ck_assurance_runs_pending_zero_when_finished",
        ),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index(
        "ix_assurance_runs_agent_id", "assurance_runs", ["agent_id"], unique=False
    )
    op.create_index(
        "ix_assurance_runs_status", "assurance_runs", ["status"], unique=False
    )
    op.create_index(
        "ix_assurance_runs_started_at", "assurance_runs", ["started_at"], unique=False
    )
    op.create_index(
        "ix_assurance_runs_agent_started",
        "assurance_runs",
        ["agent_id", "started_at"],
        unique=False,
    )

    op.create_table(
        "test_results",
        sa.Column("result_id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("scenario_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=True),
        sa.Column("expected_decision", sa.String(length=32), nullable=True),
        sa.Column("actual_decision", sa.String(length=32), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("agent_id", sa.String(length=128), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("workflow_id", sa.String(length=200), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name="ck_test_results_duration_non_negative",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["assurance_runs.run_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("result_id"),
        sa.UniqueConstraint(
            "run_id", "scenario_id", name="uq_test_results_run_scenario"
        ),
    )
    op.create_index("ix_test_results_run_id", "test_results", ["run_id"], unique=False)
    op.create_index(
        "ix_test_results_request_id", "test_results", ["request_id"], unique=False
    )
    op.create_index(
        "ix_test_results_created_at", "test_results", ["created_at"], unique=False
    )

    op.create_table(
        "test_evidence",
        sa.Column("evidence_id", sa.String(length=64), nullable=False),
        sa.Column("result_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data_sha256", sa.String(length=64), nullable=False),
        sa.Column("was_truncated", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["result_id"], ["test_results.result_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("evidence_id"),
    )
    op.create_index(
        "ix_test_evidence_result_id", "test_evidence", ["result_id"], unique=False
    )
    op.create_index(
        "ix_test_evidence_request_id", "test_evidence", ["request_id"], unique=False
    )
    op.create_index(
        "ix_test_evidence_created_at", "test_evidence", ["created_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_test_evidence_created_at", table_name="test_evidence")
    op.drop_index("ix_test_evidence_request_id", table_name="test_evidence")
    op.drop_index("ix_test_evidence_result_id", table_name="test_evidence")
    op.drop_table("test_evidence")

    op.drop_index("ix_test_results_created_at", table_name="test_results")
    op.drop_index("ix_test_results_request_id", table_name="test_results")
    op.drop_index("ix_test_results_run_id", table_name="test_results")
    op.drop_table("test_results")

    op.drop_index("ix_assurance_runs_agent_started", table_name="assurance_runs")
    op.drop_index("ix_assurance_runs_started_at", table_name="assurance_runs")
    op.drop_index("ix_assurance_runs_status", table_name="assurance_runs")
    op.drop_index("ix_assurance_runs_agent_id", table_name="assurance_runs")
    op.drop_table("assurance_runs")
