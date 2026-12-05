"""
AgentGuard — the synchronous AgentGuard SDK client.

A byte-for-byte behavioural mirror of ``AsyncAgentGuard`` (see
``sdk/async_client.py``) built on ``httpx.Client``:

  - POST /auth/token        (bounded retry on transient errors)
  - POST /gateway/execute    (NEVER auto-retried)
  - GET  /approvals/{id}     (bounded retry on transient errors)

Both clients share the models, the configuration, the exception hierarchy
and the response parsing from ``sdk.models`` / ``sdk.config`` /
``sdk.exceptions`` / ``sdk._core``, so sync and async paths validate
identically.
"""

from __future__ import annotations

import logging
import time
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


class AgentGuard:
    """Synchronous AgentGuard client (see module docstring)."""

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
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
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
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.Client(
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

    def __enter__(self) -> "AgentGuard":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def close(self) -> None:
        """Release SDK-owned resources. Injected clients are NOT closed."""
        if self._closed:
            return
        self._closed = True
        self._token_cache.clear()
        self._last_token_response = None
        if self._owns_client:
            self._client.close()

    # ------------------------------------------------------------------
    # Token management
    # ------------------------------------------------------------------

    def _request_token(self) -> TokenResponse:
        """POST /auth/token with bounded retry on transient errors."""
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
                resp = self._client.post("/auth/token", json=payload)
            except Exception as exc:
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
                try:
                    raise_for_status(resp, "auth/token")
                except AgentGuardError as exc:
                    if not is_retryable(exc):
                        raise
                    last_error = exc

            if attempt < cfg.max_attempts - 1:
                time.sleep(cfg.retry_backoff_seconds)

        assert last_error is not None
        raise last_error

    def issue_token(self) -> TokenResponse:
        """Explicitly exchange the API key for a bearer token (cached)."""
        if self._token_cache.get() and self._last_token_response is not None:
            return self._last_token_response
        return self._request_token()

    def _get_bearer_token(self) -> str:
        """Return a valid bearer token string, refreshing when needed."""
        cached = self._token_cache.get()
        if cached:
            return cached
        token_resp = self._request_token()
        return token_resp.access_token

    # ------------------------------------------------------------------
    # Gateway execution — NO automatic retry
    # ------------------------------------------------------------------

    def gateway_execute(self, request: GatewayRequest) -> GatewayResponse:
        """POST /gateway/execute (synchronous). See AsyncAgentGuard.gateway_execute
        for the full contract and retry rationale."""
        token = self._get_bearer_token()
        headers = {"Authorization": f"Bearer {token}"}
        body = serialise_gateway_request_body(request)

        try:
            resp = self._client.post(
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

    def gateway_execute_strict(self, request: GatewayRequest) -> GatewayResponse:
        """Raise on DENY / REQUIRE_APPROVAL; return only on ALLOW."""
        resp = self.gateway_execute(request)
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

    def get_approval(self, approval_id: str) -> Approval:
        """GET /approvals/{approval_id} (synchronous, bounded retry)."""
        cfg = self._config
        last_error: AgentGuardError | None = None

        for attempt in range(cfg.max_attempts):
            token = self._get_bearer_token()
            headers = {"Authorization": f"Bearer {token}"}
            try:
                resp = self._client.get(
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
                time.sleep(cfg.retry_backoff_seconds)

        assert last_error is not None
        raise last_error
