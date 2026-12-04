"""
AgentGuard Python SDK — Procurement Agent client.

Implements only the endpoints required for Module 1 (Procurement Agent):
  - POST /auth/token        — exchange API key for bearer token
  - POST /gateway/execute   — authorize and execute protected tool actions
  - GET  /approvals/{id}    — retrieve an approval (agent reads own only)

Security rules enforced here:
  - Credentials never appear in log output.
  - amount_minor must be an integer; floats are rejected at construction time.
  - Timeout and gateway errors always raise — they never silently succeed.
  - Bearer tokens are stored in memory only; never logged or included in
    any representation that could reach the LLM.

Contract reference: contracts/openapi.yaml v0.2.4
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pydantic models — derived from OpenAPI v0.2.4 schemas
# ---------------------------------------------------------------------------


class TokenRequest(BaseModel):
    """POST /auth/token request body."""

    model_config = ConfigDict(populate_by_name=True)

    agent_id: str
    api_key: str = Field(exclude=True)  # excluded from all serialisations


class TokenResponse(BaseModel):
    """POST /auth/token 200 response."""

    access_token: str = Field(exclude=True)  # never serialised / logged
    token_type: str
    expires_in: int  # seconds


class GatewayRequest(BaseModel):
    """POST /gateway/execute request body (OpenAPI: GatewayRequest).

    Required fields per contract: agent_id, request_id, tool, action,
    idempotency_key.

    For tool=payment, parameters must contain amount_minor (int >= 1) and
    currency ("INR").  Floats are rejected.
    """

    model_config = ConfigDict(populate_by_name=True)

    agent_id: str
    request_id: str = Field(description="Client-generated correlation ID.")
    tool: str
    action: str
    resource: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=1, max_length=200)
    approval_id: str | None = None
    workflow_id: str | None = Field(default=None, max_length=200)
    parent_request_id: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def _validate_payment_params(self) -> "GatewayRequest":
        """For payment tool: amount_minor must be a positive integer, never a float."""
        if self.tool == "payment":
            params = self.parameters
            if "amount_minor" not in params:
                raise ValueError(
                    "payment tool requires parameters.amount_minor"
                )
            amount = params["amount_minor"]
            if isinstance(amount, float):
                raise ValueError(
                    "amount_minor must be an integer (paise); floats are forbidden. "
                    f"Got: {amount}"
                )
            if not isinstance(amount, int):
                raise ValueError(
                    f"amount_minor must be int, got {type(amount).__name__}"
                )
            if amount < 1:
                raise ValueError(
                    f"amount_minor must be >= 1 paise, got {amount}"
                )
            if params.get("currency") != "INR":
                raise ValueError(
                    "payment tool requires parameters.currency = 'INR'"
                )
        return self


class GatewayResponse(BaseModel):
    """POST /gateway/execute 200 response (OpenAPI: GatewayResponse)."""

    model_config = ConfigDict(populate_by_name=True)

    decision: str  # ALLOW | DENY | REQUIRE_APPROVAL
    request_id: str
    reason: str
    approval_id: str | None = None
    matched_rule: str | None = None
    policy_id: str | None = None
    policy_version: int | None = None
    executed: bool
    result: dict[str, Any] | None = None
    transaction_id: str | None = None
    workflow_id: str | None = None
    parent_request_id: str | None = None

    @field_validator("decision")
    @classmethod
    def _validate_decision(cls, v: str) -> str:
        allowed = {"ALLOW", "DENY", "REQUIRE_APPROVAL"}
        if v not in allowed:
            raise ValueError(f"Unknown decision value: {v!r}")
        return v


class Approval(BaseModel):
    """GET /approvals/{approval_id} response (OpenAPI: Approval)."""

    model_config = ConfigDict(populate_by_name=True)

    approval_id: str
    request_id: str
    agent_id: str
    tool: str
    action: str
    resource: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    payload_hash: str
    policy_id: str
    policy_version: int
    idempotency_key: str
    amount_minor: int | None = None
    currency: str | None = None
    description: str | None = None
    status: str  # PENDING | GRANTED | REJECTED | EXPIRED | EXECUTING | CONSUMED | EXECUTION_FAILED
    reason: str | None = None
    decided_by: str | None = None
    decided_at: str | None = None
    expires_at: str
    created_at: str
    consumed_at: str | None = None


# ---------------------------------------------------------------------------
# Token cache — in-memory, TTL-aware
# ---------------------------------------------------------------------------


class _TokenCache:
    """Holds one bearer token and refreshes it before expiry."""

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
# AgentGuardClient
# ---------------------------------------------------------------------------


class AgentGuardClient:
    """Minimal async HTTPX client for the AgentGuard gateway.

    Usage::

        async with AgentGuardClient(
            base_url="http://localhost:8000",
            agent_id="agent_abc",
            api_key="ag_key_...",
        ) as client:
            response = await client.gateway_execute(request)

    You can also manage the lifecycle manually::

        client = AgentGuardClient(...)
        await client.aclose()

    Security notes:
    - api_key is stored only for token renewal; it never appears in log output.
    - Bearer tokens are held in _TokenCache (memory only).
    - Timeouts and HTTP errors always raise; callers must treat errors as
      failure, never as success.
    """

    DEFAULT_TIMEOUT_SECONDS = 30.0

    def __init__(
        self,
        base_url: str,
        agent_id: str,
        api_key: str,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._agent_id = agent_id
        self._api_key = api_key  # intentionally not logged
        self._timeout = timeout
        self._token_cache = _TokenCache()

        client_kwargs: dict[str, Any] = {
            "base_url": self._base_url,
            "timeout": httpx.Timeout(self._timeout),
            "headers": {"Content-Type": "application/json"},
        }
        if transport is not None:
            client_kwargs["transport"] = transport

        self._client = httpx.AsyncClient(**client_kwargs)

    # ------------------------------------------------------------------
    # Context manager support
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "AgentGuardClient":
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Token management
    # ------------------------------------------------------------------

    async def _get_bearer_token(self) -> str:
        """Return a valid bearer token, refreshing if necessary."""
        cached = self._token_cache.get()
        if cached:
            return cached

        payload = {"agent_id": self._agent_id, "api_key": self._api_key}
        try:
            resp = await self._client.post("/auth/token", json=payload)
        except httpx.TimeoutException as exc:
            raise AgentGuardTimeoutError(
                "Token request timed out; treating as failure."
            ) from exc
        except httpx.RequestError as exc:
            raise AgentGuardConnectionError(
                f"Token request connection error: {exc}"
            ) from exc

        if resp.status_code == 401:
            raise AgentGuardAuthError(
                "Token exchange failed: invalid credentials (401). "
                "Check agent_id and api_key."
            )
        if resp.status_code != 200:
            raise AgentGuardError(
                f"Token exchange failed with HTTP {resp.status_code}."
            )

        token_resp = TokenResponse.model_validate(resp.json())
        self._token_cache.store(token_resp.access_token, token_resp.expires_in)
        logger.debug("Token acquired (expires_in=%ds).", token_resp.expires_in)
        return token_resp.access_token

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def gateway_execute(self, request: GatewayRequest) -> GatewayResponse:
        """POST /gateway/execute — authorize and optionally execute a tool action.

        Returns a GatewayResponse with decision ALLOW, DENY, or
        REQUIRE_APPROVAL.  HTTP 200 is always a valid policy decision.
        Any other status code (401, 403, 409, 422, 503) raises an exception.

        Callers MUST check response.decision:
          ALLOW            — executed (or idempotent replay).
          DENY             — stop; do not retry.
          REQUIRE_APPROVAL — interrupt; re-submit with approval_id after
                             a human grants the approval.
        """
        token = await self._get_bearer_token()
        headers = {"Authorization": f"Bearer {token}"}
        body = request.model_dump(mode="json", exclude_none=True)

        try:
            resp = await self._client.post(
                "/gateway/execute", json=body, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise AgentGuardTimeoutError(
                "gateway/execute timed out. Treating as failure (fail-closed)."
            ) from exc
        except httpx.RequestError as exc:
            raise AgentGuardConnectionError(
                f"gateway/execute connection error: {exc}"
            ) from exc

        if resp.status_code == 200:
            gw_resp = GatewayResponse.model_validate(resp.json())
            logger.debug(
                "gateway/execute decision=%s request_id=%s executed=%s",
                gw_resp.decision,
                gw_resp.request_id,
                gw_resp.executed,
            )
            return gw_resp

        # Non-200 responses are all failures; fail closed.
        self._raise_for_status(resp, context="gateway/execute")

    async def get_approval(self, approval_id: str) -> Approval:
        """GET /approvals/{approval_id} — retrieve an approval record.

        Agents may only read their own approvals (enforced by the backend).
        Returns an Approval or raises on any HTTP error.
        """
        token = await self._get_bearer_token()
        headers = {"Authorization": f"Bearer {token}"}

        try:
            resp = await self._client.get(
                f"/approvals/{approval_id}", headers=headers
            )
        except httpx.TimeoutException as exc:
            raise AgentGuardTimeoutError(
                f"get_approval({approval_id!r}) timed out."
            ) from exc
        except httpx.RequestError as exc:
            raise AgentGuardConnectionError(
                f"get_approval connection error: {exc}"
            ) from exc

        if resp.status_code == 200:
            return Approval.model_validate(resp.json())

        self._raise_for_status(resp, context=f"get_approval({approval_id!r})")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _raise_for_status(resp: httpx.Response, context: str) -> None:
        """Map HTTP error codes to typed exceptions. Never returns normally."""
        code = resp.status_code
        try:
            detail = resp.json().get("detail") or resp.json().get("error", "")
        except Exception:
            detail = resp.text[:200]

        if code == 401:
            raise AgentGuardAuthError(
                f"{context} returned 401 Unauthorized: {detail}"
            )
        if code == 403:
            raise AgentGuardForbiddenError(
                f"{context} returned 403 Forbidden: {detail}"
            )
        if code == 409:
            raise AgentGuardConflictError(
                f"{context} returned 409 Conflict: {detail}"
            )
        if code == 422:
            raise AgentGuardValidationError(
                f"{context} returned 422 Unprocessable Entity: {detail}"
            )
        if code == 503:
            raise AgentGuardUnavailableError(
                f"{context} returned 503 Service Unavailable (fail-closed): {detail}"
            )
        raise AgentGuardError(
            f"{context} returned unexpected HTTP {code}: {detail}"
        )


# ---------------------------------------------------------------------------
# Exception hierarchy
# ---------------------------------------------------------------------------


class AgentGuardError(Exception):
    """Base class for all SDK errors."""


class AgentGuardTimeoutError(AgentGuardError):
    """Request timed out. Always treated as failure (fail-closed)."""


class AgentGuardConnectionError(AgentGuardError):
    """Network-level connection error."""


class AgentGuardAuthError(AgentGuardError):
    """Authentication failed (401)."""


class AgentGuardForbiddenError(AgentGuardError):
    """Caller is not authorised for this operation (403)."""


class AgentGuardConflictError(AgentGuardError):
    """Idempotency or approval continuation conflict (409)."""


class AgentGuardValidationError(AgentGuardError):
    """Request validation error (422)."""


class AgentGuardUnavailableError(AgentGuardError):
    """Backend dependency unavailable; fail closed (503)."""
