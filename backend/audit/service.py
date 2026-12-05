"""Append-only audit writer. Maps the typed events in audit/events.py onto the audit_events table."""
from __future__ import annotations

from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.models import AuditEvent

_DECISION_BY_EVENT = {"POLICY_ALLOWED": "ALLOW", "POLICY_DENIED": "DENY", "APPROVAL_REQUIRED": "REQUIRE_APPROVAL"}
_COLUMNS = {
    "event_type", "request_id", "workflow_id", "parent_request_id", "agent_id", "timestamp", "tool", "action", "resource",
    "reason", "policy_id", "policy_version", "source",
}  # fmt: skip


def record_event(db: Session, event: BaseModel, *, commit: bool = False) -> AuditEvent:
    """Persist one event. Pass commit=True on failure paths that raise afterwards: the request session is
    rolled back when an exception propagates, which would otherwise discard the audit row."""
    py = event.model_dump(mode="python")  # real datetime for the timestamp column
    js = event.model_dump(mode="json")  # JSON-safe values for the details column
    row = AuditEvent(
        decision=_DECISION_BY_EVENT.get(py["event_type"]),
        details={k: v for k, v in js.items() if k not in _COLUMNS},
        **{k: py[k] for k in _COLUMNS if k in py},
    )
    db.add(row)
    if commit:
        db.commit()
    else:
        db.flush()
    return row
