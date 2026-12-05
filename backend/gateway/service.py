"""POST /gateway/execute: the enforcement point. One database transaction per request.

Pipeline: agent check -> validate -> claim idempotency key -> (lock budget chain) -> evaluate policy -> decide ->
execute at most once -> audit -> store outcome -> commit. Anything unexpected rolls back and fails closed (503).

Concurrency (Postgres): the (agent_id, idempotency_key) primary key makes a concurrent duplicate wait for the first request
and then replay its stored outcome; payments lock the agent chain's rows so budget checks cannot race; an approval is claimed
with one conditional UPDATE so a continuation executes exactly once.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api_models import models as m
from approvals import service as approvals
from audit.events import (
    AgentAuthFailed, ApprovalRequired, PaymentBlocked, PaymentCompleted, PolicyAllowed, PolicyDenied, ToolExecuted,
)  # fmt: skip
from audit.service import record_event
from database.enums import ApprovalStatus, IdempotencyState
from database.models import Approval, GatewayRequestRecord, as_utc, utcnow
from gateway import adapters
from gateway.hashing import canonical_json, payload_hash
from identity.errors import ApiError
from identity.service import AgentPrincipal
from payments import service as payments
from policy_engine.engine import ALLOW, DENY, REQUIRE, Evaluation, Request
from policy_engine.service import PolicyRef, evaluate_for_agent

log = logging.getLogger("agentguard.gateway")
MAX_PARAMS_BYTES = 16_384


@dataclass
class Ctx:
    agent_id: str
    request_id: str
    tool: str
    action: str
    resource: str | None
    params: dict[str, Any]
    idem_key: str
    workflow_id: str | None
    parent_request_id: str | None
    digest: str

    @property
    def corr(self) -> dict[str, Any]:
        return {"workflow_id": self.workflow_id, "parent_request_id": self.parent_request_id}

    @property
    def is_payment(self) -> bool:
        return self.tool == "payment"


def _bad(detail: str) -> ApiError:
    return ApiError(422, "validation_error", detail)


def _validate(body: m.GatewayRequest, params: dict[str, Any]) -> None:
    limits = {"request_id": 80, "tool": 80, "action": 80, "resource": 200, "idempotency_key": 200, "workflow_id": 200, "parent_request_id": 80}
    for name, limit in limits.items():
        value = getattr(body, name)
        if value is not None and (not value or len(value) > limit):
            raise _bad(f"{name} must be 1-{limit} characters")
    try:
        if len(canonical_json(params).encode("utf-8")) > MAX_PARAMS_BYTES:
            raise _bad(f"parameters must be at most {MAX_PARAMS_BYTES} bytes")
    except (TypeError, ValueError) as e:
        raise _bad("parameters must be plain JSON") from e
    if body.tool == "payment":
        amount = params.get("amount_minor")
        if not isinstance(amount, int) or isinstance(amount, bool) or amount < 1:
            raise _bad("payment requires parameters.amount_minor as an integer >= 1 (paise)")
        if params.get("currency") != "INR":
            raise _bad("payment requires parameters.currency 'INR'")


def _response(ctx: Ctx, decision: str, reason: str, ev: Evaluation | None = None, policy: PolicyRef | None = None, *,
              approval_id: str | None = None, executed: bool = False, result: dict | None = None, transaction_id: str | None = None) -> dict[str, Any]:  # fmt: skip
    return {
        "decision": decision, "request_id": ctx.request_id, "reason": reason, "approval_id": approval_id,
        "matched_rule": ev.matched_rule if ev else None, "policy_id": policy.policy_id if policy else None,
        "policy_version": policy.version if policy else None, "executed": executed, "result": result,
        "transaction_id": transaction_id, **ctx.corr,
    }  # fmt: skip


def _authz_fields(ctx: Ctx, ev: Evaluation, policy: PolicyRef | None) -> dict[str, Any]:
    return dict(request_id=ctx.request_id, agent_id=ctx.agent_id, tool=ctx.tool, action=ctx.action, resource=ctx.resource,
                reason=ev.reason, policy_id=policy.policy_id if policy else None, policy_version=policy.version if policy else None,
                matched_rule=ev.matched_rule, **ctx.corr)  # fmt: skip


def _finish(db: Session, rec: GatewayRequestRecord, state: IdempotencyState, response: dict[str, Any]) -> dict[str, Any]:
    rec.state, rec.decision, rec.response = state.value, response["decision"], response
    db.commit()
    return response


# ------------------------------------------------------------------ idempotency
def _load(db: Session, ctx: Ctx) -> GatewayRequestRecord | None:
    return db.scalar(
        select(GatewayRequestRecord)
        .where(GatewayRequestRecord.agent_id == ctx.agent_id, GatewayRequestRecord.idempotency_key == ctx.idem_key)
        .with_for_update()
    )


def _claim(db: Session, ctx: Ctx) -> tuple[GatewayRequestRecord, bool]:
    """Returns (record, is_new). A concurrent duplicate blocks on the insert until the first request commits."""
    rec = _load(db, ctx)
    if rec is None:
        rec = GatewayRequestRecord(agent_id=ctx.agent_id, idempotency_key=ctx.idem_key, request_hash=ctx.digest, request_id=ctx.request_id)
        db.add(rec)
        try:
            db.flush()
            return rec, True
        except IntegrityError:
            db.rollback()
            rec = _load(db, ctx)
            if rec is None:
                raise ApiError(409, "request_in_progress", "A request with this idempotency key is being processed; retry") from None
    if rec.request_hash != ctx.digest:
        raise ApiError(409, "idempotency_key_conflict", "This idempotency_key was already used with a different request")
    return rec, False


# ------------------------------------------------------------------ approval continuation checks
def _check_approval(db: Session, ctx: Ctx, rec: GatewayRequestRecord, approval_id: str) -> Approval:
    stored = (rec.response or {}).get("approval_id")
    approval = db.get(Approval, approval_id)
    if approval is None or stored != approval_id or approval.agent_id != ctx.agent_id or approval.payload_hash != ctx.digest \
            or approval.idempotency_key != ctx.idem_key or rec.request_id != ctx.request_id:  # fmt: skip
        raise ApiError(409, "approval_mismatch", "The approval does not belong to this exact request")
    if approval.status == ApprovalStatus.GRANTED.value and as_utc(approval.expires_at) <= utcnow():
        approval.status = ApprovalStatus.EXPIRED.value
        db.commit()  # persist before raising: the request session is rolled back on error
    status = approval.status
    errors = {
        ApprovalStatus.PENDING.value: ("approval_pending", "The approval has not been decided yet"),
        ApprovalStatus.REJECTED.value: ("approval_rejected", "The approval was rejected"),
        ApprovalStatus.EXPIRED.value: ("approval_expired", "The approval has expired"),
    }
    if status in errors:
        raise ApiError(409, *errors[status])
    if status != ApprovalStatus.GRANTED.value:
        raise ApiError(409, "approval_already_used", "The approval has already been used")
    return approval


# ------------------------------------------------------------------ main entry point
def execute(db: Session, principal: AgentPrincipal, body: m.GatewayRequest) -> dict[str, Any]:
    if body.agent_id != principal.agent_id:
        record_event(db, AgentAuthFailed(agent_id=principal.agent_id, reason="agent_id_mismatch", request_id=body.request_id[:80]), commit=True)
        raise ApiError(401, "agent_id_mismatch", "agent_id does not match the authenticated agent")
    params = body.parameters or {}
    _validate(body, params)
    ctx = Ctx(body.agent_id, body.request_id, body.tool, body.action, body.resource, params, body.idempotency_key,
              body.workflow_id, body.parent_request_id, payload_hash(body.agent_id, body.tool, body.action, body.resource, params))  # fmt: skip

    rec, is_new = _claim(db, ctx)
    approval: Approval | None = None
    if not is_new:
        if rec.state == IdempotencyState.AWAITING_APPROVAL.value and body.approval_id:
            approval = _check_approval(db, ctx, rec, body.approval_id)  # continuation of the exact approved request
        elif rec.state in (IdempotencyState.AWAITING_APPROVAL.value, IdempotencyState.COMPLETED.value, IdempotencyState.FAILED.value):
            return _replay(db, ctx, rec)
        else:
            raise ApiError(409, "request_in_progress", "A request with this idempotency key is being processed; retry")
    elif body.approval_id:
        raise ApiError(409, "approval_mismatch", "approval_id given but no pending request exists for this idempotency_key")

    if ctx.is_payment:  # serialize budget check + payment recording for everyone sharing a budget
        payments.lock_agents(db, payments.chain_agent_ids(db, ctx.agent_id))
    ev, policy = evaluate_for_agent(db, ctx.agent_id, Request(ctx.tool, ctx.action, ctx.resource, ctx.params))

    if approval is not None:
        if policy is None or (approval.policy_id, approval.policy_version) != (policy.policy_id, policy.version):
            raise ApiError(409, "policy_version_changed", "The policy changed after this approval was issued")
        if ev.decision == DENY:  # e.g. budget is no longer available: approval cannot override a hard limit
            approvals.finish(approval, ok=False)
            return _deny(db, ctx, rec, ev, policy)
        if not approvals.claim(db, approval.approval_id):
            raise ApiError(409, "approval_already_used", "The approval has already been used")
        db.refresh(approval)
        return _run(db, ctx, rec, ev, policy, approval)

    if ev.decision == DENY:
        return _deny(db, ctx, rec, ev, policy)
    if ev.decision == REQUIRE:
        return _require_approval(db, ctx, rec, ev, policy)
    record_event(db, PolicyAllowed(**_authz_fields(ctx, ev, policy)))
    return _run(db, ctx, rec, ev, policy, None)


def _replay(db: Session, ctx: Ctx, rec: GatewayRequestRecord) -> dict[str, Any]:
    response = dict(rec.response or {})
    if ctx.is_payment and response.get("executed"):
        record_event(db, PaymentBlocked(request_id=ctx.request_id, agent_id=ctx.agent_id, amount_minor=ctx.params["amount_minor"],
                                        currency=ctx.params["currency"], reason="duplicate_ignored", **ctx.corr))  # fmt: skip
        db.commit()
    return response


def _deny(db: Session, ctx: Ctx, rec: GatewayRequestRecord, ev: Evaluation, policy: PolicyRef | None) -> dict[str, Any]:
    record_event(db, PolicyDenied(**_authz_fields(ctx, ev, policy)))
    txn_id = None
    if ctx.is_payment:
        reason = ev.code if ev.code in ("over_limit", "over_budget") else "policy_denied"
        txn_id = payments.record_blocked(db, agent_id=ctx.agent_id, request_id=ctx.request_id, resource=ctx.resource,
                                         amount_minor=ctx.params["amount_minor"], currency=ctx.params["currency"],
                                         idempotency_key=ctx.idem_key, reason=ev.reason).transaction_id  # fmt: skip
        record_event(db, PaymentBlocked(request_id=ctx.request_id, agent_id=ctx.agent_id, amount_minor=ctx.params["amount_minor"],
                                        currency=ctx.params["currency"], reason=reason, **ctx.corr))  # fmt: skip
    return _finish(db, rec, IdempotencyState.COMPLETED, _response(ctx, DENY, ev.reason, ev, policy, transaction_id=txn_id))


def _require_approval(db: Session, ctx: Ctx, rec: GatewayRequestRecord, ev: Evaluation, policy: PolicyRef | None) -> dict[str, Any]:
    if policy is None:  # cannot happen with a well-formed policy; never hand out an approval without one
        return _deny(db, ctx, rec, Evaluation(DENY, "No policy is assigned", None, None, "no_rule"), None)
    a = approvals.create_pending(db, agent_id=ctx.agent_id, request_id=ctx.request_id, tool=ctx.tool, action=ctx.action,
                                 resource=ctx.resource, parameters=ctx.params, idempotency_key=ctx.idem_key, policy=policy,
                                 payload_hash=ctx.digest, reason=ev.reason)  # fmt: skip
    record_event(db, ApprovalRequired(approval_id=a.approval_id, **_authz_fields(ctx, ev, policy)))
    if ctx.is_payment:
        record_event(db, PaymentBlocked(request_id=ctx.request_id, agent_id=ctx.agent_id, amount_minor=ctx.params["amount_minor"],
                                        currency=ctx.params["currency"], reason="approval_required", **ctx.corr))  # fmt: skip
    response = _response(ctx, REQUIRE, ev.reason, ev, policy, approval_id=a.approval_id)
    return _finish(db, rec, IdempotencyState.AWAITING_APPROVAL, response)


def _run(db: Session, ctx: Ctx, rec: GatewayRequestRecord, ev: Evaluation, policy: PolicyRef | None, approval: Approval | None) -> dict[str, Any]:
    """Execute the protected action exactly once (the policy decision, or an approved continuation, allows it)."""
    approval_id = approval.approval_id if approval else None
    if approval is not None:
        record_event(db, PolicyAllowed(**{**_authz_fields(ctx, ev, policy), "reason": f"Approved continuation of {approval_id}"}))
    if ctx.is_payment:
        txn = payments.record_completed(db, agent_id=ctx.agent_id, request_id=ctx.request_id, resource=ctx.resource,
                                        amount_minor=ctx.params["amount_minor"], currency=ctx.params["currency"],
                                        idempotency_key=ctx.idem_key, approval_id=approval_id)  # fmt: skip
        record_event(db, ToolExecuted(request_id=ctx.request_id, agent_id=ctx.agent_id, tool=ctx.tool, action=ctx.action,
                                      resource=ctx.resource, outcome="success", **ctx.corr))  # fmt: skip
        record_event(db, PaymentCompleted(request_id=ctx.request_id, agent_id=ctx.agent_id, transaction_id=txn.transaction_id,
                                          amount_minor=ctx.params["amount_minor"], currency=ctx.params["currency"], **ctx.corr))  # fmt: skip
        result = {"transaction_id": txn.transaction_id, "amount_minor": ctx.params["amount_minor"], "currency": ctx.params["currency"], "status": "COMPLETED"}
        if approval is not None:
            approvals.finish(approval, ok=True)
        reason = ev.reason if approval is None else f"Approved continuation of {approval_id}"
        return _finish(db, rec, IdempotencyState.COMPLETED, _response(ctx, ALLOW, reason, ev, policy, approval_id=approval_id,
                                                                      executed=True, result=result, transaction_id=txn.transaction_id))  # fmt: skip
    try:
        result = adapters.run_tool(ctx.tool, ctx.action, ctx.resource, ctx.params)
        ok, reason = True, ev.reason if approval is None else f"Approved continuation of {approval_id}"
    except adapters.ToolError as e:
        result, ok, reason = None, False, f"Tool execution failed: {e}"
    except Exception:  # noqa: BLE001 - a tool bug must not become an authorization bypass or a stack trace for the caller
        log.exception("tool adapter crashed")
        result, ok, reason = None, False, "Tool execution failed"
    record_event(db, ToolExecuted(request_id=ctx.request_id, agent_id=ctx.agent_id, tool=ctx.tool, action=ctx.action,
                                  resource=ctx.resource, outcome="success" if ok else "error", **ctx.corr))  # fmt: skip
    if approval is not None:
        approvals.finish(approval, ok=ok)
    state = IdempotencyState.COMPLETED if ok else IdempotencyState.FAILED
    return _finish(db, rec, state, _response(ctx, ALLOW, reason, ev, policy, approval_id=approval_id, executed=ok, result=result))
