import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from config import settings
from database import models  # noqa: F401
from database.base import Base
from database.session import get_db
from identity.deps import require_agent
from identity.ratelimit import auth_limiter
from main import app

ADMIN = {"X-Admin-Key": settings.admin_api_key}


# A tiny agent-only route standing in for /gateway/execute until that lands (Days 4-5).
@app.get("/_test/whoami", include_in_schema=False)
def _whoami(principal=Depends(require_agent)):
    return {"agent_id": principal.agent_id}


@pytest.fixture()
def engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def client(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        db = factory()
        try:
            yield db
        except Exception:  # mirrors database.session.get_db: roll back when an error propagates
            db.rollback()
            raise
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    auth_limiter.reset()
    with TestClient(app) as c:
        c.session_factory = factory
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def make_agent(client):
    def _make(name="shopper"):
        r = client.post("/agents", json={"name": name}, headers=ADMIN)
        assert r.status_code == 201, r.text
        body = r.json()
        return body["agent"]["agent_id"], body["api_key"]

    return _make


@pytest.fixture()
def get_token(client):
    def _get(agent_id, api_key):
        r = client.post("/auth/token", json={"agent_id": agent_id, "api_key": api_key})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    return _get


def bearer(token):
    return {"Authorization": f"Bearer {token}"}
