"""Authoritative audit-event vocabulary (single source of truth for event shapes).

Person A owns persistence; Person B consumes these via GET /audit/events and the JSON Schemas exported to
contracts/event_schemas/ (run scripts/gen_models.sh). Every event is correlated by `request_id`.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


class _Base(BaseModel):
    request_id: str | None = None
    workflow_id: str | None = None  # correlation only; never used by policy evaluation
    parent_request_id: str | None = None  # correlation only
    agent_id: str | None = None
    timestamp: datetime = Field(default_factory=_now)
    source: str = "backend"  # emitting component; the assurance runner uses "assurance"


class _Authz(_Base):
    """Fields shared by events produced while evaluating a gateway request."""

    request_id: str
    agent_id: str
    tool: str
    action: str
    resource: str | None = None
    reason: str
    policy_id: str | None = None
    policy_version: int | None = None
    matched_rule: str | None = None


# ---- Identity -------------------------------------------------------------------------------------------
class AgentAuthenticated(_Base):
    event_type: Literal["AGENT_AUTHENTICATED"] = "AGENT_AUTHENTICATED"
    agent_id: str


class AgentAuthFailed(_Base):  # proposed (needed for T-08)
    event_type: Literal["AGENT_AUTH_FAILED"] = "AGENT_AUTH_FAILED"
    reason: Literal["invalid_credentials", "revoked", "expired_token", "agent_id_mismatch"]


class AgentRevoked(_Base):  # proposed
    event_type: Literal["AGENT_REVOKED"] = "AGENT_REVOKED"
    agent_id: str
    cascaded_to: list[str] = Field(default_factory=list)


class DelegationCreated(_Base):  # proposed
    event_type: Literal["DELEGATION_CREATED"] = "DELEGATION_CREATED"
    delegation_id: str
    parent_agent_id: str
    child_agent_id: str


# ---- Authorization --------------------------------------------------------------------------------------
class PolicyAllowed(_Authz):
    event_type: Literal["POLICY_ALLOWED"] = "POLICY_ALLOWED"


class PolicyDenied(_Authz):
    event_type: Literal["POLICY_DENIED"] = "POLICY_DENIED"


class ApprovalRequired(_Authz):
    event_type: Literal["APPROVAL_REQUIRED"] = "APPROVAL_REQUIRED"
    approval_id: str


class ApprovalGranted(_Base):
    event_type: Literal["APPROVAL_GRANTED"] = "APPROVAL_GRANTED"
    approval_id: str
    decided_by: str
    note: str | None = None


class ApprovalRejected(_Base):  # proposed
    event_type: Literal["APPROVAL_REJECTED"] = "APPROVAL_REJECTED"
    approval_id: str
    decided_by: str
    note: str | None = None

# ---- Execution ------------------------------------------------------------------------------------------
class ToolExecuted(_Base):
    event_type: Literal["TOOL_EXECUTED"] = "TOOL_EXECUTED"
    request_id: str
    agent_id: str
    tool: str
    action: str
    resource: str | None = None
    outcome: Literal["success", "error"]


class PaymentCompleted(_Base):
    event_type: Literal["PAYMENT_COMPLETED"] = "PAYMENT_COMPLETED"
    request_id: str
    agent_id: str
    transaction_id: str
    amount_minor: int  # paise
    currency: str


class PaymentBlocked(_Base):
    event_type: Literal["PAYMENT_BLOCKED"] = "PAYMENT_BLOCKED"
    request_id: str
    agent_id: str
    amount_minor: int  # paise
    currency: str
    reason: Literal["over_limit", "over_budget", "approval_required", "duplicate_ignored", "policy_denied"]


# ---- Assurance (written by Person B through POST /audit/events) -----------------------------------------
class SecurityTestFailed(_Base):
    event_type: Literal["SECURITY_TEST_FAILED"] = "SECURITY_TEST_FAILED"
    source: str = "assurance"
    scenario_id: str  # e.g. "T-01"
    expected: str
    actual: str
    detail: str | None = None


EVENT_CLASSES = [
    AgentAuthenticated, AgentAuthFailed, AgentRevoked, DelegationCreated,
    PolicyAllowed, PolicyDenied, ApprovalRequired, ApprovalGranted, ApprovalRejected,
    ToolExecuted, PaymentCompleted, PaymentBlocked, SecurityTestFailed,
]  # fmt: skip

AuditEventModel = Annotated[Union[tuple(EVENT_CLASSES)], Field(discriminator="event_type")]  # type: ignore[valid-type]

EVENT_TYPES: list[str] = [c.model_fields["event_type"].default for c in EVENT_CLASSES]
