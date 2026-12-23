"""token scopes, last use, and when a session last passed multi-factor authentication

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("api_tokens", sa.Column("scope", sa.String(10), nullable=False, server_default="full"))
    op.add_column("api_tokens", sa.Column("project_id", sa.Uuid()))
    op.add_column("api_tokens", sa.Column("last_used_at", sa.DateTime(timezone=True)))
    op.add_column("api_tokens", sa.Column("mfa_at", sa.DateTime(timezone=True)))
    op.create_foreign_key(
        op.f("fk_api_tokens_project_id_projects"),
        "api_tokens",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(op.f("ix_api_tokens_project_id"), "api_tokens", ["project_id"])
    op.create_check_constraint(op.f("ck_api_tokens_scope"), "api_tokens", "scope in ('full','write','read')")


def downgrade() -> None:
    # Without the scope column a limited token would become a full one.
    op.execute("DELETE FROM api_tokens WHERE scope <> 'full'")
    op.drop_constraint(op.f("ck_api_tokens_scope"), "api_tokens", type_="check")
    op.drop_index(op.f("ix_api_tokens_project_id"), table_name="api_tokens")
    op.drop_constraint(op.f("fk_api_tokens_project_id_projects"), "api_tokens", type_="foreignkey")
    for column in ("mfa_at", "last_used_at", "project_id", "scope"):
        op.drop_column("api_tokens", column)
