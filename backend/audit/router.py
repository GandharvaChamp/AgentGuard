from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api_models import models as m
from audit.redact import redact
from database.mapping import to_model
from database.models import AuditEvent, as_utc
from database.session import get_db
from gateway.hashing import canonical_json
from identity.deps import require, require_assurance_or_admin
from identity.errors import ApiError

router = APIRouter(tags=["Audit"])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]
MAX_DETAILS_BYTES = 65_536
_assurance_only = require("assurance")


@router.get("/audit/events", operation_id="listAuditEvents", response_model=m.AuditEventPage, dependencies=[Depends(require_assurance_or_admin)])
def list_audit_events(
    request_id: str | None = None, workflow_id: str | None = None, parent_request_id: str | None = None, agent_id: str | None = None,
    event_type: m.EventType | None = None, decision: m.Decision | None = None, policy_id: str | None = None,
    since: datetime | None = None, until: datetime | None = None, limit: Limit = 100, offset: Offset = 0, db: Session = Depends(get_db),
):  # fmt: skip
    q = select(AuditEvent)
    for column, value in ((AuditEvent.request_id, request_id), (AuditEvent.workflow_id, workflow_id),
                          (AuditEvent.parent_request_id, parent_request_id), (AuditEvent.agent_id, agent_id),
                          (AuditEvent.policy_id, policy_id)):  # fmt: skip
        if value is not None:
            q = q.where(column == value)  # exact match
    if event_type:
        q = q.where(AuditEvent.event_type == event_type.value)
    if decision:
        q = q.where(AuditEvent.decision == decision.value)
    if since:
        q = q.where(AuditEvent.timestamp >= as_utc(since))
    if until:
        q = q.where(AuditEvent.timestamp <= as_utc(until))
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(AuditEvent.event_id.desc()).limit(limit).offset(offset))
    return m.AuditEventPage(items=[to_model(m.AuditEvent, e) for e in rows], page=m.PageInfo(limit=limit, offset=offset, total=total))


@router.post("/audit/events", operation_id="createAssuranceAuditEvent", status_code=201, response_model=m.AuditEvent, dependencies=[Depends(_assurance_only)])
def create_assurance_event(body: m.AuditEventCreate, db: Session = Depends(get_db)):
    """Person B records SECURITY_TEST_FAILED evidence here. Secrets are redacted BEFORE anything is stored."""
    details = body.details or {}
    missing = {"scenario_id", "expected", "actual"} - set(details)
    if missing:
        raise ApiError(422, "invalid_evidence", f"details must include {sorted(missing)}")
    if len(canonical_json(details).encode("utf-8")) > MAX_DETAILS_BYTES:
        raise ApiError(422, "invalid_evidence", f"details must be at most {MAX_DETAILS_BYTES} bytes")
    for name, limit in (("request_id", 80), ("workflow_id", 200), ("agent_id", 40)):
        value = getattr(body, name)
        if value is not None and (not value or len(value) > limit):
            raise ApiError(422, "validation_error", f"{name} must be 1-{limit} characters")
    row = AuditEvent(event_type="SECURITY_TEST_FAILED", request_id=body.request_id, workflow_id=body.workflow_id,
                     agent_id=body.agent_id, source="assurance", details=redact(details))  # fmt: skip
    db.add(row)
    db.commit()
    return to_model(m.AuditEvent, row)
