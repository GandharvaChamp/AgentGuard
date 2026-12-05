"""
AgentGuard Python SDK.

Public API:

    from sdk import AgentGuard, AsyncAgentGuard, AgentGuardConfig, GatewayRequest

    # Sync
    with AgentGuard(AgentGuardConfig.from_env()) as ag:
        response = ag.gateway_execute(request)

    # Async
    async with AsyncAgentGuard(AgentGuardConfig.from_env()) as ag:
        response = await ag.gateway_execute(request)

Security invariants (see sdk._core / sdk.models):
  - Credentials never appear in logs, reprs, or exception messages.
  - amount_minor rejects floats AND booleans.
  - Gateway execution is never auto-retried; idempotency identity is preserved.
  - The SDK never duplicates backend policy enforcement; every protected
    action goes through POST /gateway/execute.
"""

from sdk.async_client import AsyncAgentGuard
from sdk.config import AgentGuardConfig
from sdk.exceptions import (
    AgentGuardError,
    AgentGuardTimeoutError,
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

# Legacy alias kept so `from sdk import AgentGuardClient` also works.
from sdk.async_client import AsyncAgentGuard as AgentGuardClient

__version__ = "0.1.0"

__all__ = [
    "AgentGuard",
    "AsyncAgentGuard",
    "AgentGuardClient",
    "AgentGuardConfig",
    "TokenRequest",
    "TokenResponse",
    "GatewayRequest",
    "GatewayResponse",
    "Approval",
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
    "__version__",
]
