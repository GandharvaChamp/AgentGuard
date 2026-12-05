from datetime import timedelta

from conftest import ADMIN, bearer  # noqa: F401
from database.models import Transaction, utcnow
from test_gateway import call, events, pay, resume, rows, set_approval, world  # noqa: F401


def pending(client, world, amount=300_000):
    agent_id, h, _ = world()
    out = pay(client, agent_id, h, amount, key="pay_a", request_id="req_a").json()
    assert out["decision"] == "REQUIRE_APPROVAL"
    return agent_id, h, out["approval_id"]


def decide(client, approval_id, decision="GRANTED", **extra):
    return client.post(f"/approvals/{approval_id}/decision", json={"decision": decision, "decided_by": "human@example.com", **extra}, headers=ADMIN)


def status_of(client, approval_id):
    return client.get(f"/approvals/{approval_id}", headers=ADMIN).json()["status"]


def test_approval_queue_lists_filters_and_paginates(client, world):
    a1, _, id1 = pending(client, world)
    a2, h2, _ = world(name="other")
    id2 = pay(client, a2, h2, 200_000, key="pay_b", request_id="req_b").json()["approval_id"]
    page = client.get("/approvals", headers=ADMIN).json()
    assert page["page"]["total"] == 2 and {i["approval_id"] for i in page["items"]} == {id1, id2}
    first = next(i for i in page["items"] if i["approval_id"] == id1)
    assert first["status"] == "PENDING" and first["agent_id"] == a1 and first["policy_version"] == 1
    assert first["amount_minor"] == 300_000 and first["currency"] == "INR" and first["description"] == "Pay INR 3,000.00 for order_1"
    assert client.get(f"/approvals?agent_id={a1}", headers=ADMIN).json()["page"]["total"] == 1
    assert client.get("/approvals?status=GRANTED", headers=ADMIN).json()["page"]["total"] == 0
    assert len(client.get("/approvals?limit=1", headers=ADMIN).json()["items"]) == 1
    assert client.get("/approvals?limit=0", headers=ADMIN).status_code == 422


def test_queue_is_admin_only(client, world):
    _, h, _ = pending(client, world)
    assert client.get("/approvals").status_code == 401
    r = client.get("/approvals", headers=h)
    assert r.status_code == 403 and r.json()["error"] == "agent_token_not_allowed"


def test_an_agent_can_read_only_its_own_approval(client, world):
    _, h1, id1 = pending(client, world)
    _, h2, _ = world(name="other")
    assert client.get(f"/approvals/{id1}", headers=ADMIN).status_code == 200
    mine = client.get(f"/approvals/{id1}", headers=h1)
    assert mine.status_code == 200 and mine.json()["approval_id"] == id1
    assert client.get(f"/approvals/{id1}", headers=h2).status_code == 404  # someone else's approval looks absent
    assert client.get("/approvals/approval_nope", headers=ADMIN).status_code == 404
    assert client.get(f"/approvals/{id1}").status_code == 401


def test_grant_is_audited_and_the_agent_then_resumes_end_to_end(client, world):
    agent_id, h, aid = pending(client, world)
    r = decide(client, aid, "GRANTED", note="approved via test")
    assert r.status_code == 200
    assert r.json()["status"] == "GRANTED" and r.json()["decided_by"] == "human@example.com" and r.json()["decided_at"]
    assert client.get(f"/approvals/{aid}", headers=h).json()["status"] == "GRANTED"  # the agent can poll it
    (ev,) = events(client, "APPROVAL_GRANTED")
    assert (ev.request_id, ev.agent_id) == ("req_a", agent_id)
    assert (ev.details["approval_id"], ev.details["decided_by"], ev.details["note"]) == (aid, "human@example.com", "approved via test")
    done = resume(client, agent_id, h, aid).json()
    assert done["decision"] == "ALLOW" and done["executed"] is True and done["approval_id"] == aid
    assert status_of(client, aid) == "CONSUMED" and len(rows(client, Transaction)) == 1


def test_reject_blocks_the_resume_and_is_audited(client, world):
    agent_id, h, aid = pending(client, world)
    r = decide(client, aid, "REJECTED", note="too expensive")
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    assert len(events(client, "APPROVAL_REJECTED")) == 1
    blocked = resume(client, agent_id, h, aid)
    assert blocked.status_code == 409 and blocked.json()["error"] == "approval_rejected"
    assert rows(client, Transaction) == []


def test_a_decision_is_final_and_audited_once(client, world):
    _, _, aid = pending(client, world)
    assert decide(client, aid, "GRANTED").status_code == 200
    again = decide(client, aid, "REJECTED")
    assert again.status_code == 409 and again.json()["error"] == "approval_not_pending"
    assert status_of(client, aid) == "GRANTED"
    assert len(events(client, "APPROVAL_GRANTED")) == 1 and events(client, "APPROVAL_REJECTED") == []


def test_decision_validation_and_access_control(client, world):
    _, h, aid = pending(client, world)
    url = f"/approvals/{aid}/decision"
    assert client.post("/approvals/approval_nope/decision", json={"decision": "GRANTED", "decided_by": "x"}, headers=ADMIN).status_code == 404
    for bad in ({"decision": "MAYBE", "decided_by": "x"}, {"decision": "GRANTED"}, {"decision": "GRANTED", "decided_by": ""},
                {"decision": "GRANTED", "decided_by": "x", "note": "n" * 501}):  # fmt: skip
        assert client.post(url, json=bad, headers=ADMIN).status_code == 422, bad
    assert client.post(url, json={"decision": "GRANTED", "decided_by": "x"}).status_code == 401
    r = client.post(url, json={"decision": "GRANTED", "decided_by": "agent-itself"}, headers=h)  # an agent cannot approve its own request
    assert r.status_code == 403 and r.json()["error"] == "agent_token_not_allowed"
    assert status_of(client, aid) == "PENDING" and events(client, "APPROVAL_GRANTED") == []


def test_an_expired_approval_cannot_be_decided_and_is_reported_as_expired(client, world):
    _, _, aid = pending(client, world)
    set_approval(client, aid, expires_at=utcnow() - timedelta(seconds=1))
    r = decide(client, aid, "GRANTED")
    assert r.status_code == 409 and r.json()["error"] == "approval_expired"
    assert status_of(client, aid) == "EXPIRED" and events(client, "APPROVAL_GRANTED") == []


def test_listing_reports_stale_pending_and_unused_granted_approvals_as_expired(client, world):
    _, _, aid = pending(client, world)
    a2, h2, _ = world(name="other")
    id2 = pay(client, a2, h2, 200_000, key="pay_b", request_id="req_b").json()["approval_id"]
    set_approval(client, aid, expires_at=utcnow() - timedelta(seconds=1))
    set_approval(client, id2, "GRANTED", expires_at=utcnow() - timedelta(seconds=1))
    expired = client.get("/approvals?status=EXPIRED", headers=ADMIN).json()
    assert expired["page"]["total"] == 2 and {i["approval_id"] for i in expired["items"]} == {aid, id2}
    assert client.get("/approvals?status=PENDING", headers=ADMIN).json()["page"]["total"] == 0
