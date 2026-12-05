"""
SQLAlchemy 2.x database engine and session infrastructure for Assurance persistence.

Designed to work standalone (e.g., SQLite in tests / local runs) AND integrate
cleanly into Person A's FastAPI backend by accepting an externally provided
Session or engine/database URL.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class AssuranceBase(DeclarativeBase):
    """Declarative base for Person B's assurance ORM models."""


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize a datetime to timezone-aware UTC.

    SQLite strips tzinfo when storing DateTime(timezone=True); re-attaching
    timezone.utc keeps serialized ISO timestamps consistent with PostgreSQL.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _enable_sqlite_foreign_keys(dbapi_conn, _connection_record) -> None:
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def create_assurance_engine(
    database_url: str = "sqlite:///./assurance.db",
    *,
    echo: bool = False,
) -> Engine:
    """Create a SQLAlchemy 2.x Engine configured for SQLite or PostgreSQL."""
    connect_args = {}
    engine_kwargs: dict = {"echo": echo, "future": True}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        if ":memory:" in database_url:
            engine_kwargs["poolclass"] = StaticPool

    engine = create_engine(
        database_url,
        connect_args=connect_args,
        **engine_kwargs,
    )
    if database_url.startswith("sqlite"):
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy 2.x sessionmaker bound to ``engine``."""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


def init_assurance_schema(engine: Engine) -> None:
    """Create assurance tables directly (useful for in-memory SQLite tests)."""
    # Import ORM models so metadata is populated before create_all.
    import assurance.db_models  # noqa: F401

    AssuranceBase.metadata.create_all(bind=engine)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Transactional session context manager."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
