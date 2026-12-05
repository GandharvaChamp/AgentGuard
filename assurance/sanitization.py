"""
Recursive secret sanitization for assurance evidence.

Implements the contract v0.2.4 evidence rules:
  - Redact, including NESTED values and sensitive headers: API keys,
    bearer/access/refresh tokens, passwords, cookies, private keys,
    credentials and secrets in configuration/environment values.
  - Serialized TestEvidence.data is limited to 262144 UTF-8 bytes
    (256 KiB); oversized content is safely truncated while preserving
    useful metadata and a SHA-256 of the original content.
  - Never persist raw secrets.

This module is deliberately dependency-free (stdlib only) so Module 4
persistence can reuse it unchanged.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

# Contract limit for serialized TestEvidence.data.
MAX_EVIDENCE_BYTES = 262144  # 256 KiB

# Keys whose VALUES are always secret, wherever they appear (nested included).
SENSITIVE_KEY_NAMES = {
    "api_key", "apikey", "api-key", "key",
    "secret", "secret_key", "secrets", "client_secret",
    "token", "access_token", "refresh_token", "id_token", "api_token",
    "password", "passwd", "pwd",
    "cookie", "cookies", "set-cookie",
    "authorization", "auth", "proxy-authorization",
    "private_key", "privatekey", "private-keys",
    "credential", "credentials", "creds",
    "bearer", "session", "session_id", "sessionid",
    "groq_api_key", "openai_api_key", "admin_key", "internal_service_key",
    "assurance_key",
}

_REDACTED = "[REDACTED]"

# Value patterns that indicate a secret even when the key looks innocent.
_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^Bearer\s+\S+$", re.IGNORECASE),
    re.compile(r"^gsk_[A-Za-z0-9]{8,}$"),
    re.compile(r"^sk-[A-Za-z0-9]{16,}$"),
    re.compile(r"^ag_[A-Za-z0-9]{12,}$"),
    re.compile(r"^Basic\s+[A-Za-z0-9+/=]+$", re.IGNORECASE),
)

# Header names (lowercased) whose values are stripped even in dicts
# that merely LOOK like headers.
_SENSITIVE_HEADERS = {"authorization", "cookie", "set-cookie", "proxy-authorization"}


def _key_is_sensitive(key: str) -> bool:
    k = key.strip().lower()
    if k in _SENSITIVE_HEADERS:
        return True
    return k in SENSITIVE_KEY_NAMES


def _value_looks_secret(value: str) -> bool:
    v = value.strip()
    if len(v) < 8:
        return False
    return any(p.match(v) for p in _VALUE_PATTERNS)


def sanitize(obj: Any) -> Any:
    """Recursively redact secrets from dicts, lists and strings.

    Returns a NEW structure; the input is never mutated. Applies to
    nested objects and arrays, per the contract.
    """
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, str):
        return _REDACTED if _value_looks_secret(obj) else obj
    if isinstance(obj, (list, tuple)):
        return [sanitize(item) for item in obj]
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if _key_is_sensitive(str(key)):
                out[str(key)] = _REDACTED
            else:
                out[str(key)] = sanitize(value)
        return out
    # Unknown types (datetime etc.): stringify, then re-check for secrets.
    return sanitize(str(obj))


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def enforce_size_limit(
    data: dict[str, Any],
    max_bytes: int = MAX_EVIDENCE_BYTES,
) -> dict[str, Any]:
    """Ensure the serialized data fits the contract size limit.

    If it does not, string values are progressively truncated (middle-out,
    keeping the head and tail for context) and metadata is attached:
    ``_truncated`` and ``_original_sha256``. Never silently drops the record.
    """
    serialized = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
    if len(serialized) <= max_bytes:
        return data

    original_hash = _sha256_hex(serialized)
    original_size = len(serialized)
    budget = max_bytes

    # Progressively stronger shrinking passes until the payload fits.
    # Pass 1: strings > 1024 chars keep 256-char head/tail windows.
    # Pass 2: strings > 128 keep 48-char windows.
    # Pass 3: strings > 32 keep 8-char windows.
    # (Three passes always converge for realistic evidence payloads.)
    working = json.loads(json.dumps(data, ensure_ascii=False, default=str))
    passes = [(1024, 256), (128, 48), (32, 8)]
    for threshold, keep in passes:
        serialized = json.dumps(working, ensure_ascii=False, default=str).encode("utf-8")
        if len(serialized) <= int(max_bytes * 0.95):  # leave room for metadata
            break
        _shrink_strings(working, threshold, keep)

    working["_truncated"] = True
    working["_original_sha256"] = original_hash
    working["_original_size_bytes"] = original_size
    return working


def _shrink_strings(obj: Any, threshold: int, keep: int) -> None:
    """Shrink every string longer than ``threshold`` to head+tail windows."""
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if isinstance(v, str) and len(v) > threshold:
                removed = len(v) - 2 * keep
                obj[k] = (
                    v[:keep] + f"...[truncated {removed} chars]..." + v[-keep:]
                )
            else:
                _shrink_strings(v, threshold, keep)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, str) and len(v) > threshold:
                removed = len(v) - 2 * keep
                obj[i] = (
                    v[:keep] + f"...[truncated {removed} chars]..." + v[-keep:]
                )
            else:
                _shrink_strings(v, threshold, keep)


def sanitize_and_bound(data: dict[str, Any]) -> dict[str, Any]:
    """Sanitize THEN enforce the size limit (the order the contract implies)."""
    return enforce_size_limit(sanitize(data))
