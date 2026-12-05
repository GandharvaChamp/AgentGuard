"""Canonical request hash used for idempotency and approval binding (contract: info.description, 'Canonical payload hash')."""
import hashlib
import json
from typing import Any


def canonical_json(obj: Any) -> str:
    """Sorted keys, no insignificant whitespace, UTF-8, no NaN/Infinity. Money is integer minor units, never floats."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def payload_hash(agent_id: str, tool: str, action: str, resource: str | None, parameters: dict[str, Any]) -> str:
    """SHA-256 of {agent_id, tool, action, resource, parameters}. request_id, approval_id, idempotency_key, workflow_id and
    parent_request_id are deliberately NOT part of it."""
    body = {"agent_id": agent_id, "tool": tool, "action": action, "resource": resource, "parameters": parameters}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()
