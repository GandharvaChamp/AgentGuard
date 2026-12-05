"""Pure evaluator tests: no database. Every row is one behaviour of the contract's policy semantics."""
import copy

import pytest

from policy_engine.engine import ALLOW, DENY, REQUIRE, Level, Request, evaluate_chain, evaluate_level, matches
from policy_engine.validate import PolicyValidationError, validate_rules


def rule(tool="payment", action="execute", resource="*", effect=ALLOW, **constraints):
    r = {"tool": tool, "action": action, "resource": resource, "effect": effect}
    if constraints:
        r["constraints"] = constraints
    return r


def pay(amount=1000, currency="INR", resource="order_1", **extra):
    return Request("payment", "execute", resource, {"amount_minor": amount, "currency": currency, **extra})


def decide(rules, req, used=0):
    return evaluate_level(Level("agent_x", rules, used), req)


# ---- matching and default deny
@pytest.mark.parametrize("pattern,value,expected", [
    ("*", "anything", True), ("*", None, True), ("order_1", "order_1", True), ("order_1", "order_10", False),
    ("order_*", "order_99", True), ("order_*", "xorder_99", False), ("order_*", None, False), ("order_1", None, False),
    ("Order_1", "order_1", False), (None, "x", False),
])  # fmt: skip
def test_pattern_matching(pattern, value, expected):
    assert matches(pattern, value) is expected


def test_default_is_deny_with_no_rules_or_no_match():
    assert decide([], pay()).decision == DENY
    r = decide([rule(tool="product_search")], pay())
    assert r.decision == DENY and r.matched_rule is None and "No rule grants" in r.reason


def test_allow_exact_wildcard_and_prefix_glob():
    assert decide([rule(effect=ALLOW)], pay()).decision == ALLOW
    assert decide([rule(tool="*", action="*", resource="*")], pay()).decision == ALLOW
    assert decide([rule(resource="order_*")], pay(resource="order_7")).decision == ALLOW
    assert decide([rule(resource="order_*")], pay(resource="invoice_7")).decision == DENY
    assert decide([rule(resource="order_*")], Request("payment", "execute", None, {})).decision == DENY


def test_explicit_deny_overrides_allow_in_any_order():
    for rules in ([rule(effect=ALLOW), rule(effect=DENY)], [rule(effect=DENY), rule(effect=ALLOW)]):
        r = decide(rules, pay())
        assert r.decision == DENY and "Explicit DENY" in r.reason
    assert decide([rule(tool="*", effect=ALLOW), rule(resource="order_*", effect=DENY)], pay()).decision == DENY


# ---- money
def test_hard_cap_is_deny_and_equality_is_allowed():
    rules = [rule(max_amount_minor=5000)]
    assert decide(rules, pay(5000)).decision == ALLOW
    r = decide(rules, pay(5001))
    assert r.decision == DENY and "hard cap" in r.reason


def test_approval_threshold_is_strictly_greater_than():
    rules = [rule(approval_above_minor=1000)]
    assert decide(rules, pay(1000)).decision == ALLOW
    r = decide(rules, pay(1001))
    assert r.decision == REQUIRE and r.matched_rule == "rule_0"


def test_cap_beats_approval_threshold():
    rules = [rule(max_amount_minor=5000, approval_above_minor=1000)]
    assert [decide(rules, pay(a)).decision for a in (1000, 1001, 5000, 5001)] == [ALLOW, REQUIRE, REQUIRE, DENY]


def test_require_approval_effect_without_constraints():
    assert decide([rule(effect=REQUIRE)], pay()).decision == REQUIRE


def test_budget_counts_prior_spend_and_equality_is_allowed():
    rules = [rule(budget_total_minor=10_000)]
    assert decide(rules, pay(4000), used=6000).decision == ALLOW
    r = decide(rules, pay(4001), used=6000)
    assert r.decision == DENY and "budget" in r.reason


@pytest.mark.parametrize("params", [
    {}, {"currency": "INR"}, {"amount_minor": 100}, {"amount_minor": "100", "currency": "INR"},
    {"amount_minor": 10.5, "currency": "INR"}, {"amount_minor": True, "currency": "INR"},
    {"amount_minor": -5, "currency": "INR"}, {"amount_minor": 100, "currency": "USD"}, {"amount_minor": 100, "currency": "inr"},
])  # fmt: skip
def test_money_rules_fail_closed_on_missing_or_malformed_amount_or_currency(params):
    assert decide([rule(max_amount_minor=5000)], Request("payment", "execute", "o", params)).decision == DENY


