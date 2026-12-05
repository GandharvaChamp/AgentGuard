"""contract v0.2.1: integer minor units, approval binding, idempotency store, delegation depth

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    bind = op.get_bind()

    # Idempotency store for /gateway/execute
    op.create_table(
        "gateway_requests",
        sa.Column("agent_id", sa.String(40), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("request_id", sa.String(80), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("decision", sa.String(20), nullable=True),
        sa.Column("response", JSONType, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.agent_id"]),
        sa.PrimaryKeyConstraint("agent_id", "idempotency_key"),
    )
    op.create_index("ix_gateway_requests_request_id", "gateway_requests", ["request_id"])

    # Columns that can safely get a default for existing rows
    op.add_column("agents", sa.Column("delegation_depth", sa.Integer(), nullable=False, server_default="0"))
    op.alter_column("agents", "delegation_depth", server_default=None)
    op.add_column("audit_events", sa.Column("policy_version", sa.Integer(), nullable=True))
    op.add_column("audit_events", sa.Column("source", sa.String(40), nullable=False, server_default="backend"))
    op.alter_column("audit_events", "source", server_default=None)

    # Money: rupees (Numeric) -> paise (BigInteger), converting existing rows
    op.add_column("transactions", sa.Column("amount_minor", sa.BigInteger(), nullable=True))
    op.execute("UPDATE transactions SET amount_minor = ROUND(amount * 100)::bigint")
    op.alter_column("transactions", "amount_minor", nullable=False)
    op.drop_column("transactions", "amount")

    # Approvals: new binding columns have no meaningful backfill. No code wrote approvals before v0.2.1,
    # so fail loudly rather than invent values if the table is somehow non-empty.
    if bind.execute(sa.text("SELECT count(*) FROM approvals")).scalar():
        raise RuntimeError("approvals is not empty; clear pre-v0.2.1 approvals before migrating")
    op.add_column("approvals", sa.Column("idempotency_key", sa.String(200), nullable=False))
    op.add_column("approvals", sa.Column("policy_id", sa.String(40), nullable=False))
    op.add_column("approvals", sa.Column("policy_version", sa.Integer(), nullable=False))
    op.add_column("approvals", sa.Column("payload_hash", sa.String(64), nullable=False))
    op.create_foreign_key("fk_approvals_policy_id_policies", "approvals", "policies", ["policy_id"], ["policy_id"])
    op.drop_column("approvals", "request_hash")


def downgrade() -> None:
    op.add_column("approvals", sa.Column("request_hash", sa.String(64), nullable=False, server_default=""))
    op.alter_column("approvals", "request_hash", server_default=None)
    op.drop_constraint("fk_approvals_policy_id_policies", "approvals", type_="foreignkey")
    op.drop_column("approvals", "payload_hash")
    op.drop_column("approvals", "policy_version")
    op.drop_column("approvals", "policy_id")
    op.drop_column("approvals", "idempotency_key")

    op.add_column("transactions", sa.Column("amount", sa.Numeric(12, 2), nullable=True))
    op.execute("UPDATE transactions SET amount = amount_minor / 100.0")
    op.alter_column("transactions", "amount", nullable=False)
    op.drop_column("transactions", "amount_minor")

    op.drop_column("audit_events", "source")
    op.drop_column("audit_events", "policy_version")
    op.drop_column("agents", "delegation_depth")

    op.drop_index("ix_gateway_requests_request_id", table_name="gateway_requests")
    op.drop_table("gateway_requests")
