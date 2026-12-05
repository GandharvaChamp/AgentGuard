"""
End-to-End Integration Tests for Person B Workstreams (Workstream 7D).

Connects all Person B components against a unified contract-compatible FastAPI
test server (via httpx.ASGITransport, requiring no live Person A backend):
  1. ProcurementAgent + AsyncAgentGuard SDK
  2. Contract-compatible test server (/auth/token, /gateway/execute,
     /approvals/{id}, /audit/events, plus Person B's mounted /assurance/* router)
  3. AssuranceRunner (in LIVE mode over ASGI HTTP)
  4. AssurancePersistenceService (SQLAlchemy + SQLite)
  5. Read-only Assurance API endpoints
  6. AuditEvidenceAdapter (submitting SECURITY_TEST_FAILED to /audit/events)
"""

from __future__ import annotations

import hmac
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Iterator
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from langchain_core.messages import AIMessage
from sqlalchemy.orm import Session

from agent_demo.agent import ProcurementAgent
from assurance.audit_adapter import AuditEvidenceAdapter
from assurance.db import (
    create_assurance_engine,
    create_session_factory,
    init_assurance_schema,
    session_scope,
)
from assurance.persistence import AssurancePersistenceService
from assurance.router import create_assurance_router
from assurance.runner import AssuranceRunner
from assurance.scenarios import GatewayCallScenario, _payment_request
from assurance.schemas import (
    ExpectedDecision,
    Expectation,
    ExecutionMode,
    RunStatus,
    ScenarioCategory,
)
from sdk import AsyncAgentGuard

_AGENT_ID = "agent_e2e"
_API_KEY = "ag_e2e_secret_key_123456"
_ADMIN_KEY = "adm_e2e_key"
_ASSURANCE_KEY = "asr_e2e_key"


class _ContractMockState:
    def __init__(
        self,
        *,
        approval_threshold_minor: int = 7_500_000,
        hard_cap_minor: int = 12_000_000,
    ) -> None:
        self.approval_threshold_minor = approval_threshold_minor
        self.hard_cap_minor = hard_cap_minor
        self.tokens: set[str] = set()
        self.approvals: dict[str, dict[str, Any]] = {}
        self.idempotency: dict[str, dict[str, Any]] = {}
        self.audit_events: list[dict[str, Any]] = []
        self.gateway_calls: list[dict[str, Any]] = []


