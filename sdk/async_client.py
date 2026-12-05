"""
AsyncAgentGuard — the asynchronous AgentGuard SDK client.

Endpoints (contract v0.2.4, gateway-relevant only):
  - POST /auth/token
  - POST /gateway/execute
  - GET  /approvals/{id}

Retry policy (conservative and bounded):
  - Token issuance and approval reads are retried on transient errors
    (network, timeout, 5xx), up to ``config.max_retries`` extra attempts.
  - ``gateway_execute`` is NEVER retried automatically. After a transport
    failure the execution status is unknown; the contract makes same-key
    replay safe, but that decision belongs to the caller, not the SDK.
    Never blindly retry an uncertain gateway execution.

Resource management:
  - By default the SDK creates and owns its ``httpx.AsyncClient``.
  - Pass ``client=`` to inject your own; the SDK will NOT close an
    injected client (the caller owns it).
  - Pass ``transport=`` to inject a transport while keeping SDK-managed
    client lifecycle (used heavily by the test suite).

Backward compatibility: ``AgentGuardClient`` (in ``sdk.sdk``) is an alias
of this class, and the legacy keyword constructor
``AgentGuardClient(base_url=..., agent_id=..., api_key=..., timeout=...,
transport=...)`` is fully supported.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from sdk._core import (
    _TokenCache,
    build_client_kwargs,
    is_retryable,
    map_transport_error,
    parse_approval_response,
    parse_gateway_response,
    parse_token_response,
    raise_for_status,
    serialise_gateway_request_body,
)
from sdk.config import AgentGuardConfig
from sdk.exceptions import (
    AgentGuardError,
    ApprovalRequiredError,
    PolicyDeniedError,
)
from sdk.models import Approval, GatewayRequest, GatewayResponse, TokenResponse

logger = logging.getLogger(__name__)


class AsyncAgentGuard:
    """Asynchronous AgentGuard client (see module docstring)."""

    def __init__(
        self,
        config: AgentGuardConfig | None = None,
        *,
        base_url: str | None = None,
        agent_id: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        retry_backoff_seconds: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        cfg = (config or AgentGuardConfig()).with_overrides(
            base_url=base_url,
            agent_id=agent_id,
            api_key=api_key,
            timeout_seconds=timeout,
            max_retries=max_retries,
            retry_backoff_seconds=retry_backoff_seconds,
        )
        self._config = cfg
        self._token_cache = _TokenCache()
        self._last_token_response: TokenResponse | None = None
        self._closed = False

        if client is not None:
            # Caller-injected client: caller owns its lifecycle.
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.AsyncClient(
                **build_client_kwargs(cfg.base_url, cfg.timeout_seconds, transport)
            )
            self._owns_client = True

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def config(self) -> AgentGuardConfig:
        return self._config

    @property
    def is_closed(self) -> bool:
        return self._closed

    # ------------------------------------------------------------------
    # Context manager support
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "AsyncAgentGuard":
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Release SDK-owned resources. Injected clients are NOT closed."""
        if self._closed:
            return
        self._closed = True
        self._token_cache.clear()
        self._last_token_response = None
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------------
    # Token management
    # ------------------------------------------------------------------

    async def _request_token(self) -> TokenResponse:
        """POST /auth/token with bounded retry on transient errors.

        Token issuance is safe to retry: it issues a fresh token and
        performs no protected operation.
        """
        cfg = self._config
        if not cfg.agent_id or not cfg.api_key:
            raise AgentGuardError(
                "SDK is not configured with agent credentials. "
                "Set agent_id and api_key (or AGENTGUARD_AGENT_ID / "
                "AGENTGUARD_API_KEY)."
            )

        payload = {"agent_id": cfg.agent_id, "api_key": cfg.api_key}
        last_error: AgentGuardError | None = None

        for attempt in range(cfg.max_attempts):
            try:
                resp = await self._client.post("/auth/token", json=payload)
            except Exception as exc:  # httpx transport errors
                last_error = map_transport_error(exc, "auth/token")
            else:
                if resp.status_code == 200:
                    token_resp = parse_token_response(resp)
                    self._token_cache.store(
                        token_resp.access_token, token_resp.expires_in
                    )
                    self._last_token_response = token_resp
                    logger.debug("Token acquired (expires_in=%ds).", token_resp.expires_in)
                    return token_resp
                # HTTP error. Only 5xx is retryable; 401 etc. fail immediately.
                try:
                    raise_for_status(resp, "auth/token")
                except AgentGuardError as exc:
                    if not is_retryable(exc):
                        raise
                    last_error = exc

            if attempt < cfg.max_attempts - 1:
                await asyncio.sleep(cfg.retry_backoff_seconds)

        assert last_error is not None
        raise last_error

    async def issue_token(self) -> TokenResponse:
        """Explicitly exchange the API key for a bearer token.

        The token is cached in memory; a valid cached token is returned
        without another HTTP round-trip. Raises ``AuthenticationError`` on
        bad credentials.
        """
        if self._token_cache.get() and self._last_token_response is not None:
            return self._last_token_response
        return await self._request_token()

    async def _get_bearer_token(self) -> str:
        """Return a valid bearer token string, refreshing when needed.

        (Legacy internal API kept for Module 1 compatibility and tests.)
        """
        cached = self._token_cache.get()
        if cached:
            return cached
        token_resp = await self._request_token()
        return token_resp.access_token

    # ------------------------------------------------------------------
    # Gateway execution — NO automatic retry
    # ------------------------------------------------------------------

    async def gateway_execute(self, request: GatewayRequest) -> GatewayResponse:
        """POST /gateway/execute — authorize and optionally execute a tool action.

        Returns a ``GatewayResponse`` whose ``decision`` is ALLOW, DENY, or
        REQUIRE_APPROVAL. HTTP 200 is always a valid policy decision; every
        other status raises a typed exception.

        The request body is serialised with ``exclude_none=True`` so the
        idempotency contract (same key + same payload) is preserved.

        NEVER retried automatically: after a timeout or network error the
        execution status is unknown, and the SDK refuses to guess. If the
        caller chooses to retry, it must reuse the SAME request object
        (same request_id, idempotency_key, and payload).
        """
        token = await self._get_bearer_token()
        headers = {"Authorization": f"Bearer {token}"}
        body = serialise_gateway_request_body(request)

        try:
            resp = await self._client.post(
                "/gateway/execute", json=body, headers=headers
            )
        except Exception as exc:
            raise map_transport_error(exc, "gateway/execute") from exc

        if resp.status_code == 200:
            gw_resp = parse_gateway_response(resp)
            logger.debug(
                "gateway/execute decision=%s request_id=%s executed=%s",
                gw_resp.decision,
                gw_resp.request_id,
                gw_resp.executed,
            )
            return gw_resp

        raise_for_status(resp, "gateway/execute")

    async def gateway_execute_strict(
        self, request: GatewayRequest
    ) -> GatewayResponse:
        """Like ``gateway_execute`` but raises on DENY / REQUIRE_APPROVAL.

        - DENY            → ``PolicyDeniedError``
        - REQUIRE_APPROVAL→ ``ApprovalRequiredError`` (carries approval_id)
        - ALLOW           → returns the response.

        Useful for callers that treat non-ALLOW outcomes as control-flow
        exceptions. The response-object API remains the canonical one.
        """
        resp = await self.gateway_execute(request)
        if resp.decision == "DENY":
            raise PolicyDeniedError(
                f"Gateway denied the request (policy={resp.policy_id})."
            )
        if resp.decision == "REQUIRE_APPROVAL":
            raise ApprovalRequiredError(
                "Gateway requires human approval before execution.",
                approval_id=resp.approval_id,
            )
        return resp

    # ------------------------------------------------------------------
    # Approval retrieval — bounded retry (safe GET)
    # ------------------------------------------------------------------

    async def get_approval(self, approval_id: str) -> Approval:
        """GET /approvals/{approval_id} — retrieve an approval record.

        Agents may only read their own approvals (enforced by the backend).
        Retried on transient errors only; 401/403/404/409/422 fail immediately.
        """
        cfg = self._config
        last_error: AgentGuardError | None = None

        for attempt in range(cfg.max_attempts):
            token = await self._get_bearer_token()
            headers = {"Authorization": f"Bearer {token}"}
            try:
                resp = await self._client.get(
                    f"/approvals/{approval_id}", headers=headers
                )
            except Exception as exc:
                last_error = map_transport_error(exc, "get_approval")
            else:
                if resp.status_code == 200:
                    return parse_approval_response(resp)
                try:
                    raise_for_status(resp, "get_approval")
                except AgentGuardError as exc:
                    if not is_retryable(exc):
                        raise
                    last_error = exc

            if attempt < cfg.max_attempts - 1:
                await asyncio.sleep(cfg.retry_backoff_seconds)

        assert last_error is not None
        raise last_error
