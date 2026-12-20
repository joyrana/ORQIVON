from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agentic_sdlc.core.db import Base, TimestampMixin


class KnowledgeSyncState(TimestampMixin, Base):
    """Where a project's knowledge graph stands in TrustGraph (one row per project).

    Postgres stays the source of truth; this row only records what was last pushed, so a sync can
    skip an unchanged graph and readers know which TrustGraph collection is current.
    """

    __tablename__ = "knowledge_sync_state"
    __table_args__ = (CheckConstraint("status in ('disabled','pending','synced','error')", name="status"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    # disabled | pending | synced | error
    status: Mapped[str] = mapped_column(String(20), default="pending")
    content_hash: Mapped[str | None] = mapped_column(String(64))
    ontology_version: Mapped[str | None] = mapped_column(String(20))
    triple_count: Mapped[int] = mapped_column(Integer, default=0)
    # Highest workflow event seq the pushed graph reflects; an older build never overwrites a newer.
    source_seq: Mapped[int] = mapped_column(BigInteger, default=0)
    active_collection: Mapped[str | None] = mapped_column(String(120))
    core_ids: Mapped[list[Any]] = mapped_column(default=list)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)


class KnowledgeDomainState(TimestampMixin, Base):
    """Where a domain pack stands in TrustGraph (one shared collection per pack)."""

    __tablename__ = "knowledge_domain_state"
    __table_args__ = (CheckConstraint("status in ('pending','synced','error')", name="status"),)

    domain: Mapped[str] = mapped_column(String(63), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    pack_version: Mapped[str | None] = mapped_column(String(20))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    triple_count: Mapped[int] = mapped_column(Integer, default=0)
    active_collection: Mapped[str | None] = mapped_column(String(120))
    core_ids: Mapped[list[Any]] = mapped_column(default=list)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
