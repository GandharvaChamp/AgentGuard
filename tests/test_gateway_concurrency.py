"""Real concurrency tests. They need PostgreSQL (row locks and unique-index waits are what make the gateway safe), so they
are skipped unless AGENTGUARD_TEST_DATABASE_URL points at a THROWAWAY database. Tables are dropped and recreated.

    createdb agentguard_test
    set AGENTGUARD_TEST_DATABASE_URL=postgresql+psycopg://agentguard:agentguard@localhost:5432/agentguard_test
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import gateway.service as gw
from api_models import models as m
from database.base import Base
from database.models import Approval, Transaction
from identity.errors import ApiError
from identity.service import AgentPrincipal, register_agent
from permissions.service import assign_policy, create_policy

URL = os.environ.get("AGENTGUARD_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set AGENTGUARD_TEST_DATABASE_URL to a throwaway PostgreSQL database")

THREADS = 12


@pytest.fixture()
def pg():
    engine = create_engine(URL, pool_size=THREADS + 2)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    Base.metadata.drop_all(engine)
    engine.dispose()


def make_agent(factory, constraints):
    rule = {"tool": "payment", "action": "execute", "resource": "*", "effect": "ALLOW", "constraints": {"currency": "INR", **constraints}}
    with factory() as db:
        agent, _ = register_agent(db, "racer", None, None)
        policy = create_policy(db, "p", None, [rule])
        assign_policy(db, agent.agent_id, policy.policy_id, None)
        return AgentPrincipal(agent.agent_id, "cred", "jti", 0)


def req(principal, amount, key, request_id="req", approval_id=None):
    return m.GatewayRequest(agent_id=principal.agent_id, request_id=request_id, tool="payment", action="execute", resource="order_1",
                            parameters={"amount_minor": amount, "currency": "INR"}, idempotency_key=key, approval_id=approval_id)  # fmt: skip


def fire(factory, principal, bodies):
    def one(body):
        with factory() as db:
            try:
                return gw.execute(db, principal, body)
            except ApiError as e:
                return {"error": e.error, "status": e.status_code}

    with ThreadPoolExecutor(THREADS) as pool:
        return list(pool.map(one, bodies))


def count_txn(factory, status="COMPLETED"):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(Transaction).where(Transaction.status == status))


def test_concurrent_duplicates_of_one_payment_execute_exactly_once(pg):
    p = make_agent(pg, {"max_amount_minor": 500_000})
    results = fire(pg, p, [req(p, 90_000, "same-key", "req_1")] * THREADS)
    assert count_txn(pg) == 1
    assert all("error" not in r for r in results), results  # every duplicate replays the one stored outcome
    assert len({r["transaction_id"] for r in results}) == 1 and all(r["executed"] for r in results)


def test_concurrent_payments_can_never_overspend_the_budget(pg):
    p = make_agent(pg, {"budget_total_minor": 100_000})
    results = fire(pg, p, [req(p, 30_000, f"k{i}", f"r{i}") for i in range(THREADS)])
    assert count_txn(pg) == 3  # 3 x 30,000 fits in 100,000; a fourth would not
    with pg() as db:
        assert db.scalar(select(func.sum(Transaction.amount_minor)).where(Transaction.status == "COMPLETED")) == 90_000
    assert sorted(r["decision"] for r in results) == ["ALLOW"] * 3 + ["DENY"] * (THREADS - 3)
    assert count_txn(pg, "BLOCKED") == THREADS - 3


def test_a_granted_approval_executes_exactly_once_under_concurrent_resumes(pg):
    p = make_agent(pg, {"approval_above_minor": 100_000})
    first = fire(pg, p, [req(p, 300_000, "pay-a", "req_a")])[0]
    assert first["decision"] == "REQUIRE_APPROVAL"
    with pg() as db:
        a = db.get(Approval, first["approval_id"])
        a.status, a.decided_by = "GRANTED", "human"
        db.commit()
    results = fire(pg, p, [req(p, 300_000, "pay-a", "req_a", first["approval_id"])] * THREADS)
    assert count_txn(pg) == 1
    done = [r for r in results if "error" not in r]
    assert done and all(r["executed"] and r["decision"] == "ALLOW" for r in done)
    assert len({r["transaction_id"] for r in done}) == 1
    with pg() as db:
        assert db.get(Approval, first["approval_id"]).status == "CONSUMED"
