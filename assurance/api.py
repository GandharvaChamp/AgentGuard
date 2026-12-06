"""FastAPI router entry point mounted by backend/main.py.

Wires Person B's read-only Assurance router (assurance/router.py) to Person A's
database session dependency (database.session.get_db) and authentication
dependency (identity.deps.require_assurance_or_admin).
"""

from __future__ import annotations

from assurance.router import create_assurance_router
from database.session import get_db
from identity.deps import require_assurance_or_admin

router = create_assurance_router(
    get_db,
    auth_dependency=require_assurance_or_admin,
)
