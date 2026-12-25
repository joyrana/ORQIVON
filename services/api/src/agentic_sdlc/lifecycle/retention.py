"""Retention: the worker runs `run_maintenance` once a day (and `agentic-sdlc maintenance` runs it now).

Deliverables (documents, requirements, designs, decisions, releases, token and cost records) are kept
until their project is deleted, and audit events are kept for good. What ages out is working data:
workflow checkpoints, finished jobs, dead tokens and, if configured, agent traces and activity events.
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any

from sqlalchemy import CursorResult, delete, exists, or_, select, text, update
from sqlalchemy.orm import Session

from agentic_sdlc.audit import service as audit
from agentic_sdlc.core.db import session_scope, utcnow
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.core.storage import get_storage
from agentic_sdlc.lifecycle.projects import FINISHED, delete_checkpoints, enqueue_purge
from agentic_sdlc.orm import (
    AgentRun,
    ApiToken,
    DocumentVersion,
    IdempotencyKey,
    Project,
    Release,
    RepositoryBranch,
    ToolInvocation,
    WorkflowEvent,
    WorkflowJob,
    WorkflowRun,
)
from agentic_sdlc.workflows import jobs

logger = logging.getLogger("agentic_sdlc.lifecycle")

OBJECT_GRACE_S = 24 * 3600  # an unreferenced object may belong to an upload still being recorded


def enqueue_daily(db: Session) -> None:
    """Called by every worker; the date in the key makes one of them do the work once a day."""
    jobs.enqueue(db, kind="maintenance", dedup_key=f"maintenance:{utcnow().date().isoformat()}")


def _count(result: Any) -> int:
    return result.rowcount if isinstance(result, CursorResult) else 0


def run_maintenance() -> dict[str, int]:
    s = get_settings()
    now = utcnow()
    report: dict[str, int] = {}

    if s.retention_checkpoints_days:
        cutoff = now - timedelta(days=s.retention_checkpoints_days)
        with session_scope() as db:
            threads = db.scalars(
                select(WorkflowRun.thread_id).where(
                    WorkflowRun.status.in_(FINISHED),
                    WorkflowRun.updated_at < cutoff,
                    text("EXISTS (SELECT 1 FROM checkpoints c WHERE c.thread_id = workflow_runs.thread_id)"),
                )
            ).all()
        delete_checkpoints(list(threads))
        report["checkpointed_runs"] = len(threads)

    with session_scope() as db:
        run_finished = exists().where(WorkflowRun.id == WorkflowJob.run_id, WorkflowRun.status.in_(FINISHED))
        if s.retention_jobs_days:
            report["jobs"] = _count(
                db.execute(
                    delete(WorkflowJob).where(
                        WorkflowJob.status.in_(("done", "failed")),
                        WorkflowJob.updated_at < now - timedelta(days=s.retention_jobs_days),
                        or_(WorkflowJob.run_id.is_(None), run_finished),
                    )
                )
            )
        report["idempotency_keys"] = _count(
            db.execute(delete(IdempotencyKey).where(IdempotencyKey.created_at < now - timedelta(days=1)))
        )
        if s.retention_tokens_days:
            cutoff = now - timedelta(days=s.retention_tokens_days)
            report["tokens"] = _count(
                db.execute(
                    delete(ApiToken).where(or_(ApiToken.expires_at < cutoff, ApiToken.revoked_at < cutoff))
                )
            )
        if s.retention_agent_traces_days:
            cutoff = now - timedelta(days=s.retention_agent_traces_days)
            old = select(AgentRun.id).where(AgentRun.finished_at < cutoff)
            report["tool_invocations"] = _count(
                db.execute(delete(ToolInvocation).where(ToolInvocation.agent_run_id.in_(old)))
            )
            # The row stays: token and cost records hang off it, and it says which skill and model ran.
            report["agent_traces"] = _count(
                db.execute(
                    update(AgentRun)
                    .where(
                        AgentRun.finished_at < cutoff,
                        or_(AgentRun.input_summary != {}, AgentRun.output_summary != {}),
                    )
                    .values(input_summary={}, output_summary={}, error=None)
                    .execution_options(synchronize_session=False)
                )
            )
        if s.retention_events_days:
            finished = select(WorkflowRun.id).where(WorkflowRun.status.in_(FINISHED))
            report["events"] = _count(
                db.execute(
                    delete(WorkflowEvent).where(
                        WorkflowEvent.ts < now - timedelta(days=s.retention_events_days),
                        or_(WorkflowEvent.run_id.is_(None), WorkflowEvent.run_id.in_(finished)),
                    )
                )
            )

    # A purge job that ran out of retries must not leave a project undeleted for good.
    with session_scope() as db:
        overdue = db.scalars(select(Project).where(Project.deletion_due_at < now - timedelta(days=1))).all()
        for project in overdue:
            assert project.deletion_due_at is not None
            enqueue_purge(db, project.id, project.deletion_due_at, attempt=now.date().isoformat())
        report["overdue_deletions"] = len(overdue)

    report["objects"] = sweep_objects()
    with session_scope() as db:
        audit.record(db, action="retention.applied", actor_id=None, actor_type="system", details=dict(report))
    logger.info("retention applied: %s", report)
    return report


def referenced_objects(db: Session) -> set[str]:
    keys = set(db.scalars(select(DocumentVersion.storage_key)))
    keys |= set(db.scalars(select(Release.artifact_key)))
    keys |= set(db.scalars(select(RepositoryBranch.bundle_key)))
    suites = select(WorkflowRun.outcome["acceptance_suite"]["files"]).where(
        WorkflowRun.outcome.has_key("acceptance_suite")
    )
    for files in db.scalars(suites):
        keys |= set((files or {}).values())
    return keys


def sweep_objects() -> int:
    """Delete stored objects nothing refers to any more. `put` refreshes an object's timestamp, so one
    that was just uploaded again is never old enough to be swept."""
    store = get_storage()
    limit = time.time() - OBJECT_GRACE_S
    old = set(store.stale(limit))
    if not old:
        return 0
    with session_scope() as db:
        keep = referenced_objects(db)
    # Look again: something may have been uploaded once more since the first pass.
    doomed = (old - keep) & set(store.stale(limit)) if old - keep else set()
    for key in doomed:
        store.delete(key)
    return len(doomed)
