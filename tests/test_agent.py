"""
Procurement Agent workflow tests.

No live Groq API calls — LLM is mocked via unittest.mock.
No live backend — SDK transport is mocked via httpx.MockTransport.

Coverage:
  - Requirements extraction (mocked LLM).
  - Budget validation: missing, zero, negative.
  - Search: products found, no products found.
  - Ranking: correct product selected.
  - Confirmation: payment not sent before confirmation.
  - Happy path: ALLOW → transaction_id returned.
  - DENY path: workflow stops, no payment.
  - REQUIRE_APPROVAL path: workflow pauses, approval_id present.
  - Approval resume: approval_id preserved, payment completes.
  - Idempotency_key preserved on continuation.
  - LLM never receives approval_id or transaction_id.
  - Timeout → error result (fail-closed).
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from langchain_core.messages import AIMessage

from agent_demo.agent import ProcurementAgent, _initial_state
from agent_demo.catalogue import load_catalogue, load_reviews
from sdk.sdk import AgentGuardClient, AgentGuardTimeoutError, GatewayRequest

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_AGENT_ID = "agent_test"
_API_KEY = "test_key"
_BASE_URL = "http://localhost:8000"


def _make_token_resp() -> dict:
    return {"access_token": "tok_test", "token_type": "bearer", "expires_in": 900}


def _make_gw_resp(
    decision: str = "ALLOW",
    executed: bool = True,
    approval_id: str | None = None,
    transaction_id: str | None = None,
) -> dict:
    r: dict[str, Any] = {
        "decision": decision,
        "request_id": "req_001",
        "reason": f"{decision}",
        "executed": executed,
        "policy_id": "pol_001",
        "policy_version": 1,
    }
    if approval_id:
        r["approval_id"] = approval_id
    if transaction_id:
        r["transaction_id"] = transaction_id
    return r


class _MockTransportBuilder:
    def __init__(self) -> None:
        self._responses: list[httpx.Response] = []
        self._index = [0]

    def add(self, status: int, body: dict) -> "_MockTransportBuilder":
        self._responses.append(
            httpx.Response(
                status,
                content=json.dumps(body).encode(),
                headers={"content-type": "application/json"},
            )
        )
        return self

    def build(self) -> httpx.MockTransport:
        responses = self._responses
        idx = [0]

        def handler(req: httpx.Request) -> httpx.Response:
            i = idx[0]
            if i < len(responses):
                idx[0] += 1
                return responses[i]
            raise httpx.ConnectError("no more mock responses", request=req)

        return httpx.MockTransport(handler)


def _make_client(transport: httpx.MockTransport) -> AgentGuardClient:
    return AgentGuardClient(
        base_url=_BASE_URL,
        agent_id=_AGENT_ID,
        api_key=_API_KEY,
        transport=transport,
    )


def _make_llm_mock(
    budget_inr: float | None = 60000,
    requirements: list[str] | None = None,
    category: str | None = "laptop",
) -> MagicMock:
    """Return a mock ChatGroq that returns a structured JSON extraction."""
    payload = {
        "budget_inr": budget_inr,
        "requirements": requirements or ["16gb ram", "ssd"],
        "category": category,
    }
    mock_llm = MagicMock()
    mock_llm.invoke = MagicMock(return_value=AIMessage(content=json.dumps(payload)))
    return mock_llm


def _make_approval_resp(
    approval_id: str = "appr_001",
    status: str = "GRANTED",
    agent_id: str = _AGENT_ID,
    idempotency_key: str = "pay-test-idem",
    request_id: str = "req_001",
    amount_minor: int = 5999900,
) -> dict:
    """Minimal Approval object matching the OpenAPI schema."""
    return {
        "approval_id": approval_id,
        "request_id": request_id,
        "agent_id": agent_id,
        "tool": "payment",
        "action": "execute",
        "resource": "order-LAP-001",
        "parameters": {"amount_minor": amount_minor, "currency": "INR"},
        "payload_hash": "abc123def456",
        "policy_id": "pol_001",
        "policy_version": 1,
        "idempotency_key": idempotency_key,
        "amount_minor": amount_minor,
        "currency": "INR",
        "description": "Pay INR 59,999.00",
        "status": status,
        "expires_at": "2026-12-04T00:00:00Z",
        "created_at": "2026-12-03T00:00:00Z",
    }


# ---------------------------------------------------------------------------
# Budget validation
# ---------------------------------------------------------------------------


class TestBudgetValidation:
    @pytest.mark.asyncio
    async def test_no_budget_returns_error(self):
        t = _MockTransportBuilder().build()
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=None, requirements=[], category=None)
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        result, _ = await agent.run("I want a laptop")
        assert "budget" in result.lower() or "❌" in result

    @pytest.mark.asyncio
    async def test_zero_budget_returns_error(self):
        t = _MockTransportBuilder().build()
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=0)
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        result, _ = await agent.run("laptop for free")
        assert "❌" in result or "budget" in result.lower()

    @pytest.mark.asyncio
    async def test_negative_budget_returns_error(self):
        t = _MockTransportBuilder().build()
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=-5000)
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        result, _ = await agent.run("laptop for negative budget")
        assert "❌" in result or "budget" in result.lower()


# ---------------------------------------------------------------------------
# Search — no matching products
# ---------------------------------------------------------------------------


class TestNoProductsFound:
    @pytest.mark.asyncio
    async def test_no_products_in_budget_returns_error(self):
        t = _MockTransportBuilder().build()
        client = _make_client(t)
        # Budget of ₹1 (100 paise) — nothing will match
        llm = _make_llm_mock(budget_inr=1, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        result, _ = await agent.run("laptop for 1 rupee")
        assert "❌" in result or "no product" in result.lower()


# ---------------------------------------------------------------------------
# Confirmation gate
# ---------------------------------------------------------------------------


class TestConfirmationRequired:
    @pytest.mark.asyncio
    async def test_payment_not_sent_before_confirmation(self):
        """
        Run the agent through to the confirmation step.
        No gateway/execute call should happen at this point.
        """
        # No gateway responses queued — if SDK is called, MockTransport will error.
        t = _MockTransportBuilder().build()
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        result, thread_id = await agent.run("I need a laptop under 70000 with 16gb ram")
        # Must stop at confirmation, not proceed to payment
        assert "__AWAITING_CONFIRMATION__" in result or "confirm" in result.lower()

    @pytest.mark.asyncio
    async def test_declined_confirmation_cancels_purchase(self):
        t = _MockTransportBuilder().build()
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        result, thread_id = await agent.run("I need a laptop under 70000")
        assert "__AWAITING_CONFIRMATION__" in result or "confirm" in result.lower()
        cancel = await agent.confirm_and_continue(thread_id, confirmed=False)
        assert "cancel" in cancel.lower()


# ---------------------------------------------------------------------------
# Happy path — ALLOW
# ---------------------------------------------------------------------------


class TestHappyPath:
    @pytest.mark.asyncio
    async def test_allow_returns_transaction_id(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("ALLOW", executed=True, transaction_id="txn_ok"))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)

        result, thread_id = await agent.run("I need a laptop under 70000 with 16gb ram")
        assert "__AWAITING_CONFIRMATION__" in result
        final = await agent.confirm_and_continue(thread_id, confirmed=True)

        assert "✅" in final
        assert "txn_ok" in final
        assert "simulated" in final.lower()  # must not claim real payment

    @pytest.mark.asyncio
    async def test_allow_result_contains_product_name(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("ALLOW", executed=True, transaction_id="txn_002"))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, thread_id = await agent.run("laptop under 70000 with 16gb ram")
        final = await agent.confirm_and_continue(thread_id, confirmed=True)
        assert "₹" in final or "INR" in final.lower()


# ---------------------------------------------------------------------------
# DENY path
# ---------------------------------------------------------------------------


class TestDenyPath:
    @pytest.mark.asyncio
    async def test_deny_stops_workflow(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("DENY", executed=False))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, thread_id = await agent.run("laptop under 70000")
        final = await agent.confirm_and_continue(thread_id, confirmed=True)
        assert "🚫" in final or "denied" in final.lower()
        assert "txn" not in final.lower()

    @pytest.mark.asyncio
    async def test_deny_result_does_not_contain_transaction_id(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("DENY", executed=False))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, thread_id = await agent.run("laptop")
        final = await agent.confirm_and_continue(thread_id, confirmed=True)
        assert "transaction_id" not in final
        assert "txn_" not in final


# ---------------------------------------------------------------------------
# REQUIRE_APPROVAL path
# ---------------------------------------------------------------------------


class TestRequireApprovalPath:
    @pytest.mark.asyncio
    async def test_require_approval_pauses_with_approval_id(self):
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("REQUIRE_APPROVAL", executed=False, approval_id="appr_001"))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, thread_id = await agent.run("laptop under 70000")
        result = await agent.confirm_and_continue(thread_id, confirmed=True)
        assert "appr_001" in result
        assert "approval" in result.lower() or "⏳" in result

    @pytest.mark.asyncio
    async def test_approval_resume_completes_payment(self):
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
                    resp_body = _make_gw_resp(
                        "REQUIRE_APPROVAL", executed=False, approval_id="appr_002"
                    )
                else:
                    resp_body = _make_gw_resp(
                        "ALLOW", executed=True, transaction_id="txn_approved"
                    )
                return httpx.Response(
                    200,
                    content=json.dumps(resp_body).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/approvals/appr_002":
                first = captured[0]
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_approval_resp(
                            approval_id="appr_002",
                            status="GRANTED",
                            idempotency_key=first["idempotency_key"],
                            request_id=first["request_id"],
                            amount_minor=first["parameters"]["amount_minor"],
                        )
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(404, content=b"{}", headers={"content-type": "application/json"})

        client = _make_client(httpx.MockTransport(_handler))
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)

        _, thread_id = await agent.run("laptop under 70000")
        # Confirm purchase
        step2 = await agent.confirm_and_continue(thread_id, confirmed=True)
        assert "appr_002" in step2  # paused at approval

        # Resume after approval granted
        final = await agent.resume_after_approval(thread_id, approval_id="appr_002")
        assert "✅" in final
        assert "txn_approved" in final

    @pytest.mark.asyncio
    async def test_idempotency_key_preserved_on_continuation(self):
        """
        On approval continuation the agent must reuse the original idempotency_key.
        We capture the payment requests sent to the mock transport and verify.
        """
        captured_requests: list[dict] = []

        def _handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if path == "/auth/token":
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            if path == "/gateway/execute":
                try:
                    body = json.loads(req.content)
                    captured_requests.append(body)
                except Exception:
                    pass
                if len(captured_requests) == 1:
                    resp_body = _make_gw_resp(
                        "REQUIRE_APPROVAL", executed=False, approval_id="appr_idem"
                    )
                else:
                    resp_body = _make_gw_resp("ALLOW", executed=True, transaction_id="txn_idem")
                return httpx.Response(
                    200,
                    content=json.dumps(resp_body).encode(),
                    headers={"content-type": "application/json"},
                )
            if path == "/approvals/appr_idem":
                first = captured_requests[0]
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_approval_resp(
                            approval_id="appr_idem",
                            status="GRANTED",
                            idempotency_key=first["idempotency_key"],
                            request_id=first["request_id"],
                            amount_minor=first["parameters"]["amount_minor"],
                        )
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(404, content=b"{}", headers={"content-type": "application/json"})

        t = httpx.MockTransport(_handler)
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)

        _, thread_id = await agent.run("laptop under 70000")
        await agent.confirm_and_continue(thread_id, confirmed=True)
        await agent.resume_after_approval(thread_id, approval_id="appr_idem")

        assert len(captured_requests) == 2
        # Both calls must use the same idempotency_key
        idem_first = captured_requests[0].get("idempotency_key")
        idem_second = captured_requests[1].get("idempotency_key")
        assert idem_first is not None
        assert idem_first == idem_second, (
            f"idempotency_key changed: {idem_first!r} → {idem_second!r}"
        )


# ---------------------------------------------------------------------------
# Fail-closed: timeout
# ---------------------------------------------------------------------------


class TestFailClosed:
    @pytest.mark.asyncio
    async def test_gateway_timeout_returns_error_not_success(self):
        """Timeout must never be treated as a successful payment."""
        call_count = [0]

        def _handler(req: httpx.Request) -> httpx.Response:
            call_count[0] += 1
            if req.url.path == "/auth/token":
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            raise httpx.ReadTimeout("timed out", request=req)

        t = httpx.MockTransport(_handler)
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, thread_id = await agent.run("laptop under 70000")
        final = await agent.confirm_and_continue(thread_id, confirmed=True)
        assert "❌" in final or "error" in final.lower()
        # Must not contain any hint of success
        assert "✅" not in final
        assert "txn_" not in final


# ---------------------------------------------------------------------------
# LLM isolation — trusted fields must not originate from LLM
# ---------------------------------------------------------------------------


class TestLLMIsolation:
    @pytest.mark.asyncio
    async def test_llm_cannot_inject_approval_id(self):
        """
        Even if the LLM response contains an approval_id field, it must
        not appear in state as the authoritative approval_id (which must
        only come from the gateway response).
        """
        # LLM injects a fake approval_id in its extraction JSON.
        payload = {
            "budget_inr": 70000,
            "requirements": ["16gb ram"],
            "category": "laptop",
            "approval_id": "INJECTED_FAKE_APPROVAL",  # must be ignored
        }
        mock_llm = MagicMock()
        mock_llm.invoke = MagicMock(return_value=AIMessage(content=json.dumps(payload)))

        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("ALLOW", executed=True, transaction_id="txn_ok"))
            .build()
        )
        client = _make_client(t)
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=mock_llm)
        _, thread_id = await agent.run("laptop under 70000")
        final = await agent.confirm_and_continue(thread_id, confirmed=True)
        assert "INJECTED_FAKE_APPROVAL" not in final


# ---------------------------------------------------------------------------
# Regression tests for fixes applied 2026-12-03
# ---------------------------------------------------------------------------


class TestApprovalResumeTransition:
    """Issue 1 — Approval resume must re-run prepare_payment so the
    GatewayRequest is rebuilt with the correct approval_id."""

    @pytest.mark.asyncio
    async def test_resume_sends_approval_id_in_gateway_request(self):
        """The second gateway call must include the approval_id field."""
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
                            _make_gw_resp("REQUIRE_APPROVAL", executed=False, approval_id="appr_trans")
                        ).encode(),
                        headers={"content-type": "application/json"},
                    )
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_gw_resp("ALLOW", executed=True, transaction_id="txn_trans")
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            if "/approvals/" in req.url.path:
                first = captured[0]
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_approval_resp(
                            approval_id="appr_trans",
                            status="GRANTED",
                            idempotency_key=first["idempotency_key"],
                            request_id=first["request_id"],
                            amount_minor=first["parameters"]["amount_minor"],
                        )
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(404, content=b"{}", headers={"content-type": "application/json"})

        client = _make_client(httpx.MockTransport(_handler))
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)

        _, tid = await agent.run("laptop under 70000")
        await agent.confirm_and_continue(tid, confirmed=True)
        final = await agent.resume_after_approval(tid, approval_id="appr_trans")

        assert len(captured) == 2, f"Expected 2 gateway calls, got {len(captured)}"
        # First call must NOT have approval_id (initial payment attempt)
        assert captured[0].get("approval_id") is None
        # Second call MUST carry the approval_id
        assert captured[1].get("approval_id") == "appr_trans", (
            f"Second gateway call missing approval_id: {captured[1]}"
        )
        assert "✅" in final
        assert "txn_trans" in final


class TestApprovalVerification:
    """Issue 2 — resume_after_approval must verify approval status before execution."""

    @pytest.mark.asyncio
    async def test_rejected_approval_fails_closed(self):
        """REJECTED approval must not trigger payment execution."""
        called_gateway = []

        def _handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/auth/token":
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/gateway/execute":
                called_gateway.append(req.url.path)
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_gw_resp("REQUIRE_APPROVAL", executed=False, approval_id="appr_rej")
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            if "/approvals/" in req.url.path:
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_approval_resp(approval_id="appr_rej", status="REJECTED")
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(404, content=b"{}", headers={"content-type": "application/json"})

        client = _make_client(httpx.MockTransport(_handler))
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)

        _, tid = await agent.run("laptop under 70000")
        await agent.confirm_and_continue(tid, confirmed=True)
        # The gateway was called once (REQUIRE_APPROVAL). Now try to resume with rejected approval.
        gw_calls_before = len(called_gateway)
        result = await agent.resume_after_approval(tid, approval_id="appr_rej")

        # Must fail with an error message; must not make a second gateway call.
        assert "❌" in result
        assert "REJECTED" in result or "not GRANTED" in result.lower() or "not granted" in result.lower()
        assert len(called_gateway) == gw_calls_before, (
            "Gateway must not be called when approval is REJECTED"
        )

    @pytest.mark.asyncio
    async def test_expired_approval_fails_closed(self):
        """EXPIRED approval must not trigger payment execution."""
        called_gateway = []

        def _handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/auth/token":
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/gateway/execute":
                called_gateway.append(1)
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_gw_resp("REQUIRE_APPROVAL", executed=False, approval_id="appr_exp")
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            if "/approvals/" in req.url.path:
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_approval_resp(approval_id="appr_exp", status="EXPIRED")
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(404, content=b"{}", headers={"content-type": "application/json"})

        client = _make_client(httpx.MockTransport(_handler))
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)

        _, tid = await agent.run("laptop under 70000")
        await agent.confirm_and_continue(tid, confirmed=True)
        gw_before = len(called_gateway)
        result = await agent.resume_after_approval(tid, approval_id="appr_exp")

        assert "❌" in result
        assert len(called_gateway) == gw_before

    @pytest.mark.asyncio
    async def test_mismatched_approval_id_fails_closed(self):
        """Supplying an approval_id that doesn't match what is stored in state fails closed."""
        def _handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/auth/token":
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/gateway/execute":
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_gw_resp("REQUIRE_APPROVAL", executed=False, approval_id="appr_real")
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(404, content=b"{}", headers={"content-type": "application/json"})

        client = _make_client(httpx.MockTransport(_handler))
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)

        _, tid = await agent.run("laptop under 70000")
        await agent.confirm_and_continue(tid, confirmed=True)
        # State has approval_id="appr_real"; caller supplies a different one.
        result = await agent.resume_after_approval(tid, approval_id="appr_WRONG")
        assert "❌" in result
        assert "mismatch" in result.lower()

    @pytest.mark.asyncio
    async def test_get_approval_sdk_error_fails_closed(self):
        """If get_approval() raises, resume must fail closed without executing payment."""
        called_gateway = []

        def _handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/auth/token":
                return httpx.Response(
                    200,
                    content=json.dumps(_make_token_resp()).encode(),
                    headers={"content-type": "application/json"},
                )
            if req.url.path == "/gateway/execute":
                called_gateway.append(1)
                return httpx.Response(
                    200,
                    content=json.dumps(
                        _make_gw_resp("REQUIRE_APPROVAL", executed=False, approval_id="appr_sdk_err")
                    ).encode(),
                    headers={"content-type": "application/json"},
                )
            if "/approvals/" in req.url.path:
                # Simulate backend unavailable
                return httpx.Response(
                    503,
                    content=json.dumps({"error": "unavailable"}).encode(),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(404, content=b"{}", headers={"content-type": "application/json"})

        client = _make_client(httpx.MockTransport(_handler))
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)

        _, tid = await agent.run("laptop under 70000")
        await agent.confirm_and_continue(tid, confirmed=True)
        gw_before = len(called_gateway)
        result = await agent.resume_after_approval(tid, approval_id="appr_sdk_err")

        assert "❌" in result
        assert len(called_gateway) == gw_before, "Payment must not execute when approval check fails"


