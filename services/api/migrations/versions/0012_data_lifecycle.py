"""data lifecycle: project deletion, and audit events that outlive their project

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("deletion_due_at", sa.DateTime(timezone=True)))
    # ON DELETE SET NULL updated audit_events, which the append-only trigger rejects: no project with
    # any history could be deleted. The trail keeps the id of a project that no longer exists.
    op.drop_constraint(op.f("fk_audit_events_project_id_projects"), "audit_events", type_="foreignkey")


def downgrade() -> None:
    # NOT VALID: events of projects deleted since the upgrade have nothing to refer to.
    op.execute(
        "ALTER TABLE audit_events ADD CONSTRAINT fk_audit_events_project_id_projects "
        "FOREIGN KEY (project_id) REFERENCES projects (id) ON DELETE SET NULL NOT VALID"
    )
    op.drop_column("projects", "deletion_due_at")
