from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from api_models import models as m
from approvals import service
from database.mapping import to_model
from database.session import get_db
from identity.deps import Caller, require_admin, require_agent_or_admin
from identity.errors import ApiError

router = APIRouter(tags=["Approvals"])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/approvals", operation_id="listApprovals", response_model=m.ApprovalPage, dependencies=[Depends(require_admin)])
def list_approvals(status: m.ApprovalStatus | None = None, agent_id: str | None = None, limit: Limit = 100, offset: Offset = 0,
                   db: Session = Depends(get_db)):  # fmt: skip
    items, total = service.list_approvals(db, status.value if status else None, agent_id, limit, offset)
    return m.ApprovalPage(items=[to_model(m.Approval, a) for a in items], page=m.PageInfo(limit=limit, offset=offset, total=total))


@router.get("/approvals/{approval_id}", operation_id="getApproval", response_model=m.Approval)
def get_approval(approval_id: str, caller: Caller = Depends(require_agent_or_admin), db: Session = Depends(get_db)):
    approval = service.get_approval(db, approval_id)
    if caller.role == "agent" and approval.agent_id != caller.agent.agent_id:
        raise ApiError(404, "not_found", "Approval not found")  # an agent can poll only its own approvals; others look absent
    return to_model(m.Approval, approval)


@router.post("/approvals/{approval_id}/decision", operation_id="decideApproval", response_model=m.Approval, dependencies=[Depends(require_admin)])
def decide_approval(approval_id: str, body: m.ApprovalDecision, db: Session = Depends(get_db)):
    return to_model(m.Approval, service.decide(db, approval_id, body.decision.value, body.decided_by, body.note))
