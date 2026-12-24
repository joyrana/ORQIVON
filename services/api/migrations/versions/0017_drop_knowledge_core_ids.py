"""graphs are imported directly, not as knowledge cores

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("knowledge_sync_state", "knowledge_domain_state")


def upgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "core_ids")


def downgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column("core_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        )
