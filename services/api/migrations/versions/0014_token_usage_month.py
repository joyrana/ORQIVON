"""index token usage by time, for monthly budgets

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(op.f("ix_token_usage_created_at"), "token_usage", ["created_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_token_usage_created_at"), table_name="token_usage")
