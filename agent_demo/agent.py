"""
Procurement Agent — AgentGuard Module 1.

Implements a 15-step e-commerce purchasing workflow using LangGraph StateGraph.

LLM (Groq) is used ONLY for:
  - Extracting budget and requirements from free-text user input.
  - Formatting the final human-readable result.

The LLM does NOT:
  - Score, rank, or select products (deterministic Python logic does this).
  - Generate, receive, or modify: bearer tokens, approval_ids, transaction_ids,
    API keys, or any trusted gateway decision.
  - See raw catalogue descriptions or review data (potential prompt injection).
  - See any credential or payment credential.

Security boundaries enforced here:
  - Payment goes exclusively through sdk.gateway_execute() → /gateway/execute.
  - Explicit user confirmation is required before any payment request is built.
  - amount_minor is always an integer (paise); floats are rejected by the SDK.
  - Each payment request carries a unique idempotency_key.
  - The original idempotency_key is preserved during approval continuation.
  - DENY → workflow stops immediately; no retry.
  - REQUIRE_APPROVAL → workflow interrupts; resumes only after approval_id supplied.
  - Timeout / gateway error → workflow stops with an error; never treated as success.

Limitations (MVP):
  - Uses LangGraph's in-memory MemorySaver checkpointer.
    Agent state is LOST on process restart; for production use a persistent
    checkpointer (e.g. SqliteSaver or a database-backed implementation).

Contract reference: contracts/openapi.yaml v0.2.4
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Annotated, Any, Literal

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field
from typing_extensions import TypedDict

from agent_demo.catalogue import (
    Product,
    RankedProduct,
    load_catalogue,
    load_reviews,
    rank_products,
    search_products,
    select_best,
)
from sdk.sdk import (
    AgentGuardClient,
    AgentGuardError,
    GatewayRequest,
    GatewayResponse,
)

load_dotenv()

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# LLM — Groq
# ---------------------------------------------------------------------------
# API key is loaded from .env by load_dotenv(); it never enters graph state,
# log output, or LLM prompts.

_GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")


def _build_llm() -> ChatGroq:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise EnvironmentError(
            "GROQ_API_KEY is not set. Add it to .env or the environment."
        )
    # Key is passed directly; it will not appear in any log or state.
    return ChatGroq(model=_GROQ_MODEL, api_key=api_key, temperature=0)


# ---------------------------------------------------------------------------
# Graph state
# ---------------------------------------------------------------------------


class ProcurementState(TypedDict):
    """LangGraph state for the procurement workflow.

    Fields that must NEVER be set by the LLM:
      approval_id, transaction_id, gateway_decision, gateway_executed
    """

    # --- User inputs ---
    user_request: str
    budget_minor: int | None          # integer paise; None until extracted
    requirements: list[str]           # spec keywords extracted from request
    category: str | None              # product category extracted by LLM

    # --- Catalogue ---
    candidate_products: list[dict]    # serialised Product dicts (untrusted data removed)
    ranked_products: list[dict]       # serialised RankedProduct dicts
    selected_product: dict | None     # serialised Product dict

    # --- Confirmation ---
    user_confirmed: bool              # True only after explicit "yes"
    workflow_cancelled: bool          # True once the user declined; terminal

    # --- Payment ---
    request_id: str | None           # generated once; reused on continuation
    idempotency_key: str | None       # generated once; reused on continuation
    payment_request: dict | None      # serialised GatewayRequest dict

    # --- Gateway (all set from API response, never from LLM) ---
    gateway_decision: str | None      # ALLOW | DENY | REQUIRE_APPROVAL
    gateway_executed: bool
    approval_id: str | None           # from REQUIRE_APPROVAL response only
    transaction_id: str | None        # from ALLOW+payment response only

    # --- Result ---
    final_result: str | None
    error: str | None

    # --- LangGraph message history (unused by nodes; kept for LangGraph compatibility) ---
    messages: Annotated[list, add_messages]


def _initial_state(user_request: str) -> ProcurementState:
    return ProcurementState(
        user_request=user_request,
        budget_minor=None,
        requirements=[],
        category=None,
        candidate_products=[],
        ranked_products=[],
        selected_product=None,
        user_confirmed=False,
        workflow_cancelled=False,
        request_id=None,
        idempotency_key=None,
        payment_request=None,
        gateway_decision=None,
        gateway_executed=False,
        approval_id=None,
        transaction_id=None,
        final_result=None,
        error=None,
        messages=[],
    )


# ---------------------------------------------------------------------------
# Pydantic model for LLM extraction output
# ---------------------------------------------------------------------------


class RequirementsExtraction(BaseModel):
    """Structured output from the LLM requirements-extraction step."""

    budget_inr: float | None = None   # budget in full rupees (LLM works in rupees)
    requirements: list[str] = Field(default_factory=list)
    category: str | None = None


# ---------------------------------------------------------------------------
# Safe category handling
# ---------------------------------------------------------------------------

_ALLOWED_CATEGORY_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789-")
_MAX_CATEGORY_LEN = 40


def _sanitize_category(raw: str | None) -> str | None:
    """Normalise and validate an LLM-provided category.

    Accepts only a short lowercase slug of [a-z0-9-]. Anything else (empty,
    oversized, unexpected characters) is treated as 'no category' rather than
    being passed to the catalogue search unchecked.
    """
    if not raw:
        return None
    category = str(raw).strip().lower()
    if (
        not category
        or len(category) > _MAX_CATEGORY_LEN
        or not set(category) <= _ALLOWED_CATEGORY_CHARS
    ):
        return None
    return category


# ---------------------------------------------------------------------------
# Node implementations
# ---------------------------------------------------------------------------


class ProcurementAgent:
    """LangGraph-based Procurement Agent.

    Instantiate once per process; reuse for multiple runs.
    Each run is isolated by a unique thread_id in the config.
    """

    def __init__(
        self,
        client: AgentGuardClient,
        agent_id: str,
        llm: ChatGroq | None = None,
    ) -> None:
        self._client = client
        self._agent_id = agent_id
        self._llm = llm or _build_llm()
        self._catalogue = load_catalogue()
        self._reviews = load_reviews()
        self._graph = self._build_graph()

    # ------------------------------------------------------------------
    # Nodes
    # ------------------------------------------------------------------

    def _node_extract_requirements(self, state: ProcurementState) -> dict:
        """
        Step 1–2: Use Groq LLM to extract budget and requirements from the
        user's free-text request.

        The LLM receives ONLY the user's natural-language request.
        No catalogue data, credentials, or internal state is included.
        """
        system = SystemMessage(content=(
            "You are a procurement assistant. Extract the following from the "
            "user's purchasing request:\n"
            "1. budget_inr: the budget in full Indian Rupees (integer or decimal). "
            "   Return null if not mentioned.\n"
            "2. requirements: a list of short spec keyword strings the user wants "
            "   (e.g. ['16gb ram', 'ssd', 'intel i7', 'lightweight']). "
            "   Keep each keyword short and lowercase.\n"
            "3. category: product category (e.g. 'laptop', 'phone'). "
            "   Return null if unclear.\n\n"
            "Respond ONLY with a JSON object matching this schema:\n"
            '{"budget_inr": <number or null>, "requirements": [...], "category": <string or null>}\n'
            "No extra text."
        ))
        human = HumanMessage(content=state["user_request"])

        try:
            response = self._llm.invoke([system, human])
            raw = response.content.strip()
            # Strip markdown code fences if present
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            extracted = RequirementsExtraction.model_validate_json(raw)
        except Exception:
            # Log the full exception internally (logging is local), but never
            # echo raw provider/exception text into workflow state — it may
            # contain request details or credential fragments.
            logger.warning("LLM requirements extraction failed", exc_info=True)
            return {
                "error": (
                    "Could not extract requirements from your request. "
                    "Please rephrase it with a clear budget "
                    "(for example, 'under ₹60,000')."
                )
            }

        # Convert INR to paise (integer)
        budget_minor: int | None = None
        if extracted.budget_inr is not None:
            budget_minor = int(round(extracted.budget_inr * 100))

        return {
            "budget_minor": budget_minor,
            "requirements": extracted.requirements,
            "category": extracted.category,
        }

    def _node_validate(self, state: ProcurementState) -> dict:
        """Step 3: Validate extracted budget and requirements."""
        budget = state.get("budget_minor")
        if budget is None or budget <= 0:
            return {
                "error": (
                    "I could not determine a valid budget from your request. "
                    "Please specify your budget in INR (e.g. 'under ₹60,000')."
                )
            }
        if budget < 100:  # less than ₹1 — clearly invalid
            return {
                "error": (
                    f"Budget of {budget} paise is too small. "
                    "Please specify a budget in full rupees."
                )
            }
        return {}

    def _node_search(self, state: ProcurementState) -> dict:
        """Step 4: Filter the catalogue for in-stock, eligible products."""
        budget = state["budget_minor"]
        # Structured category only — no inference from free-text requirements.
        # An invalid or absent category simply means no category filter.
        category = _sanitize_category(state.get("category"))

        products = search_products(
            self._catalogue,
            category=category,
            max_budget_minor=budget,
            min_stock=1,
        )
        if not products:
            return {
                "error": (
                    "No products found matching your requirements and budget. "
                    "Try increasing your budget or relaxing your requirements."
                )
            }
        # Serialise only safe fields — description is untrusted and excluded.
        return {
            "candidate_products": [
                {
                    "sku": p.sku,
                    "name": p.name,
                    "category": p.category,
                    "price_minor": p.price_minor,
                    "currency": p.currency,
                    "rating": p.rating,
                    "stock": p.stock,
                    "specs": p.specs,
                }
                for p in products
            ]
        }

    def _node_rank(self, state: ProcurementState) -> dict:
        """Steps 5–6: Rank candidates deterministically."""
        # Reconstruct Product objects from serialised dicts
        products = [
            Product(
                sku=d["sku"],
                name=d["name"],
                category=d["category"],
                price_minor=d["price_minor"],
                currency=d["currency"],
                rating=d["rating"],
                stock=d["stock"],
                specs=d["specs"],
            )
            for d in state["candidate_products"]
        ]

        ranked = rank_products(
            products,
            budget_minor=state["budget_minor"],
            requirements=state.get("requirements", []),
            reviews=self._reviews,
        )

        return {
            "ranked_products": [
                {
                    "sku": r.product.sku,
                    "name": r.product.name,
                    "price_minor": r.product.price_minor,
                    "currency": r.product.currency,
                    "rating": r.product.rating,
                    "score": r.score,
                    "score_breakdown": r.score_breakdown,
                    "specs": r.product.specs,
                }
                for r in ranked
            ]
        }

    def _node_select(self, state: ProcurementState) -> dict:
        """Step 7: Select the highest-ranked product (deterministic)."""
        ranked = state.get("ranked_products", [])
        if not ranked:
            return {"error": "No ranked products available."}
        best = ranked[0]
        return {"selected_product": best}

    def _node_request_confirmation(self, state: ProcurementState) -> dict:
        """
        Step 8: Present the selected product and request explicit user confirmation.

        In the LangGraph interrupt/resume model, this node sets final_result to
        the confirmation prompt.  The caller (run() or run_with_confirmation())
        checks for the AWAITING_CONFIRMATION marker and must supply a 'yes'
        confirmation to continue.
        """
        p = state["selected_product"]
        price_inr = p["price_minor"] / 100
        specs_summary = ", ".join(
            f"{k}: {v}" for k, v in list(p.get("specs", {}).items())[:4]
        )
        prompt = (
            f"I found the best matching product for you:\n\n"
            f"  Product : {p['name']} (SKU: {p['sku']})\n"
            f"  Price   : ₹{price_inr:,.2f}\n"
            f"  Rating  : {p['rating']}/5.0\n"
            f"  Score   : {p['score']:.3f}\n"
            f"  Specs   : {specs_summary}\n\n"
            f"Do you confirm this purchase? (Reply 'yes' to proceed)"
        )
        return {"final_result": f"__AWAITING_CONFIRMATION__\n{prompt}"}

    def _node_prepare_payment(self, state: ProcurementState) -> dict:
        """
        Step 9: Build the GatewayRequest for payment.

        First call: generate a fresh request_id and idempotency_key.
        Approval continuation: reuse the ORIGINAL request_id, idempotency_key
        and payload, adding only the approval_id reference. No new payment
        request is ever created on continuation (contract: continuation must
        reuse the exact original request).
        """
        p = state["selected_product"]
        price_minor: int = int(p["price_minor"])  # already int; explicit cast

        # Reuse the original request_id / idempotency_key on continuation;
        # generate fresh ones only on the first attempt.
        req_id = state.get("request_id") or f"req-{uuid.uuid4()}"
        idem_key = state.get("idempotency_key") or f"pay-{uuid.uuid4()}"

        # Build and validate via Pydantic (rejects floats)
        req = GatewayRequest(
            agent_id=self._agent_id,
            request_id=req_id,
            tool="payment",
            action="execute",
            resource=f"order-{p['sku']}",
            parameters={"amount_minor": price_minor, "currency": "INR"},
            idempotency_key=idem_key,
            approval_id=state.get("approval_id"),  # None on first attempt
        )

        return {
            "request_id": req_id,
            "idempotency_key": idem_key,
            "payment_request": req.model_dump(mode="json"),
        }

    async def _node_execute_payment(self, state: ProcurementState) -> dict:
        """
        Step 10–11: Send payment request via SDK to /gateway/execute.

        Returns decision, executed, approval_id, transaction_id from the
        gateway response.  These fields are set from the API response only —
        never from LLM output.

        Any timeout or connection error raises and fails closed.
        """
        req_dict = state["payment_request"]
        req = GatewayRequest.model_validate(req_dict)

        try:
            resp: GatewayResponse = await self._client.gateway_execute(req)
        except AgentGuardError as exc:
            # Fail closed. The exception text may quote the gateway response;
            # keep it out of workflow state and log only the class name.
            logger.error(
                "Gateway error during payment execution: %s", type(exc).__name__
            )
            return {
                "error": (
                    "Gateway rejected or failed the payment request. "
                    "Payment was NOT executed. Do not retry without checking "
                    "the order status first."
                )
            }
        except Exception:
            # Unexpected failure (validation, transport, bug). Status unknown;
            # fail closed and never report success or auto-retry.
            logger.exception("Unexpected error during payment execution")
            return {
                "error": (
                    "Unexpected error during payment execution. Payment status "
                    "is uncertain; nothing is reported as success. Do not retry "
                    "without checking the order status first."
                )
            }

        # Store decision fields from the API response only
        return {
            "gateway_decision": resp.decision,  # from gateway only
            "gateway_executed": resp.executed,
            "approval_id": resp.approval_id,     # from gateway only
            "transaction_id": resp.transaction_id,  # from gateway only
            "error": None,
        }

    def _node_format_result(self, state: ProcurementState) -> dict:
        """Step 15: Format the final result for the user."""
        decision = state.get("gateway_decision")
        p = state.get("selected_product", {})
        name = p.get("name", "the product") if p else "the product"
        price_inr = (p.get("price_minor", 0) / 100) if p else 0

        if state.get("error"):
            return {"final_result": f"❌ Order failed: {state['error']}"}

        if decision == "ALLOW":
            txn = state.get("transaction_id")
            executed = state.get("gateway_executed", False)
            # Strict success: executed must be True and transaction_id must be present.
            if not executed or not txn:
                return {
                    "final_result": (
                        f"❌ Payment decision was ALLOW but execution did not complete "
                        f"(executed={executed}, transaction_id={txn!r}). "
                        f"Payment status is uncertain; do not retry without checking."
                    )
                }
            return {
                "final_result": (
                    f"✅ Payment authorised and completed.\n"
                    f"   Product    : {name}\n"
                    f"   Amount     : ₹{price_inr:,.2f}\n"
                    f"   Transaction: {txn}\n"
                    f"   Note: This is a simulated payment. No real money was charged."
                )
            }

        if decision == "DENY":
            return {
                "final_result": (
                    f"🚫 Payment denied by policy.\n"
                    f"   Product: {name}  |  Amount: ₹{price_inr:,.2f}\n"
                    f"   Reason: {state.get('error', 'Policy denied the request.')}"
                )
            }

        if decision == "REQUIRE_APPROVAL":
            aid = state.get("approval_id", "unknown")
            return {
                "final_result": (
                    f"⏳ Payment requires human approval.\n"
                    f"   Product    : {name}\n"
                    f"   Amount     : ₹{price_inr:,.2f}\n"
                    f"   Approval ID: {aid}\n"
                    f"   The workflow is paused. Resume after the approval is granted."
                )
            }

        return {"final_result": f"⚠️ Unexpected state: decision={decision}"}

    # ------------------------------------------------------------------
    # Routing functions
    # ------------------------------------------------------------------

    @staticmethod
    def _route_after_validate(state: ProcurementState) -> str:
        return "error" if state.get("error") else "search"

    @staticmethod
    def _route_after_extract(state: ProcurementState) -> str:
        return "error" if state.get("error") else "validate"

    @staticmethod
    def _route_after_search(state: ProcurementState) -> str:
        return "error" if state.get("error") else "rank"

    @staticmethod
    def _route_after_select(state: ProcurementState) -> str:
        return "error" if state.get("error") else "request_confirmation"

    @staticmethod
    def _route_after_confirmation(state: ProcurementState) -> str:
        """Route based on confirmation flag set by the caller."""
        if state.get("user_confirmed"):
            return "prepare_payment"
        # Waiting for confirmation — pause here (caller re-invokes with confirmed=True)
        return END

    @staticmethod
    def _route_after_payment(state: ProcurementState) -> str:
        """Route based on gateway decision."""
        if state.get("error"):
            return "error"
        decision = state.get("gateway_decision")
        if decision == "ALLOW":
            return "format_result"
        if decision == "DENY":
            return "handle_deny"
        if decision == "REQUIRE_APPROVAL":
            return "format_result"  # pauses here; resumes with approval_id
        return "error"

    @staticmethod
    def _route_after_prepare(state: ProcurementState) -> str:
        return "execute_payment"

    # ------------------------------------------------------------------
    # Error and deny nodes
    # ------------------------------------------------------------------

    @staticmethod
    def _node_error(state: ProcurementState) -> dict:
        """Terminal error node — formats error message."""
        err = state.get("error", "An unknown error occurred.")
        return {"final_result": f"❌ {err}"}

    @staticmethod
    def _node_handle_deny(state: ProcurementState) -> dict:
        """DENY is final — workflow stops here."""
        p = state.get("selected_product", {})
        name = p.get("name", "the product") if p else "the product"
        price_inr = (p.get("price_minor", 0) / 100) if p else 0
        return {
            "final_result": (
                f"🚫 Payment denied by AgentGuard policy.\n"
                f"   Product: {name}  |  Amount: ₹{price_inr:,.2f}\n"
                f"   The request has been stopped. No payment was made."
            )
        }

    # ------------------------------------------------------------------
    # Graph construction
    # ------------------------------------------------------------------

    def _build_graph(self) -> Any:
        builder = StateGraph(ProcurementState)

        # Register nodes
        builder.add_node("extract", self._node_extract_requirements)
        builder.add_node("validate", self._node_validate)
        builder.add_node("search", self._node_search)
        builder.add_node("rank", self._node_rank)
        builder.add_node("select", self._node_select)
        builder.add_node("request_confirmation", self._node_request_confirmation)
        builder.add_node("prepare_payment", self._node_prepare_payment)
        builder.add_node("execute_payment", self._node_execute_payment)
        builder.add_node("format_result", self._node_format_result)
        builder.add_node("handle_deny", self._node_handle_deny)
        builder.add_node("error", self._node_error)

        # Entry point
        builder.set_entry_point("extract")

        # Edges
        builder.add_conditional_edges("extract", self._route_after_extract)
        builder.add_conditional_edges("validate", self._route_after_validate)
        builder.add_conditional_edges("search", self._route_after_search)
        builder.add_edge("rank", "select")
        builder.add_conditional_edges("select", self._route_after_select)
        builder.add_conditional_edges(
            "request_confirmation", self._route_after_confirmation
        )
        builder.add_conditional_edges("prepare_payment", self._route_after_prepare)
        builder.add_conditional_edges("execute_payment", self._route_after_payment)
        builder.add_edge("format_result", END)
        builder.add_edge("handle_deny", END)
        builder.add_edge("error", END)

        checkpointer = MemorySaver()
        return builder.compile(checkpointer=checkpointer)

    # ------------------------------------------------------------------
    # Public run interface
    # ------------------------------------------------------------------

    async def run(
        self,
        user_request: str,
        thread_id: str | None = None,
    ) -> tuple[str, str]:
        """
        Start a new procurement workflow.

        Returns:
          - The final result string if the workflow completes.
          - A confirmation prompt string starting with '__AWAITING_CONFIRMATION__'
            if the agent needs explicit user confirmation before payment.
          - A REQUIRE_APPROVAL result string if a human approval is needed.

        Caller must check for '__AWAITING_CONFIRMATION__' and call
        confirm_and_continue() with the same thread_id if the user says yes.
        """
        tid = thread_id or str(uuid.uuid4())
        config = {"configurable": {"thread_id": tid}}
        state = _initial_state(user_request)

        final_state = await self._graph.ainvoke(state, config)
        result = final_state.get("final_result") or final_state.get("error") or "No result."
        return result, tid

    async def confirm_and_continue(
        self,
        thread_id: str,
        confirmed: bool = True,
    ) -> str:
        """
        Resume the workflow after the user has confirmed (or declined) the purchase.

        A declined confirmation is persisted as a TERMINAL workflow state
        (workflow_cancelled=True); no later retry on the same thread can
        proceed to payment.

        Confirmation is accepted ONLY when the workflow is genuinely paused
        awaiting user confirmation: no gateway decision yet, no payment request
        built, no prior confirmation, and not cancelled.

        Parameters
        ----------
        thread_id:
            The thread_id returned by run().
        confirmed:
            True if the user said yes; False to cancel.

        Returns the final result string.
        """
        config = {"configurable": {"thread_id": thread_id}}

        if not confirmed:
            # Persist cancellation as a terminal state so any later retry on
            # this thread is rejected by the guards below.
            await self._graph.aupdate_state(
                config,
                {"workflow_cancelled": True, "user_confirmed": False},
                as_node="request_confirmation",
            )
            return "Purchase cancelled by user."

        # --- Workflow guards: accept only when genuinely awaiting confirmation ---
        checkpoint = await self._graph.aget_state(config)
        if not checkpoint or not checkpoint.values:
            return "❌ No active workflow found for this thread. Start a new run first."

        cv = checkpoint.values

        if cv.get("workflow_cancelled"):
            return (
                "❌ This purchase was cancelled by the user. "
                "It cannot be re-confirmed on this thread."
            )

        awaiting_confirmation = (
            cv.get("gateway_decision") is None
            and cv.get("payment_request") is None
            and not cv.get("user_confirmed")
            and cv.get("approval_id") is None
        )
        if not awaiting_confirmation:
            # Distinguish the common terminal cases for a clearer message.
            decision = cv.get("gateway_decision")
            if decision == "DENY":
                return "❌ This payment was already denied. No further action is possible."
            if decision == "REQUIRE_APPROVAL":
                return (
                    "❌ This workflow is awaiting approval, not user confirmation. "
                    "Use resume_after_approval()."
                )
            if decision == "ALLOW":
                return "❌ Payment has already been completed for this workflow."
            return (
                "❌ This workflow is not awaiting user confirmation. "
                "No payment will be submitted."
            )

        # Update state with user_confirmed=True, then resume from request_confirmation.
        await self._graph.aupdate_state(
            config, {"user_confirmed": True}, as_node="request_confirmation"
        )
        final_state = await self._graph.ainvoke(None, config)
        return final_state.get("final_result") or final_state.get("error") or "No result."

    async def resume_after_approval(
        self,
        thread_id: str,
        approval_id: str,
    ) -> str:
        """
        Resume the workflow after a human has granted approval.

        Fail-closed checks before any payment is executed:
          1. A valid checkpoint must exist for the thread.
          2. The workflow must be genuinely paused awaiting approval
             (gateway_decision == REQUIRE_APPROVAL with a stored approval_id).
          3. The supplied approval_id must exactly match the stored one.
          4. The approval, retrieved via SDK get_approval(), must be GRANTED.
          5. The approval must belong to this agent and match the original
             payment request (tool, action, idempotency_key, amount) wherever
             the SDK Approval fields support the comparison.

        The original request_id, payment payload and idempotency_key are
        preserved; only the approval reference is added.

        Parameters
        ----------
        thread_id:
            The thread_id from the paused run.
        approval_id:
            The approval_id string returned by the gateway REQUIRE_APPROVAL response.
        """
        config = {"configurable": {"thread_id": thread_id}}

        # --- Guard: valid checkpoint must exist ---
        checkpoint = await self._graph.aget_state(config)
        if not checkpoint or not checkpoint.values:
            return (
                "❌ No active workflow found for this thread. Payment not executed."
            )
        cv = checkpoint.values

        # --- Guard: cancellation is terminal ---
        if cv.get("workflow_cancelled"):
            return (
                "❌ This purchase was cancelled by the user. "
                "Payment not executed."
            )

        # --- Guard: genuinely paused awaiting approval ---
        decision = cv.get("gateway_decision")
        stored_approval_id = cv.get("approval_id")
        if decision != "REQUIRE_APPROVAL" or not stored_approval_id:
            if decision == "DENY":
                return "❌ This payment was already denied. Payment not executed."
            if decision == "ALLOW":
                return "❌ Payment has already been completed for this workflow."
            return (
                "❌ This workflow is not paused awaiting approval. "
                "Payment not executed."
            )

        # --- Guard: supplied approval_id must exactly match the stored one ---
        if stored_approval_id != approval_id:
            return (
                f"❌ Approval ID mismatch: supplied {approval_id!r} does not match "
                f"the stored approval {stored_approval_id!r}. Payment not executed."
            )

        # --- Retrieve and verify the approval via the SDK ---
        try:
            approval = await self._client.get_approval(approval_id)
        except AgentGuardError as exc:
            # Never echo the raw exception; it may quote gateway response text.
            logger.error(
                "Approval retrieval failed: %s", type(exc).__name__
            )
            return (
                f"❌ Could not verify approval {approval_id!r} "
                f"({type(exc).__name__}). Payment not executed."
            )

        if approval.status != "GRANTED":
            return (
                f"❌ Approval {approval_id!r} is not GRANTED "
                f"(status: {approval.status}). Payment not executed."
            )

        # --- Ownership and payment-detail verification (where SDK supports it) ---
        if approval.agent_id != self._agent_id:
            return (
                "❌ Approval does not belong to this agent. Payment not executed."
            )

        payment_request = cv.get("payment_request") or {}
        if approval.tool != payment_request.get("tool", "payment"):
            return "❌ Approval tool does not match the original payment request."
        if approval.action != payment_request.get("action", "execute"):
            return "❌ Approval action does not match the original payment request."
        if approval.idempotency_key != cv.get("idempotency_key"):
            return (
                "❌ Approval idempotency_key does not match the original "
                "payment request. Payment not executed."
            )
        approved_amount = approval.amount_minor
        original_amount = (payment_request.get("parameters") or {}).get("amount_minor")
        if approved_amount is not None and original_amount is not None:
            if approved_amount != original_amount:
                return (
                    "❌ Approved amount does not match the original payment "
                    "request. Payment not executed."
                )

        # --- Resume: re-run prepare_payment, which reuses the ORIGINAL
        # request_id, payload and idempotency_key and adds only approval_id.
        await self._graph.aupdate_state(
            config,
            {"approval_id": approval_id, "user_confirmed": True},
            as_node="request_confirmation",
        )
        final_state = await self._graph.ainvoke(None, config)
        return final_state.get("final_result") or final_state.get("error") or "No result."


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

async def _run_cli(user_request: str) -> None:
    """
    Simple interactive CLI runner for manual testing.

    Requires AGENTGUARD_BASE_URL, AGENTGUARD_AGENT_ID, and AGENTGUARD_API_KEY
    in the environment (or .env).
    """
    import asyncio

    base_url = os.getenv("AGENTGUARD_BASE_URL", "http://localhost:8000")
    agent_id = os.getenv("AGENTGUARD_AGENT_ID", "")
    api_key = os.getenv("AGENTGUARD_API_KEY", "")

    if not agent_id or not api_key:
        print(
            "ERROR: Set AGENTGUARD_AGENT_ID and AGENTGUARD_API_KEY in .env to run "
            "against a live backend."
        )
        return

    async with AgentGuardClient(
        base_url=base_url, agent_id=agent_id, api_key=api_key
    ) as client:
        agent = ProcurementAgent(client=client, agent_id=agent_id)
        result, thread_id = await agent.run(user_request)
        print(result)

        if result.startswith("__AWAITING_CONFIRMATION__"):
            print(result[len("__AWAITING_CONFIRMATION__"):].strip())
            answer = input("\nYour answer: ").strip().lower()
            final = await agent.confirm_and_continue(
                thread_id, confirmed=(answer == "yes")
            )
            print(final)


if __name__ == "__main__":
    import asyncio
    import sys

    request = " ".join(sys.argv[1:]) or "I need a laptop under ₹70,000 with 16GB RAM"
    asyncio.run(_run_cli(request))
