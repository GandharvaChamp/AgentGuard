"""Secret redaction for assurance evidence (contract: evidence MUST be sanitized before persistence).

Redacts by KEY name (api_key, authorization, password, token, cookie, secret, ...) and by VALUE pattern (agent API keys,
Bearer tokens, JWTs, private keys, 'password=...' fragments), recursively. It errs on the side of redacting.
"""
from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"
MAX_DEPTH = 20
_SENSITIVE_KEY = re.compile(
    r"(api[-_]?key|authorization|bearer|password|passwd|secret|token|cookie|private[-_]?key|credential|session|x-admin-key|x-assurance-key|x-internal)",
    re.IGNORECASE,
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.DOTALL)
_BEARER = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/\-]+=*", re.IGNORECASE)
_AGENT_KEY = re.compile(r"ag_live_[A-Za-z0-9_\-]{8,}")
_JWT = re.compile(r"eyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]*")
_ASSIGNMENT = re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token)(\s*[=:]\s*)[^\s,;&\"']+")


def _clean_text(text: str) -> str:
    text = _PRIVATE_KEY.sub(REDACTED, text)
    text = _BEARER.sub("Bearer " + REDACTED, text)
    text = _AGENT_KEY.sub(REDACTED, text)
    text = _JWT.sub(REDACTED, text)
    return _ASSIGNMENT.sub(r"\1\2" + REDACTED, text)


def redact(value: Any, _depth: int = 0) -> Any:
    """Return a redacted deep copy; the input is never modified."""
    if _depth > MAX_DEPTH:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {k: (REDACTED if _SENSITIVE_KEY.search(str(k)) else redact(v, _depth + 1)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, _depth + 1) for v in value]
    if isinstance(value, str):
        return _clean_text(value)
    return value
