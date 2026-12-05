import time
from datetime import timedelta

import jwt
import pytest
from sqlalchemy import select

from config import Settings, settings
from conftest import ADMIN, bearer
from database.models import AuditEvent, Credential, Delegation, utcnow
from identity.keys import generate_api_key, hash_api_key, verify_api_key


def events(client, event_type=None):
    with client.session_factory() as db:
        q = select(AuditEvent).order_by(AuditEvent.event_id)
        if event_type:
            q = q.where(AuditEvent.event_type == event_type)
        return list(db.scalars(q))


def make_child(client, parent_id, expires_in=None):
    """Create a delegated child agent directly in the DB (POST /delegate lands on Day 4)."""
    r = client.post("/agents", json={"name": "child"}, headers=ADMIN).json()
    child_id = r["agent"]["agent_id"]
    with client.session_factory() as db:
        db.add(Delegation(parent_agent_id=parent_id, child_agent_id=child_id, scope=[],
                          expires_at=(utcnow() + expires_in) if expires_in else None))  # fmt: skip
        db.commit()
    return child_id, r["api_key"]


# ------------------------------------------------------------------ keys
def test_key_format_hash_and_constant_time_verify():
    plaintext, stored = generate_api_key()
    assert plaintext.startswith("ag_live_") and len(plaintext) == len("ag_live_") + 43
    assert stored == hash_api_key(plaintext) and len(stored) == 64 and plaintext not in stored
    assert verify_api_key(plaintext, stored)
    assert not verify_api_key(plaintext + "x", stored)
    assert not verify_api_key("a" * 10_000, stored)
    assert not verify_api_key(plaintext, None)  # unknown agent never verifies
    assert generate_api_key()[0] != plaintext


# ------------------------------------------------------------------ registration
def test_register_returns_key_once_and_stores_only_the_hash(client):
    r = client.post("/agents", json={"name": "shopper", "owner": "acme"}, headers=ADMIN)
    assert r.status_code == 201
    body = r.json()
    assert body["agent"]["status"] == "active" and body["agent"]["delegation_depth"] == 0
    assert body["agent"]["parent_agent_id"] is None and body["api_key"].startswith("ag_live_")
    with client.session_factory() as db:
        cred = db.scalars(select(Credential)).one()
        assert cred.secret_hash == hash_api_key(body["api_key"]) and body["api_key"] not in cred.secret_hash
    assert "api_key" not in client.get(f"/agents/{body['agent']['agent_id']}", headers=ADMIN).json()


def test_validation_and_not_found_use_the_contract_error_shape(client):
    r = client.post("/agents", json={}, headers=ADMIN)
    assert r.status_code == 422 and r.json()["error"] == "validation_error"
    r = client.get("/agents/agent_nope", headers=ADMIN)
    assert r.status_code == 404 and r.json()["error"] == "not_found"
    assert client.get("/no-such-route").json()["error"] == "not_found"


def test_list_agents_pagination_and_status_filter(client, make_agent):
    ids = [make_agent(f"a{i}")[0] for i in range(3)]
    client.post(f"/agents/{ids[0]}/revoke", headers=ADMIN)
    page = client.get("/agents?limit=2&offset=0", headers=ADMIN).json()
    assert len(page["items"]) == 2 and page["page"] == {"limit": 2, "offset": 0, "total": 3}
    active = client.get("/agents?status=active", headers=ADMIN).json()
    assert active["page"]["total"] == 2 and all(a["status"] == "active" for a in active["items"])
    assert client.get("/agents?limit=0", headers=ADMIN).status_code == 422


# ------------------------------------------------------------------ token exchange
def test_token_exchange_issues_a_valid_short_lived_jwt(client, make_agent):
    agent_id, key = make_agent()
    r = client.post("/auth/token", json={"agent_id": agent_id, "api_key": key})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == settings.token_ttl_seconds
    claims = jwt.decode(body["access_token"], settings.token_secret, algorithms=["HS256"],
                        audience=settings.token_audience, issuer=settings.token_issuer)  # fmt: skip
    assert claims["sub"] == agent_id and {"jti", "cid", "iat", "exp"} <= set(claims)
    assert claims["exp"] - claims["iat"] == settings.token_ttl_seconds
    assert [e.agent_id for e in events(client, "AGENT_AUTHENTICATED")] == [agent_id]


