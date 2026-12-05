"""contract v0.2.2: correlation fields on audit events, amount/currency/description on approvals

All new columns are nullable, so this migration is safe on a database that already has rows.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_events", sa.Column("workflow_id", sa.String(200), nullable=True))
    op.add_column("audit_events", sa.Column("parent_request_id", sa.String(80), nullable=True))
    op.create_index("ix_audit_events_workflow_id", "audit_events", ["workflow_id"])
    op.add_column("approvals", sa.Column("amount_minor", sa.BigInteger(), nullable=True))
    op.add_column("approvals", sa.Column("currency", sa.String(3), nullable=True))
    op.add_column("approvals", sa.Column("description", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("approvals", "description")
    op.drop_column("approvals", "currency")
    op.drop_column("approvals", "amount_minor")
    op.drop_index("ix_audit_events_workflow_id", table_name="audit_events")
    op.drop_column("audit_events", "parent_request_id")
    op.drop_column("audit_events", "workflow_id")
