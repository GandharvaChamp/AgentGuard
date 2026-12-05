"""
AgentGuard SDK configuration.

``AgentGuardConfig`` centralises every tunable and supports environment
variables so deployments can configure the SDK without code changes:

  AGENTGUARD_BASE_URL      (default http://localhost:8000)
  AGENTGUARD_AGENT_ID
  AGENTGUARD_API_KEY       (never logged, never repr'd)
  AGENTGUARD_TIMEOUT       (seconds, default 30)
  AGENTGUARD_MAX_RETRIES   (bounded retries for SAFE operations only, default 1)

The api_key field is excluded from repr to prevent accidental credential
exposure in logs and tracebacks.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Mapping

_ENV_BASE_URL = "AGENTGUARD_BASE_URL"
_ENV_AGENT_ID = "AGENTGUARD_AGENT_ID"
_ENV_API_KEY = "AGENTGUARD_API_KEY"
_ENV_TIMEOUT = "AGENTGUARD_TIMEOUT"
_ENV_MAX_RETRIES = "AGENTGUARD_MAX_RETRIES"


@dataclass
class AgentGuardConfig:
    """Immutable-by-convention configuration for AgentGuard clients."""

    base_url: str = "http://localhost:8000"
    agent_id: str = ""
    api_key: str = field(default="", repr=False)  # never in repr/logs
    timeout_seconds: float = 30.0
    # Bounded retries apply ONLY to safe operations (token issuance, GET
    # /approvals/{id}). Gateway execution is NEVER auto-retried.
    max_retries: int = 1
    retry_backoff_seconds: float = 0.25

    def __post_init__(self) -> None:
        if not self.base_url or not self.base_url.strip():
            raise ValueError("base_url must not be empty")
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be > 0")
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if self.max_retries > 5:
            raise ValueError("max_retries is capped at 5 (bounded retries only)")
        if self.retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds must be >= 0")

    @property
    def max_attempts(self) -> int:
        """Total attempts per safe operation (1 + max_retries)."""
        return 1 + self.max_retries

    def with_overrides(
        self,
        *,
        base_url: str | None = None,
        agent_id: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        retry_backoff_seconds: float | None = None,
    ) -> "AgentGuardConfig":
        """Return a copy with only the provided fields replaced."""
        return replace(
            self,
            base_url=base_url if base_url is not None else self.base_url,
            agent_id=agent_id if agent_id is not None else self.agent_id,
            api_key=api_key if api_key is not None else self.api_key,
            timeout_seconds=(
                timeout_seconds if timeout_seconds is not None else self.timeout_seconds
            ),
            max_retries=max_retries if max_retries is not None else self.max_retries,
            retry_backoff_seconds=(
                retry_backoff_seconds
                if retry_backoff_seconds is not None
                else self.retry_backoff_seconds
            ),
        )

    @classmethod
    def from_env(
        cls, env: Mapping[str, str] | None = None
    ) -> "AgentGuardConfig":
        """Build a config from environment variables.

        ``env`` defaults to ``os.environ``; an explicit mapping can be passed
        for testing. Unset variables fall back to the defaults.
        """
        source = os.environ if env is None else env

        def _get(name: str) -> str | None:
            value = source.get(name)
            return value if value not in (None, "") else None

        timeout_raw = _get(_ENV_TIMEOUT)
        retries_raw = _get(_ENV_MAX_RETRIES)

        return cls(
            base_url=_get(_ENV_BASE_URL) or "http://localhost:8000",
            agent_id=_get(_ENV_AGENT_ID) or "",
            api_key=_get(_ENV_API_KEY) or "",
            timeout_seconds=float(timeout_raw) if timeout_raw else 30.0,
            max_retries=int(retries_raw) if retries_raw else 1,
        )