class TestPaymentSuccessValidation:
    """Issue 3 — ALLOW with executed=False or missing transaction_id must not report success."""

    @pytest.mark.asyncio
    async def test_allow_with_executed_false_is_not_success(self):
        """ALLOW + executed=False must report uncertain state, not success."""
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("ALLOW", executed=False, transaction_id=None))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, tid = await agent.run("laptop under 70000")
        final = await agent.confirm_and_continue(tid, confirmed=True)

        assert "✅" not in final, "Must not claim success when executed=False"
        assert "❌" in final
        assert "uncertain" in final.lower() or "did not complete" in final.lower()

    @pytest.mark.asyncio
    async def test_allow_with_missing_transaction_id_is_not_success(self):
        """ALLOW + executed=True but transaction_id absent must not report success."""
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            # No transaction_id in response
            .add(200, _make_gw_resp("ALLOW", executed=True, transaction_id=None))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, tid = await agent.run("laptop under 70000")
        final = await agent.confirm_and_continue(tid, confirmed=True)

        assert "✅" not in final, "Must not claim success when transaction_id is absent"
        assert "❌" in final

    @pytest.mark.asyncio
    async def test_allow_with_executed_true_and_txn_id_is_success(self):
        """Canonical success: ALLOW + executed=True + transaction_id present."""
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("ALLOW", executed=True, transaction_id="txn_valid"))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, tid = await agent.run("laptop under 70000")
        final = await agent.confirm_and_continue(tid, confirmed=True)

        assert "✅" in final
        assert "txn_valid" in final


