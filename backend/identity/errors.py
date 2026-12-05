class ApiError(Exception):
    """Raised anywhere; rendered by main.py as the contract's Error object {error, detail}."""

    def __init__(self, status_code: int, error: str, detail: str | None = None, headers: dict[str, str] | None = None):
        super().__init__(detail or error)
        self.status_code = status_code
        self.error = error
        self.detail = detail
        self.headers = headers or {}
