"""browser-bound sign-ins, and approvals by several people

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("oidc_login_states", sa.Column("browser_hash", sa.String(64)))
    op.add_column(
        "approval_requests",
        sa.Column("required_approvals", sa.Integer(), nullable=False, server_default="1"),
    )
    op.drop_constraint(op.f("uq_approval_decisions_request_id"), "approval_decisions", type_="unique")
    op.create_index(op.f("ix_approval_decisions_request_id"), "approval_decisions", ["request_id"])
    op.create_unique_constraint(
        op.f("uq_approval_decisions_request_id_approver_id"),
        "approval_decisions",
        ["request_id", "approver_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("uq_approval_decisions_request_id_approver_id"), "approval_decisions", type_="unique"
    )
    op.drop_index(op.f("ix_approval_decisions_request_id"), "approval_decisions")
    op.create_unique_constraint(
        op.f("uq_approval_decisions_request_id"), "approval_decisions", ["request_id"]
    )
    op.drop_column("approval_requests", "required_approvals")
    op.drop_column("oidc_login_states", "browser_hash")