def test_rules_without_money_limits_ignore_the_amount():
    assert decide([rule(tool="product_search", action="query")], Request("product_search", "query", None, {"amount_minor": "junk"})).decision == ALLOW


def test_most_restrictive_overlapping_rule_wins_and_cannot_be_loosened():
    rules = [rule(tool="*", action="*", resource="*", effect=ALLOW), rule(approval_above_minor=100)]
    assert decide(rules, pay(500)).decision == REQUIRE  # the broad ALLOW cannot override the narrower threshold
    assert decide(rules, pay(50)).decision == ALLOW


# ---- delegation chain
def chain(child, parent, grandparent=None):
    levels = [Level("child", child), Level("parent", parent)]
    return levels + ([Level("root", grandparent)] if grandparent is not None else [])


def test_child_cannot_exceed_parent_cap():
    levels = chain([rule(max_amount_minor=9000)], [rule(max_amount_minor=5000)])
    assert evaluate_chain(levels, pay(5000)).decision == ALLOW
    r = evaluate_chain(levels, pay(6000))
    assert r.decision == DENY and r.level == "parent" and "parent authority" in r.reason and r.matched_rule == "parent:rule_0"


def test_parent_deny_or_missing_grant_blocks_the_child():
    assert evaluate_chain(chain([rule()], [rule(effect=DENY)]), pay()).decision == DENY
    assert evaluate_chain(chain([rule()], []), pay()).decision == DENY  # tightened/emptied parent -> child loses authority
    assert evaluate_chain(chain([], [rule()]), pay()).decision == DENY  # parent allows, but the child was never granted it


def test_parent_approval_requirement_propagates_and_child_own_restriction_wins_ties():
    assert evaluate_chain(chain([rule()], [rule(approval_above_minor=100)]), pay(500)).decision == REQUIRE
    r = evaluate_chain(chain([rule(approval_above_minor=100)], [rule(approval_above_minor=100)]), pay(500))
    assert r.decision == REQUIRE and r.level == "child"


def test_three_level_chain_uses_the_tightest_level():
    levels = chain([rule()], [rule(max_amount_minor=9000)], [rule(max_amount_minor=2000)])
    assert evaluate_chain(levels, pay(2000)).decision == ALLOW and evaluate_chain(levels, pay(2001)).level == "root"


def test_empty_chain_is_deny():
    assert evaluate_chain([], pay()).decision == DENY


# ---- purity
def test_evaluation_is_deterministic_and_never_mutates_its_inputs():
    rules = [rule(max_amount_minor=5000, approval_above_minor=1000), rule(effect=DENY, resource="blocked_*")]
    req, before = pay(2000), copy.deepcopy(rules)
    assert [decide(rules, req) for _ in range(3)] == [decide(rules, req)] * 3
    assert rules == before and req.parameters == {"amount_minor": 2000, "currency": "INR"}


# ---- validation
def test_validation_accepts_good_rules():
    validate_rules([rule(), rule(tool="*", resource="order_*"), rule(effect=DENY, resource="admin_*"), rule(max_amount_minor=5000, approval_above_minor=5000)])


@pytest.mark.parametrize("bad,msg", [
    ([], "at least one"),
    ([rule(resource="or*der")], "prefix glob"), ([rule(tool="pay?")], "prefix glob"), ([rule(action="a**")], "prefix glob"),
    ([rule(resource="")], "prefix glob"), ([rule(effect="MAYBE")], "effect"),
    ([rule(effect=DENY, max_amount_minor=1)], "DENY"),
    ([rule(max_amount_minor=1.5)], "integer"), ([rule(max_amount_minor=-1)], "integer"), ([rule(budget_total_minor=True)], "integer"),
    ([rule(max_amount_minor=100, approval_above_minor=200)], "must not exceed"),
])  # fmt: skip
def test_validation_rejects_bad_rules(bad, msg):
    with pytest.raises(PolicyValidationError, match=msg):
        validate_rules(bad)
