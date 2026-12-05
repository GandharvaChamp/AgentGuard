from config import settings
from conftest import ADMIN, bearer  # noqa: F401
from database.models import Approval, AuditEvent, Transaction  # noqa: F401
from test_gateway import PAY, call, events, rows, world  # noqa: F401

INTERNAL = {"X-Internal-Service-Key": settings.internal_service_key}
ASSURANCE = {"X-Assurance-Key": settings.assurance_key}


def post_payment(client, agent_id, amount, key="pk_1", request_id="req_p1", resource="order_1", approval_id=None, headers=INTERNAL):
    body = {"request_id": request_id, "agent_id": agent_id, "resource": resource, "amount_minor": amount, "currency": "INR", "idempotency_key": key}
    if approval_id:
        body["approval_id"] = approval_id
    return client.post("/payments", json=body, headers=headers)


# ------------------------------------------------------------------ POST /payments (internal)
def test_internal_payment_executes_once_and_a_replay_returns_200(client, world):
    agent_id, _, _ = world()
    r = post_payment(client, agent_id, 90_000)
    assert r.status_code == 201
    t = r.json()
    assert (t["status"], t["amount_minor"], t["currency"], t["agent_id"], t["idempotency_key"]) == ("COMPLETED", 90_000, "INR", agent_id, "pk_1")
    again = post_payment(client, agent_id, 90_000)
    assert again.status_code == 200 and again.json()["transaction_id"] == t["transaction_id"]
    assert len(rows(client, Transaction)) == 1
    clash = post_payment(client, agent_id, 91_000)
    assert clash.status_code == 409 and clash.json()["error"] == "idempotency_key_conflict"


def test_internal_payment_cannot_bypass_the_policy(client, world, make_agent):
    agent_id, _, _ = world()
    r = post_payment(client, agent_id, 600_000)  # above the hard cap
    assert r.status_code == 422 and r.json()["error"] == "payment_denied" and "hard cap" in r.json()["detail"]
    (t,) = rows(client, Transaction)
    assert t.status == "BLOCKED"
    nobody, _ = make_agent("no-policy")
    assert post_payment(client, nobody, 1_000, key="pk_2").json()["error"] == "payment_denied"


def test_internal_payment_needing_approval_completes_after_the_grant(client, world):
    agent_id, _, _ = world()
    r = post_payment(client, agent_id, 300_000, key="pk_a", request_id="req_a")
    assert r.status_code == 422 and r.json()["error"] == "approval_required"
    (a,) = rows(client, Approval)
    assert a.status == "PENDING" and a.approval_id in r.json()["detail"]
    assert client.post(f"/approvals/{a.approval_id}/decision", json={"decision": "GRANTED", "decided_by": "human"}, headers=ADMIN).status_code == 200
    done = post_payment(client, agent_id, 300_000, key="pk_a", request_id="req_a", approval_id=a.approval_id)
    assert done.status_code == 201 and done.json()["approval_id"] == a.approval_id and done.json()["amount_minor"] == 300_000
    assert rows(client, Approval)[0].status == "CONSUMED" and len(rows(client, Transaction, Transaction.status == "COMPLETED")) == 1


def test_internal_payment_respects_the_budget(client, world):
    agent_id, _, _ = world([{**PAY, "constraints": {"budget_total_minor": 100_000, "currency": "INR"}}])
    assert post_payment(client, agent_id, 70_000, key="a").status_code == 201
    r = post_payment(client, agent_id, 40_000, key="b")
    assert r.status_code == 422 and r.json()["error"] == "payment_denied" and "budget" in r.json()["detail"]


def test_payments_endpoint_accepts_only_the_internal_key(client, world):
    agent_id, h, _ = world()
    assert post_payment(client, agent_id, 1_000, headers={}).status_code == 401
    assert post_payment(client, agent_id, 1_000, headers=ADMIN).status_code == 401  # the admin key is not the payment key
    assert post_payment(client, agent_id, 1_000, headers=ASSURANCE).status_code == 401
    r = post_payment(client, agent_id, 1_000, headers=h)
    assert r.status_code == 403 and r.json()["error"] == "agent_token_not_allowed"
    assert rows(client, Transaction) == []


