"""Delegation creation: validates parent state, depth, scope subset, and expiry in one transaction."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from api_models import models as m
from audit.events import DelegationCreated
from audit.service import record_event
from database.enums import AgentStatus, Decision
from database.models import Agent, Credential, Delegation, as_utc, utcnow
from identity.errors import ApiError
from identity.keys import generate_api_key
from identity.service import MAX_DELEGATION_DEPTH, _chain_failure
from payments.service import lock_agents
from policy_engine.service import active_assignment, effective_authority
from policy_engine.validate import PolicyValidationError, validate_rules

_ALLOW = Decision.ALLOW.value
_REQUIRE = Decision.REQUIRE_APPROVAL.value
_DENY = Decision.DENY.value
_SEVERITY = {_ALLOW: 0, _REQUIRE: 1}
_LIMITS = ("max_amount_minor", "budget_total_minor", "approval_above_minor")


def _covers(parent_pat: str, child_pat: str) -> bool:
    if parent_pat == "*" or parent_pat == child_pat:
        return True
    if parent_pat.endswith("*"):
        prefix = parent_pat[:-1]
        target = child_pat[:-1] if child_pat.endswith("*") else child_pat
        return target.startswith(prefix)
    return False


def _overlaps(a: str, b: str) -> bool:
    return _covers(a, b) or _covers(b, a)


def _rule_covers_target(rp: dict[str, Any], rc: dict[str, Any]) -> bool:
    return all(_covers(rp.get(f) or "*", rc.get(f) or "*") for f in ("tool", "action", "resource"))


def _rule_covers_constraints(rp: dict[str, Any], rc: dict[str, Any]) -> bool:
    if _SEVERITY[rc["effect"]] < _SEVERITY[rp["effect"]]:
        return False
    cp = rp.get("constraints") or {}
    cc = rc.get("constraints") or {}
    if (cc.get("currency") or "INR") != (cp.get("currency") or "INR"):
        return False
    for key in _LIMITS:
        if cp.get(key) is None:
            continue
        if key == "approval_above_minor" and rc["effect"] == _REQUIRE:
            continue
        if cc.get(key) is None or cc[key] > cp[key]:
            return False
    return True


def _check_scope_subset(parent_rules: list[dict[str, Any]], child_rules: list[dict[str, Any]]) -> None:
    parent_denies = [r for r in parent_rules if r.get("effect") == _DENY]
    parent_permits = [r for r in parent_rules if r.get("effect") in (_ALLOW, _REQUIRE)]

    for i, rc in enumerate(child_rules):
        if rc.get("effect") == _DENY:
            continue
        for rp in parent_denies:
            if all(_overlaps(rp.get(f) or "*", rc.get(f) or "*") for f in ("tool", "action", "resource")):
                raise ApiError(422, "scope_exceeds_parent", f"rule {i}: overlaps a parent DENY rule")
        target_matches = [rp for rp in parent_permits if _rule_covers_target(rp, rc)]
        if not target_matches:
            raise ApiError(422, "scope_exceeds_parent", f"rule {i}: tool, action, or resource is not covered by parent rules")
        if not any(_rule_covers_constraints(rp, rc) for rp in target_matches):
            raise ApiError(422, "scope_exceeds_parent", f"rule {i}: effect, currency, or limits exceed parent rule")


def _parent_effective_expiry(db: Session, parent_id: str) -> datetime | None:
    expiries: list[datetime] = []
    current = parent_id
    for _ in range(MAX_DELEGATION_DEPTH + 1):
        d = db.scalar(select(Delegation).where(Delegation.child_agent_id == current))
        if d is not None:
            if d.expires_at is not None:
                expiries.append(as_utc(d.expires_at))
            current = d.parent_agent_id
            continue
        assignment = active_assignment(db, current)
        if assignment is not None and assignment.expires_at is not None:
            expiries.append(as_utc(assignment.expires_at))
        break
    return min(expiries) if expiries else None


def create_delegation(
    db: Session,
    parent_agent_id: str,
    child_name: str,
    scope: list[m.Rule],
    expires_at: datetime | None,
) -> tuple[Delegation, Agent, str]:
    parent = db.get(Agent, parent_agent_id)
    if parent is None:
        raise ApiError(404, "not_found", "Parent agent not found")
    if parent.status != AgentStatus.active.value:
        raise ApiError(422, "agent_revoked", "Cannot delegate from a revoked agent")

    lock_agents(db, [parent_agent_id])
    db.refresh(parent)
    if parent.status != AgentStatus.active.value:
        raise ApiError(422, "agent_revoked", "Cannot delegate from a revoked agent")

    now = utcnow()
    if reason := _chain_failure(db, parent_agent_id, now):
        raise ApiError(422, "parent_not_active", f"Parent delegation chain is not active ({reason})")

    child_depth = parent.delegation_depth + 1
    if child_depth > MAX_DELEGATION_DEPTH:
        raise ApiError(422, "max_delegation_depth_exceeded", f"Maximum delegation depth of {MAX_DELEGATION_DEPTH} exceeded")

    rules = [r.model_dump(mode="json", exclude_none=True, warnings=False) for r in scope]
    try:
        validate_rules(rules)
    except PolicyValidationError as e:
        raise ApiError(422, "invalid_policy", str(e)) from e

    parent_rules = effective_authority(db, parent_agent_id).levels[0].rules
    _check_scope_subset(parent_rules, rules)

    parent_expiry = _parent_effective_expiry(db, parent_agent_id)
    if expires_at is not None:
        exp_utc = as_utc(expires_at)
        if exp_utc <= now:
            raise ApiError(422, "invalid_expiry", "expires_at must be in the future")
        if parent_expiry is not None and exp_utc > parent_expiry:
            raise ApiError(422, "invalid_expiry", "expires_at cannot exceed the parent's effective expiry")
        effective_expiry = exp_utc
    else:
        effective_expiry = parent_expiry

    child = Agent(
        name=child_name,
        owner=parent.owner,
        description=f"Delegated from {parent_agent_id}",
        delegation_depth=child_depth,
    )
    db.add(child)
    db.flush()

    plaintext, key_hash = generate_api_key()
    db.add(Credential(agent_id=child.agent_id, secret_hash=key_hash))

    delegation = Delegation(
        parent_agent_id=parent_agent_id,
        child_agent_id=child.agent_id,
        scope=rules,
        expires_at=effective_expiry,
    )
    db.add(delegation)
    db.flush()

    record_event(
        db,
        DelegationCreated(
            delegation_id=delegation.delegation_id,
            parent_agent_id=parent_agent_id,
            child_agent_id=child.agent_id,
            agent_id=parent_agent_id,
        ),
    )
    db.commit()
    return delegation, child, plaintext
