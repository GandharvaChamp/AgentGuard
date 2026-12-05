from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from api_models import models as m
from database.models import Agent, as_utc
from database.session import get_db
from identity import service
from identity.deps import require_admin
from identity.errors import ApiError
from identity.ratelimit import auth_limiter

router = APIRouter(tags=["Identity"])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]


def _agent_model(agent: Agent, parent_id: str | None) -> m.Agent:
    return m.Agent(
        agent_id=agent.agent_id, name=agent.name, owner=agent.owner, description=agent.description,
        status=agent.status, parent_agent_id=parent_id, delegation_depth=agent.delegation_depth,
        created_at=as_utc(agent.created_at), revoked_at=as_utc(agent.revoked_at),
    )  # fmt: skip


def _single(db: Session, agent: Agent) -> m.Agent:
    return _agent_model(agent, service.parent_ids(db, [agent.agent_id]).get(agent.agent_id))


@router.post("/agents", operation_id="registerAgent", status_code=201, response_model=m.AgentRegistered, dependencies=[Depends(require_admin)])
def register_agent(body: m.AgentCreate, db: Session = Depends(get_db)):
    agent, api_key = service.register_agent(db, body.name, body.owner, body.description)
    return m.AgentRegistered(agent=_single(db, agent), api_key=api_key)


@router.get("/agents", operation_id="listAgents", response_model=m.AgentPage, dependencies=[Depends(require_admin)])
def list_agents(
    status: m.AgentStatus | None = None, limit: Limit = 100, offset: Offset = 0, db: Session = Depends(get_db)
):
    items, total = service.list_agents(db, status.value if status else None, limit, offset)
    parents = service.parent_ids(db, [a.agent_id for a in items])
    return m.AgentPage(
        items=[_agent_model(a, parents.get(a.agent_id)) for a in items],
        page=m.PageInfo(limit=limit, offset=offset, total=total),
    )


@router.get("/agents/{agent_id}", operation_id="getAgent", response_model=m.Agent, dependencies=[Depends(require_admin)])
def get_agent(agent_id: str, db: Session = Depends(get_db)):
    return _single(db, service.get_agent_or_404(db, agent_id))


@router.post("/agents/{agent_id}/revoke", operation_id="revokeAgent", response_model=m.Agent, dependencies=[Depends(require_admin)])
def revoke_agent(agent_id: str, db: Session = Depends(get_db)):
    return _single(db, service.revoke_agent(db, agent_id))


@router.post(
    "/agents/{agent_id}/rotate-key", operation_id="rotateAgentKey", response_model=m.AgentKeyRotation,
    dependencies=[Depends(require_admin)],
)  # fmt: skip
def rotate_key(agent_id: str, db: Session = Depends(get_db)):
    api_key, rotated_at = service.rotate_key(db, agent_id)
    return m.AgentKeyRotation(agent_id=agent_id, api_key=api_key, rotated_at=as_utc(rotated_at))


@router.post("/auth/token", operation_id="issueToken", response_model=m.TokenResponse)
def issue_token(body: m.TokenRequest, request: Request, db: Session = Depends(get_db)):
    limiter_key = f"{request.client.host if request.client else 'unknown'}|{body.agent_id}"
    wait = auth_limiter.retry_after(limiter_key)
    if wait is not None:
        raise ApiError(429, "rate_limited", "Too many failed attempts; retry later", headers={"Retry-After": str(wait)})
    try:
        token, expires_in = service.exchange_api_key(db, body.agent_id, body.api_key)
    except service.AuthFailure as f:
        auth_limiter.record_failure(limiter_key)
        service.audit_auth_failure(db, f)
        raise ApiError(401, f.error, f.detail) from f
    auth_limiter.reset(limiter_key)
    return m.TokenResponse(access_token=token, token_type="bearer", expires_in=expires_in)
