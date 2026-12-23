"""Workspace-wide audit export for a SIEM or an auditor: JSON Lines, read forward by event id."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from agentic_sdlc.orm import AuditEvent, User

# Ids are handed out before their transactions commit, so a reader that only remembers the last id
# could step over one that commits late. Stop at the oldest transaction still running; the one-day
# bound keeps a stuck transaction (or transaction-id wraparound) from holding the export back for good.
_SETTLED = text(
    "(age(audit_events.xmin) > age(pg_snapshot_xmin(pg_current_snapshot())::xid) "
    "OR audit_events.ts < now() - interval '1 day')"
)


def export_page(
    db: Session,
    *,
    after: int = 0,
    limit: int = 1000,
    project_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[dict[str, Any]]:
    stmt = (
        select(AuditEvent, User.email)
        .outerjoin(User, User.id == AuditEvent.actor_id)
        .where(AuditEvent.id > after, _SETTLED)
        .order_by(AuditEvent.id)
        .limit(limit)
    )
    if project_id:
        stmt = stmt.where(AuditEvent.project_id == project_id)
    if since:
        stmt = stmt.where(AuditEvent.ts >= since)
    if until:
        stmt = stmt.where(AuditEvent.ts < until)
    return [
        {
            "id": e.id,
            "ts": e.ts.isoformat(),
            "action": e.action,
            "actor_id": str(e.actor_id) if e.actor_id else None,
            "actor_type": e.actor_type,
            "actor_email": email,
            "project_id": str(e.project_id) if e.project_id else None,
            "run_id": str(e.run_id) if e.run_id else None,
            "target_type": e.target_type,
            "target_id": e.target_id,
            "correlation_id": e.correlation_id,
            "details": e.details,
        }
        for e, email in db.execute(stmt)
    ]


def to_jsonl(rows: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)
