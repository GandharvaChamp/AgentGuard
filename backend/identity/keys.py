"""Agent API keys: 256-bit random secret, only its SHA-256 is stored.

SHA-256 (not Argon2/bcrypt) is deliberate: keys are machine-generated with 256 bits of entropy, so brute-forcing
the hash is infeasible and a slow hash would only add latency to every request.
"""
import base64
import hashlib
import secrets

KEY_PREFIX = "ag_live_"
MAX_KEY_LENGTH = 128  # reject absurd inputs before hashing
_DUMMY_HASH = hashlib.sha256(b"agentguard-dummy").hexdigest()


def generate_api_key() -> tuple[str, str]:
    """Return (plaintext, sha256_hex). The plaintext is shown to the caller once and never stored."""
    random_part = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    plaintext = f"{KEY_PREFIX}{random_part}"
    return plaintext, hash_api_key(plaintext)


def hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def verify_api_key(candidate: str, stored_hash: str | None) -> bool:
    """Constant-time check. Always does the same work, even for an unknown agent (stored_hash=None)."""
    if len(candidate) > MAX_KEY_LENGTH:
        candidate = ""
    expected = stored_hash or _DUMMY_HASH
    matches = secrets.compare_digest(hash_api_key(candidate).encode(), expected.encode())
    return matches and stored_hash is not None
