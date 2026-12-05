from datetime import timedelta

from sqlalchemy import select

from conftest import ADMIN, bearer
from database.models import Delegation, Transaction, utcnow
from policy_engine.engine import ALLOW, DENY, REQUIRE, Request
from policy_engine.service import effective_authority, evaluate_for_agent

PAY_RULE = {"tool": "payment", "action": "execute", "resource": "*", "effect": "ALLOW",
            "constraints": {"max_amount_minor": 500000, "approval_above_minor": 100000, "currency": "INR"}}  # fmt: skip
SEARCH_RULE = {"tool": "product_search", "action": "query", "effect": "ALLOW"}


def pay(amount):
    return Request("payment", "execute", "order_1", {"amount_minor": amount, "currency": "INR"})


def new_policy(client, rules, name="shopping"):
    r = client.post("/policies", json={"name": name, "rules": rules}, headers=ADMIN)
    assert r.status_code == 201, r.text
    return r.json()


def assign(client, agent_id, policy_id, **body):
    return client.post(f"/agents/{agent_id}/policies", json={"policy_id": policy_id, **body}, headers=ADMIN)


def make_child(client, parent_id, scope, expires_in=None):
    child_id = client.post("/agents", json={"name": "child"}, headers=ADMIN).json()["agent"]["agent_id"]
    with client.session_factory() as db:
        db.add(Delegation(parent_agent_id=parent_id, child_agent_id=child_id, scope=scope,
                          expires_at=(utcnow() + expires_in) if expires_in else None))  # fmt: skip
        db.commit()
    return child_id


def evaluate(client, agent_id, req):
    with client.session_factory() as db:
        return evaluate_for_agent(db, agent_id, req)


# ------------------------------------------------------------------ POST /policies, GET /policies
def test_create_policy_versions_immutably_per_name(client):
    p1 = new_policy(client, [PAY_RULE])
    p2 = new_policy(client, [SEARCH_RULE])
    other = new_policy(client, [SEARCH_RULE], name="other")
    assert (p1["version"], p2["version"], other["version"]) == (1, 2, 1) and p1["policy_id"] != p2["policy_id"]
    assert p1["rules"][0]["constraints"]["max_amount_minor"] == 500000 and p1["rules"][0]["effect"] == "ALLOW"
    assert p1["rules"][0]["action"] == "execute" and p2["rules"][0]["resource"] == "*"  # defaults are applied


def test_list_policies_filters_by_name_and_paginates(client):
    for _ in range(3):
        new_policy(client, [SEARCH_RULE])
    new_policy(client, [SEARCH_RULE], name="other")
    page = client.get("/policies?name=shopping&limit=2", headers=ADMIN).json()
    assert [p["version"] for p in page["items"]] == [3, 2] and page["page"] == {"limit": 2, "offset": 0, "total": 3}
    assert client.get("/policies", headers=ADMIN).json()["page"]["total"] == 4


def test_invalid_policies_are_rejected_with_422(client):
    assert client.post("/policies", json={"name": "p", "rules": []}, headers=ADMIN).status_code == 422
    assert client.post("/policies", json={"rules": [SEARCH_RULE]}, headers=ADMIN).json()["error"] == "validation_error"
    bad = {**SEARCH_RULE, "resource": "or*der"}
    r = client.post("/policies", json={"name": "p", "rules": [bad]}, headers=ADMIN)
    assert r.status_code == 422 and r.json()["error"] == "invalid_policy"
    deny_cap = {"tool": "x", "effect": "DENY", "constraints": {"max_amount_minor": 1}}
    assert client.post("/policies", json={"name": "p", "rules": [deny_cap]}, headers=ADMIN).json()["error"] == "invalid_policy"
    float_cap = {"tool": "x", "effect": "ALLOW", "constraints": {"max_amount_minor": 10.5}}
    assert client.post("/policies", json={"name": "p", "rules": [float_cap]}, headers=ADMIN).status_code == 422
    assert client.get("/policies", headers=ADMIN).json()["page"]["total"] == 0  # nothing partially saved


