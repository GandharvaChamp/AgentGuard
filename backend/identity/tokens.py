"""Short-lived HS256 access tokens for agents.

A token proves who the caller is, nothing more: whether the agent is still allowed is decided on every request
by identity.service.authenticate_bearer (agent/credential/delegation status), which makes revocation immediate.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

import jwt

from config import settings

ALGORITHM = "HS256"  # always passed explicitly; never read from the token header
REQUIRED_CLAIMS = ["exp", "iat", "sub", "jti", "cid", "iss", "aud"]


@dataclass(frozen=True)
class TokenClaims:
    agent_id: str
    credential_id: str
    jti: str
    expires_at: int


class TokenError(Exception):
    def __init__(self, reason: str, error: str, detail: str):
        super().__init__(detail)
        self.reason = reason  # AGENT_AUTH_FAILED reason
        self.error = error  # public error code
        self.detail = detail


def issue_access_token(agent_id: str, credential_id: str) -> tuple[str, int]:
    now = int(time.time())
    claims = {
        "iss": settings.token_issuer, "aud": settings.token_audience,
        "sub": agent_id, "cid": credential_id, "jti": uuid.uuid4().hex,
        "iat": now, "exp": now + settings.token_ttl_seconds,
    }  # fmt: skip
    return jwt.encode(claims, settings.token_secret, algorithm=ALGORITHM), settings.token_ttl_seconds


def decode_access_token(token: str) -> TokenClaims:
    try:
        c = jwt.decode(
            token,
            settings.token_secret,
            algorithms=[ALGORITHM],
            audience=settings.token_audience,
            issuer=settings.token_issuer,
            options={"require": REQUIRED_CLAIMS},
            leeway=5,
        )
    except jwt.ExpiredSignatureError as e:
        raise TokenError("expired_token", "token_expired", "Access token has expired") from e
    except jwt.InvalidTokenError as e:
        raise TokenError("invalid_credentials", "invalid_token", "Access token is invalid") from e
    return TokenClaims(agent_id=c["sub"], credential_id=c["cid"], jti=c["jti"], expires_at=c["exp"])
