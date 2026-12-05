"""
Typed exception hierarchy for the AgentGuard SDK.

Design rules:
  - Messages NEVER contain credentials, bearer tokens, or raw provider text.
  - Every failure mode the contract can produce has a distinct type:
    authentication (401), forbidden (403), policy denial (DENY decision),
    approval required (REQUIRE_APPROVAL decision), approval/idempotency
    conflict (409), request validation (422), network, timeout, server (5xx),
    and protocol (malformed response).

Legacy aliases at the bottom keep ``sdk.sdk`` import compatibility with the
Module 1 clients and tests.
"""

from __future__ import annotations


class AgentGuardError(Exception):
    """Base class for all SDK errors."""


class AuthenticationError(AgentGuardError):
    """Authentication failed (HTTP 401) or credentials are missing/invalid."""


class ForbiddenError(AgentGuardError):
    """The authenticated caller is not authorised for this operation (HTTP 403)."""


class PolicyDeniedError(AgentGuardError):
    """The gateway returned a DENY policy decision.

    Only raised by the strict ``gateway_execute_strict`` helpers; the normal
    ``gateway_execute`` returns the DENY decision as a ``GatewayResponse``
    because DENY is a valid outcome the caller must handle, not a transport
    failure.
    """


class ApprovalRequiredError(AgentGuardError):
    """The gateway returned a REQUIRE_APPROVAL decision (strict helpers only).

    Carries ``approval_id`` so callers that prefer exceptions can branch on
    it. The non-strict ``gateway_execute`` returns the response instead.
    """

    def __init__(self, message: str, approval_id: str | None = None) -> None:
        super().__init__(message)
        self.approval_id = approval_id


class ApprovalConflictError(AgentGuardError):
    """Idempotency or approval continuation conflict (HTTP 409)."""


class RequestValidationError(AgentGuardError):
    """The backend rejected the request payload (HTTP 422)."""


class NetworkError(AgentGuardError):
    """Transport-level connection failure. Fail-closed: never means success."""


class AgentGuardTimeoutError(AgentGuardError):
    """Request timed out. Fail-closed: never means success."""


class ServerError(AgentGuardError):
    """Backend dependency unavailable or unexpected 5xx. Fail-closed."""


class ProtocolError(AgentGuardError):
    """The response did not match the frozen contract schema, or carried an
    unknown decision value. The SDK refuses to guess; callers must treat this
    as an unknown outcome, never as success."""


# ---------------------------------------------------------------------------
# Legacy aliases — Module 1 compatibility (imported from sdk.sdk)
# ---------------------------------------------------------------------------

AgentGuardAuthError = AuthenticationError
AgentGuardConnectionError = NetworkError
AgentGuardConflictError = ApprovalConflictError
AgentGuardValidationError = RequestValidationError
AgentGuardUnavailableError = ServerError
AgentGuardForbiddenError = ForbiddenError
