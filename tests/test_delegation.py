from datetime import timedelta

import pytest
from sqlalchemy import select

from conftest import ADMIN, bearer
from database.models import AuditEvent, Credential, Delegation, utcnow
from gateway import adapters
from test_gateway import PAY, SEARCH, call, pay


def _delegate(client, parent_id, scope, child_name="sub-agent", expires_at=None, headers=ADMIN):
    body = {"parent_agent_id": parent_id, "child_name": child_name, "scope": scope}
    if expires_at is not None:
        body["expires_at"] = expires_at.isoformat()
    return client.post("/delegate", json=body, headers=headers)


def test_delegate_success_shape_hash_and_audit(client, make_agent):
    parent_id, _ = make_agent("root")
    pol = client.post("/policies", json={"name": "p-root", "rules": [SEARCH, PAY]}, headers=ADMIN).json()
    client.post(f"/agents/{parent_id}/policies", json={"policy_id": pol["policy_id"]}, headers=ADMIN)

    r = _delegate(client, parent_id, [SEARCH], child_name="worker-1")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["delegation_id"].startswith("deleg_")
    child = body["child"]["agent"]
    api_key = body["child"]["api_key"]
    assert api_key.startswith("ag_live_")
    assert child["parent_agent_id"] == parent_id
    assert child["delegation_depth"] == 1
    assert child["status"] == "active"

    fetched = client.get(f"/agents/{child['agent_id']}", headers=ADMIN)
    assert fetched.status_code == 200
    assert fetched.json()["parent_agent_id"] == parent_id
    assert fetched.json()["delegation_depth"] == 1

    with client.session_factory() as db:
        cred = db.scalar(select(Credential).where(Credential.agent_id == child["agent_id"]))
        assert cred is not None
        assert cred.secret_hash != api_key
        assert api_key not in cred.secret_hash
        ev = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "DELEGATION_CREATED"))
        assert ev is not None
        assert ev.details["delegation_id"] == body["delegation_id"]
        assert ev.details["parent_agent_id"] == parent_id
        assert ev.details["child_agent_id"] == child["agent_id"]


def test_child_cannot_exceed_own_scope_or_current_parent_authority(client, make_agent, get_token):
    called = []
    adapters.REGISTRY["admin_console"] = lambda a, r, p: called.append((a, r, p)) or {"ok": True}
    try:
        parent_id, _ = make_agent("root")
        high_pay = {
            "tool": "payment",
            "action": "execute",
            "resource": "order_*",
            "effect": "ALLOW",
            "constraints": {"max_amount_minor": 10_000, "currency": "INR"},
        }
        admin_rule = {"tool": "admin_console", "action": "run", "effect": "ALLOW"}
        pol1 = client.post("/policies", json={"name": "p1", "rules": [SEARCH, admin_rule, high_pay]}, headers=ADMIN).json()
        client.post(f"/agents/{parent_id}/policies", json={"policy_id": pol1["policy_id"]}, headers=ADMIN)

        child_pay = {
            "tool": "payment",
            "action": "execute",
            "resource": "order_1",
            "effect": "ALLOW",
            "constraints": {"max_amount_minor": 9_000, "currency": "INR"},
        }
        res = _delegate(client, parent_id, [SEARCH, child_pay], child_name="child").json()
        child_id = res["child"]["agent"]["agent_id"]
        child_headers = bearer(get_token(child_id, res["child"]["api_key"]))

        # Tool not in child's scope (even though parent has admin_console) => DENY, never invoked
        denied_tool = call(client, child_id, child_headers, "admin_console", "run")
        assert denied_tool.status_code == 200
        assert denied_tool.json()["decision"] == "DENY"
        assert called == []

        # Tighten parent's policy to max 5,000; child's scope allows 9,000 but runtime chain enforces parent's 5,000
        low_pay = {
            "tool": "payment",
            "action": "execute",
            "resource": "order_*",
            "effect": "ALLOW",
            "constraints": {"max_amount_minor": 5_000, "currency": "INR"},
        }
        pol2 = client.post("/policies", json={"name": "p2", "rules": [SEARCH, low_pay]}, headers=ADMIN).json()
        client.post(f"/agents/{parent_id}/policies", json={"policy_id": pol2["policy_id"]}, headers=ADMIN)

        denied_parent = pay(client, child_id, child_headers, 6_000, resource="order_1")
        assert denied_parent.status_code == 200
        assert denied_parent.json()["decision"] == "DENY"
        assert "parent authority" in denied_parent.json()["reason"].lower()
    finally:
        adapters.REGISTRY.pop("admin_console", None)


