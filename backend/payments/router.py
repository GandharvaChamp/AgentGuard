"""POST /payments (internal) and GET /transactions.

POST /payments deliberately goes through the SAME gateway pipeline as an agent's payment (policy, approvals, idempotency,
budget lock, audit). So even a holder of the internal key cannot pay outside policy.
"""
from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api_models import models as m
from database.enums import AgentStatus
from database.mapping import to_model
from database.models import Agent, Transaction
from database.session import get_db
from gateway import service as gateway
from identity.deps import require_admin, require_internal
from identity.errors import ApiError
from identity.service import AgentPrincipal

router = APIRouter(tags=["Payments"])
log = logging.getLogger("agentguard.payments")

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]


@router.post("/payments", operation_id="createPayment", status_code=201, response_model=m.Transaction, dependencies=[Depends(require_internal)])
def create_payment(body: m.PaymentRequest, response: Response, db: Session = Depends(get_db)):
    agent = db.get(Agent, body.agent_id)
    if agent is None:
        raise ApiError(404, "not_found", "Agent not found")
    if agent.status != AgentStatus.active.value:
        raise ApiError(422, "agent_revoked", "A revoked agent cannot make payments")
    existed = db.scalar(select(Transaction.transaction_id).where(
        Transaction.agent_id == body.agent_id, Transaction.idempotency_key == body.idempotency_key, Transaction.status == "COMPLETED")) is not None  # fmt: skip
    request = m.GatewayRequest(
        agent_id=body.agent_id, request_id=body.request_id, tool="payment", action="execute", resource=body.resource,
        parameters={"amount_minor": body.amount_minor, "currency": body.currency}, idempotency_key=body.idempotency_key,
        approval_id=body.approval_id,
    )  # fmt: skip
    try:
        out = gateway.execute(db, AgentPrincipal(agent.agent_id, "internal", "internal", agent.delegation_depth), request)
    except ApiError:
        db.rollback()
        raise
    except Exception as e:  # fail closed, same as the gateway
        db.rollback()
        log.exception("payment failed closed")
        raise ApiError(503, "dependency_unavailable", "A security dependency is unavailable; nothing was executed") from e
    if out["executed"] and out["transaction_id"]:
        response.status_code = 200 if existed else 201
        return to_model(m.Transaction, db.get(Transaction, out["transaction_id"]))
    if out["decision"] == "REQUIRE_APPROVAL":
        raise ApiError(422, "approval_required", f"Approval {out['approval_id']} is required: {out['reason']}")
    raise ApiError(422, "payment_denied", out["reason"])


@router.get("/transactions", operation_id="listTransactions", response_model=m.TransactionPage, dependencies=[Depends(require_admin)])
def list_transactions(agent_id: str | None = None, status: m.TransactionStatus | None = None, limit: Limit = 100, offset: Offset = 0,
                      db: Session = Depends(get_db)):  # fmt: skip
    q = select(Transaction)
    if agent_id:
        q = q.where(Transaction.agent_id == agent_id)
    if status:
        q = q.where(Transaction.status == status.value)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(Transaction.created_at.desc(), Transaction.transaction_id).limit(limit).offset(offset))
    return m.TransactionPage(items=[to_model(m.Transaction, t) for t in rows], page=m.PageInfo(limit=limit, offset=offset, total=total))
