"""
Shared Pydantic request/response models for the AgentGuard SDK.

Derived directly from contracts/openapi.yaml v0.2.4. Used by BOTH the sync
(``AgentGuard``) and async (``AsyncAgentGuard``) clients, so validation is
identical on both paths.

Security rules enforced here:
  - ``api_key`` and ``access_token`` are excluded from every serialisation
    (``Field(exclude=True)``), so they can never leak into logs, state, or
    prompts via ``model_dump``.
  - ``amount_minor`` for the payment tool must be a positive integer.
    Floats AND booleans are rejected (``bool`` is an ``int`` subclass in
    Python, so it needs an explicit check).
  - The gateway decision enum is validated; unknown values fail.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_ALLOWED_DECISIONS = {"ALLOW", "DENY", "REQUIRE_APPROVAL"}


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

    Required per contract: agent_id, request_id, tool, action,
    idempotency_key.

    For tool=payment, parameters must contain amount_minor (int >= 1) and
    currency ("INR"). Floats and booleans are rejected.

    Idempotency note: this model is immutable in spirit — the SDK never
    mutates request_id, idempotency_key, or parameters after construction,
    preserving original request identity for approval continuation.
    """

    model_config = ConfigDict(populate_by_name=True, frozen=True)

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
        """For the payment tool: amount_minor must be a positive int.

        Rejects floats, booleans, zero, and negatives. currency must be INR.
        """
        if self.tool != "payment":
            return self

        params = self.parameters
        if "amount_minor" not in params:
            raise ValueError("payment tool requires parameters.amount_minor")

        amount = params["amount_minor"]
        # bool is a subclass of int in Python — reject it explicitly first.
        if isinstance(amount, bool):
            raise ValueError(
                "amount_minor must be an integer (paise); booleans are forbidden. "
                f"Got: {amount!r}"
            )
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
            raise ValueError(f"amount_minor must be >= 1 paise, got {amount}")
        if params.get("currency") != "INR":
            raise ValueError("payment tool requires parameters.currency = 'INR'")
        return self

    def for_approval_continuation(self, approval_id: str) -> "GatewayRequest":
        """Return a copy carrying ONLY the approval reference.

        The original request_id, idempotency_key, payload, tool, action and
        resource are preserved byte-for-byte; only approval_id is added, per
        the contract's continuation rule. Never generates a new identity.
        """
        return self.model_copy(update={"approval_id": approval_id})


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
        if v not in _ALLOWED_DECISIONS:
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