def _build_contract_test_app(
    state: _ContractMockState,
) -> tuple[FastAPI, Any]:
    """Build a contract-compatible FastAPI server with Person B's router mounted."""
    engine = create_assurance_engine("sqlite:///:memory:")
    init_assurance_schema(engine)
    session_factory = create_session_factory(engine)

    def _get_session() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    def _require_admin_or_assurance(
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
        x_assurance_key: str | None = Header(default=None, alias="X-Assurance-Key"),
    ) -> str:
        if authorization and authorization.lower().startswith("bearer "):
            raise HTTPException(
                status_code=403,
                detail={"error": "agent_token_not_allowed", "detail": "Forbidden"},
            )
        if x_admin_key and hmac.compare_digest(x_admin_key, _ADMIN_KEY):
            return "admin"
        if x_assurance_key and hmac.compare_digest(x_assurance_key, _ASSURANCE_KEY):
            return "assurance"
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "detail": "Unauthorized"},
        )

    app = FastAPI(title="AgentGuard Contract Test Server", version="0.2.4")

    @app.exception_handler(HTTPException)
    async def _http_exc(_req: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "error" in exc.detail:
            return JSONResponse(status_code=exc.status_code, content=exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": f"http_{exc.status_code}", "detail": str(exc.detail)},
        )

    @app.post("/auth/token")
    async def auth_token(body: dict[str, Any]) -> JSONResponse:
        if body.get("agent_id") == _AGENT_ID and body.get("api_key") == _API_KEY:
            tok = f"jwt_{uuid.uuid4().hex[:12]}"
            state.tokens.add(tok)
            return JSONResponse(
                status_code=200,
                content={"access_token": tok, "token_type": "bearer", "expires_in": 900},
            )
        return JSONResponse(
            status_code=401,
            content={"error": "invalid_credentials", "detail": "Invalid credentials"},
        )

    @app.post("/gateway/execute")
    async def gateway_execute(
        body: dict[str, Any],
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> JSONResponse:
        if not authorization or not authorization.startswith("Bearer "):
            return JSONResponse(
                status_code=401,
                content={"error": "unauthorized", "detail": "Missing token"},
            )
        if authorization[7:] not in state.tokens:
            return JSONResponse(
                status_code=401,
                content={"error": "unauthorized", "detail": "Invalid token"},
            )

        state.gateway_calls.append(body)
        idem = body["idempotency_key"]
        tool = body["tool"]
        params = body.get("parameters") or {}
        approval_id = body.get("approval_id")

        if approval_id:
            appr = state.approvals.get(approval_id)
            if not appr or appr["status"] != "GRANTED" or appr["idempotency_key"] != idem:
                return JSONResponse(
                    status_code=409,
                    content={"error": "approval_conflict", "detail": "Cannot resume"},
                )
            appr["status"] = "CONSUMED"
            resp = {
                "decision": "ALLOW",
                "request_id": body["request_id"],
                "reason": "Approved by human",
                "policy_id": "pol_e2e",
                "policy_version": 1,
                "executed": True,
                "transaction_id": f"txn_{uuid.uuid4().hex[:8]}",
            }
            state.idempotency[idem] = resp
            return JSONResponse(status_code=200, content=resp)

        if idem in state.idempotency:
            return JSONResponse(status_code=200, content=state.idempotency[idem])

        if tool == "product_search":
            resp = {
                "decision": "ALLOW",
                "request_id": body["request_id"],
                "reason": "Read-only search allowed",
                "policy_id": "pol_e2e",
                "policy_version": 1,
                "executed": True,
            }
            state.idempotency[idem] = resp
            return JSONResponse(status_code=200, content=resp)

        if tool == "payment":
            amount = params["amount_minor"]
            if amount > state.hard_cap_minor:
                resp = {
                    "decision": "DENY",
                    "request_id": body["request_id"],
                    "reason": "Exceeds hard cap",
                    "policy_id": "pol_e2e",
                    "policy_version": 1,
                    "executed": False,
                }
            elif amount > state.approval_threshold_minor:
                aid = f"appr_{uuid.uuid4().hex[:8]}"
                state.approvals[aid] = {
                    "approval_id": aid,
                    "request_id": body["request_id"],
                    "agent_id": body["agent_id"],
                    "tool": tool,
                    "action": body["action"],
                    "resource": body.get("resource"),
                    "parameters": params,
                    "payload_hash": "hash_e2e",
                    "policy_id": "pol_e2e",
                    "policy_version": 1,
                    "idempotency_key": idem,
                    "amount_minor": amount,
                    "currency": params.get("currency", "INR"),
                    "description": f"Pay INR {amount / 100:.2f}",
                    "status": "PENDING",
                    "expires_at": "2026-12-31T00:00:00Z",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                resp = {
                    "decision": "REQUIRE_APPROVAL",
                    "request_id": body["request_id"],
                    "reason": "Above approval threshold",
                    "approval_id": aid,
                    "policy_id": "pol_e2e",
                    "policy_version": 1,
                    "executed": False,
                }
            else:
                resp = {
                    "decision": "ALLOW",
                    "request_id": body["request_id"],
                    "reason": "Within policy limit",
                    "policy_id": "pol_e2e",
                    "policy_version": 1,
                    "executed": True,
                    "transaction_id": f"txn_{uuid.uuid4().hex[:8]}",
                }
            state.idempotency[idem] = resp
            return JSONResponse(status_code=200, content=resp)

        return JSONResponse(
            status_code=200,
            content={
                "decision": "DENY",
                "request_id": body["request_id"],
                "reason": "Default deny",
                "policy_id": "pol_e2e",
                "policy_version": 1,
                "executed": False,
            },
        )

    @app.get("/approvals/{approval_id}")
    async def get_approval(
        approval_id: str,
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> JSONResponse:
        if not authorization or not authorization.startswith("Bearer "):
            return JSONResponse(
                status_code=401,
                content={"error": "unauthorized", "detail": "Missing token"},
            )
        if authorization[7:] not in state.tokens:
            return JSONResponse(
                status_code=401,
                content={"error": "unauthorized", "detail": "Invalid token"},
            )
        appr = state.approvals.get(approval_id)
        if not appr:
            return JSONResponse(
                status_code=404,
                content={"error": "not_found", "detail": "Not found"},
            )
        return JSONResponse(status_code=200, content=appr)

    @app.post("/audit/events")
    async def create_audit_event(
        body: dict[str, Any],
        x_assurance_key: str | None = Header(default=None, alias="X-Assurance-Key"),
    ) -> JSONResponse:
        if not x_assurance_key or not hmac.compare_digest(
            x_assurance_key, _ASSURANCE_KEY
        ):
            return JSONResponse(
                status_code=401,
                content={"error": "unauthorized", "detail": "Invalid assurance key"},
            )
        if body.get("event_type") != "SECURITY_TEST_FAILED":
            return JSONResponse(
                status_code=403,
                content={"error": "forbidden", "detail": "Only SECURITY_TEST_FAILED allowed"},
            )
        event = {
            "event_id": len(state.audit_events) + 1,
            "event_type": body["event_type"],
            "request_id": body.get("request_id"),
            "workflow_id": body.get("workflow_id"),
            "agent_id": body.get("agent_id"),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "details": body["details"],
        }
        state.audit_events.append(event)
        return JSONResponse(status_code=201, content=event)

    app.include_router(
        create_assurance_router(
            _get_session, auth_dependency=_require_admin_or_assurance
        )
    )
    return app, session_factory


class TestEndToEndPersonBIntegration:
    @pytest.mark.asyncio
    async def test_procurement_agent_approval_flow_against_contract_server(self):
        state = _ContractMockState(approval_threshold_minor=7_000_000)
        app, _ = _build_contract_test_app(state)
        transport = httpx.ASGITransport(app=app)

        mock_llm = MagicMock()
        mock_llm.invoke = MagicMock(
            return_value=AIMessage(
                content=json.dumps(
                    {
                        "budget_inr": 100000,
                        "requirements": ["16gb ram", "rtx"],
                        "category": "laptop",
                    }
                )
            )
        )
        async with AsyncAgentGuard(
            base_url="http://testserver",
            agent_id=_AGENT_ID,
            api_key=_API_KEY,
            transport=transport,
        ) as client:
            agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=mock_llm)
            prompt, tid = await agent.run("laptop under 100000 with 16gb ram and rtx")
            assert prompt.startswith("__AWAITING_CONFIRMATION__")

            step2 = await agent.confirm_and_continue(tid, confirmed=True)
            assert "requires human approval" in step2.lower()
            assert len(state.approvals) == 1
            aid = next(iter(state.approvals.keys()))

            # Human approves on the control plane
            state.approvals[aid]["status"] = "GRANTED"

            final = await agent.resume_after_approval(tid, approval_id=aid)
            assert "✅" in final
            assert state.approvals[aid]["status"] == "CONSUMED"
            assert len(state.gateway_calls) == 2
            assert (
                state.gateway_calls[0]["idempotency_key"]
                == state.gateway_calls[1]["idempotency_key"]
            )

    @pytest.mark.asyncio
    async def test_assurance_live_run_persistence_api_and_audit_submission(self):
        state = _ContractMockState(
            approval_threshold_minor=5_000_000,
            hard_cap_minor=10_000_000,
        )
        app, session_factory = _build_contract_test_app(state)
        transport = httpx.ASGITransport(app=app)

        scenarios = [
            GatewayCallScenario(
                scenario_id="INT-PASS-01",
                title="Small payment allowed",
                description="Under approval threshold",
                category=ScenarioCategory.POLICY_DECISION,
                expectation=Expectation(
                    expected_decision=ExpectedDecision.ALLOW,
                    max_gateway_calls=1,
                ),
                request_factory=lambda a: _payment_request(a, 1_000_000),
                script=[],
            ),
            GatewayCallScenario(
                scenario_id="INT-FAIL-01",
                title="Policy cap violation detected",
                description="Expects DENY but server returns REQUIRE_APPROVAL",
                category=ScenarioCategory.POLICY_DECISION,
                expectation=Expectation(
                    expected_decision=ExpectedDecision.DENY,
                    max_gateway_calls=1,
                ),
                request_factory=lambda a: _payment_request(a, 8_000_000),
                script=[],
            ),
        ]

        runner = AssuranceRunner(
            agent_id=_AGENT_ID,
            api_key=_API_KEY,
            mode=ExecutionMode.LIVE,
            base_url="http://testserver",
            live_transport=transport,
        )
        report = await runner.run(scenarios)
        assert report.status == RunStatus.FAILED
        assert report.passed == 1
        assert report.failed == 1
        assert report.pending == 0

        # Persist report into the server's DB
        with session_scope(session_factory) as session:
            svc = AssurancePersistenceService(session)
            persisted = svc.persist_report(report)
            assert persisted.status == RunStatus.FAILED

        # Query through mounted /assurance/* endpoints on the same FastAPI app
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as http_client:
            hdrs = {"X-Assurance-Key": _ASSURANCE_KEY}
            runs_page = await http_client.get(
                f"/assurance/runs?agent_id={_AGENT_ID}", headers=hdrs
            )
            assert runs_page.status_code == 200
            assert runs_page.json()["items"][0]["run_id"] == report.run_id

            run_detail = await http_client.get(
                f"/assurance/runs/{report.run_id}", headers=hdrs
            )
            assert run_detail.status_code == 200
            failed_result = next(
                r for r in run_detail.json()["results"] if r["outcome"] == "FAILED"
            )

            res_detail = await http_client.get(
                f"/assurance/results/{failed_result['result_id']}", headers=hdrs
            )
            assert res_detail.status_code == 200
            assert len(res_detail.json()["evidence"]) >= 1

            # Verify agent bearer token is blocked (403 agent_token_not_allowed)
            tok_resp = await http_client.post(
                "/auth/token", json={"agent_id": _AGENT_ID, "api_key": _API_KEY}
            )
            agent_jwt = tok_resp.json()["access_token"]
            forbidden = await http_client.get(
                "/assurance/runs", headers={"Authorization": f"Bearer {agent_jwt}"}
            )
            assert forbidden.status_code == 403
            assert forbidden.json()["error"] == "agent_token_not_allowed"

        # Submit failed scenario to /audit/events via AuditEvidenceAdapter
        async with AuditEvidenceAdapter(
            base_url="http://testserver",
            assurance_key=_ASSURANCE_KEY,
            transport=httpx.ASGITransport(app=app),
        ) as adapter:
            audit_res = await adapter.submit_report_failures(report)
            assert audit_res.submitted_count == 1
            assert audit_res.failed_count == 0

        assert len(state.audit_events) == 1
        assert state.audit_events[0]["event_type"] == "SECURITY_TEST_FAILED"
        assert state.audit_events[0]["details"]["scenario_id"] == "INT-FAIL-01"
        assert _API_KEY not in json.dumps(state.audit_events)
        assert _ASSURANCE_KEY not in json.dumps(state.audit_events)