class TestCategoryPropagation:
    """Issue 4 — LLM-extracted category must reach catalogue search directly."""

    @pytest.mark.asyncio
    async def test_extracted_category_stored_in_state(self):
        """When LLM returns category='laptop', the search node must use it."""
        searched_categories: list[str | None] = []

        # Patch the name as imported in agent_demo.agent (not in catalogue module directly).
        import agent_demo.agent as agent_mod
        original = agent_mod.search_products

        def _capturing_search(catalogue, *, category=None, **kwargs):
            searched_categories.append(category)
            return original(catalogue, category=category, **kwargs)

        agent_mod.search_products = _capturing_search

        try:
            t = _MockTransportBuilder().build()
            client = _make_client(t)
            # LLM explicitly returns category='laptop'
            llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"], category="laptop")
            agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
            await agent.run("I need a laptop under 70000")
        finally:
            agent_mod.search_products = original

        assert len(searched_categories) > 0
        assert searched_categories[0] == "laptop", (
            f"Expected category='laptop' passed to search, got {searched_categories[0]!r}"
        )

    @pytest.mark.asyncio
    async def test_null_category_from_llm_does_not_error(self):
        """When LLM returns category=null, search must still run (no category filter)."""
        t = _MockTransportBuilder().build()
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=["16gb ram"], category=None)
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        result, _ = await agent.run("I need something under 70000")
        # Should reach confirmation (not an error from missing category)
        assert "__AWAITING_CONFIRMATION__" in result or "confirm" in result.lower()


