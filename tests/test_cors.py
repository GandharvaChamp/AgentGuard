import pytest

from config import Settings


def test_cors_preflight_allowed_origin(client):
    r = client.options(
        "/agents",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Admin-Key",
        },
    )
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "X-Internal-Service-Key" not in (r.headers.get("access-control-allow-headers") or "")


def test_cors_preflight_disallowed_origin(client):
    r = client.options(
        "/agents",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert r.headers.get("access-control-allow-origin") is None


def test_cors_wildcard_rejected_in_production():
    s = Settings(
        env="production",
        admin_api_key="a" * 32,
        internal_service_key="b" * 32,
        assurance_key="c" * 32,
        token_secret="d" * 32,
        cors_origins="*",
    )
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        s.assert_production_safe()
