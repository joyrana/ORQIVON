"""Monthly model spending limits, for a project and for the whole workspace.

They are checked before every model call against what has been recorded since the start of the calendar
month (UTC), so a change to a limit applies to runs already in progress. Calls in flight at the same
moment do not see each other: spending can pass a limit by up to one call per worker.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentic_sdlc.core.db import session_scope, utcnow
from agentic_sdlc.core.errors import BudgetExceeded
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.orm import Project, TokenUsage

PROJECT_LIMIT = "max_cost_usd_per_month"  # key in Project.limits


def month_start() -> datetime:
    return utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def spent_this_month(db: Session, project_id: uuid.UUID | None = None) -> float:
    stmt = select(func.coalesce(func.sum(TokenUsage.cost_usd), 0.0)).where(
        TokenUsage.created_at >= month_start()
    )
    if project_id is not None:
        stmt = stmt.where(TokenUsage.project_id == project_id)
    return float(db.scalar(stmt) or 0.0)


def monthly_guard(project_id: uuid.UUID) -> Callable[[float], None]:
    """A check for BudgetTracker: raises when a call of this estimated cost would pass a limit."""

    def check(estimated_cost: float) -> None:
        if estimated_cost <= 0:
            return  # self-hosted models are free here and keep working when the money runs out
        workspace_limit = get_settings().max_cost_usd_per_month
        with session_scope() as db:
            project = db.get(Project, project_id)
            limit = (project.limits or {}).get(PROJECT_LIMIT) if project else None
            if limit is not None and spent_this_month(db, project_id) + estimated_cost > float(limit):
                raise BudgetExceeded(
                    "this project's monthly model budget is used up; raise it in the project's settings",
                    details={"limit_usd": float(limit), "scope": "project"},
                )
            if workspace_limit is not None and spent_this_month(db) + estimated_cost > workspace_limit:
                raise BudgetExceeded(
                    "the workspace's monthly model budget is used up; ask an administrator",
                    details={"limit_usd": workspace_limit, "scope": "workspace"},
                )

    return check
