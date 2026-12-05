from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from api_models import models as m
from database.models import Policy, as_utc
from database.session import get_db
from identity.deps import require_admin
from identity.router import _agent_model
from permissions import delegation as delegation_service
from permissions import service

router = APIRouter(tags=["Permissions"], dependencies=[Depends(require_admin)])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]


def _policy_model(p: Policy) -> m.Policy:
    return m.Policy(
        policy_id=p.policy_id, name=p.name, version=p.version, description=p.description,
        rules=[m.Rule.model_validate(r) for r in p.rules], created_at=as_utc(p.created_at),
    )  # fmt: skip


@router.post("/policies", operation_id="createPolicy", status_code=201, response_model=m.Policy)
def create_policy(body: m.PolicyCreate, db: Session = Depends(get_db)):
    rules = [r.model_dump(mode="json", exclude_none=True, warnings=False) for r in body.rules]  # warnings=False: generated model defaults currency to the str "INR"
    return _policy_model(service.create_policy(db, body.name, body.description, rules))


@router.get("/policies", operation_id="listPolicies", response_model=m.PolicyPage)
def list_policies(name: str | None = None, limit: Limit = 100, offset: Offset = 0, db: Session = Depends(get_db)):
    items, total = service.list_policies(db, name, limit, offset)
    return m.PolicyPage(items=[_policy_model(p) for p in items], page=m.PageInfo(limit=limit, offset=offset, total=total))


@router.post("/agents/{agent_id}/policies", operation_id="assignPolicy", status_code=201, response_model=m.PolicyAssignment)
def assign_policy(agent_id: str, body: m.AssignPolicyRequest, db: Session = Depends(get_db)):
    a, policy = service.assign_policy(db, agent_id, body.policy_id, body.expires_at)
    return m.PolicyAssignment(
        assignment_id=a.assignment_id, agent_id=a.agent_id, policy_id=a.policy_id, policy_version=policy.version,
        assigned_at=as_utc(a.assigned_at), expires_at=as_utc(a.expires_at),
    )  # fmt: skip


@router.post("/delegate", operation_id="delegate", status_code=201, response_model=m.DelegationResponse)
def delegate(body: m.DelegationRequest, db: Session = Depends(get_db)):
    d, child, api_key = delegation_service.create_delegation(
        db, body.parent_agent_id, body.child_name, body.scope, body.expires_at
    )
    return m.DelegationResponse(
        delegation_id=d.delegation_id,
        child=m.AgentRegistered(agent=_agent_model(child, body.parent_agent_id), api_key=api_key),
    )
