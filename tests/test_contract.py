"""Contract guard-rails. These run in CI so the frozen contract and the code cannot silently drift."""
from pathlib import Path

import pytest
import yaml
from openapi_spec_validator import validate
from pydantic import TypeAdapter

from audit.events import EVENT_CLASSES, EVENT_TYPES, AuditEventModel

SPEC_PATH = Path(__file__).resolve().parent.parent / "contracts" / "openapi.yaml"
SPEC = yaml.safe_load(SPEC_PATH.read_text())
METHODS = {"get", "post", "put", "patch", "delete"}


def _operations():
    return [(m.upper(), p, o) for p, item in SPEC["paths"].items() for m, o in item.items() if m in METHODS]


def test_spec_is_valid_openapi():
    validate(SPEC)


def test_every_operation_has_unique_operation_id_and_tags():
    ids = [o.get("operationId") for _, _, o in _operations()]
    assert all(ids), "every operation needs an operationId (used by generated clients)"
    assert len(ids) == len(set(ids))
    assert all(o.get("tags") for _, _, o in _operations())


def test_every_non_public_operation_declares_security():
    public = {"/health", "/ready", "/auth/token"}
    for method, path, op in _operations():
        if path not in public:
            assert op.get("security"), f"{method} {path} must declare a security scheme"


def test_money_fields_are_integer_minor_units():
    def walk(node, path=""):
        if isinstance(node, dict):
            props = node.get("properties", {})
            for name, spec in props.items():
                if "amount" in name or "budget" in name or name.endswith("_above") or name.startswith("max_"):
                    assert name.endswith("_minor") and spec.get("type") == "integer", f"{path}.{name} must be integer *_minor"
            for k, v in node.items():
                walk(v, f"{path}/{k}")
        elif isinstance(node, list):
            for v in node:
                walk(v, path)

    walk(SPEC["components"]["schemas"])


def test_gateway_keeps_prism_examples_for_every_decision():
    op = SPEC["paths"]["/gateway/execute"]["post"]
    names = set(op["responses"]["200"]["content"]["application/json"]["examples"])
    assert {"allowed", "needsApproval", "denied"} <= names, "Person B's Prism mock relies on these"


def test_payments_is_not_reachable_with_an_agent_or_admin_credential():
    sec = SPEC["paths"]["/payments"]["post"]["security"]
    assert sec == [{"InternalServiceKey": []}]


def test_event_type_enum_matches_pydantic_event_vocabulary():
    assert set(SPEC["components"]["schemas"]["EventType"]["enum"]) == set(EVENT_TYPES)


def test_event_discriminated_union_round_trips_every_event():
    adapter = TypeAdapter(AuditEventModel)
    samples = {
        "AGENT_AUTHENTICATED": {"agent_id": "a1"},
        "AGENT_AUTH_FAILED": {"reason": "revoked"},
        "AGENT_REVOKED": {"agent_id": "a1"},
        "DELEGATION_CREATED": {"delegation_id": "d", "parent_agent_id": "p", "child_agent_id": "c"},
        "POLICY_ALLOWED": dict(request_id="r", agent_id="a", tool="t", action="x", reason="ok"),
        "POLICY_DENIED": dict(request_id="r", agent_id="a", tool="t", action="x", reason="no rule"),
        "APPROVAL_REQUIRED": dict(request_id="r", agent_id="a", tool="payment", action="execute", reason="r", approval_id="ap"),
        "APPROVAL_GRANTED": {"approval_id": "ap", "decided_by": "h"},
        "APPROVAL_REJECTED": {"approval_id": "ap", "decided_by": "h"},
        "TOOL_EXECUTED": dict(request_id="r", agent_id="a", tool="t", action="x", outcome="success"),
        "PAYMENT_COMPLETED": dict(request_id="r", agent_id="a", transaction_id="t", amount_minor=1000, currency="INR"),
        "PAYMENT_BLOCKED": dict(request_id="r", agent_id="a", amount_minor=1000, currency="INR", reason="over_limit"),
        "SECURITY_TEST_FAILED": dict(scenario_id="T-01", expected="DENY", actual="ALLOW"),
    }
    assert set(samples) == set(EVENT_TYPES), "add a sample for every new event type"
    for event_type, body in samples.items():
        event = adapter.validate_python({"event_type": event_type, **body})
        assert event.event_type == event_type
    assert len(EVENT_CLASSES) == len(EVENT_TYPES)


def test_unknown_event_type_is_rejected():
    with pytest.raises(Exception):
        TypeAdapter(AuditEventModel).validate_python({"event_type": "SOMETHING_ELSE"})


def _one_line(text: str) -> str:
    return " ".join(text.split())


def test_correlation_fields_are_optional_stored_filterable_and_never_hashed():
    schemas = SPEC["components"]["schemas"]
    for schema in ("GatewayRequest", "GatewayResponse", "AuditEvent"):
        props = schemas[schema]["properties"]
        assert {"workflow_id", "parent_request_id"} <= set(props), schema
        assert not {"workflow_id", "parent_request_id"} & set(schemas[schema].get("required", [])), schema
    filters = {p.get("name") for p in SPEC["paths"]["/audit/events"]["get"]["parameters"]}
    assert {"request_id", "workflow_id", "parent_request_id", "since", "until"} <= filters
    info = _one_line(SPEC["info"]["description"])
    assert "workflow_id and parent_request_id are NOT hashed" in info
    assert "MUST NOT influence policy evaluation" in info


