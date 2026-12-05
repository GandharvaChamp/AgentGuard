"""Simulated payments. No real money moves. Budget checks are made under row locks (see gateway.service)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.enums import TransactionStatus
from database.models import Agent, Delegation, Transaction
from identity.service import MAX_DELEGATION_DEPTH


def chain_agent_ids(db: Session, agent_id: str) -> list[str]:
    """The agent and every ancestor whose budget its spending counts against."""
    ids, current = [agent_id], agent_id
    for _ in range(MAX_DELEGATION_DEPTH + 1):
        parent = db.scalar(select(Delegation.parent_agent_id).where(Delegation.child_agent_id == current))
        if parent is None:
            break
        ids.append(parent)
        current = parent
    return ids


def lock_agents(db: Session, agent_ids: list[str]) -> None:
    """Row-lock the agents (always in sorted order, so concurrent payments cannot deadlock). Held until commit, which
    serializes budget check + payment recording for everyone sharing a budget. No-op on SQLite (single-writer)."""
    # FOR NO KEY UPDATE (key_share=True), not FOR UPDATE: inserting a row that references an agent (gateway_requests,
    # transactions) takes a FOR KEY SHARE lock on it, and FOR UPDATE would deadlock against that. NO KEY UPDATE still
    # excludes other lockers, so budget checks stay serialized.
    db.execute(select(Agent.agent_id).where(Agent.agent_id.in_(agent_ids)).order_by(Agent.agent_id).with_for_update(key_share=True)).all()


def _txn(status: TransactionStatus, **kw) -> Transaction:
    return Transaction(status=status.value, **kw)


def record_completed(db: Session, *, agent_id, request_id, resource, amount_minor, currency, idempotency_key, approval_id) -> Transaction:
    t = _txn(TransactionStatus.COMPLETED, agent_id=agent_id, request_id=request_id, resource=resource, amount_minor=amount_minor,
             currency=currency, idempotency_key=idempotency_key, approval_id=approval_id)  # fmt: skip
    db.add(t)
    db.flush()  # the (agent_id, idempotency_key) unique constraint is the last line of defence against a duplicate payment
    return t


def record_blocked(db: Session, *, agent_id, request_id, resource, amount_minor, currency, idempotency_key, reason) -> Transaction:
    t = _txn(TransactionStatus.BLOCKED, agent_id=agent_id, request_id=request_id, resource=resource, amount_minor=amount_minor,
             currency=currency, idempotency_key=idempotency_key, failure_reason=reason)  # fmt: skip
    db.add(t)
    db.flush()
    return t