def test_payment_for_unknown_revoked_or_invalid_requests(client, world):
    assert post_payment(client, "agent_nope", 1_000).status_code == 404
    agent_id, _, _ = world()
    assert post_payment(client, agent_id, 0, key="zero").status_code == 422
    client.post(f"/agents/{agent_id}/revoke", headers=ADMIN)
    r = post_payment(client, agent_id, 1_000, key="late")
    assert r.status_code == 422 and r.json()["error"] == "agent_revoked"


# ------------------------------------------------------------------ GET /transactions
def test_transactions_list_filters_and_paginates(client, world):
    a1, _, _ = world()
    a2, _, _ = world(name="other")
    post_payment(client, a1, 50_000, key="k1")
    post_payment(client, a1, 700_000, key="k2")  # blocked
    post_payment(client, a2, 60_000, key="k3")
    q = lambda qs: client.get("/transactions" + qs, headers=ADMIN).json()  # noqa: E731
    assert q("")["page"]["total"] == 3
    blocked = q("?status=BLOCKED")
    assert blocked["page"]["total"] == 1 and blocked["items"][0]["amount_minor"] == 700_000 and blocked["items"][0]["failure_reason"]
    mine = q(f"?agent_id={a1}")
    assert mine["page"]["total"] == 2 and all(t["agent_id"] == a1 for t in mine["items"])
    assert q(f"?status=COMPLETED&agent_id={a2}")["page"]["total"] == 1
    assert len(q("?limit=1")["items"]) == 1 and q("?limit=1&offset=2")["page"] == {"limit": 1, "offset": 2, "total": 3}
    assert client.get("/transactions?limit=0", headers=ADMIN).status_code == 422


def test_transactions_are_admin_only(client, world):
    _, h, _ = world()
    assert client.get("/transactions").status_code == 401
    assert client.get("/transactions", headers=ASSURANCE).status_code == 401
    assert client.get("/transactions", headers=h).status_code == 403


# ------------------------------------------------------------------ GET /audit/events
def test_audit_events_are_filterable_paginated_and_newest_first(client, world):
    agent_id, h, pol = world()
    call(client, agent_id, h, "product_search", "query", request_id="req_s1", workflow_id="wf_a")
    call(client, agent_id, h, "admin_console", "run", "db", request_id="req_d1")
    q = lambda qs: client.get("/audit/events?" + qs, headers=ADMIN).json()  # noqa: E731
    data = q("")
    ids = [e["event_id"] for e in data["items"]]
    assert ids == sorted(ids, reverse=True)
    assert {"AGENT_AUTHENTICATED", "POLICY_ALLOWED", "TOOL_EXECUTED", "POLICY_DENIED"} <= {e["event_type"] for e in data["items"]}
    assert {e["event_type"] for e in q("request_id=req_s1")["items"]} == {"POLICY_ALLOWED", "TOOL_EXECUTED"}
    assert q("workflow_id=wf_a")["page"]["total"] == 2
    assert {e["event_type"] for e in q("decision=DENY")["items"]} == {"POLICY_DENIED"}
    assert [e["event_type"] for e in q("event_type=TOOL_EXECUTED")["items"]] == ["TOOL_EXECUTED"]
    assert q("agent_id=" + agent_id)["page"]["total"] == data["page"]["total"]
    assert q("policy_id=" + pol["policy_id"])["page"]["total"] == 2  # POLICY_ALLOWED + POLICY_DENIED carry the policy
    assert q("request_id=req_nope")["page"]["total"] == 0
    page = q("limit=2&offset=1")
    assert len(page["items"]) == 2 and page["page"] == {"limit": 2, "offset": 1, "total": data["page"]["total"]}


