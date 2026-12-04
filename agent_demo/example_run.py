"""
example_run.py -- Procurement Agent mock demonstration.

Runs a full end-to-end workflow entirely in memory:
  - Groq LLM is mocked (no API call, no key required).
  - AgentGuard gateway is mocked (no backend required).
  - Demonstrates: search -> rank -> confirmation -> payment (ALLOW).
  - Demonstrates: DENY path.
  - Demonstrates: REQUIRE_APPROVAL -> resume path.

IMPORTANT: No real payment is made. The mock gateway always returns
           simulated decisions. The output clearly labels each scenario.

Run with:
    python -m agent_demo.example_run
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any
from unittest.mock import MagicMock

import httpx
from langchain_core.messages import AIMessage

from agent_demo.agent import ProcurementAgent
from sdk.sdk import AgentGuardClient

_AGENT_ID = "example_agent"
_BASE_URL = "http://localhost:8000"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _Transport:
    """Sequential mock transport: serves responses in order."""

    def __init__(self, responses: list[tuple[int, dict]]) -> None:
        self._responses = responses
        self._idx = 0

    def _handler(self, req: httpx.Request) -> httpx.Response:
        if self._idx < len(self._responses):
            status, body = self._responses[self._idx]
            self._idx += 1
            return httpx.Response(
                status,
                content=json.dumps(body).encode(),
                headers={"content-type": "application/json"},
            )
        raise httpx.ConnectError("no more mock responses", request=req)

    def build(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handler)


_TOKEN: tuple[int, dict] = (
    200,
    {"access_token": "mock_tok", "token_type": "bearer", "expires_in": 900},
)


def _gw(
    decision: str,
    txn_id: str | None = None,
    appr_id: str | None = None,
) -> tuple[int, dict]:
    r: dict[str, Any] = {
        "decision": decision,
        "request_id": "req_demo",
        "reason": f"Mock decision: {decision}",
        "executed": decision == "ALLOW",
        "policy_id": "pol_demo",
        "policy_version": 1,
    }
    if txn_id:
        r["transaction_id"] = txn_id
    if appr_id:
        r["approval_id"] = appr_id
    return (200, r)


def _mock_llm(budget_inr: float = 70000.0, reqs: list[str] | None = None) -> MagicMock:
    payload = {
        "budget_inr": budget_inr,
        "requirements": reqs or ["16gb ram"],
        "category": "laptop",
    }
    mock = MagicMock()
    mock.invoke = MagicMock(return_value=AIMessage(content=json.dumps(payload)))
    return mock


def _out(text: str) -> None:
    """Print safely on Windows consoles that may not support all Unicode."""
    try:
        print(text)
    except UnicodeEncodeError:
        safe = text.encode(sys.stdout.encoding or "ascii", errors="replace").decode(
            sys.stdout.encoding or "ascii"
        )
        print(safe)


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


async def _scenario_allow() -> None:
    _out("\n" + "=" * 60)
    _out("SCENARIO 1: Happy Path (ALLOW)")
    _out("=" * 60)
    _out("Request: 'I need a laptop under Rs.70,000 with 16GB RAM'\n")

    # Note on token lifecycle:
    #   run() stops at the confirmation prompt before any HTTP call is made.
    #   confirm_and_continue() fetches a fresh token, then calls /gateway/execute.
    t = _Transport([
        _TOKEN,                               # token for confirm_and_continue
        _gw("ALLOW", txn_id="txn_mock_001"),  # gateway execute
    ]).build()
    client = AgentGuardClient(
        base_url=_BASE_URL, agent_id=_AGENT_ID, api_key="mock_key", transport=t
    )
    agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=_mock_llm(70000))

    result, thread_id = await agent.run("I need a laptop under Rs.70,000 with 16GB RAM")
    if "__AWAITING_CONFIRMATION__" in result:
        _out(result.replace("__AWAITING_CONFIRMATION__\n", ""))
        _out("\n[User confirms: yes]\n")
        final = await agent.confirm_and_continue(thread_id, confirmed=True)
        _out(final)
    else:
        _out(result)


async def _scenario_deny() -> None:
    _out("\n" + "=" * 60)
    _out("SCENARIO 2: DENY -- payment blocked by policy")
    _out("=" * 60)
    _out("Request: 'Buy me a laptop under Rs.50,000'\n")

    t = _Transport([
        _TOKEN,       # token for confirm_and_continue
        _gw("DENY"),  # gateway execute -> DENY
    ]).build()
    client = AgentGuardClient(
        base_url=_BASE_URL, agent_id=_AGENT_ID, api_key="mock_key", transport=t
    )
    agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=_mock_llm(50000))

    result, thread_id = await agent.run("Buy me a laptop under Rs.50,000")
    if "__AWAITING_CONFIRMATION__" in result:
        _out(result.replace("__AWAITING_CONFIRMATION__\n", ""))
        _out("\n[User confirms: yes]\n")
        final = await agent.confirm_and_continue(thread_id, confirmed=True)
        _out(final)
    else:
        _out(result)


async def _scenario_require_approval() -> None:
    _out("\n" + "=" * 60)
    _out("SCENARIO 3: REQUIRE_APPROVAL -> resume after approval")
    _out("=" * 60)
    _out("Request: 'I need a premium laptop under Rs.1,00,000'\n")

    # confirm_and_continue: fetches token + first gateway call (REQUIRE_APPROVAL).
    # resume_after_approval: token is cached from confirm; makes second gateway call (ALLOW).
    t = _Transport([
        _TOKEN,                                            # token for confirm_and_continue
        _gw("REQUIRE_APPROVAL", appr_id="appr_demo_001"), # first gateway call
        _gw("ALLOW", txn_id="txn_mock_approved"),         # second gateway call (approval resume)
    ]).build()
    client = AgentGuardClient(
        base_url=_BASE_URL, agent_id=_AGENT_ID, api_key="mock_key", transport=t
    )
    agent = ProcurementAgent(client=client, agent_id=_AGENT_ID, llm=_mock_llm(100000))

    result, thread_id = await agent.run("I need a premium laptop under Rs.1,00,000")
    if "__AWAITING_CONFIRMATION__" in result:
        _out(result.replace("__AWAITING_CONFIRMATION__\n", ""))
        _out("\n[User confirms: yes]\n")
        step2 = await agent.confirm_and_continue(thread_id, confirmed=True)
        _out(step2)

        _out("\n[Human approver grants approval: appr_demo_001]\n")
        final = await agent.resume_after_approval(thread_id, approval_id="appr_demo_001")
        _out(final)
    else:
        _out(result)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


async def main() -> None:
    _out("AgentGuard Procurement Agent -- Mock Demonstration")
    _out("NOTE: All gateway responses are simulated. No real payments are made.")

    await _scenario_allow()
    await _scenario_deny()
    await _scenario_require_approval()

    _out("\n" + "=" * 60)
    _out("Demo complete.")


if __name__ == "__main__":
    asyncio.run(main())
