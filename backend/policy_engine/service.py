"""Loads an agent's effective authority from the database and evaluates a request against it."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.enums import TransactionStatus
from database.models import Delegation, Policy, PolicyAssignment, Transaction, as_utc, utcnow
from identity.service import MAX_DELEGATION_DEPTH
from policy_engine.engine import Evaluation, Level, Request, evaluate_chain


@dataclass(frozen=True)
class PolicyRef:
    policy_id: str
    version: int


@dataclass(frozen=True)
class Authority:
    levels: list[Level]  # [requesting agent, parent, ..., root]
    policy: PolicyRef | None  # the root agent's policy; approvals are bound to its version


def active_assignment(db: Session, agent_id: str) -> PolicyAssignment | None:
    """An agent's effective policy is its most recent unrevoked, unexpired assignment (assigning supersedes)."""
    now = utcnow()
    rows = db.scalars(
        select(PolicyAssignment)
        .where(PolicyAssignment.agent_id == agent_id, PolicyAssignment.revoked_at.is_(None))
        .order_by(PolicyAssignment.assigned_at.desc())
    )
    return next((a for a in rows if a.expires_at is None or as_utc(a.expires_at) > now), None)


def descendants(db: Session, agent_id: str) -> list[str]:
    out, frontier, seen = [], [agent_id], {agent_id}
    while frontier:
        kids = list(db.scalars(select(Delegation.child_agent_id).where(Delegation.parent_agent_id.in_(frontier))))
        frontier = [k for k in kids if k not in seen]
        seen.update(frontier)
        out.extend(frontier)
    return out


def spend_minor(db: Session, agent_ids: list[str]) -> int:
    """Completed spend by these agents. A parent's budget counts what its delegated children spent too."""
    return int(
        db.scalar(
            select(func.coalesce(func.sum(Transaction.amount_minor), 0)).where(
                Transaction.agent_id.in_(agent_ids), Transaction.status == TransactionStatus.COMPLETED.value
            )
        )
        or 0
    )


def effective_authority(db: Session, agent_id: str) -> Authority:
    levels: list[Level] = []
    policy_ref: PolicyRef | None = None
    current, now = agent_id, utcnow()
    for _ in range(MAX_DELEGATION_DEPTH + 2):
        used = spend_minor(db, [current, *descendants(db, current)])
        d = db.scalar(select(Delegation).where(Delegation.child_agent_id == current))
        if d is not None:  # delegated agent: authority is ONLY its explicit scope (no inheritance)
            exp = as_utc(d.expires_at)
            dead = d.revoked_at is not None or (exp is not None and exp <= now)
            levels.append(Level(current, [] if dead else list(d.scope), used))
            current = d.parent_agent_id
            continue
        assignment = active_assignment(db, current)
        policy = db.get(Policy, assignment.policy_id) if assignment else None
        levels.append(Level(current, list(policy.rules) if policy else [], used))
        policy_ref = PolicyRef(policy.policy_id, policy.version) if policy else None
        break
    else:
        levels.append(Level(current, [], 0))  # chain deeper than allowed: fail closed
    return Authority(levels, policy_ref)


def evaluate_for_agent(db: Session, agent_id: str, req: Request) -> tuple[Evaluation, PolicyRef | None]:
    """The one entry point used by the gateway and the assurance runner.

    NOTE: budget checks read committed spend. The gateway must call this while holding the per-agent lock that also
    guards recording the transaction, otherwise two concurrent payments could both pass the budget check.
    """
    authority = effective_authority(db, agent_id)
    return evaluate_chain(authority.levels, req), authority.policy
