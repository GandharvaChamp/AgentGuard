"""widen gateway_requests.state: 'AWAITING_APPROVAL' (17 chars) did not fit in VARCHAR(16)

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("gateway_requests", "state", existing_type=sa.String(16), type_=sa.String(24), existing_nullable=False)


def downgrade() -> None:
    # fails if any row is AWAITING_APPROVAL (does not fit); resolve those requests first
    op.alter_column("gateway_requests", "state", existing_type=sa.String(24), type_=sa.String(16), existing_nullable=False)
