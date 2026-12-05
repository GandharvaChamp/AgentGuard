"""Identity: registration, API-key exchange, bearer authentication, revocation (with cascade) and key rotation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from audit.events import AgentAuthenticated, AgentAuthFailed, AgentRevoked
from audit.service import record_event
from database.enums import AgentStatus
from database.models import Agent, Credential, Delegation, as_utc, utcnow
from identity.errors import ApiError
from identity.keys import generate_api_key, verify_api_key
from identity.tokens import TokenError, decode_access_token, issue_access_token

MAX_DELEGATION_DEPTH = 3
_ACTIVE = AgentStatus.active.value
_REVOKED = AgentStatus.revoked.value


@dataclass(frozen=True)
class AgentPrincipal:
    agent_id: str
    credential_id: str
    jti: str
    delegation_depth: int


class AuthFailure(Exception):
    """Authentication failed. `reason` goes to the audit log; `error`/`detail` are what the caller sees."""

    def __init__(self, reason: str, error: str, detail: str, agent_id: str | None = None):
        super().__init__(detail)
        self.reason, self.error, self.detail, self.agent_id = reason, error, detail, agent_id


# ---------------------------------------------------------------- registration
def register_agent(db: Session, name: str, owner: str | None, description: str | None) -> tuple[Agent, str]:
    agent = Agent(name=name, owner=owner, description=description)
    db.add(agent)
    db.flush()
    plaintext, key_hash = generate_api_key()
    db.add(Credential(agent_id=agent.agent_id, secret_hash=key_hash))
    db.commit()
    return agent, plaintext


def get_agent_or_404(db: Session, agent_id: str) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise ApiError(404, "not_found", "Agent not found")
    return agent


def parent_ids(db: Session, agent_ids: list[str]) -> dict[str, str]:
    rows = db.execute(
        select(Delegation.child_agent_id, Delegation.parent_agent_id).where(Delegation.child_agent_id.in_(agent_ids))
    )
    return {child: parent for child, parent in rows}


def list_agents(db: Session, status: str | None, limit: int, offset: int) -> tuple[list[Agent], int]:
    q = select(Agent)
    if status:
        q = q.where(Agent.status == status)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    items = list(db.scalars(q.order_by(Agent.created_at.desc(), Agent.agent_id).limit(limit).offset(offset)))
    return items, total


# ---------------------------------------------------------------- active-state checks
def _chain_failure(db: Session, agent_id: str, now: datetime) -> str | None:
    """Walk up delegations. Every ancestor must be active and every delegation unrevoked and unexpired."""
    current = agent_id
    for _ in range(MAX_DELEGATION_DEPTH + 1):
        d = db.scalar(select(Delegation).where(Delegation.child_agent_id == current))
        if d is None:
            return None
        if d.revoked_at is not None:
            return "delegation revoked"
        expires = as_utc(d.expires_at)
        if expires is not None and expires <= now:
            return "delegation expired"
        parent = db.get(Agent, d.parent_agent_id)
        if parent is None or parent.status != _ACTIVE:
            return "parent agent revoked"
        current = parent.agent_id
    return "delegation chain too deep"


# ---------------------------------------------------------------- POST /auth/token
def exchange_api_key(db: Session, agent_id: str, api_key: str) -> tuple[str, int]:
    """Verify an agent API key and issue an access token. Raises AuthFailure."""
    agent = db.get(Agent, agent_id)
    # Check the key against ALL of the agent's credentials, including revoked ones, so the audit log can say
    # "a correct but revoked key was used" (e.g. an old key after rotation). A dummy hash keeps timing uniform
    # for unknown agents. The caller always gets the same generic answer either way.
    credentials = list(db.scalars(select(Credential).where(Credential.agent_id == agent_id))) if agent else []
    matched = None
    for cred in credentials or [None]:
        if verify_api_key(api_key, cred.secret_hash if cred else None) and cred is not None:
            matched = cred
    generic = ("invalid_credentials", "Invalid agent credentials")
    if agent is None or matched is None:
        raise AuthFailure("invalid_credentials", *generic, agent_id=agent_id)
    if matched.status != _ACTIVE or agent.status != _ACTIVE or _chain_failure(db, agent_id, utcnow()):
        raise AuthFailure("revoked", *generic, agent_id=agent_id)
    token, expires_in = issue_access_token(agent_id, matched.credential_id)
    record_event(db, AgentAuthenticated(agent_id=agent_id))
    db.commit()
    return token, expires_in


# ---------------------------------------------------------------- bearer authentication (every gateway call)
def authenticate_bearer(db: Session, raw_token: str) -> AgentPrincipal:
    """Validate the token AND the live state of agent, credential and delegation chain. Raises AuthFailure."""
    try:
        claims = decode_access_token(raw_token)
    except TokenError as e:
        raise AuthFailure(e.reason, e.error, e.detail) from e

    revoked = ("revoked", "credential_revoked", "Agent or credential has been revoked")
    agent = db.get(Agent, claims.agent_id)
    if agent is None:
        raise AuthFailure("invalid_credentials", "invalid_token", "Access token is invalid", claims.agent_id)
    if agent.status != _ACTIVE:
        raise AuthFailure(*revoked, agent_id=agent.agent_id)
    cred = db.get(Credential, claims.credential_id)
    if cred is None or cred.agent_id != agent.agent_id or cred.status != _ACTIVE:
        raise AuthFailure(*revoked, agent_id=agent.agent_id)
    if _chain_failure(db, agent.agent_id, utcnow()):
        raise AuthFailure(*revoked, agent_id=agent.agent_id)
    return AgentPrincipal(agent.agent_id, cred.credential_id, claims.jti, agent.delegation_depth)


def audit_auth_failure(db: Session, failure: AuthFailure, request_id: str | None = None) -> None:
    """Persist AGENT_AUTH_FAILED immediately (commit) because the caller is about to raise."""
    agent_id = failure.agent_id[:40] if failure.agent_id else None  # may be attacker-supplied; keep it bounded
    record_event(db, AgentAuthFailed(agent_id=agent_id, reason=failure.reason, request_id=request_id), commit=True)


# ---------------------------------------------------------------- revoke / rotate
def revoke_agent(db: Session, agent_id: str) -> Agent:
    """Revoke an agent, its credentials, and every delegated descendant. Idempotent."""
    root = get_agent_or_404(db, agent_id)
    now = utcnow()
    descendants: list[str] = []
    frontier, seen = [agent_id], {agent_id}
    while frontier:
        children = list(db.scalars(select(Delegation.child_agent_id).where(Delegation.parent_agent_id.in_(frontier))))
        frontier = [c for c in children if c not in seen]
        seen.update(frontier)
        descendants.extend(frontier)

    changed = False
    for aid in [agent_id, *descendants]:
        agent = db.get(Agent, aid)
        if agent is not None and agent.status != _REVOKED:
            agent.status, agent.revoked_at, changed = _REVOKED, now, True
        for cred in db.scalars(select(Credential).where(Credential.agent_id == aid, Credential.status == _ACTIVE)):
            cred.status, cred.revoked_at, changed = _REVOKED, now, True
    for d in db.scalars(select(Delegation).where(Delegation.child_agent_id.in_(descendants or [""]), Delegation.revoked_at.is_(None))):
        d.revoked_at, changed = now, True
    if changed:
        record_event(db, AgentRevoked(agent_id=agent_id, cascaded_to=descendants))
    db.commit()
    return root


def rotate_key(db: Session, agent_id: str) -> tuple[str, datetime]:
    """Invalidate every existing key immediately and issue a new one (no grace window)."""
    agent = get_agent_or_404(db, agent_id)
    if agent.status != _ACTIVE:
        raise ApiError(409, "agent_revoked", "A revoked agent cannot be given a new key")
    now = utcnow()
    for cred in db.scalars(select(Credential).where(Credential.agent_id == agent_id, Credential.status == _ACTIVE)):
        cred.status, cred.revoked_at = _REVOKED, now
    plaintext, key_hash = generate_api_key()
    db.add(Credential(agent_id=agent_id, secret_hash=key_hash))
    db.commit()
    return plaintext, now