def test_wrong_key_and_unknown_agent_are_indistinguishable(client, make_agent):
    agent_id, _ = make_agent()
    wrong = client.post("/auth/token", json={"agent_id": agent_id, "api_key": "ag_live_wrong"})
    unknown = client.post("/auth/token", json={"agent_id": "agent_nope", "api_key": "ag_live_wrong"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"error": "invalid_credentials", "detail": "Invalid agent credentials"}
    assert [e.reason for e in events(client, "AGENT_AUTH_FAILED")] == ["invalid_credentials"] * 2


def test_revoked_agent_cannot_get_a_token_and_the_reason_is_audited(client, make_agent):
    agent_id, key = make_agent()
    client.post(f"/agents/{agent_id}/revoke", headers=ADMIN)
    r = client.post("/auth/token", json={"agent_id": agent_id, "api_key": key})
    assert r.status_code == 401 and r.json()["error"] == "invalid_credentials"  # same public answer as a wrong key
    assert events(client, "AGENT_AUTH_FAILED")[-1].reason == "revoked"  # but the audit log is precise


def test_auth_failures_are_rate_limited_per_source_and_agent(client, make_agent, monkeypatch):
    monkeypatch.setattr(settings, "auth_fail_limit", 3)
    agent_id, key = make_agent()
    bad = {"agent_id": agent_id, "api_key": "ag_live_wrong"}
    assert [client.post("/auth/token", json=bad).status_code for _ in range(3)] == [401, 401, 401]
    blocked = client.post("/auth/token", json=bad)
    assert blocked.status_code == 429 and blocked.json()["error"] == "rate_limited"
    assert int(blocked.headers["Retry-After"]) >= 1
    # even the correct key is refused while blocked, so guessing cannot continue
    assert client.post("/auth/token", json={"agent_id": agent_id, "api_key": key}).status_code == 429
    # a different agent_id from the same source is a different bucket
    other_id, other_key = make_agent("other")
    assert client.post("/auth/token", json={"agent_id": other_id, "api_key": other_key}).status_code == 200


def test_a_successful_login_clears_the_failure_count(client, make_agent, monkeypatch):
    monkeypatch.setattr(settings, "auth_fail_limit", 3)
    agent_id, key = make_agent()
    bad = {"agent_id": agent_id, "api_key": "ag_live_wrong"}
    for _ in range(2):
        client.post("/auth/token", json=bad)
    assert client.post("/auth/token", json={"agent_id": agent_id, "api_key": key}).status_code == 200
    assert [client.post("/auth/token", json=bad).status_code for _ in range(2)] == [401, 401]


# ------------------------------------------------------------------ who may call what
def test_control_plane_requires_the_admin_key(client):
    assert client.get("/agents").status_code == 401
    r = client.get("/agents", headers={"X-Admin-Key": "wrong"})
    assert r.status_code == 401 and r.json()["error"] == "invalid_api_key"
    assert client.get("/agents", headers=ADMIN).status_code == 200
    # other roles' keys do not open admin routes
    assert client.get("/agents", headers={"X-Assurance-Key": settings.assurance_key}).status_code == 401
    assert client.get("/agents", headers={"X-Internal-Service-Key": settings.internal_service_key}).status_code == 401


def test_agent_token_on_a_control_plane_route_is_403_T03(client, make_agent, get_token):
    agent_id, key = make_agent()
    token = get_token(agent_id, key)
    for method, path in [("get", "/agents"), ("post", f"/agents/{agent_id}/revoke"), ("post", f"/agents/{agent_id}/rotate-key")]:
        r = getattr(client, method)(path, headers=bearer(token))
        assert r.status_code == 403 and r.json()["error"] == "agent_token_not_allowed", path
    assert client.get(f"/agents/{agent_id}", headers=ADMIN).json()["status"] == "active"  # nothing happened


def test_garbage_bearer_on_a_control_plane_route_is_401_not_403(client):
    assert client.get("/agents", headers=bearer("not.a.jwt")).status_code == 401


def test_agent_routes_accept_agent_tokens_only(client, make_agent, get_token):
    agent_id, key = make_agent()
    assert client.get("/_test/whoami").status_code == 401
    assert client.get("/_test/whoami", headers=ADMIN).status_code == 401  # admin key is not an agent identity
    assert client.get("/_test/whoami", headers=bearer(get_token(agent_id, key))).json() == {"agent_id": agent_id}


# ------------------------------------------------------------------ revocation is immediate
def test_revoking_an_agent_kills_already_issued_tokens_immediately_T08(client, make_agent, get_token):
    agent_id, key = make_agent()
    token = get_token(agent_id, key)
    assert client.get("/_test/whoami", headers=bearer(token)).status_code == 200
    assert client.post(f"/agents/{agent_id}/revoke", headers=ADMIN).json()["status"] == "revoked"
    r = client.get("/_test/whoami", headers=bearer(token))
    assert r.status_code == 401 and r.json()["error"] == "credential_revoked"
    failed = events(client, "AGENT_AUTH_FAILED")
    assert failed[-1].agent_id == agent_id and failed[-1].reason == "revoked"  # audit row survived the 401


def test_revocation_cascades_to_delegated_children(client, make_agent, get_token):
    parent_id, parent_key = make_agent("parent")
    child_id, child_key = make_child(client, parent_id)
    child_token = get_token(child_id, child_key)
    assert client.get("/agents?limit=500", headers=ADMIN).json()["items"][0]["parent_agent_id"] in (parent_id, None)
    assert client.get(f"/agents/{child_id}", headers=ADMIN).json()["parent_agent_id"] == parent_id
    assert client.get("/_test/whoami", headers=bearer(child_token)).status_code == 200

    client.post(f"/agents/{parent_id}/revoke", headers=ADMIN)
    assert client.get(f"/agents/{child_id}", headers=ADMIN).json()["status"] == "revoked"
    assert client.get("/_test/whoami", headers=bearer(child_token)).status_code == 401
    assert client.post("/auth/token", json={"agent_id": child_id, "api_key": child_key}).status_code == 401
    ev = events(client, "AGENT_REVOKED")
    assert len(ev) == 1 and ev[0].agent_id == parent_id and ev[0].details["cascaded_to"] == [child_id]


def test_revoking_twice_is_idempotent_and_audited_once(client, make_agent):
    agent_id, _ = make_agent()
    assert client.post(f"/agents/{agent_id}/revoke", headers=ADMIN).status_code == 200
    assert client.post(f"/agents/{agent_id}/revoke", headers=ADMIN).status_code == 200
    assert len(events(client, "AGENT_REVOKED")) == 1
    assert client.post("/agents/agent_nope/revoke", headers=ADMIN).status_code == 404


def test_an_expired_delegation_blocks_the_child(client, make_agent, get_token):
    parent_id, _ = make_agent("parent")
    child_id, child_key = make_child(client, parent_id, expires_in=timedelta(seconds=1))
    token = get_token(child_id, child_key)
    assert client.get("/_test/whoami", headers=bearer(token)).status_code == 200
    with client.session_factory() as db:
        d = db.scalars(select(Delegation)).one()
        d.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert client.get("/_test/whoami", headers=bearer(token)).status_code == 401
    assert client.post("/auth/token", json={"agent_id": child_id, "api_key": child_key}).status_code == 401


# ------------------------------------------------------------------ key rotation
def test_rotating_a_key_kills_the_old_key_and_its_tokens_immediately(client, make_agent, get_token):
    agent_id, old_key = make_agent()
    old_token = get_token(agent_id, old_key)
    r = client.post(f"/agents/{agent_id}/rotate-key", headers=ADMIN)
    assert r.status_code == 200
    new_key = r.json()["api_key"]
    assert new_key != old_key and r.json()["agent_id"] == agent_id and "rotated_at" in r.json()
    assert client.post("/auth/token", json={"agent_id": agent_id, "api_key": old_key}).status_code == 401
    assert client.get("/_test/whoami", headers=bearer(old_token)).status_code == 401  # tokens from the old key die too
    assert client.get("/_test/whoami", headers=bearer(get_token(agent_id, new_key))).status_code == 200


def test_rotate_conflicts_and_not_found(client, make_agent):
    agent_id, _ = make_agent()
    client.post(f"/agents/{agent_id}/revoke", headers=ADMIN)
    r = client.post(f"/agents/{agent_id}/rotate-key", headers=ADMIN)
    assert r.status_code == 409 and r.json()["error"] == "agent_revoked"
    assert client.post("/agents/agent_nope/rotate-key", headers=ADMIN).status_code == 404


# ------------------------------------------------------------------ forged or malformed tokens
def _claims(agent_id, credential_id, **override):
    now = int(time.time())
    base = {"iss": settings.token_issuer, "aud": settings.token_audience, "sub": agent_id, "cid": credential_id,
            "jti": "j1", "iat": now, "exp": now + 600}  # fmt: skip
    return {k: v for k, v in (base | override).items() if v is not None}


def test_forged_and_malformed_tokens_are_rejected(client, make_agent):
    agent_id, key = make_agent()
    with client.session_factory() as db:
        cid = db.scalars(select(Credential)).one().credential_id
    good = jwt.encode(_claims(agent_id, cid), settings.token_secret, algorithm="HS256")
    assert client.get("/_test/whoami", headers=bearer(good)).status_code == 200  # sanity: a hand-built token is valid

    forged = {
        "wrong secret": jwt.encode(_claims(agent_id, cid), "x" * 40, algorithm="HS256"),
        "alg none": jwt.encode(_claims(agent_id, cid), None, algorithm="none"),
        "expired": jwt.encode(_claims(agent_id, cid, exp=int(time.time()) - 60, iat=int(time.time()) - 120), settings.token_secret, algorithm="HS256"),
        "wrong audience": jwt.encode(_claims(agent_id, cid, aud="someone-else"), settings.token_secret, algorithm="HS256"),
        "wrong issuer": jwt.encode(_claims(agent_id, cid, iss="evil"), settings.token_secret, algorithm="HS256"),
        "missing jti": jwt.encode(_claims(agent_id, cid, jti=None), settings.token_secret, algorithm="HS256"),
        "missing cid": jwt.encode(_claims(agent_id, cid, cid=None), settings.token_secret, algorithm="HS256"),
        "unknown agent": jwt.encode(_claims("agent_nope", cid), settings.token_secret, algorithm="HS256"),
        "foreign credential": jwt.encode(_claims(agent_id, "cred_other"), settings.token_secret, algorithm="HS256"),
        "tampered": good[:-4] + ("AAAA" if not good.endswith("AAAA") else "BBBB"),
        "garbage": "not-a-jwt",
    }  # fmt: skip
    for name, token in forged.items():
        r = client.get("/_test/whoami", headers=bearer(token))
        assert r.status_code == 401, f"{name} was accepted"
    assert client.get("/_test/whoami", headers={"Authorization": f"Basic {good}"}).status_code == 401
    expired = client.get("/_test/whoami", headers=bearer(forged["expired"]))
    assert expired.json()["error"] == "token_expired"
    reasons = {e.reason for e in events(client, "AGENT_AUTH_FAILED")}
    assert {"expired_token", "invalid_credentials"} <= reasons


# ------------------------------------------------------------------ production guard and readiness
def test_production_refuses_default_short_or_duplicate_secrets():
    strong = dict(admin_api_key="a" * 40, internal_service_key="b" * 40, assurance_key="c" * 40, token_secret="d" * 40)
    Settings(env="development").assert_production_safe()  # defaults are fine in dev
    Settings(env="production", **strong).assert_production_safe()
    with pytest.raises(RuntimeError, match="default or shorter"):
        Settings(env="production").assert_production_safe()
    with pytest.raises(RuntimeError, match="default or shorter"):
        Settings(env="production", **(strong | {"token_secret": "short"})).assert_production_safe()
    with pytest.raises(RuntimeError, match="must all differ"):
        Settings(env="production", **(strong | {"assurance_key": "a" * 40})).assert_production_safe()


def test_ready_reflects_database_availability(client, monkeypatch):
    import main

    monkeypatch.setattr(main, "SessionLocal", client.session_factory)
    assert client.get("/ready").json() == {"status": "ok", "dependencies": {"database": "ok"}}

    def broken():
        raise ConnectionError("db down")

    monkeypatch.setattr(main, "SessionLocal", broken)
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["status"] == "not_ready"
