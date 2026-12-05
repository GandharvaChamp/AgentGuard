from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.enums import AgentStatus
from database.models import Delegation, Policy, PolicyAssignment, as_utc, utcnow
from identity.errors import ApiError
from identity.service import get_agent_or_404
from policy_engine.validate import PolicyValidationError, validate_rules


def create_policy(db: Session, name: str, description: str | None, rules: list[dict[str, Any]]) -> Policy:
    """Policies are immutable: an existing name gets the next version."""
    try:
        validate_rules(rules)
    except PolicyValidationError as e:
        raise ApiError(422, "invalid_policy", str(e)) from e
    for _ in range(3):  # retry if two requests race for the same version number
        latest = db.scalar(select(func.max(Policy.version)).where(Policy.name == name)) or 0
        policy = Policy(name=name, version=latest + 1, description=description, rules=rules)
        db.add(policy)
        try:
            db.commit()
            return policy
        except IntegrityError:
            db.rollback()
    raise ApiError(409, "version_conflict", "Could not allocate a policy version; retry")


def list_policies(db: Session, name: str | None, limit: int, offset: int) -> tuple[list[Policy], int]:
    q = select(Policy)
    if name:
        q = q.where(Policy.name == name)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    items = list(db.scalars(q.order_by(Policy.name, Policy.version.desc()).limit(limit).offset(offset)))
    return items, total


def assign_policy(db: Session, agent_id: str, policy_id: str, expires_at: datetime | None) -> tuple[PolicyAssignment, Policy]:
    agent = get_agent_or_404(db, agent_id)
    policy = db.get(Policy, policy_id)
    if policy is None:
        raise ApiError(404, "not_found", "Policy not found")
    if agent.status != AgentStatus.active.value:
        raise ApiError(422, "agent_revoked", "Cannot assign a policy to a revoked agent")
    if db.scalar(select(Delegation.delegation_id).where(Delegation.child_agent_id == agent_id)) is not None:
        raise ApiError(422, "delegated_agent", "A delegated agent gets authority only from its delegation scope")
    now = utcnow()
    if expires_at is not None and as_utc(expires_at) <= now:
        raise ApiError(422, "invalid_expiry", "expires_at must be in the future")
    for old in db.scalars(select(PolicyAssignment).where(PolicyAssignment.agent_id == agent_id, PolicyAssignment.revoked_at.is_(None))):
        old.revoked_at = now  # superseded: exactly one active assignment per agent
    assignment = PolicyAssignment(agent_id=agent_id, policy_id=policy_id, assigned_at=now, expires_at=expires_at)
    db.add(assignment)
    db.commit()
    return assignment, policy
