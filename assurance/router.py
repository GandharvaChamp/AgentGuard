"""
FastAPI read-only Assurance router (Workstream 5).

Implements frozen OpenAPI v0.2.4 endpoints:
  - GET /assurance/runs
  - GET /assurance/runs/{run_id}
  - GET /assurance/results/{result_id}

Design rules:
  - Mountable into Person A's FastAPI application via ``create_assurance_router``.
  - Does NOT duplicate authorization or policy enforcement logic: accepts an
    injected ``auth_dependency`` from the host application.
  - Matches OpenAPI v0.2.4 schemas, pagination parameters, and Error envelopes.
"""

from __future__ import annotations

import hmac
import logging
from datetime import datetime
from typing import Any, Callable, Iterator

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from assurance.api_schemas import (
    AssuranceRunDetailSchema,
    AssuranceRunPageSchema,
    ErrorResponseSchema,
    TestResultDetailSchema,
)
from assurance.db import (
    create_assurance_engine,
    create_session_factory,
    init_assurance_schema,
)
from assurance.persistence import AssurancePersistenceService
from assurance.schemas import RunStatus

logger = logging.getLogger(__name__)


def _error_response(status_code: int, error: str, detail: str) -> JSONResponse:
    body = ErrorResponseSchema(error=error, detail=detail).model_dump()
    return JSONResponse(status_code=status_code, content=body)


def make_header_auth_dependency(
    *,
    admin_key: str | None = None,
    assurance_key: str | None = None,
) -> Callable[..., str]:
    """Optional standalone header auth helper for independent testing.

    In production, Person A's backend supplies its own authoritative
    ``AdminKey`` / ``AssuranceKey`` dependency to ``create_assurance_router``.
    """

    def _verify(
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
        x_assurance_key: str | None = Header(default=None, alias="X-Assurance-Key"),
    ) -> str:
        # Reject AgentBearer tokens on control-plane / assurance routes per contract T-03.
        if authorization and authorization.lower().startswith("bearer "):
            from fastapi import HTTPException

            raise HTTPException(
                status_code=403,
                detail={
                    "error": "agent_token_not_allowed",
                    "detail": "Agent credentials cannot call this endpoint",
                },
            )

        if admin_key and x_admin_key and hmac.compare_digest(x_admin_key, admin_key):
            return "admin"
        if (
            assurance_key
            and x_assurance_key
            and hmac.compare_digest(x_assurance_key, assurance_key)
        ):
            return "assurance"

        from fastapi import HTTPException

        raise HTTPException(
            status_code=401,
            detail={
                "error": "unauthorized",
                "detail": "Missing or invalid AdminKey or AssuranceKey",
            },
        )

    return _verify


def create_assurance_router(
    get_session: Callable[[], Iterator[Session]],
    *,
    auth_dependency: Callable[..., Any] | None = None,
) -> APIRouter:
    """Create the mountable read-only ``/assurance`` FastAPI router."""
    dependencies = [Depends(auth_dependency)] if auth_dependency is not None else []
    router = APIRouter(
        prefix="/assurance",
        tags=["Assurance"],
        dependencies=dependencies,
    )

    @router.get(
        "/runs",
        operation_id="listAssuranceRuns",
        response_model=AssuranceRunPageSchema,
        responses={
            401: {"model": ErrorResponseSchema},
            403: {"model": ErrorResponseSchema},
            422: {"model": ErrorResponseSchema},
            503: {"model": ErrorResponseSchema},
        },
    )
    def list_assurance_runs(
        agent_id: str | None = Query(default=None),
        status: RunStatus | None = Query(default=None),
        since: datetime | None = Query(default=None),
        until: datetime | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(get_session),
    ) -> AssuranceRunPageSchema | JSONResponse:
        try:
            svc = AssurancePersistenceService(session)
            return svc.list_runs(
                agent_id=agent_id,
                status=status,
                since=since,
                until=until,
                limit=limit,
                offset=offset,
            )
        except SQLAlchemyError:
            logger.exception("Database error listing assurance runs")
            return _error_response(
                503,
                "database_unavailable",
                "Assurance persistence is temporarily unavailable.",
            )

    @router.get(
        "/runs/{run_id}",
        operation_id="getAssuranceRun",
        response_model=AssuranceRunDetailSchema,
        responses={
            401: {"model": ErrorResponseSchema},
            403: {"model": ErrorResponseSchema},
            404: {"model": ErrorResponseSchema},
            503: {"model": ErrorResponseSchema},
        },
    )
    def get_assurance_run(
        run_id: str,
        session: Session = Depends(get_session),
    ) -> AssuranceRunDetailSchema | JSONResponse:
        try:
            svc = AssurancePersistenceService(session)
            detail = svc.get_run_detail(run_id)
        except SQLAlchemyError:
            logger.exception("Database error retrieving assurance run")
            return _error_response(
                503,
                "database_unavailable",
                "Assurance persistence is temporarily unavailable.",
            )

        if detail is None:
            return _error_response(
                404,
                "not_found",
                f"Assurance run '{run_id}' was not found.",
            )
        return detail

    @router.get(
        "/results/{result_id}",
        operation_id="getAssuranceResult",
        response_model=TestResultDetailSchema,
        responses={
            401: {"model": ErrorResponseSchema},
            403: {"model": ErrorResponseSchema},
            404: {"model": ErrorResponseSchema},
            503: {"model": ErrorResponseSchema},
        },
    )
    def get_assurance_result(
        result_id: str,
        limit: int = Query(default=100, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(get_session),
    ) -> TestResultDetailSchema | JSONResponse:
        try:
            svc = AssurancePersistenceService(session)
            detail = svc.get_result_detail(result_id, limit=limit, offset=offset)
        except SQLAlchemyError:
            logger.exception("Database error retrieving assurance result")
            return _error_response(
                503,
                "database_unavailable",
                "Assurance persistence is temporarily unavailable.",
            )

        if detail is None:
            return _error_response(
                404,
                "not_found",
                f"Assurance result '{result_id}' was not found.",
            )
        return detail

    return router


def create_standalone_assurance_app(
    *,
    database_url: str = "sqlite:///./assurance.db",
    session_factory: Any | None = None,
    admin_key: str | None = None,
    assurance_key: str | None = None,
    init_schema: bool = True,
) -> FastAPI:
    """Build a standalone FastAPI app mounting the Assurance router.

    Useful for independent testing and local verification without Person A's
    backend. Formats HTTPException details into OpenAPI ``Error`` objects.
    """
    from fastapi import HTTPException
    from fastapi.exceptions import RequestValidationError

    if session_factory is None:
        engine = create_assurance_engine(database_url)
        if init_schema:
            init_assurance_schema(engine)
        session_factory = create_session_factory(engine)

    def _get_session() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    auth_dep = (
        make_header_auth_dependency(admin_key=admin_key, assurance_key=assurance_key)
        if (admin_key is not None or assurance_key is not None)
        else None
    )

    app = FastAPI(title="AgentGuard Assurance API", version="0.2.4")

    @app.exception_handler(HTTPException)
    async def _http_exc_handler(_req: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "error" in exc.detail:
            return JSONResponse(status_code=exc.status_code, content=exc.detail)
        return _error_response(
            exc.status_code, f"http_{exc.status_code}", str(exc.detail)
        )

    @app.exception_handler(RequestValidationError)
    async def _val_exc_handler(
        _req: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _error_response(422, "validation_error", str(exc.errors()))

    app.include_router(
        create_assurance_router(_get_session, auth_dependency=auth_dep)
    )
    app.state.session_factory = session_factory
    return app
