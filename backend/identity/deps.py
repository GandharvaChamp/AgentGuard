"""FastAPI dependencies that enforce which credential may call which route.

401 = missing or invalid credential.   403 `agent_token_not_allowed` = valid agent token on a control-plane route (T-03).
Keys are compared in constant time. Failed agent-token checks are written to the audit log.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from config import settings
from database.session import get_db
from identity.errors import ApiError
from identity.service import AgentPrincipal, AuthFailure, audit_auth_failure, authenticate_bearer

# role -> (header name, settings attribute). Header names match the securitySchemes in contracts/openapi.yaml.
ROLES = {
    "admin": ("X-Admin-Key", "admin_api_key"),
    "internal": ("X-Internal-Service-Key", "internal_service_key"),
    "assurance": ("X-Assurance-Key", "assurance_key"),
}


@dataclass(frozen=True)
class Caller:
    role: str  # "admin" | "internal" | "assurance" | "agent"
    agent: AgentPrincipal | None = None


def _key_matches(supplied: str, expected: str) -> bool:
    return secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def _bearer_token(request: Request) -> str | None:
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    return value.strip() or None if scheme.lower() == "bearer" else None


def _authenticate_agent(db: Session, token: str) -> AgentPrincipal:
    try:
        return authenticate_bearer(db, token)
    except AuthFailure as f:
        audit_auth_failure(db, f)
        raise ApiError(401, f.error, f.detail) from f


def require(*roles: str, allow_agent: bool = False):
    """Dependency factory: accept any of the given control-plane roles (and optionally an agent token)."""
    for r in roles:
        assert r in ROLES, f"unknown role {r}"

    def dependency(request: Request, db: Session = Depends(get_db)) -> Caller:
        wrong_key_supplied = False
        for role in roles:
            header, attr = ROLES[role]
            supplied = request.headers.get(header)
            if supplied is None:
                continue
            if _key_matches(supplied, getattr(settings, attr)):
                return Caller(role)
            wrong_key_supplied = True
        if wrong_key_supplied:
            raise ApiError(401, "invalid_api_key", "Invalid control-plane credential")
        token = _bearer_token(request)
        if token is not None:
            principal = _authenticate_agent(db, token)  # invalid token -> 401
            if allow_agent:
                return Caller("agent", principal)
            raise ApiError(403, "agent_token_not_allowed", "Agent credentials cannot call this endpoint")
        raise ApiError(401, "missing_credentials", "Authentication required")

    return dependency


def require_agent(request: Request, db: Session = Depends(get_db)) -> AgentPrincipal:
    """Agent-only routes (the gateway). Control-plane keys are not accepted here."""
    token = _bearer_token(request)
    if token is None:
        raise ApiError(401, "missing_credentials", "Bearer token required")
    return _authenticate_agent(db, token)


require_admin = require("admin")
require_internal = require("internal")
require_assurance_or_admin = require("assurance", "admin")
require_agent_or_admin = require("admin", allow_agent=True)
