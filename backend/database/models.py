"""Database entities (Person A). Schema is changed only through Alembic migrations.

Security notes
- Credentials: only a hash of the API key is stored (never the secret).
- Approvals are bound to the exact request via `payload_hash` (+ idempotency key and policy version), so an approval
  for one action cannot release another. Continuation claims an approval atomically (GRANTED -> EXECUTING).
- Money is stored as integer minor units (paise); floats and Numeric are never used.
- gateway_requests is the idempotency store: PK (agent_id, idempotency_key) makes a concurrent duplicate lose the insert.
- Transactions are unique per (agent_id, idempotency_key): the DB itself prevents a duplicate payment (T-06).
- Audit events are append-only; application code must never UPDATE or DELETE them.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .enums import AgentStatus, ApprovalStatus, IdempotencyState, TransactionStatus

# JSONB on Postgres, plain JSON elsewhere (lets tests run on SQLite).
JSONType = JSON().with_variant(JSONB(), "postgresql")


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; treat them as UTC so behaviour matches Postgres (which returns aware ones)."""
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _id_col(prefix: str) -> Mapped[str]:
    return mapped_column(String(40), primary_key=True, default=lambda: new_id(prefix))


class Agent(Base):
    __tablename__ = "agents"

    agent_id: Mapped[str] = _id_col("agent")
    name: Mapped[str] = mapped_column(String(120))
    owner: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default=AgentStatus.active.value, index=True)
    delegation_depth: Mapped[int] = mapped_column(Integer, default=0)  # root = 0; max 3 (enforced in the delegate service)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Credential(Base):
    """API key for an agent. Multiple rows allow rotation; revoking an agent revokes all of them."""

    __tablename__ = "credentials"

    credential_id: Mapped[str] = _id_col("cred")
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.agent_id", ondelete="CASCADE"), index=True)
    secret_hash: Mapped[str] = mapped_column(String(128))  # hash of the API key; plaintext is shown once
    status: Mapped[str] = mapped_column(String(16), default=AgentStatus.active.value)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Policy(Base):
    """Immutable policy version. A new version of a name is a new row."""

    __tablename__ = "policies"
    __table_args__ = (UniqueConstraint("name", "version", name="uq_policy_name_version"),)

    policy_id: Mapped[str] = _id_col("policy")
    name: Mapped[str] = mapped_column(String(120), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str | None] = mapped_column(Text)
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONType)  # list of Rule objects (see openapi.yaml)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PolicyAssignment(Base):
    __tablename__ = "policy_assignments"

    assignment_id: Mapped[str] = _id_col("assign")
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.agent_id", ondelete="CASCADE"), index=True)
    policy_id: Mapped[str] = mapped_column(ForeignKey("policies.policy_id"))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Delegation(Base):
    """Parent -> child authority grant. `scope` is validated as a subset of the parent's authority on creation."""

    __tablename__ = "delegations"

    delegation_id: Mapped[str] = _id_col("deleg")
    parent_agent_id: Mapped[str] = mapped_column(ForeignKey("agents.agent_id"), index=True)
    child_agent_id: Mapped[str] = mapped_column(ForeignKey("agents.agent_id"), unique=True)
    scope: Mapped[list[dict[str, Any]]] = mapped_column(JSONType)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Approval(Base):
    __tablename__ = "approvals"

    approval_id: Mapped[str] = _id_col("approval")
    request_id: Mapped[str] = mapped_column(String(80), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.agent_id"), index=True)
    tool: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(80))
    resource: Mapped[str | None] = mapped_column(String(200))
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    policy_id: Mapped[str] = mapped_column(ForeignKey("policies.policy_id"))
    policy_version: Mapped[int] = mapped_column(Integer)  # approval is invalid if the effective version changes
    payload_hash: Mapped[str] = mapped_column(String(64))  # sha256 of canonical {agent_id,tool,action,resource,parameters}
    amount_minor: Mapped[int | None] = mapped_column(BigInteger)  # paise, when the action is a payment
    currency: Mapped[str | None] = mapped_column(String(3))
    description: Mapped[str | None] = mapped_column(Text)  # generated by the gateway; never agent-supplied text
    status: Mapped[str] = mapped_column(String(16), default=ApprovalStatus.PENDING.value, index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(200))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (UniqueConstraint("agent_id", "idempotency_key", name="uq_txn_agent_idempotency"),)

    transaction_id: Mapped[str] = _id_col("txn")
    request_id: Mapped[str] = mapped_column(String(80), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.agent_id"), index=True)
    resource: Mapped[str | None] = mapped_column(String(200))
    amount_minor: Mapped[int] = mapped_column(BigInteger)  # paise for INR
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(16), default=TransactionStatus.COMPLETED.value, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120))
    approval_id: Mapped[str | None] = mapped_column(ForeignKey("approvals.approval_id"))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    """Append-only. The per-type payload lives in `details`; shapes are defined in audit/events.py."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_request", "request_id"), Index("ix_audit_agent_time", "agent_id", "timestamp"))

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(40), index=True)
    request_id: Mapped[str | None] = mapped_column(String(80))
    workflow_id: Mapped[str | None] = mapped_column(String(200), index=True)  # correlation only
    parent_request_id: Mapped[str | None] = mapped_column(String(80))  # correlation only
    agent_id: Mapped[str | None] = mapped_column(String(40))  # no FK: auth failures may reference unknown agents
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    tool: Mapped[str | None] = mapped_column(String(80))
    action: Mapped[str | None] = mapped_column(String(80))
    resource: Mapped[str | None] = mapped_column(String(200))
    decision: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(Text)
    policy_id: Mapped[str | None] = mapped_column(String(40))
    policy_version: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(40), default="backend")  # backend component or 'assurance'
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class GatewayRequestRecord(Base):
    """Idempotency store for /gateway/execute, scoped to (agent_id, idempotency_key).

    Same key + same request_hash -> return the stored outcome. Same key + different hash -> 409.
    Inserted as IN_PROGRESS before any side effect, so concurrent duplicates cannot both execute.
    """

    __tablename__ = "gateway_requests"

    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.agent_id"), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str] = mapped_column(String(80), index=True)
    state: Mapped[str] = mapped_column(String(16), default=IdempotencyState.IN_PROGRESS.value)
    decision: Mapped[str | None] = mapped_column(String(20))
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