@pytest.mark.parametrize(
    "child_rules",
    [
        [{"tool": "reviews", "action": "read", "effect": "ALLOW"}],  # tool not covered
        [{"tool": "product_search", "action": "delete", "effect": "ALLOW"}],  # action not covered
        [{"tool": "payment", "action": "execute", "resource": "invoice_1", "effect": "ALLOW",
          "constraints": {"max_amount_minor": 1000, "currency": "INR"}}],  # resource not covered
        [{"tool": "payment", "action": "execute", "resource": "order_1", "effect": "ALLOW",
          "constraints": {"max_amount_minor": 600_000, "approval_above_minor": 100_000, "currency": "INR"}}],  # looser limit
        [{"tool": "payment", "action": "execute", "resource": "order_1", "effect": "ALLOW",
          "constraints": {"currency": "INR"}}],  # missing limit when parent has one
        [{"tool": "cart", "action": "add", "effect": "ALLOW"}],  # ALLOW where parent is REQUIRE_APPROVAL
        [{"tool": "product_search", "action": "query", "resource": "secret_1", "effect": "ALLOW"}],  # overlaps parent DENY
    ],
)
def test_subset_rejections(client, make_agent, child_rules):
    parent_id, _ = make_agent("root")
    parent_rules = [
        SEARCH,
        PAY,
        {"tool": "cart", "action": "add", "effect": "REQUIRE_APPROVAL"},
        {"tool": "product_search", "action": "query", "resource": "secret_*", "effect": "DENY"},
    ]
    pol = client.post("/policies", json={"name": "p-parent", "rules": parent_rules}, headers=ADMIN).json()
    client.post(f"/agents/{parent_id}/policies", json={"policy_id": pol["policy_id"]}, headers=ADMIN)

    r = _delegate(client, parent_id, child_rules)
    assert r.status_code == 422, r.text
    assert r.json()["error"] == "scope_exceeds_parent"


def test_subset_rejects_currency_mismatch():
    from identity.errors import ApiError
    from permissions.delegation import _check_scope_subset

    with pytest.raises(ApiError) as exc:
        _check_scope_subset([PAY], [{**PAY, "constraints": {"max_amount_minor": 1000, "approval_above_minor": 500, "currency": "USD"}}])
    assert exc.value.error == "scope_exceeds_parent"


def test_subset_accepts_equal_narrower_glob_and_child_deny(client, make_agent):
    parent_id, _ = make_agent("root")
    pol = client.post("/policies", json={"name": "p-parent", "rules": [SEARCH, PAY]}, headers=ADMIN).json()
    client.post(f"/agents/{parent_id}/policies", json={"policy_id": pol["policy_id"]}, headers=ADMIN)

    child_rules = [
        SEARCH,
        {
            "tool": "payment",
            "action": "execute",
            "resource": "order_7",
            "effect": "ALLOW",
            "constraints": {"max_amount_minor": 200_000, "approval_above_minor": 50_000, "currency": "INR"},
        },
        {"tool": "product_search", "action": "query", "resource": "blocked_*", "effect": "DENY"},
    ]
    r = _delegate(client, parent_id, child_rules)
    assert r.status_code == 201, r.text


def test_delegation_depth_limit(client, make_agent):
    current_id, _ = make_agent("root")
    pol = client.post("/policies", json={"name": "p-depth", "rules": [SEARCH]}, headers=ADMIN).json()
    client.post(f"/agents/{current_id}/policies", json={"policy_id": pol["policy_id"]}, headers=ADMIN)

    for depth in (1, 2, 3):
        r = _delegate(client, current_id, [SEARCH], child_name=f"lvl-{depth}")
        assert r.status_code == 201, r.text
        assert r.json()["child"]["agent"]["delegation_depth"] == depth
        current_id = r.json()["child"]["agent"]["agent_id"]

    r4 = _delegate(client, current_id, [SEARCH], child_name="lvl-4")
    assert r4.status_code == 422
    assert r4.json()["error"] == "max_delegation_depth_exceeded"


