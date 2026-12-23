"""Up to which id the audit trail is complete.

Ids are handed out before transactions commit, so a reader that remembers "the last id I saw" can step
over an event with a lower id that commits later. An insert holds a lock on the table until its
transaction ends, which shows whether anything can still arrive.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

# When a transaction holding the table's write lock is running, events recorded before it began cannot be
# preceded by anything it adds. The margin allows for clock differences between the application and the
# database.
_BUSY_SINCE = text("""
    SELECT count(*) AS writers,
           min(coalesce(a.xact_start, '-infinity'::timestamptz)) - interval '5 seconds' AS since
    FROM pg_locks l LEFT JOIN pg_stat_activity a ON a.pid = l.pid
    WHERE l.locktype = 'relation' AND l.relation = 'audit_events'::regclass
      AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())
      AND l.mode = 'RowExclusiveLock' AND l.granted AND l.pid <> pg_backend_pid()
""")


def settled_up_to(db: Session, after: int) -> int:
    """The highest id that may be read without missing a lower one. Needs READ COMMITTED (the default):
    each statement must see what committed before it."""
    highest = db.execute(text("SELECT coalesce(max(id), 0) FROM audit_events")).scalar_one()
    if highest <= after:
        return after
    writers, since = db.execute(_BUSY_SINCE).one()
    if not writers:
        return int(highest)
    first_open = db.execute(
        text("SELECT min(id) FROM audit_events WHERE id > :after AND ts >= :since"),
        {"after": after, "since": since},
    ).scalar_one()
    return int(highest) if first_open is None else int(first_open) - 1
