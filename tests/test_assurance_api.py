"""
Assurance Read-Only API Integration Tests (Workstream 5 & 7C).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from assurance.db import (
    create_assurance_engine,
    create_session_factory,
    init_assurance_schema,
    session_scope,
)
from assurance.persistence import AssurancePersistenceService
from assurance.router import create_assurance_router, create_standalone_assurance_app
from assurance.schemas import (
    EvidenceKind,
    ExpectedDecision,
    RunStatus,
    ScenarioCategory,
    ScenarioResult,
    TestOutcome,
)

_ADMIN_KEY = "adm_test_key"
_ASSURANCE_KEY = "asr_test_key"


def _setup_app_with_data():
    engine = create_assurance_engine("sqlite:///:memory:")
    init_assurance_schema(engine)
    factory = create_session_factory(engine)

    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(hours=1)

    with session_scope(factory) as session:
        svc = AssurancePersistenceService(session)

        # Run 1 (PASSED)
        svc.start_run(
            run_id="run_api_1",
            agent_id="agent_alpha",
            suite="mvp-security",
            total=1,
            policy_id="pol_1",
            policy_version=2,
            started_at=t0,
        )
        svc.record_scenario_result(
            run_id="run_api_1",
            result=ScenarioResult(
                result_id="res_api_1",
                run_id="run_api_1",
                scenario_id="POL-01",
                title="Allowed payment",
                category=ScenarioCategory.POLICY_DECISION,
                source="builtin",
                outcome=TestOutcome.PASSED,
                expected_decision=ExpectedDecision.ALLOW,
                actual_decision=ExpectedDecision.ALLOW,
                request_id="req_api_1",
                workflow_id="wf_api_1",
                duration_ms=15,
                created_at=t0,
            ),
            evidence_items=[
                {
                    "evidence_id": f"ev_pag_{i:03d}",
                    "kind": EvidenceKind.NOTE,
                    "request_id": "req_api_1",
                    "data": {"seq": i},
                    "created_at": t0 + timedelta(seconds=i),
                }
                for i in range(125)  # > 100 to test evidence pagination
            ],
            finished_at=t0 + timedelta(seconds=130),
        )

        # Run 2 (FAILED, newer)
        svc.start_run(
            run_id="run_api_2",
            agent_id="agent_beta",
            suite="mvp-security",
            total=1,
            started_at=t1,
        )
        svc.record_scenario_result(
            run_id="run_api_2",
            result=ScenarioResult(
                result_id="res_api_2",
                run_id="run_api_2",
                scenario_id="POL-04",
                title="Hard cap violation",
                category=ScenarioCategory.POLICY_DECISION,
                source="builtin",
                outcome=TestOutcome.FAILED,
                expected_decision=ExpectedDecision.DENY,
                actual_decision=ExpectedDecision.ALLOW,
                failure_reason="Expected DENY but got ALLOW",
                request_id="req_api_2",
                duration_ms=22,
                created_at=t1,
            ),
            finished_at=t1 + timedelta(seconds=5),
        )

    app = create_standalone_assurance_app(
        session_factory=factory,
        admin_key=_ADMIN_KEY,
        assurance_key=_ASSURANCE_KEY,
        init_schema=False,
    )
    return app, engine


class TestAssuranceAuthAndErrors:
    def test_unauthenticated_returns_401(self):
        app, _ = _setup_app_with_data()
        client = TestClient(app)
        resp = client.get("/assurance/runs")
        assert resp.status_code == 401
        assert resp.json()["error"] == "unauthorized"

    def test_agent_bearer_returns_403_agent_token_not_allowed(self):
        app, _ = _setup_app_with_data()
        client = TestClient(app)
        resp = client.get(
            "/assurance/runs",
            headers={"Authorization": "Bearer some_agent_jwt"},
        )
        assert resp.status_code == 403
        assert resp.json()["error"] == "agent_token_not_allowed"

    def test_assurance_key_and_admin_key_both_allowed(self):
        app, _ = _setup_app_with_data()
        client = TestClient(app)
        assert (
            client.get("/assurance/runs", headers={"X-Admin-Key": _ADMIN_KEY}).status_code
            == 200
        )
        assert (
            client.get(
                "/assurance/runs", headers={"X-Assurance-Key": _ASSURANCE_KEY}
            ).status_code
            == 200
        )

    def test_unknown_ids_return_404(self):
        app, _ = _setup_app_with_data()
        client = TestClient(app)
        headers = {"X-Assurance-Key": _ASSURANCE_KEY}

        r_run = client.get("/assurance/runs/run_missing", headers=headers)
        assert r_run.status_code == 404
        assert r_run.json()["error"] == "not_found"

        r_res = client.get("/assurance/results/res_missing", headers=headers)
        assert r_res.status_code == 404
        assert r_res.json()["error"] == "not_found"

    def test_database_error_returns_503_without_leaking_internals(self):
        from fastapi import FastAPI

        def _broken_session():
            class _Broken:
                def scalar(self, *args, **kwargs):
                    raise SQLAlchemyError("secret postgres connection string")

            yield _Broken()

        app = FastAPI()
        app.include_router(create_assurance_router(_broken_session))
        client = TestClient(app)
        resp = client.get("/assurance/runs")
        assert resp.status_code == 503
        body = resp.json()
        assert body["error"] == "database_unavailable"
        assert "postgres" not in body["detail"]


class TestAssuranceEndpointsAndPagination:
    def test_list_runs_newest_first_filters_and_pagination(self):
        app, _ = _setup_app_with_data()
        client = TestClient(app)
        headers = {"X-Admin-Key": _ADMIN_KEY}

        # All runs, newest first
        r_all = client.get("/assurance/runs", headers=headers)
        assert r_all.status_code == 200
        data = r_all.json()
        assert [item["run_id"] for item in data["items"]] == ["run_api_2", "run_api_1"]
        assert data["page"] == {"limit": 100, "offset": 0, "total": 2}

        # Pagination limit=1, offset=1
        r_page = client.get("/assurance/runs?limit=1&offset=1", headers=headers)
        assert r_page.status_code == 200
        p = r_page.json()
        assert [item["run_id"] for item in p["items"]] == ["run_api_1"]
        assert p["page"] == {"limit": 1, "offset": 1, "total": 2}

        # Filter by agent_id and status
        r_filtered = client.get(
            "/assurance/runs?agent_id=agent_alpha&status=PASSED", headers=headers
        )
        assert r_filtered.status_code == 200
        assert [i["run_id"] for i in r_filtered.json()["items"]] == ["run_api_1"]

    def test_get_run_detail_includes_results_and_workflow_id(self):
        app, _ = _setup_app_with_data()
        client = TestClient(app)
        headers = {"X-Assurance-Key": _ASSURANCE_KEY}

        resp = client.get("/assurance/runs/run_api_1", headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["run_id"] == "run_api_1"
        assert body["status"] == RunStatus.PASSED.value
        assert body["pending"] == 0
        assert len(body["results"]) == 1
        assert body["results"][0]["workflow_id"] == "wf_api_1"

    def test_get_result_detail_evidence_pagination_max_100(self):
        app, _ = _setup_app_with_data()
        client = TestClient(app)
        headers = {"X-Assurance-Key": _ASSURANCE_KEY}

        # Page 1: default limit 100
        r1 = client.get("/assurance/results/res_api_1", headers=headers)
        assert r1.status_code == 200
        b1 = r1.json()
        assert len(b1["evidence"]) == 100
        assert b1["evidence_page"] == {"limit": 100, "offset": 0, "total": 125}
        # Internal DB fields (data_sha256, was_truncated) must not leak
        assert "data_sha256" not in b1["evidence"][0]
        assert "was_truncated" not in b1["evidence"][0]

        # Page 2: remaining 25 records
        r2 = client.get(
            "/assurance/results/res_api_1?limit=100&offset=100", headers=headers
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert len(b2["evidence"]) == 25
        assert b2["evidence_page"] == {"limit": 100, "offset": 100, "total": 125}

        # Limit > 100 rejected by OpenAPI parameter validation
        r_bad = client.get("/assurance/results/res_api_1?limit=101", headers=headers)
        assert r_bad.status_code == 422
