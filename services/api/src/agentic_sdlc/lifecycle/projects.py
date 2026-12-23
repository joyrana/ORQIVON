"""Deleting a project: a request with a grace period, then a permanent purge by the worker.

While a deletion is pending the project is read-only and the request can be withdrawn. The purge
removes, in this order, so an interrupted attempt can simply run again:

1. the project's TrustGraph collection (if it was ever pushed),
2. workflow checkpoints, repository mirrors and copies, and staging files,
3. the project row, which cascades to everything recorded under it.

Uploaded files and release artifacts are content-addressed and may be shared with other projects, so
they go when `retention.sweep_objects` finds nothing referring to them. Audit events are kept.
"""

from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from agentic_sdlc.audit import service as audit
from agentic_sdlc.auth.service import Principal
from agentic_sdlc.core.db import session_scope, utcnow
from agentic_sdlc.core.errors import Conflict, ValidationFailed
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.orm import KnowledgeSyncState, Project, ProjectRepository, TokenUsage, WorkflowRun
from agentic_sdlc.workflows import jobs

FINISHED = ("completed", "escalated", "cancelled", "failed")


def _active_runs(db: Session, project_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(WorkflowRun)
            .where(WorkflowRun.project_id == project_id, WorkflowRun.status.not_in(FINISHED))
        )
        or 0
    )


def request_deletion(db: Session, principal: Principal, project: Project, *, confirm_key: str) -> Project:
    if confirm_key != project.key:
        raise ValidationFailed("confirm_key must be the project's key")
    if project.deletion_due_at is not None:
        return project
    if n := _active_runs(db, project.id):
        raise Conflict("cancel the project's active runs first", details={"active_runs": n})
    grace = get_settings().project_deletion_grace_days
    project.deletion_due_at = utcnow() + timedelta(days=grace)
    enqueue_purge(db, project.id, project.deletion_due_at)
    audit.record(
        db,
        action="project.deletion_requested",
        actor_id=principal.user_id,
        actor_type=principal.actor_type,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"key": project.key, "due_at": project.deletion_due_at.isoformat()},
    )
    return project


def cancel_deletion(db: Session, principal: Principal, project: Project) -> Project:
    if project.deletion_due_at is None:
        raise Conflict("no deletion is pending for this project")
    project.deletion_due_at = None
    audit.record(
        db,
        action="project.deletion_cancelled",
        actor_id=principal.user_id,
        actor_type=principal.actor_type,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"key": project.key},
    )
    return project


def enqueue_purge(db: Session, project_id: uuid.UUID, due_at: datetime, *, attempt: str = "") -> None:
    jobs.enqueue(
        db,
        kind="project.purge",
        dedup_key=f"project.purge:{project_id}:{due_at.isoformat()}:{attempt}",
        payload={"project_id": str(project_id)},
        max_attempts=6,
        delay=max(due_at - utcnow(), timedelta(0)),
    )


def purge(project_id: uuid.UUID) -> bool:
    """Permanently delete a project whose deletion is due. False if there is nothing to do."""
    s = get_settings()
    with session_scope() as db:
        # Locked until commit, so a withdrawal either lands before the purge or fails with 404 after.
        project = db.scalar(select(Project).where(Project.id == project_id).with_for_update())
        if project is None or project.deletion_due_at is None or project.deletion_due_at > utcnow():
            return False
        if _active_runs(db, project_id):
            raise Conflict("the project still has active runs")
        _purge_knowledge_graph(db, project_id)
        threads = db.scalars(select(WorkflowRun.thread_id).where(WorkflowRun.project_id == project_id)).all()
        delete_checkpoints(list(threads))
        for repo_id in db.scalars(
            select(ProjectRepository.id).where(ProjectRepository.project_id == project_id)
        ):
            root = s.data_dir / "repositories"
            for path in (root / str(repo_id), root / f"{repo_id}.git"):
                if path.exists():
                    shutil.rmtree(path)
        staging = s.staging_dir / str(project_id)
        if staging.exists():
            shutil.rmtree(staging)
        audit.record(
            db,
            action="project.deleted",
            actor_id=None,
            actor_type="system",
            project_id=project_id,
            target_type="project",
            target_id=project_id,
            details={"key": project.key, "runs": len(threads), "usage": _usage(db, project_id)},
        )
        db.flush()
        db.execute(
            delete(Project).where(Project.id == project_id).execution_options(synchronize_session=False)
        )
    return True


def _usage(db: Session, project_id: uuid.UUID) -> dict[str, dict[str, float]]:
    """Model use, kept in the audit trail so lifetime totals (core.metrics) never go down."""
    rows = db.execute(
        select(
            TokenUsage.is_estimated,
            func.sum(TokenUsage.input_tokens + TokenUsage.output_tokens),
            func.sum(TokenUsage.cost_usd),
        )
        .where(TokenUsage.project_id == project_id)
        .group_by(TokenUsage.is_estimated)
    )
    return {str(bool(e)).lower(): {"used": int(t or 0), "cost_usd": float(c or 0)} for e, t, c in rows}


def _purge_knowledge_graph(db: Session, project_id: uuid.UUID) -> None:
    state = db.get(KnowledgeSyncState, project_id)
    if state is None or not (state.active_collection or state.core_ids):
        return
    from agentic_sdlc.knowledge import service as knowledge

    knowledge.remove_project_graph(state)


def delete_checkpoints(thread_ids: list[str]) -> None:
    if not thread_ids:
        return
    from agentic_sdlc.workflows.checkpoint import checkpointer

    with checkpointer() as saver:
        for thread_id in thread_ids:
            saver.delete_thread(thread_id)
