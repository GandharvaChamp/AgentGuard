"""Export JSON Schemas that Person B (agent tool adapter / assurance runner) can consume without importing backend code.

- contracts/schemas/*.json        : key request/response payloads, from the generated OpenAPI models
- contracts/event_schemas/*.json  : strict per-event-type schemas, from backend/audit/events.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from pydantic import TypeAdapter  # noqa: E402

from api_models import models  # noqa: E402
from audit.events import EVENT_CLASSES, AuditEventModel  # noqa: E402

PAYLOADS = ["GatewayRequest", "GatewayResponse", "Rule", "Policy", "PolicyCreate", "Approval", "Transaction"]


def write(path: Path, schema: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")


for name in PAYLOADS:
    write(ROOT / "contracts/schemas" / f"{name}.json", getattr(models, name).model_json_schema())

for cls in EVENT_CLASSES:
    event_type = cls.model_fields["event_type"].default
    write(ROOT / "contracts/event_schemas" / f"{event_type}.json", cls.model_json_schema())
write(ROOT / "contracts/event_schemas" / "_AuditEvent.json", TypeAdapter(AuditEventModel).json_schema())
print(f"exported {len(PAYLOADS)} payload schemas and {len(EVENT_CLASSES) + 1} event schemas")