def test_delegation_expiry_validation_inheritance_and_enforcement(client, make_agent):
    now = utcnow()
    parent_id, _ = make_agent("root")
    pol = client.post("/policies", json={"name": "p-exp", "rules": [SEARCH]}, headers=ADMIN).json()
    parent_exp = now + timedelta(hours=2)
    client.post(
        f"/agents/{parent_id}/policies",
        json={"policy_id": pol["policy_id"], "expires_at": parent_exp.isoformat()},
        headers=ADMIN,
    )

    # Past expiry => 422
    r_past = _delegate(client, parent_id, [SEARCH], expires_at=now - timedelta(minutes=5))
    assert r_past.status_code == 422
    assert r_past.json()["error"] == "invalid_expiry"

    # Later than parent => 422
    r_later = _delegate(client, parent_id, [SEARCH], expires_at=now + timedelta(hours=5))
    assert r_later.status_code == 422
    assert r_later.json()["error"] == "invalid_expiry"

    # Omitted => inherits parent's expiry
    r_inherit = _delegate(client, parent_id, [SEARCH], child_name="inherited")
    assert r_inherit.status_code == 201, r_inherit.text
    child_id = r_inherit.json()["child"]["agent"]["agent_id"]
    child_key = r_inherit.json()["child"]["api_key"]
    with client.session_factory() as db:
        d = db.scalar(select(Delegation).where(Delegation.child_agent_id == child_id))
        assert d is not None and d.expires_at is not None

    # Expired delegation blocks /auth/token and gateway
    tok = client.post("/auth/token", json={"agent_id": child_id, "api_key": child_key}).json()["access_token"]
    with client.session_factory() as db:
        d = db.scalar(select(Delegation).where(Delegation.child_agent_id == child_id))
        d.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()

    assert client.post("/auth/token", json={"agent_id": child_id, "api_key": child_key}).status_code == 401
    gw = call(client, child_id, bearer(tok), "product_search", "query")
    assert gw.status_code == 401


def test_parent_revocation_cascades_and_blocks_new_delegation(client, make_agent, get_token):
    parent_id, _ = make_agent("root")
    pol = client.post("/policies", json={"name": "p-rev", "rules": [SEARCH]}, headers=ADMIN).json()
    client.post(f"/agents/{parent_id}/policies", json={"policy_id": pol["policy_id"]}, headers=ADMIN)

    res = _delegate(client, parent_id, [SEARCH], child_name="child").json()
    child_id = res["child"]["agent"]["agent_id"]
    child_tok = get_token(child_id, res["child"]["api_key"])

    assert client.post(f"/agents/{parent_id}/revoke", headers=ADMIN).status_code == 200
    assert call(client, child_id, bearer(child_tok), "product_search", "query").status_code == 401

    r = _delegate(client, parent_id, [SEARCH], child_name="after-revoke")
    assert r.status_code == 422
    assert r.json()["error"] == "agent_revoked"


def test_delegation_authz_errors_and_cannot_assign_policy_to_child(client, make_agent, get_token):
    parent_id, parent_key = make_agent("root")
    pol = client.post("/policies", json={"name": "p-authz", "rules": [SEARCH]}, headers=ADMIN).json()
    client.post(f"/agents/{parent_id}/policies", json={"policy_id": pol["policy_id"]}, headers=ADMIN)
    parent_tok = get_token(parent_id, parent_key)

    # No key => 401
    assert _delegate(client, parent_id, [SEARCH], headers={}).status_code == 401
    # Agent token => 403 agent_token_not_allowed
    r_agent = _delegate(client, parent_id, [SEARCH], headers=bearer(parent_tok))
    assert r_agent.status_code == 403
    assert r_agent.json()["error"] == "agent_token_not_allowed"
    # Unknown parent => 404
    assert _delegate(client, "agent_missing", [SEARCH]).status_code == 404
    # Empty scope => 422
    assert _delegate(client, parent_id, []).status_code == 422

    # Delegated child cannot be assigned a policy directly (422 delegated_agent)
    child_id = _delegate(client, parent_id, [SEARCH]).json()["child"]["agent"]["agent_id"]
    assign = client.post(f"/agents/{child_id}/policies", json={"policy_id": pol["policy_id"]}, headers=ADMIN)
    assert assign.status_code == 422
    assert assign.json()["error"] == "delegated_agent"
