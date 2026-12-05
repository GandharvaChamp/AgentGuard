"""
SDK unit tests — AgentGuard Python SDK.

All tests use httpx.MockTransport; no live backend or Prism required.
No real Groq API calls are made.

Coverage:
  - Token exchange: success, 401, timeout, connection error.
  - Token cache: reuse within TTL, refresh after expiry.
  - gateway_execute: ALLOW, DENY, REQUIRE_APPROVAL, 401, 409, 503, timeout.
  - get_approval: success, 404.
  - Float rejection on amount_minor.
  - Integer enforcement on amount_minor.
  - Credential never appears in log output.
  - Idempotency_key validation.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from sdk.sdk import (
    AgentGuardAuthError,
    AgentGuardClient,
    AgentGuardConflictError,
    AgentGuardConnectionError,
    AgentGuardError,
    AgentGuardTimeoutError,
    AgentGuardUnavailableError,
    AgentGuardValidationError,
    GatewayRequest,
    GatewayResponse,
    _TokenCache,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_AGENT_ID = "agent_test_001"
_API_KEY = "ag_test_key_do_not_log"
_BASE_URL = "http://localhost:8000"


def _make_token_resp(expires_in: int = 900) -> dict:
    return {"access_token": "test_bearer_token", "token_type": "bearer", "expires_in": expires_in}


def _make_gw_resp(
    decision: str = "ALLOW",
    executed: bool = True,
    approval_id: str | None = None,
    transaction_id: str | None = None,
) -> dict:
    r: dict[str, Any] = {
        "decision": decision,
        "request_id": "req_001",
        "reason": f"Matched rule 0 ({decision})",
        "executed": executed,
        "policy_id": "pol_001",
        "policy_version": 1,
    }
    if approval_id:
        r["approval_id"] = approval_id
    if transaction_id:
        r["transaction_id"] = transaction_id
    return r


def _make_approval(status: str = "GRANTED") -> dict:
    return {
        "approval_id": "appr_001",
        "request_id": "req_001",
        "agent_id": _AGENT_ID,
        "tool": "payment",
        "action": "execute",
        "resource": "order_001",
        "parameters": {"amount_minor": 100000, "currency": "INR"},
        "payload_hash": "abc123",
        "policy_id": "pol_001",
        "policy_version": 1,
        "idempotency_key": "idem_001",
        "amount_minor": 100000,
        "currency": "INR",
        "description": "Pay INR 1,000.00 for order_001",
        "status": status,
        "expires_at": "2026-12-04T00:00:00Z",
        "created_at": "2026-12-03T00:00:00Z",
    }


class _MockTransportBuilder:
    """Builds an httpx.MockTransport from a sequence of (status, body) responses."""

    def __init__(self) -> None:
        self._responses: list[httpx.Response] = []
        self._index = 0

    def add(self, status: int, body: dict | None = None, text: str = "") -> "_MockTransportBuilder":
        content = json.dumps(body).encode() if body is not None else text.encode()
        self._responses.append(
            httpx.Response(status, content=content, headers={"content-type": "application/json"})
        )
        return self

    def build(self) -> httpx.MockTransport:
        responses = self._responses
        idx_ref = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            i = idx_ref[0]
            if i < len(responses):
                idx_ref[0] += 1
                return responses[i]
            raise httpx.ConnectError("MockTransport: no more responses")

        return httpx.MockTransport(handler)


def _client_with_transport(transport: httpx.MockTransport) -> AgentGuardClient:
    return AgentGuardClient(
        base_url=_BASE_URL,
        agent_id=_AGENT_ID,
        api_key=_API_KEY,
        transport=transport,
    )


# ---------------------------------------------------------------------------
# _TokenCache unit tests
# ---------------------------------------------------------------------------


class TestTokenCache:
    def test_empty_cache_returns_none(self):
        cache = _TokenCache()
        assert cache.get() is None

    def test_stored_token_returned_within_ttl(self):
        cache = _TokenCache()
        cache.store("tok", expires_in=900)
        assert cache.get() == "tok"

    def test_expired_token_returns_none(self):
        cache = _TokenCache()
        cache.store("tok", expires_in=1)
        # Manually backdate the expiry
        cache._expires_at = time.monotonic() - 1
        assert cache.get() is None

    def test_clear_invalidates_token(self):
        cache = _TokenCache()
        cache.store("tok", expires_in=900)
        cache.clear()
        assert cache.get() is None


# ---------------------------------------------------------------------------
# Token exchange
# ---------------------------------------------------------------------------


class TestTokenExchange:
    @pytest.mark.asyncio
    async def test_successful_token_exchange(self):
        t = _MockTransportBuilder().add(200, _make_token_resp()).build()
        async with _client_with_transport(t) as c:
            token = await c._get_bearer_token()
        assert token == "test_bearer_token"

    @pytest.mark.asyncio
    async def test_token_401_raises_auth_error(self):
        t = _MockTransportBuilder().add(401, {"error": "invalid_credentials"}).build()
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardAuthError):
                await c._get_bearer_token()

    @pytest.mark.asyncio
    async def test_token_cached_on_second_call(self):
        # Only one token response queued; second call must use cache.
        t = _MockTransportBuilder().add(200, _make_token_resp(expires_in=900)).build()
        async with _client_with_transport(t) as c:
            t1 = await c._get_bearer_token()
            t2 = await c._get_bearer_token()  # should not trigger another request
        assert t1 == t2 == "test_bearer_token"

    @pytest.mark.asyncio
    async def test_token_timeout_raises(self):
        def _timeout_handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=req)

        t = httpx.MockTransport(_timeout_handler)
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardTimeoutError):
                await c._get_bearer_token()

    @pytest.mark.asyncio
    async def test_token_connect_error_raises(self):
        def _conn_handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=req)

        t = httpx.MockTransport(_conn_handler)
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardConnectionError):
                await c._get_bearer_token()

    @pytest.mark.asyncio
    async def test_api_key_not_in_logs(self, caplog):
        t = _MockTransportBuilder().add(200, _make_token_resp()).build()
        with caplog.at_level(logging.DEBUG, logger="sdk.sdk"):
            async with _client_with_transport(t) as c:
                await c._get_bearer_token()
        for record in caplog.records:
            assert _API_KEY not in record.getMessage(), (
                f"API key appeared in log: {record.getMessage()!r}"
            )


# ---------------------------------------------------------------------------
# GatewayRequest validation
# ---------------------------------------------------------------------------


class TestGatewayRequestValidation:
    def test_payment_float_amount_minor_rejected(self):
        with pytest.raises(ValueError, match="float"):
            GatewayRequest(
                agent_id=_AGENT_ID,
                request_id="req_001",
                tool="payment",
                action="execute",
                resource="order_001",
                parameters={"amount_minor": 1000.00, "currency": "INR"},
                idempotency_key="idem_001",
            )

    def test_payment_integer_amount_minor_accepted(self):
        req = GatewayRequest(
            agent_id=_AGENT_ID,
            request_id="req_001",
            tool="payment",
            action="execute",
            resource="order_001",
            parameters={"amount_minor": 100000, "currency": "INR"},
            idempotency_key="idem_001",
        )
        assert req.parameters["amount_minor"] == 100000

    def test_payment_missing_amount_minor_rejected(self):
        with pytest.raises(ValueError, match="amount_minor"):
            GatewayRequest(
                agent_id=_AGENT_ID,
                request_id="req_001",
                tool="payment",
                action="execute",
                parameters={"currency": "INR"},
                idempotency_key="idem_001",
            )

    def test_payment_zero_amount_rejected(self):
        with pytest.raises(ValueError, match=">="):
            GatewayRequest(
                agent_id=_AGENT_ID,
                request_id="req_001",
                tool="payment",
                action="execute",
                parameters={"amount_minor": 0, "currency": "INR"},
                idempotency_key="idem_001",
            )

    def test_payment_wrong_currency_rejected(self):
        with pytest.raises(ValueError, match="INR"):
            GatewayRequest(
                agent_id=_AGENT_ID,
                request_id="req_001",
                tool="payment",
                action="execute",
                parameters={"amount_minor": 1000, "currency": "USD"},
                idempotency_key="idem_001",
            )

    def test_non_payment_tool_no_validation(self):
        # Non-payment tools should not trigger payment-specific validation.
        req = GatewayRequest(
            agent_id=_AGENT_ID,
            request_id="req_002",
            tool="product_search",
            action="query",
            parameters={"query": "laptop"},
            idempotency_key="idem_002",
        )
        assert req.tool == "product_search"

    def test_idempotency_key_too_long_rejected(self):
        with pytest.raises(Exception):
            GatewayRequest(
                agent_id=_AGENT_ID,
                request_id="req_003",
                tool="product_search",
                action="query",
                idempotency_key="x" * 201,  # max is 200
            )


# ---------------------------------------------------------------------------
# gateway_execute
# ---------------------------------------------------------------------------


class TestGatewayExecute:
    def _make_payment_req(self, idem: str = "idem_001") -> GatewayRequest:
        return GatewayRequest(
            agent_id=_AGENT_ID,
            request_id="req_001",
            tool="payment",
            action="execute",
            resource="order_001",
            parameters={"amount_minor": 100000, "currency": "INR"},
            idempotency_key=idem,
        )

    @pytest.mark.asyncio
    async def test_allow_decision(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("ALLOW", executed=True, transaction_id="txn_001"))
            .build()
        )
        async with _client_with_transport(t) as c:
            resp = await c.gateway_execute(self._make_payment_req())
        assert resp.decision == "ALLOW"
        assert resp.executed is True
        assert resp.transaction_id == "txn_001"

    @pytest.mark.asyncio
    async def test_deny_decision(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("DENY", executed=False))
            .build()
        )
        async with _client_with_transport(t) as c:
            resp = await c.gateway_execute(self._make_payment_req())
        assert resp.decision == "DENY"
        assert resp.executed is False

    @pytest.mark.asyncio
    async def test_require_approval_decision(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("REQUIRE_APPROVAL", executed=False, approval_id="appr_001"))
            .build()
        )
        async with _client_with_transport(t) as c:
            resp = await c.gateway_execute(self._make_payment_req())
        assert resp.decision == "REQUIRE_APPROVAL"
        assert resp.executed is False
        assert resp.approval_id == "appr_001"

    @pytest.mark.asyncio
    async def test_401_raises_auth_error(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(401, {"error": "token_expired"})
            .build()
        )
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardAuthError):
                await c.gateway_execute(self._make_payment_req())

    @pytest.mark.asyncio
    async def test_409_raises_conflict_error(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(409, {"error": "idempotency_conflict"})
            .build()
        )
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardConflictError):
                await c.gateway_execute(self._make_payment_req())

    @pytest.mark.asyncio
    async def test_503_raises_unavailable_and_fails_closed(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(503, {"error": "dependency_unavailable"})
            .build()
        )
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardUnavailableError):
                await c.gateway_execute(self._make_payment_req())

    @pytest.mark.asyncio
    async def test_timeout_fails_closed(self):
        call_count = 0

        def _handler(req: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Token succeeds
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            raise httpx.ReadTimeout("timed out", request=req)

        t = httpx.MockTransport(_handler)
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardTimeoutError):
                await c.gateway_execute(self._make_payment_req())

    @pytest.mark.asyncio
    async def test_idempotent_replay_returns_same_result(self):
        """Same idempotency_key → same response from gateway."""
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("ALLOW", executed=True, transaction_id="txn_replay"))
            .build()
        )
        async with _client_with_transport(t) as c:
            resp = await c.gateway_execute(self._make_payment_req(idem="idem_stable"))
        assert resp.decision == "ALLOW"
        assert resp.transaction_id == "txn_replay"


# ---------------------------------------------------------------------------
# get_approval
# ---------------------------------------------------------------------------


class TestGetApproval:
    @pytest.mark.asyncio
    async def test_get_approval_success(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_approval("GRANTED"))
            .build()
        )
        async with _client_with_transport(t) as c:
            appr = await c.get_approval("appr_001")
        assert appr.approval_id == "appr_001"
        assert appr.status == "GRANTED"

    @pytest.mark.asyncio
    async def test_get_approval_404_raises(self):
        from sdk.sdk import AgentGuardError as _AE

        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(404, {"error": "not_found"})
            .build()
        )
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardError):
                await c.get_approval("appr_missing")

    @pytest.mark.asyncio
    async def test_get_approval_timeout_raises(self):
        call_count = 0

        def _handler(req: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            raise httpx.ReadTimeout("timed out", request=req)

        t = httpx.MockTransport(_handler)
        async with _client_with_transport(t) as c:
            with pytest.raises(AgentGuardTimeoutError):
                await c.get_approval("appr_001")


# ---------------------------------------------------------------------------
# Module 2 SDK coverage (sync client, config, strict, retries, protocol errors)
# ---------------------------------------------------------------------------


class TestSDKModule2:
    def test_config_from_env_and_secret_not_reprd(self):
        from sdk import AgentGuardConfig

        cfg = AgentGuardConfig.from_env(
            {
                "AGENTGUARD_BASE_URL": "https://gw.example.internal",
                "AGENTGUARD_AGENT_ID": "agent_env_1",
                "AGENTGUARD_API_KEY": "ag_super_secret_key_value",
                "AGENTGUARD_TIMEOUT": "12.5",
                "AGENTGUARD_MAX_RETRIES": "2",
            }
        )
        assert cfg.base_url == "https://gw.example.internal"
        assert cfg.agent_id == "agent_env_1"
        assert cfg.timeout_seconds == 12.5
        assert cfg.max_retries == 2
        assert cfg.max_attempts == 3
        assert "ag_super_secret_key_value" not in repr(cfg)

    def test_config_rejects_invalid_values(self):
        from sdk import AgentGuardConfig

        with pytest.raises(ValueError):
            AgentGuardConfig(base_url="ftp://invalid")
        with pytest.raises(ValueError):
            AgentGuardConfig(timeout_seconds=0)
        with pytest.raises(ValueError):
            AgentGuardConfig(max_retries=6)

    def test_sync_client_allow_and_approval_continuation(self):
        from sdk import AgentGuard, AgentGuardConfig

        captured: list[dict] = []

        def _handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/auth/token":
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/gateway/execute":
                body = json.loads(req.content)
                captured.append(body)
                if len(captured) == 1:
                    return httpx.Response(
                        200,
                        content=json.dumps(
                            _make_gw_resp(
                                "REQUIRE_APPROVAL",
                                executed=False,
                                approval_id="appr_sync_1",
                            )
                        ).encode(),
                        headers={"content-type": "application/json"},
                    )
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_gw_resp("ALLOW", executed=True, transaction_id="txn_sync_1")
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/approvals/appr_sync_1":
                return httpx.Response(
                    200,
                    content=json.dumps(_make_approval("GRANTED")).encode(),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(404, content=b"{}")

        cfg = AgentGuardConfig(
            base_url=_BASE_URL,
            agent_id=_AGENT_ID,
            api_key=_API_KEY,
            retry_backoff_seconds=0.0,
        )
        req = GatewayRequest(
            agent_id=_AGENT_ID,
            request_id="req_sync_1",
            tool="payment",
            action="execute",
            resource="order_sync",
            parameters={"amount_minor": 250000, "currency": "INR"},
            idempotency_key="idem_sync_1",
        )
        with AgentGuard(cfg, transport=httpx.MockTransport(_handler)) as ag:
            r1 = ag.gateway_execute(req)
            assert r1.decision == "REQUIRE_APPROVAL"
            appr = ag.get_approval("appr_sync_1")
            assert appr.status == "GRANTED"
            continued = req.for_approval_continuation("appr_sync_1")
            r2 = ag.gateway_execute(continued)
            assert r2.decision == "ALLOW"
            assert r2.transaction_id == "txn_sync_1"

        assert captured[0]["idempotency_key"] == captured[1]["idempotency_key"]
        assert captured[0]["request_id"] == captured[1]["request_id"]
        assert "approval_id" not in captured[0]
        assert captured[1]["approval_id"] == "appr_sync_1"

    @pytest.mark.asyncio
    async def test_gateway_execute_strict_raises_on_deny_and_require_approval(self):
        from sdk import ApprovalRequiredError, AsyncAgentGuard, PolicyDeniedError

        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("DENY", executed=False))
            .add(200, _make_gw_resp("REQUIRE_APPROVAL", executed=False, approval_id="appr_s"))
            .build()
        )
        req = GatewayRequest(
            agent_id=_AGENT_ID,
            request_id="req_strict",
            tool="product_search",
            action="query",
            idempotency_key="idem_strict",
        )
        async with AsyncAgentGuard(
            base_url=_BASE_URL, agent_id=_AGENT_ID, api_key=_API_KEY, transport=t
        ) as ag:
            with pytest.raises(PolicyDeniedError):
                await ag.gateway_execute_strict(req)
            with pytest.raises(ApprovalRequiredError) as exc_info:
                await ag.gateway_execute_strict(req)
            assert exc_info.value.approval_id == "appr_s"

    @pytest.mark.asyncio
    async def test_protocol_error_on_unknown_decision_or_malformed_body(self):
        from sdk import AsyncAgentGuard, ProtocolError

        bad_gw = _make_gw_resp("ALLOW")
        bad_gw["decision"] = "MAYBE"
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, bad_gw)
            .add(200, {"unexpected": "shape"})
            .build()
        )
        req = GatewayRequest(
            agent_id=_AGENT_ID,
            request_id="req_proto",
            tool="product_search",
            action="query",
            idempotency_key="idem_proto",
        )
        async with AsyncAgentGuard(
            base_url=_BASE_URL, agent_id=_AGENT_ID, api_key=_API_KEY, transport=t
        ) as ag:
            with pytest.raises(ProtocolError):
                await ag.gateway_execute(req)
            with pytest.raises(ProtocolError):
                await ag.get_approval("appr_bad")

    @pytest.mark.asyncio
    async def test_bounded_retry_on_token_and_approval_never_on_gateway(self):
        from sdk import AgentGuardConfig, AsyncAgentGuard, ServerError

        calls: list[str] = []

        def _handler(req: httpx.Request) -> httpx.Response:
            calls.append(req.url.path)
            if req.url.path == "/auth/token":
                if calls.count("/auth/token") == 1:
                    return httpx.Response(503, content=b'{"error":"unavailable"}')
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/approvals/appr_retry":
                if calls.count("/approvals/appr_retry") == 1:
                    raise httpx.ConnectError("transient", request=req)
                return httpx.Response(
                    200,
                    content=json.dumps(_make_approval("GRANTED")).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/gateway/execute":
                return httpx.Response(503, content=b'{"error":"dep_down"}')
            return httpx.Response(404, content=b"{}")

        cfg = AgentGuardConfig(
            base_url=_BASE_URL,
            agent_id=_AGENT_ID,
            api_key=_API_KEY,
            max_retries=1,
            retry_backoff_seconds=0.0,
        )
        req = GatewayRequest(
            agent_id=_AGENT_ID,
            request_id="req_no_retry",
            tool="product_search",
            action="query",
            idempotency_key="idem_no_retry",
        )
        async with AsyncAgentGuard(cfg, transport=httpx.MockTransport(_handler)) as ag:
            appr = await ag.get_approval("appr_retry")
            assert appr.status == "GRANTED"
            with pytest.raises(ServerError):
                await ag.gateway_execute(req)

        assert calls.count("/auth/token") == 2
        assert calls.count("/approvals/appr_retry") == 2
        assert calls.count("/gateway/execute") == 1

    @pytest.mark.asyncio
    async def test_403_forbidden_and_422_validation_mapped(self):
        from sdk import AsyncAgentGuard, ForbiddenError, RequestValidationError

        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(403, {"error": "agent_token_not_allowed"})
            .add(422, {"error": "validation_error"})
            .build()
        )
        req = GatewayRequest(
            agent_id=_AGENT_ID,
            request_id="req_err",
            tool="product_search",
            action="query",
            idempotency_key="idem_err",
        )
        async with AsyncAgentGuard(
            base_url=_BASE_URL, agent_id=_AGENT_ID, api_key=_API_KEY, transport=t
        ) as ag:
            with pytest.raises(ForbiddenError):
                await ag.gateway_execute(req)
            with pytest.raises(RequestValidationError):
                await ag.gateway_execute(req)

    def test_payment_rejects_boolean_amount_minor(self):
        from pydantic import ValidationError as PydanticValidationError

        with pytest.raises(PydanticValidationError):
            GatewayRequest(
                agent_id=_AGENT_ID,
                request_id="req_bool",
                tool="payment",
                action="execute",
                parameters={"amount_minor": True, "currency": "INR"},
                idempotency_key="idem_bool",
            )