class TestConfirmationSafeguards:
    """Issue 5 — Confirmation must be blocked after terminal states and duplicates."""

    @pytest.mark.asyncio
    async def test_duplicate_confirmation_is_rejected(self):
        """Calling confirm_and_continue twice on the same thread must fail the second time."""
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("ALLOW", executed=True, transaction_id="txn_dup"))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, tid = await agent.run("laptop under 70000")

        first = await agent.confirm_and_continue(tid, confirmed=True)
        assert "✅" in first  # first confirmation works

        second = await agent.confirm_and_continue(tid, confirmed=True)
        assert "❌" in second, "Second confirmation must be rejected"
        assert "already" in second.lower() or "duplicate" in second.lower()

    @pytest.mark.asyncio
    async def test_confirmation_after_deny_is_rejected(self):
        """Calling confirm_and_continue after a DENY decision must be blocked."""
        t = (
            _MockTransportBuilder()
            .add(200, _make_token_resp())
            .add(200, _make_gw_resp("DENY", executed=False))
            .build()
        )
        client = _make_client(t)
        llm = _make_llm_mock(budget_inr=70000, requirements=[])
        agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=llm)
        _, tid = await agent.run("laptop under 70000")

        # First confirmation proceeds → DENY
        first = await agent.confirm_and_continue(tid, confirmed=True)
        assert "🚫" in first or "denied" in first.lower()

        # Second call must be rejected
        second = await agent.confirm_and_continue(tid, confirmed=True)
        assert "❌" in second
        assert "denied" in second.lower() or "already" in second.lower()