def test_policy_endpoints_are_control_plane_only(client, make_agent, get_token):
    agent_id, key = make_agent()
    body = {"name": "p", "rules": [SEARCH_RULE]}
    assert client.post("/policies", json=body).status_code == 401
    r = client.post("/policies", json=body, headers=bearer(get_token(agent_id, key)))
    assert r.status_code == 403 and r.json()["error"] == "agent_token_not_allowed"  # T-03: no self-escalation
    pol = new_policy(client, [SEARCH_RULE])
    r = client.post(f"/agents/{agent_id}/policies", json={"policy_id": pol["policy_id"]}, headers=bearer(get_token(agent_id, key)))
    assert r.status_code == 403
    assert evaluate(client, agent_id, Request("product_search", "query"))[0].decision == DENY  # nothing was granted


# ------------------------------------------------------------------ assignment
def test_assign_returns_the_policy_version_and_enforces_it(client, make_agent):
    agent_id, _ = make_agent()
    pol = new_policy(client, [PAY_RULE])
    r = assign(client, agent_id, pol["policy_id"])
    assert r.status_code == 201 and r.json()["policy_version"] == 1 and r.json()["agent_id"] == agent_id
    d, ref = evaluate(client, agent_id, pay(50_000))
    assert d.decision == ALLOW and (ref.policy_id, ref.version) == (pol["policy_id"], 1)
    assert evaluate(client, agent_id, pay(200_000))[0].decision == REQUIRE
    assert evaluate(client, agent_id, pay(600_000))[0].decision == DENY
    assert evaluate(client, agent_id, Request("admin_console", "run"))[0].decision == DENY


def test_agent_with_no_policy_is_denied_everything(client, make_agent):
    agent_id, _ = make_agent()
    d, ref = evaluate(client, agent_id, Request("product_search", "query"))
    assert d.decision == DENY and ref is None


def test_a_new_assignment_supersedes_the_previous_one_and_new_versions_must_be_reassigned(client, make_agent):
    agent_id, _ = make_agent()
    v1 = new_policy(client, [SEARCH_RULE])
    v2 = new_policy(client, [PAY_RULE])
    assign(client, agent_id, v1["policy_id"])
    assert evaluate(client, agent_id, Request("product_search", "query"))[0].decision == ALLOW
    assign(client, agent_id, v2["policy_id"])
    d, ref = evaluate(client, agent_id, Request("product_search", "query"))
    assert d.decision == DENY and ref.version == 2  # v1's grant is gone, not stacked


def test_expired_assignment_stops_applying(client, make_agent):
    agent_id, _ = make_agent()
    pol = new_policy(client, [SEARCH_RULE])
    assert assign(client, agent_id, pol["policy_id"], expires_at=(utcnow() - timedelta(seconds=1)).isoformat()).status_code == 422
    assert assign(client, agent_id, pol["policy_id"], expires_at=(utcnow() + timedelta(hours=1)).isoformat()).status_code == 201
    from database.models import PolicyAssignment
    with client.session_factory() as db:
        a = db.scalars(select(PolicyAssignment)).one()
        a.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert evaluate(client, agent_id, Request("product_search", "query"))[0].decision == DENY


def test_assignment_error_cases(client, make_agent):
    agent_id, _ = make_agent()
    pol = new_policy(client, [SEARCH_RULE])
    assert assign(client, "agent_nope", pol["policy_id"]).status_code == 404
    assert assign(client, agent_id, "policy_nope").status_code == 404
    child_id = make_child(client, agent_id, [SEARCH_RULE])
    r = assign(client, child_id, pol["policy_id"])
    assert r.status_code == 422 and r.json()["error"] == "delegated_agent"  # authority only via delegation scope
    client.post(f"/agents/{agent_id}/revoke", headers=ADMIN)
    assert assign(client, agent_id, pol["policy_id"]).json()["error"] == "agent_revoked"


