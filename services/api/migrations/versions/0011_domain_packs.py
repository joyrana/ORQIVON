"""domain packs: project domains and domain sync state

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("domains", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"),
    )
    op.create_table(
        "knowledge_domain_state",
        sa.Column("domain", sa.String(63), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("pack_version", sa.String(20)),
        sa.Column("content_hash", sa.String(64)),
        sa.Column("triple_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("active_collection", sa.String(120)),
        sa.Column("core_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"),
        sa.Column("last_synced_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status in ('pending','synced','error')", name=op.f("ck_knowledge_domain_state_status")
        ),
    )


def downgrade() -> None:
    op.drop_table("knowledge_domain_state")
    op.drop_column("projects", "domains")
