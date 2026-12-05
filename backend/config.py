from pydantic_settings import BaseSettings, SettingsConfigDict

_SECRET_FIELDS = ("admin_api_key", "internal_service_key", "assurance_key", "token_secret")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"  # set ENV=production to enforce the secret checks below
    database_url: str = "postgresql+psycopg://agentguard:agentguard@localhost:5432/agentguard"

    # Control-plane credentials. Never given to agents. Defaults are for local dev only.
    admin_api_key: str = "dev-admin-key-change-me-00000000"  # X-Admin-Key
    internal_service_key: str = "dev-internal-key-change-me-0000000"  # X-Internal-Service-Key (/payments only)
    assurance_key: str = "dev-assurance-key-change-me-000000"  # X-Assurance-Key (evidence + audit reads)

    # Agent access tokens (HS256 JWT; issuer and verifier are the same service)
    token_secret: str = "dev-token-secret-change-me-0000000000"
    token_issuer: str = "agentguard"
    token_audience: str = "agentguard-gateway"
    token_ttl_seconds: int = 900

    # POST /auth/token brute-force protection (per source IP + agent_id, in-process)
    auth_fail_limit: int = 10
    auth_fail_window_seconds: int = 60

    approval_ttl_seconds: int = 600  # approvals are short-lived and bound to one request

    cors_origins: str = "http://localhost:5173,http://localhost:3000"  # comma-separated; never "*"

    def parsed_cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip() and o.strip() != "*"]

    def assert_production_safe(self) -> None:
        """Refuse to start in production with default or weak secrets."""
        if self.env.lower() != "production":
            return
        bad = [f for f in _SECRET_FIELDS if getattr(self, f).startswith("dev-") or len(getattr(self, f)) < 32]
        if bad:
            raise RuntimeError(f"ENV=production but these secrets are default or shorter than 32 chars: {bad}")
        if len({getattr(self, f) for f in _SECRET_FIELDS}) != len(_SECRET_FIELDS):
            raise RuntimeError("ENV=production but control-plane keys and the token secret must all differ")
        if any(o.strip() == "*" for o in self.cors_origins.split(",")):
            raise RuntimeError("ENV=production but CORS_ORIGINS must not contain '*'")


settings = Settings()
