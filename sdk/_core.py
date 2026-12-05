"""
Shared core for the sync and async AgentGuard clients.

Everything here is client-agnostic: the token cache, response parsing
(with protocol-error wrapping), HTTP-status → typed-exception mapping, and
the retry policy. Both clients import from this module so their behaviour is
identical.

Security rules enforced here:
  - Error messages carry only the backend error CODE (``{"error": ...}``),
    never free-text details that could contain sensitive data.
  - Network/timeout errors use fixed messages; the underlying httpx
    exception is chained (``from exc``) but not interpolated into the
    message.
  - Response bodies that do not match the contract schema raise
    ``ProtocolError`` — the SDK never guesses.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from pydantic import ValidationError

from sdk.exceptions import (
    AgentGuardError,
    AgentGuardTimeoutError,
    ApprovalConflictError,
    AuthenticationError,
    ForbiddenError,
    NetworkError,
    ProtocolError,
    RequestValidationError,
    ServerError,
)
from sdk.models import Approval, GatewayResponse, TokenResponse

# ---------------------------------------------------------------------------
# Token cache — in-memory, TTL-aware
# ---------------------------------------------------------------------------


class _TokenCache:
    """Holds one bearer token and refreshes it before expiry.

    The token lives in memory only; it is never logged, serialised, or
    exposed to the LLM.
    """

    # Refresh 60 s before actual expiry to avoid clock-skew races.
    _EXPIRY_MARGIN_SECONDS = 60

    def __init__(self) -> None:
        self._token: str | None = None
        self._expires_at: float = 0.0

    def store(self, token: str, expires_in: int) -> None:
        self._token = token
        self._expires_at = time.monotonic() + expires_in - self._EXPIRY_MARGIN_SECONDS

    def get(self) -> str | None:
        if self._token and time.monotonic() < self._expires_at:
            return self._token
        self._token = None
        return None

    def clear(self) -> None:
        self._token = None
        self._expires_at = 0.0


# ---------------------------------------------------------------------------
# Response parsing (contract shapes; ProtocolError on mismatch)
# ---------------------------------------------------------------------------


def parse_token_response(resp: httpx.Response) -> TokenResponse:
    try:
        return TokenResponse.model_validate(resp.json())
    except ValidationError as exc:
        raise ProtocolError(
            "auth/token response did not match the contract schema"
        ) from exc


def parse_gateway_response(resp: httpx.Response) -> GatewayResponse:
    try:
        return GatewayResponse.model_validate(resp.json())
    except ValidationError as exc:
        raise ProtocolError(
            "gateway/execute response did not match the contract schema "
            "(unknown decision or missing required fields)"
        ) from exc


def parse_approval_response(resp: httpx.Response) -> Approval:
    try:
        return Approval.model_validate(resp.json())
    except ValidationError as exc:
        raise ProtocolError(
            "approvals response did not match the contract schema"
        ) from exc


# ---------------------------------------------------------------------------
# HTTP status → typed exceptions
# ---------------------------------------------------------------------------


def _error_code(resp: httpx.Response) -> str:
    """Extract ONLY the machine-readable error code from the body.

    Free-text ``detail`` fields are deliberately not included; they could
    echo request data. Falls back to the bare status code.
    """
    try:
        body = resp.json()
        if isinstance(body, dict):
            code = body.get("error")
            if isinstance(code, str) and code:
                return code[:80]
    except Exception:
        pass
    return f"HTTP {resp.status_code}"


def raise_for_status(resp: httpx.Response, context: str) -> None:
    """Map an HTTP error status to a typed exception. Never returns normally."""
    code = resp.status_code
    detail = _error_code(resp)

    if code == 401:
        raise AuthenticationError(f"{context}: not authenticated (401, {detail})")
    if code == 403:
        raise ForbiddenError(f"{context}: not authorised (403, {detail})")
    if code == 409:
        raise ApprovalConflictError(f"{context}: conflict (409, {detail})")
    if code == 422:
        raise RequestValidationError(f"{context}: invalid request (422, {detail})")
    if code >= 500:
        raise ServerError(f"{context}: server unavailable (fail-closed) ({code}, {detail})")
    raise AgentGuardError(f"{context}: unexpected HTTP {code} ({detail})")


# ---------------------------------------------------------------------------
# Transport exception mapping (fixed messages; no data interpolation)
# ---------------------------------------------------------------------------


def map_transport_error(exc: Exception, context: str) -> AgentGuardError:
    """Convert an httpx transport exception to a typed SDK error.

    The httpx exception is chained but its message is NOT interpolated —
    transport errors can embed request context.
    """
    if isinstance(exc, httpx.TimeoutException):
        return AgentGuardTimeoutError(
            f"{context} timed out. Outcome unknown; treated as failure (fail-closed)."
        )
    if isinstance(exc, httpx.RequestError):
        return NetworkError(
            f"{context} failed at network level. Outcome unknown; "
            "treated as failure (fail-closed)."
        )
    return AgentGuardError(f"{context} failed unexpectedly (fail-closed).")


def is_retryable(exc: AgentGuardError) -> bool:
    """Whether a SAFE operation may be retried after this error.

    Retryable: transient network failures and 5xx server errors.
    Never retryable: authentication, authorisation, conflicts, validation,
    protocol — those are deterministic responses.
    """
    return isinstance(exc, (NetworkError, AgentGuardTimeoutError, ServerError))


# ---------------------------------------------------------------------------
# Client construction helpers
# ---------------------------------------------------------------------------


def build_client_kwargs(
    base_url: str,
    timeout_seconds: float,
    transport: Any | None,
) -> dict[str, Any]:
    """Common httpx.Client / httpx.AsyncClient keyword arguments."""
    base = base_url.rstrip("/")
    kwargs: dict[str, Any] = {
        "base_url": base,
        "timeout": httpx.Timeout(timeout_seconds),
        "headers": {"Content-Type": "application/json"},
    }
    if transport is not None:
        kwargs["transport"] = transport
    return kwargs


def serialise_gateway_request_body(request: Any) -> dict[str, Any]:
    """Serialise a GatewayRequest for the wire, preserving identity fields.

    ``exclude_none=True`` keeps the payload stable so the idempotency
    contract (same key + same payload) holds across retries.
    """
    return request.model_dump(mode="json", exclude_none=True)
