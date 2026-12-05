import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import models
from database.base import Base


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def test_expected_tables_exist():
    assert set(Base.metadata.tables) == {
        "agents", "credentials", "policies", "policy_assignments",
        "delegations", "approvals", "transactions", "audit_events", "gateway_requests",
    }  # fmt: skip


def test_duplicate_payment_is_blocked_by_the_database(db):
    agent = models.Agent(name="shopper")
    db.add(agent)
    db.flush()
    db.add(models.Transaction(request_id="r1", agent_id=agent.agent_id, amount_minor=10000, currency="INR", idempotency_key="pay_1"))
    db.commit()
    db.add(models.Transaction(request_id="r2", agent_id=agent.agent_id, amount_minor=10000, currency="INR", idempotency_key="pay_1"))
    with pytest.raises(IntegrityError):
        db.commit()  # T-06: a replay cannot create a second transaction


def test_policy_versions_are_unique_per_name(db):
    db.add(models.Policy(name="p", version=1, rules=[]))
    db.commit()
    db.add(models.Policy(name="p", version=1, rules=[]))
    with pytest.raises(IntegrityError):
        db.commit()


def test_ids_are_prefixed_and_audit_events_get_monotonic_ids(db):
    agent = models.Agent(name="a")
    db.add(agent)
    db.add_all([models.AuditEvent(event_type="POLICY_DENIED"), models.AuditEvent(event_type="POLICY_ALLOWED")])
    db.commit()
    assert agent.agent_id.startswith("agent_")
    ids = [e.event_id for e in db.scalars(select(models.AuditEvent).order_by(models.AuditEvent.event_id))]
    assert ids == sorted(ids) and len(set(ids)) == 2


def test_idempotency_store_rejects_a_second_claim_for_the_same_key(db):
    agent = models.Agent(name="a")
    db.add(agent)
    db.flush()
    db.add(models.GatewayRequestRecord(agent_id=agent.agent_id, idempotency_key="k1", request_hash="h", request_id="r1"))
    db.commit()
    db.add(models.GatewayRequestRecord(agent_id=agent.agent_id, idempotency_key="k1", request_hash="h2", request_id="r2"))
    with pytest.raises(IntegrityError):
        db.commit()  # a concurrent duplicate loses the insert, so it cannot also execute


def test_approval_is_bound_to_payload_and_policy_version(db):
    agent = models.Agent(name="a")
    policy = models.Policy(name="p", version=2, rules=[])
    db.add_all([agent, policy])
    db.flush()
    approval = models.Approval(
        request_id="r", agent_id=agent.agent_id, tool="payment", action="execute", idempotency_key="k",
        policy_id=policy.policy_id, policy_version=2, payload_hash="ab" * 32,
        expires_at=models.utcnow(),
    )  # fmt: skip
    db.add(approval)
    db.commit()
    assert approval.status == "PENDING" and approval.policy_version == 2 and agent.delegation_depth == 0


def test_audit_events_store_correlation_fields_without_putting_them_in_details(db):
    from audit.events import PolicyDenied
    from audit.service import record_event

    row = record_event(
        db,
        PolicyDenied(request_id="r1", workflow_id="wf_1", parent_request_id="r0", agent_id="a", tool="t", action="x", reason="no rule", policy_version=3),
    )
    db.commit()
    assert (row.workflow_id, row.parent_request_id, row.policy_version, row.decision) == ("wf_1", "r0", 3, "DENY")
    assert "workflow_id" not in row.details and "parent_request_id" not in row.details


def test_approval_amount_currency_description_are_optional(db):
    agent = models.Agent(name="a")
    policy = models.Policy(name="p", version=1, rules=[])
    db.add_all([agent, policy])
    db.flush()
    plain = models.Approval(request_id="r", agent_id=agent.agent_id, tool="t", action="x", idempotency_key="k1",
                            policy_id=policy.policy_id, policy_version=1, payload_hash="a" * 64, expires_at=models.utcnow())  # fmt: skip
    pay = models.Approval(request_id="r2", agent_id=agent.agent_id, tool="payment", action="execute", idempotency_key="k2",
                          policy_id=policy.policy_id, policy_version=1, payload_hash="b" * 64, expires_at=models.utcnow(),
                          amount_minor=300000, currency="INR", description="Pay INR 3,000.00 for order_789")  # fmt: skip
    db.add_all([plain, pay])
    db.commit()
    assert plain.amount_minor is None and pay.amount_minor == 300000 and pay.currency == "INR"


def test_idempotency_has_a_non_final_awaiting_approval_state():
    from database.enums import IdempotencyState

    assert {s.value for s in IdempotencyState} == {"IN_PROGRESS", "AWAITING_APPROVAL", "COMPLETED", "FAILED"}


def test_every_enum_value_fits_its_column():
    """SQLite ignores VARCHAR lengths but PostgreSQL does not. This caught 'AWAITING_APPROVAL' (17) in a VARCHAR(16)."""
    from database import enums

    checks = [
        (models.Agent.status, enums.AgentStatus), (models.Credential.status, enums.AgentStatus),
        (models.Approval.status, enums.ApprovalStatus), (models.Transaction.status, enums.TransactionStatus),
        (models.GatewayRequestRecord.state, enums.IdempotencyState), (models.GatewayRequestRecord.decision, enums.Decision),
        (models.AuditEvent.decision, enums.Decision),
    ]  # fmt: skip
    for column, enum in checks:
        limit = column.property.columns[0].type.length
        assert all(len(v.value) <= limit for v in enum), f"{column} (VARCHAR({limit})) cannot hold {max((v.value for v in enum), key=len)}"
    from audit.events import EVENT_TYPES

    assert max(map(len, EVENT_TYPES)) <= models.AuditEvent.event_type.property.columns[0].type.length