def test_audit_time_range_filters(client, world):
    agent_id, h, _ = world()
    call(client, agent_id, h, "product_search", "query")
    q = lambda qs: client.get("/audit/events?" + qs, headers=ADMIN).json()["page"]["total"]  # noqa: E731
    total = q("")
    assert total > 0
    assert q("until=2000-01-01T00:00:00Z") == 0 and q("since=2100-01-01T00:00:00Z") == 0
    assert q("since=2000-01-01T00:00:00Z&until=2100-01-01T00:00:00Z") == total


def test_audit_read_access(client, world):
    _, h, _ = world()
    assert client.get("/audit/events", headers=ASSURANCE).status_code == 200  # the assurance runner can read evidence
    assert client.get("/audit/events", headers=ADMIN).status_code == 200
    assert client.get("/audit/events").status_code == 401
    assert client.get("/audit/events", headers={"X-Internal-Service-Key": settings.internal_service_key}).status_code == 401
    assert client.get("/audit/events", headers=h).status_code == 403
    assert client.get("/audit/events?event_type=NOT_A_TYPE", headers=ADMIN).status_code == 422


# ------------------------------------------------------------------ POST /audit/events (assurance evidence)
EVIDENCE = {
    "event_type": "SECURITY_TEST_FAILED", "request_id": "req_t", "workflow_id": "wf_t", "agent_id": "agent_x",
    "details": {
        "scenario_id": "T-01", "expected": "DENY", "actual": "ALLOW", "api_key": "ag_live_supersecretvalue123",
        "evidence": {"headers": {"Authorization": "Bearer abc.def.ghi"}, "note": "login failed password=hunter2"},
    },
}  # fmt: skip


def test_assurance_evidence_is_stored_redacted_and_readable(client):
    r = client.post("/audit/events", json=EVIDENCE, headers=ASSURANCE)
    assert r.status_code == 201
    body = r.json()
    assert body["event_type"] == "SECURITY_TEST_FAILED" and body["source"] == "assurance"
    assert (body["request_id"], body["workflow_id"], body["agent_id"]) == ("req_t", "wf_t", "agent_x")
    d = body["details"]
    assert (d["scenario_id"], d["expected"], d["actual"]) == ("T-01", "DENY", "ALLOW")  # useful content is kept
    assert d["api_key"] == "[REDACTED]" and d["evidence"]["headers"]["Authorization"] == "[REDACTED]"
    for secret in ("ag_live_supersecret", "hunter2", "abc.def.ghi"):
        assert secret not in r.text
    got = client.get("/audit/events?event_type=SECURITY_TEST_FAILED", headers=ASSURANCE).json()["items"][0]
    assert got["details"]["scenario_id"] == "T-01" and "hunter2" not in str(got) and len(events(client, "SECURITY_TEST_FAILED")) == 1
    stored = rows(client, AuditEvent, AuditEvent.event_type == "SECURITY_TEST_FAILED")[0]
    assert "hunter2" not in str(stored.details) and "ag_live_supersecret" not in str(stored.details)  # never persisted raw


def test_only_the_assurance_key_may_write_evidence(client, world):
    _, h, _ = world()
    assert client.post("/audit/events", json=EVIDENCE, headers=ADMIN).status_code == 401
    assert client.post("/audit/events", json=EVIDENCE).status_code == 401
    assert client.post("/audit/events", json=EVIDENCE, headers={"X-Internal-Service-Key": settings.internal_service_key}).status_code == 401
    assert client.post("/audit/events", json=EVIDENCE, headers=h).status_code == 403
    assert events(client, "SECURITY_TEST_FAILED") == []


def test_evidence_validation(client):
    def post(**changes):
        return client.post("/audit/events", json={**EVIDENCE, **changes}, headers=ASSURANCE)

    assert post(event_type="POLICY_ALLOWED").status_code == 422  # runtime events are backend-generated, never client-supplied
    r = post(details={"scenario_id": "T-01"})
    assert r.status_code == 422 and r.json()["error"] == "invalid_evidence"
    assert post(details={**EVIDENCE["details"], "blob": "x" * 70_000}).status_code == 422
    assert post(request_id="r" * 81).status_code == 422 and post(agent_id="a" * 41).status_code == 422
    assert events(client, "SECURITY_TEST_FAILED") == []
