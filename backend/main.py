from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from api_models import models as m
from config import settings
from database.session import SessionLocal
from identity.errors import ApiError
from identity.router import router as identity_router
from permissions.router import router as permissions_router
from gateway.router import router as gateway_router
from approvals.router import router as approvals_router
from audit.router import router as audit_router
from payments.router import router as payments_router

settings.assert_production_safe()  # refuse to boot with default/weak secrets when ENV=production

app = FastAPI(title="AgentGuard API", version="0.2.3")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_cors_origins(),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Admin-Key", "X-Assurance-Key"],
    allow_credentials=False,
)
app.include_router(identity_router)
app.include_router(permissions_router)
app.include_router(gateway_router)
app.include_router(approvals_router)
app.include_router(payments_router)
app.include_router(audit_router)

try:
    from assurance.api import router as assurance_router
except ModuleNotFoundError as exc:
    if exc.name not in {"assurance", "assurance.api"}:
        raise
else:
    app.include_router(assurance_router)
# Next routers (Days 3-5): permissions -> gateway -> approvals -> payments -> audit


def _error(status: int, error: str, detail: str | None = None, headers: dict[str, str] | None = None) -> JSONResponse:
    body = {"error": error, **({"detail": detail} if detail else {})}
    return JSONResponse(body, status_code=status, headers=headers)


@app.exception_handler(ApiError)
async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
    return _error(exc.status_code, exc.error, exc.detail, exc.headers)


@app.exception_handler(RequestValidationError)
async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", []))
    return _error(422, "validation_error", f"{where}: {first.get('msg', 'invalid request')}".strip(": "))


@app.exception_handler(StarletteHTTPException)
async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    return _error(exc.status_code, "not_found" if exc.status_code == 404 else "http_error", str(exc.detail))


@app.get("/health", operation_id="getHealth", tags=["System"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready", operation_id="getReadiness", tags=["System"], response_model=m.HealthStatus)
def ready() -> JSONResponse:
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return JSONResponse({"status": "ok", "dependencies": {"database": "ok"}})
    except Exception:  # noqa: BLE001 - any failure means not ready
        return JSONResponse({"status": "not_ready", "dependencies": {"database": "unavailable"}}, status_code=503)
