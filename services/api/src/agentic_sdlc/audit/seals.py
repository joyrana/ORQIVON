"""Seals over the audit trail, so that a change made behind the database's back can be found.

Triggers stop anyone from updating or deleting audit events through SQL as the application's user, but a
database superuser can remove a trigger. So every hour a worker seals the new events: it hashes them
together with the previous seal. Changing, removing or inserting an old event breaks every later seal.

Someone who can rewrite the table can recompute the seals as well. To rule that out, keep them somewhere
out of reach: each one is logged, and `audit-verify --expect ID=DIGEST` compares.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentic_sdlc.audit.settled import settled_up_to
from agentic_sdlc.core.db import session_scope
from agentic_sdlc.orm import AuditEvent, AuditSeal

logger = logging.getLogger("agentic_sdlc.audit")

GENESIS = "0" * 64
BATCH = 10_000
_LOCK = 7_302_114  # advisory lock: one worker seals at a time


def _canonical(e: AuditEvent) -> bytes:
    fields = [
        e.id,
        e.ts.timestamp(),
        str(e.actor_id) if e.actor_id else None,
        e.actor_type,
        e.action,
        str(e.project_id) if e.project_id else None,
        str(e.run_id) if e.run_id else None,
        e.target_type,
        e.target_id,
        e.correlation_id,
        e.details,
    ]
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _digest(previous: str, events: list[AuditEvent]) -> str:
    h = hashlib.sha256(previous.encode())
    for e in events:
        h.update(hashlib.sha256(_canonical(e)).digest())
    return h.hexdigest()


def _last(db: Session) -> AuditSeal | None:
    return db.scalar(select(AuditSeal).order_by(AuditSeal.id.desc()).limit(1))


def seal() -> int:
    """Seal all settled events. Returns how many were sealed."""
    total = 0
    while True:
        with session_scope() as db:
            if not db.scalar(select(func.pg_try_advisory_xact_lock(_LOCK))):
                return total
            last = _last(db)
            after = last.last_event_id if last else 0
            events = list(
                db.scalars(
                    select(AuditEvent)
                    .where(AuditEvent.id > after, AuditEvent.id <= settled_up_to(db, after))
                    .order_by(AuditEvent.id)
                    .limit(BATCH)
                )
            )
            if not events:
                return total
            new = AuditSeal(
                first_event_id=events[0].id,
                last_event_id=events[-1].id,
                events=len(events),
                digest=_digest(last.digest if last else GENESIS, events),
            )
            db.add(new)
            db.flush()
            logger.info("audit seal %s: events up to %s, digest %s", new.id, new.last_event_id, new.digest)
            total += len(events)


def verify(db: Session, *, expect: dict[int, str] | None = None) -> dict[str, Any]:
    """Recompute every seal. `expect` maps seal ids to digests kept outside the database."""
    problems: list[str] = []
    previous, after, checked, number = GENESIS, 0, 0, 0
    remaining = dict(expect or {})
    for s in db.scalars(select(AuditSeal).order_by(AuditSeal.id)).all():
        events = list(
            db.scalars(
                select(AuditEvent)
                .where(AuditEvent.id > after, AuditEvent.id <= s.last_event_id)
                .order_by(AuditEvent.id)
            )
        )
        digest = _digest(previous, events)
        if len(events) != s.events:
            problems.append(
                f"seal {s.id}: {len(events)} events between ids {after + 1} and {s.last_event_id}, "
                f"but {s.events} were sealed"
            )
        elif digest != s.digest:
            problems.append(f"seal {s.id}: events {s.first_event_id} to {s.last_event_id} were changed")
        known = remaining.pop(s.id, None)
        if known is not None and known != s.digest:
            problems.append(f"seal {s.id}: its digest is not the one you kept")
        # Go on from the stored digest, so that one broken seal does not hide or repeat others.
        previous, after = s.digest, s.last_event_id
        checked += len(events)
        number += 1
        db.expunge_all()
    problems += [f"seal {i}: missing" for i in sorted(remaining)]
    unsealed = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.id > after)) or 0
    return {
        "ok": not problems,
        "seals": number,
        "events_checked": checked,
        "events_not_sealed_yet": unsealed,
        "problems": problems,
    }
