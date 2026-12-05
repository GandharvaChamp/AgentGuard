"""Pure policy evaluator: no database, no I/O, no LLM. The gateway AND the assurance runner both call this,
so "the permissions we test are the permissions we enforce" is true by construction.

Semantics (contract v0.2.4)
- Default DENY. A request is matched against every rule; tool/action are exact or "*", resource is exact, "*" or a
  trailing-"*" prefix glob such as "order_*".
- Several rules may match: the MOST RESTRICTIVE result wins (DENY > REQUIRE_APPROVAL > ALLOW), so an explicit DENY always
  overrides an ALLOW and a broad ALLOW can never loosen a narrower restriction.
- Constraints apply to ALLOW / REQUIRE_APPROVAL rules and use integer minor units (paise):
  currency mismatch, amount > max_amount_minor, or spend + amount > budget_total_minor -> DENY;
  amount strictly greater than approval_above_minor -> REQUIRE_APPROVAL. A rule with money limits and no valid integer
  amount_minor in the request fails closed (DENY).
- Delegation: a child's effective authority is its own scope intersected with every ancestor's CURRENT authority, i.e.
  each level is evaluated and the most restrictive result wins.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from database.enums import Decision

ALLOW, DENY, REQUIRE = Decision.ALLOW.value, Decision.DENY.value, Decision.REQUIRE_APPROVAL.value
_SEVERITY = {ALLOW: 0, REQUIRE: 1, DENY: 2}
_MONEY_KEYS = ("max_amount_minor", "approval_above_minor", "budget_total_minor")


@dataclass(frozen=True)
class Request:
    tool: str
    action: str
    resource: str | None = None
    parameters: dict[str, Any] = field(default_factory=dict)

    @property
    def amount_minor(self) -> int | None:
        """The amount if (and only if) it is a non-negative integer; floats, strings and booleans are rejected."""
        v = self.parameters.get("amount_minor")
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


@dataclass(frozen=True)
class Level:
    """One layer of authority: the agent's own rules, or an ancestor's. Budget is the spend counted against it."""

    label: str
    rules: list[dict[str, Any]]
    budget_used_minor: int = 0


@dataclass(frozen=True)
class Evaluation:
    decision: str
    reason: str
    matched_rule: str | None = None
    level: str | None = None
    code: str | None = None  # explicit_deny | no_rule | invalid_rule | amount_required | currency | over_limit | over_budget | approval_threshold


def _clip(text: object, n: int = 60) -> str:
    s = str(text)
    return s if len(s) <= n else s[: n - 1] + "..."


def matches(pattern: str | None, value: str | None) -> bool:
    if pattern is None:
        return False
    if pattern == "*":
        return True
    if value is None:
        return False
    if pattern.endswith("*"):
        return value.startswith(pattern[:-1])
    return pattern == value


def _decide_rule(idx: int, rule: dict[str, Any], req: Request, budget_used: int) -> tuple[str, str, str | None]:
    effect = rule.get("effect")
    if effect == DENY:
        return DENY, f"Explicit DENY rule {idx}", "explicit_deny"
    if effect not in (ALLOW, REQUIRE):
        return DENY, f"Rule {idx} has an invalid effect", "invalid_rule"  # fail closed on corrupt data
    c = rule.get("constraints") or {}
    decision, reason, code = effect, f"Matched rule {idx} ({'allow' if effect == ALLOW else 'requires approval'})", None
    if any(c.get(k) is not None for k in _MONEY_KEYS):
        amount = req.amount_minor
        if amount is None:
            return DENY, f"Rule {idx} has amount limits but the request has no valid integer amount_minor", "amount_required"
        allowed_currency = c.get("currency") or "INR"
        if req.parameters.get("currency") != allowed_currency:
            return DENY, f"Rule {idx} requires currency {allowed_currency}", "currency"
        if c.get("max_amount_minor") is not None and amount > c["max_amount_minor"]:
            return DENY, f"Amount {amount} exceeds the hard cap of {c['max_amount_minor']} (rule {idx})", "over_limit"
        if c.get("budget_total_minor") is not None and budget_used + amount > c["budget_total_minor"]:
            return DENY, f"Amount {amount} would exceed the total budget of {c['budget_total_minor']} (rule {idx})", "over_budget"
        if c.get("approval_above_minor") is not None and amount > c["approval_above_minor"]:
            decision, reason, code = REQUIRE, f"Amount {amount} exceeds the approval threshold of {c['approval_above_minor']} (rule {idx})", "approval_threshold"
    return decision, reason, code


def evaluate_level(level: Level, req: Request) -> Evaluation:
    outcomes = [
        (i, *_decide_rule(i, rule, req, level.budget_used_minor))
        for i, rule in enumerate(level.rules)
        if matches(rule.get("tool"), req.tool)
        and matches(rule.get("action", "*"), req.action)
        and matches(rule.get("resource", "*"), req.resource)
    ]  # fmt: skip
    if not outcomes:
        return Evaluation(DENY, f"No rule grants tool '{_clip(req.tool)}' action '{_clip(req.action)}'", None, level.label, "no_rule")
    i, decision, reason, code = max(outcomes, key=lambda o: (_SEVERITY[o[1]], -o[0]))  # most restrictive; ties -> first rule
    return Evaluation(decision, reason, f"rule_{i}", level.label, code)


def evaluate_chain(levels: list[Level], req: Request) -> Evaluation:
    """levels[0] is the requesting agent, then its parent, ... up to the root. Most restrictive level wins."""
    if not levels:
        return Evaluation(DENY, "No authority is configured for this agent")
    results = [evaluate_level(level, req) for level in levels]
    idx, worst = max(enumerate(results), key=lambda t: (_SEVERITY[t[1].decision], -t[0]))
    if idx == 0:
        return worst
    return Evaluation(worst.decision, f"Limited by parent authority {worst.level}: {worst.reason}",
                      f"{worst.level}:{worst.matched_rule}" if worst.matched_rule else None, worst.level, worst.code)  # fmt: skip