# ------------------------------------------------------------------ delegation + attenuation
def test_child_authority_is_only_its_scope_intersected_with_the_parent(client, make_agent):
    parent_id, _ = make_agent("parent")
    assign(client, parent_id, new_policy(client, [PAY_RULE, SEARCH_RULE])["policy_id"])
    child_scope = [{**PAY_RULE, "constraints": {"max_amount_minor": 300000, "currency": "INR"}}]
    child_id = make_child(client, parent_id, child_scope)
    assert evaluate(client, child_id, pay(90_000))[0].decision == ALLOW  # inside both
    d, _ = evaluate(client, child_id, pay(250_000))
    assert d.decision == REQUIRE and d.level == parent_id  # the parent's approval threshold applies to the child too
    d, _ = evaluate(client, child_id, pay(400_000))
    assert d.decision == DENY and d.level == child_id  # child's own cap
    assert evaluate(client, child_id, Request("product_search", "query"))[0].decision == DENY  # no inheritance
    wide = make_child(client, parent_id, [{**PAY_RULE, "constraints": {"max_amount_minor": 900000, "currency": "INR"}}])
    d, _ = evaluate(client, wide, pay(600_000))
    assert d.decision == DENY and d.level == parent_id and "parent authority" in d.reason  # cannot exceed the parent


def test_tightening_the_parent_immediately_constrains_existing_children(client, make_agent):
    parent_id, _ = make_agent("parent")
    assign(client, parent_id, new_policy(client, [PAY_RULE])["policy_id"])
    child_id = make_child(client, parent_id, [PAY_RULE])
    assert evaluate(client, child_id, pay(90_000))[0].decision == ALLOW
    tight = {**PAY_RULE, "constraints": {"max_amount_minor": 50_000, "currency": "INR"}}
    assign(client, parent_id, new_policy(client, [tight])["policy_id"])
    assert evaluate(client, child_id, pay(90_000))[0].decision == DENY
    assign(client, parent_id, new_policy(client, [SEARCH_RULE], name="no-pay")["policy_id"])
    assert evaluate(client, child_id, pay(1))[0].decision == DENY  # parent lost the grant -> child lost it too


def test_expired_or_revoked_delegation_gives_the_child_no_authority(client, make_agent):
    parent_id, _ = make_agent("parent")
    assign(client, parent_id, new_policy(client, [PAY_RULE])["policy_id"])
    child_id = make_child(client, parent_id, [PAY_RULE])
    assert evaluate(client, child_id, pay(1000))[0].decision == ALLOW
    with client.session_factory() as db:
        d = db.scalars(select(Delegation)).one()
        d.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert evaluate(client, child_id, pay(1000))[0].decision == DENY


def test_policy_ref_for_a_child_is_the_root_policy_version(client, make_agent):
    parent_id, _ = make_agent("parent")
    pol = new_policy(client, [PAY_RULE])
    assign(client, parent_id, pol["policy_id"])
    child_id = make_child(client, parent_id, [PAY_RULE])
    assert evaluate(client, child_id, pay(1000))[1].policy_id == pol["policy_id"]
    with client.session_factory() as db:
        assert [lv.label for lv in effective_authority(db, child_id).levels] == [child_id, parent_id]


# ------------------------------------------------------------------ budget (spend counted from COMPLETED transactions)
def _spend(client, agent_id, amount, status="COMPLETED", key="k"):
    with client.session_factory() as db:
        db.add(Transaction(request_id="r_" + key, agent_id=agent_id, amount_minor=amount, currency="INR", status=status, idempotency_key=key))
        db.commit()


def test_budget_uses_completed_spend_only_and_includes_delegated_children(client, make_agent):
    parent_id, _ = make_agent("parent")
    budget_rule = {**PAY_RULE, "constraints": {"budget_total_minor": 100_000, "currency": "INR"}}
    assign(client, parent_id, new_policy(client, [budget_rule])["policy_id"])
    assert evaluate(client, parent_id, pay(100_000))[0].decision == ALLOW
    _spend(client, parent_id, 40_000, key="a")
    _spend(client, parent_id, 999_999, status="BLOCKED", key="b")  # blocked payments do not consume budget
    assert evaluate(client, parent_id, pay(60_000))[0].decision == ALLOW
    assert evaluate(client, parent_id, pay(60_001))[0].decision == DENY
    child_id = make_child(client, parent_id, [PAY_RULE])
    _spend(client, child_id, 30_000, key="c")  # the child's spend counts against the parent's budget
    assert evaluate(client, parent_id, pay(30_001))[0].decision == DENY
    assert evaluate(client, child_id, pay(30_000))[0].decision == ALLOW  # still within the parent's remaining 30000
    assert evaluate(client, child_id, pay(30_001))[0].decision == DENY