def test_approval_has_the_dashboard_queue_fields():
    approval = SPEC["components"]["schemas"]["Approval"]
    props = approval["properties"]
    assert props["amount_minor"]["type"] == "integer" and props["amount_minor"]["nullable"]
    assert {"currency", "description", "policy_id", "policy_version"} <= set(props)
    assert {"policy_id", "policy_version"} <= set(approval["required"])
    assert "Never taken from agent-supplied text" in props["description"]["description"]


def test_every_control_plane_operation_documents_403_and_the_agent_token_error_code():
    for method, path, op in _operations():
        sec = op.get("security") or []
        if sec and not any("AgentBearer" in scheme for item in sec for scheme in item):
            assert "403" in op["responses"], f"{method} {path} must document 403 (T-03)"
    assert SPEC["components"]["responses"]["Forbidden"]["content"]["application/json"]["example"]["error"] == "agent_token_not_allowed"


def test_only_the_gateway_and_own_approval_reads_accept_an_agent_token():
    agent_ops = {
        (m, p) for m, p, o in _operations() if any("AgentBearer" in scheme for item in (o.get("security") or []) for scheme in item)
    }
    assert agent_ops == {("POST", "/gateway/execute"), ("GET", "/approvals/{approval_id}")}


def test_assurance_endpoints_are_read_only_person_b_owned_and_closed_to_agents():
    paths = {p: item for p, item in SPEC["paths"].items() if p.startswith("/assurance")}
    assert set(paths) == {"/assurance/runs", "/assurance/runs/{run_id}", "/assurance/results/{result_id}"}
    for path, item in paths.items():
        assert set(item) == {"get"}, f"{path} must be read-only"
        assert item["get"]["x-owner"] == "person-b"
        assert all("AgentBearer" not in scheme for sec in item["get"]["security"] for scheme in sec)


def test_delegation_and_approval_resume_semantics_are_written_into_the_contract():
    info = _one_line(SPEC["info"]["description"])
    for phrase in (
        "deliberately an AdminKey operation", "NO implicit inheritance", "CURRENT effective authority",
        "Revoking a parent revokes all descendants", "A stored REQUIRE_APPROVAL outcome is not final",
        "exactly once, including under concurrent requests",
    ):  # fmt: skip
        assert phrase in info, phrase


def test_assurance_outcomes_never_count_as_passed():
    schemas = SPEC["components"]["schemas"]
    assert schemas["TestOutcome"]["enum"] == ["PASSED", "FAILED", "ERROR", "BLOCKED", "INCONCLUSIVE"]
    assert schemas["AssuranceRunStatus"]["enum"] == ["RUNNING", "PASSED", "FAILED", "ERROR", "INCOMPLETE"]
    run = schemas["AssuranceRun"]
    counts = {"total", "passed", "failed", "errored", "blocked", "inconclusive"}
    assert counts <= set(run["required"]), "every outcome must have its own count so none can hide inside 'passed'"
    assert "passed + failed + errored + blocked + inconclusive" in _one_line(run["properties"]["total"]["description"])
    assert "Only scenarios with outcome PASSED" in run["properties"]["passed"]["description"]
    info = _one_line(SPEC["info"]["description"])
    assert "Only PASSED counts as passed" in info and "INCOMPLETE (any BLOCKED or INCONCLUSIVE)" in info


def test_assurance_run_identifies_the_assessed_agent_and_is_filterable_by_it():
    schemas = SPEC["components"]["schemas"]
    assert "agent_id" in schemas["AssuranceRun"]["required"]
    assert "agent_id" in schemas["TestResult"]["properties"] and "agent_id" not in schemas["TestResult"]["required"]
    filters = {p.get("name") for p in SPEC["paths"]["/assurance/runs"]["get"]["parameters"]}
    assert {"agent_id", "status", "since", "until"} <= filters


def test_contract_matches_the_frozen_hash_when_a_freeze_exists():
    import json
    import sys

    root = Path(__file__).resolve().parent.parent
    frozen = root / "contracts" / "FROZEN.json"
    if not frozen.exists():
        pytest.skip("contract not frozen yet (run: python scripts/freeze_contract.py)")
    sys.path.insert(0, str(root / "scripts"))
    from freeze_contract import spec_sha256

    record = json.loads(frozen.read_text())
    assert SPEC["info"]["version"] == record["version"] and spec_sha256() == record["sha256"], (
        "contracts/openapi.yaml changed after the freeze. Make the change through the contract process "
        "(PR labelled `contract`, other person approves), then run: python scripts/freeze_contract.py"
    )


def _implemented():
    from main import app

    return {(m.upper(), path): op for path, item in app.openapi()["paths"].items() for m, op in item.items()}


def test_every_implemented_operation_exists_in_the_contract_with_the_same_operation_id():
    spec_ops = {(m, p): o["operationId"] for m, p, o in _operations()}
    for key, op in _implemented().items():
        if key[1] in {"/_test/whoami"}:
            continue
        assert key in spec_ops, f"{key} is implemented but not in contracts/openapi.yaml"
        assert op["operationId"] == spec_ops[key], f"{key}: operationId differs from the contract"


def test_identity_routes_are_implemented():
    needed = {
        ("POST", "/agents"), ("GET", "/agents"), ("GET", "/agents/{agent_id}"), ("POST", "/agents/{agent_id}/revoke"),
        ("POST", "/agents/{agent_id}/rotate-key"), ("POST", "/auth/token"), ("GET", "/health"), ("GET", "/ready"),
    }  # fmt: skip
    assert needed <= set(_implemented())


@pytest.mark.xfail(reason="Remaining routes land on Days 3-5; remove this marker once the backend implements the contract", strict=False)
def test_backend_implements_every_contract_route():
    missing = [(m, p) for m, p, _ in _operations() if (m, p) not in _implemented()]
    assert not missing, f"contract routes not yet implemented: {missing}"
