"""
Backward-compatibility module for the AgentGuard SDK.

The SDK was restructured into a package (Module 2):

    sdk.exceptions   — typed exception hierarchy
    sdk.models        — shared Pydantic request/response models
    sdk.config        — AgentGuardConfig (+ environment-variable support)
    sdk._core         — shared token cache, parsing, error mapping, retries
    sdk.async_client  — AsyncAgentGuard (async)
    sdk.sync_client   — AgentGuard (sync)

This module preserves the Module 1 import surface exactly:

    from sdk.sdk import AgentGuardClient, AgentGuardError, GatewayRequest, ...

``AgentGuardClient`` is an alias of ``AsyncAgentGuard`` and accepts the
legacy keyword constructor (base_url, agent_id, api_key, timeout,
transport). All existing Module 1 code and tests keep working unchanged.

Contract reference: contracts/openapi.yaml v0.2.4
"""

from __future__ import annotations

from sdk._core import _TokenCache
from sdk.async_client import AsyncAgentGuard
from sdk.config import AgentGuardConfig
from sdk.exceptions import (
    AgentGuardAuthError,            # legacy alias of AuthenticationError
    AgentGuardConnectionError,     # legacy alias of NetworkError
    AgentGuardConflictError,       # legacy alias of ApprovalConflictError
    AgentGuardError,
    AgentGuardForbiddenError,      # legacy alias of ForbiddenError
    AgentGuardTimeoutError,
    AgentGuardUnavailableError,    # legacy alias of ServerError
    AgentGuardValidationError,    # legacy alias of RequestValidationError
    ApprovalConflictError,
    ApprovalRequiredError,
    AuthenticationError,
    ForbiddenError,
    NetworkError,
    PolicyDeniedError,
    ProtocolError,
    RequestValidationError,
    ServerError,
)
from sdk.models import (
    Approval,
    GatewayRequest,
    GatewayResponse,
    TokenRequest,
    TokenResponse,
)
from sdk.sync_client import AgentGuard

# Module 1 compatibility: the async client was named AgentGuardClient.
AgentGuardClient = AsyncAgentGuard

__all__ = [
    # Clients
    "AgentGuard",          # sync
    "AsyncAgentGuard",     # async
    "AgentGuardClient",    # legacy alias of AsyncAgentGuard
    # Config
    "AgentGuardConfig",
    # Models
    "TokenRequest",
    "TokenResponse",
    "GatewayRequest",
    "GatewayResponse",
    "Approval",
    # Exceptions (new canonical names)
    "AgentGuardError",
    "AuthenticationError",
    "ForbiddenError",
    "PolicyDeniedError",
    "ApprovalRequiredError",
    "ApprovalConflictError",
    "RequestValidationError",
    "NetworkError",
    "AgentGuardTimeoutError",
    "ServerError",
    "ProtocolError",
    # Exceptions (legacy aliases)
    "AgentGuardAuthError",
    "AgentGuardConnectionError",
    "AgentGuardConflictError",
    "AgentGuardValidationError",
    "AgentGuardUnavailableError",
    "AgentGuardForbiddenError",
    # Internals re-exported for Module 1 tests
    "_TokenCache",
]
