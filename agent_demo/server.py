"""FastAPI runner service for the Procurement Agent (agent_demo).

Exposes a thin HTTP wrapper around the existing LangGraph ProcurementAgent and
AgentGuard Python SDK so the React dashboard can drive the 15-step purchasing
workflow without duplicating agent logic or bypassing the runtime gateway.

Environment variables:
  AGENTGUARD_BASE_URL   (default http://localhost:8000)
  AGENTGUARD_AGENT_ID   (registered agent ID)
  AGENTGUARD_API_KEY    (agent API key; never exposed to the browser)
  GROQ_API_KEY          (Groq LLM key; never exposed to the browser)
  CORS_ORIGINS          (comma-separated; default http://localhost:5173,http://localhost:3000)
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from agent_demo.agent import ProcurementAgent
from sdk import AgentGuardConfig, AsyncAgentGuard

load_dotenv()

_agent_instance: ProcurementAgent | None = None
_sdk_client: AsyncAgentGuard | None = None


def _cors_origins() -> list[str]:
    raw = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://localhost:3000")
    return [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]


def _get_agent() -> ProcurementAgent:
    global _agent_instance, _sdk_client
    cfg = AgentGuardConfig.from_env()
    if not cfg.agent_id or not cfg.api_key:
        raise HTTPException(
            status_code=503,
            detail=(
                "Procurement Agent credentials are not configured. "
                "Set AGENTGUARD_AGENT_ID and AGENTGUARD_API_KEY in .env."
            ),
        )
    if _agent_instance is None:
        _sdk_client = AsyncAgentGuard(cfg)
        try:
            _agent_instance = ProcurementAgent(client=_sdk_client, agent_id=cfg.agent_id)
        except EnvironmentError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _agent_instance


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    yield
    if _sdk_client is not None:
        await _sdk_client.aclose()


app = FastAPI(title="AgentGuard Procurement Agent Service", version="0.1.0", lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    allow_credentials=False,
)


class RunRequest(BaseModel):
    user_request: str = Field(min_length=1, max_length=1000)
    thread_id: str | None = None


class ConfirmRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    confirmed: bool


class ResumeRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    approval_id: str = Field(min_length=1)


def _snapshot(agent: ProcurementAgent, thread_id: str, message: str) -> dict[str, Any]:
    """Return non-sensitive workflow state for UI rendering."""
    config = {"configurable": {"thread_id": thread_id}}
    state = agent._graph.get_state(config)
    vals = state.values if state and state.values else {}
    status = "completed"
    if message.startswith("__AWAITING_CONFIRMATION__"):
        status = "awaiting_confirmation"
    elif vals.get("workflow_cancelled"):
        status = "cancelled"
    elif vals.get("gateway_decision") == "REQUIRE_APPROVAL":
        status = "awaiting_approval"
    elif vals.get("gateway_decision") == "DENY":
        status = "denied"
    elif vals.get("error"):
        status = "error"

    return {
        "thread_id": thread_id,
        "status": status,
        "message": message.replace("__AWAITING_CONFIRMATION__\n", ""),
        "budget_minor": vals.get("budget_minor"),
        "requirements": vals.get("requirements", []),
        "category": vals.get("category"),
        "selected_product": vals.get("selected_product"),
        "ranked_products": vals.get("ranked_products", [])[:5],
        "request_id": vals.get("request_id"),
        "idempotency_key": vals.get("idempotency_key"),
        "gateway_decision": vals.get("gateway_decision"),
        "gateway_executed": vals.get("gateway_executed", False),
        "approval_id": vals.get("approval_id"),
        "transaction_id": vals.get("transaction_id"),
        "error": vals.get("error"),
    }


@app.get("/agent/health")
def agent_health() -> dict[str, Any]:
    cfg = AgentGuardConfig.from_env()
    return {
        "status": "ok",
        "gateway_base_url": cfg.base_url,
        "agent_configured": bool(cfg.agent_id and cfg.api_key),
        "agent_id": cfg.agent_id or None,
        "groq_configured": bool(os.getenv("GROQ_API_KEY")),
    }


@app.post("/agent/run")
async def run_agent(body: RunRequest) -> dict[str, Any]:
    agent = _get_agent()
    message, thread_id = await agent.run(body.user_request, thread_id=body.thread_id)
    return _snapshot(agent, thread_id, message)


@app.post("/agent/confirm")
async def confirm_purchase(body: ConfirmRequest) -> dict[str, Any]:
    agent = _get_agent()
    message = await agent.confirm_and_continue(body.thread_id, confirmed=body.confirmed)
    return _snapshot(agent, body.thread_id, message)


@app.post("/agent/resume")
async def resume_after_approval(body: ResumeRequest) -> dict[str, Any]:
    agent = _get_agent()
    message = await agent.resume_after_approval(body.thread_id, approval_id=body.approval_id)
    return _snapshot(agent, body.thread_id, message)
