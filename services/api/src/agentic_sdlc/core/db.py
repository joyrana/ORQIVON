"""Database engine, sessions and declarative base."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import DateTime, Engine, MetaData, create_engine, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from agentic_sdlc.core.settings import get_settings

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB, uuid.UUID: UUID(as_uuid=True)}


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now(), nullable=False
    )


@lru_cache
def get_engine(url: str | None = None) -> Engine:
    # SQL_ECHO=true logs every statement (through logging, so it uses the configured format).
    if get_settings().sql_echo:
        logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO)
    s = get_settings()
    return create_engine(
        url or s.database_url,
        pool_pre_ping=True,
        pool_size=s.db_pool_size,
        max_overflow=s.db_max_overflow,
        pool_timeout=s.db_pool_timeout_s,
        pool_recycle=s.db_pool_recycle_s,
        future=True,
    )


@lru_cache
def side_engine() -> Engine:
    """A small separate pool for short writes made while a request already holds a connection.

    Taking a second connection from the main pool could deadlock under load: every connection held by
    a request that is waiting for one more.
    """
    s = get_settings()
    return create_engine(
        s.database_url,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=3,
        pool_timeout=s.db_pool_timeout_s,
        pool_recycle=s.db_pool_recycle_s,
        future=True,
    )


@lru_cache
def _factory(url: str | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(url), expire_on_commit=False)


def SessionLocal() -> Session:
    return _factory()()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for workers and scripts: commit on success, rollback on error."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency. Routes commit explicitly through services."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def psycopg_url() -> str:
    """Plain libpq URL (for LangGraph's psycopg-based checkpointer)."""
    return get_settings().database_url.replace("postgresql+psycopg://", "postgresql://")
