"""Prove that the newest backup can be restored, without touching the installation.

A scheduled job restores it into a scratch database and a temporary directory, then checks what came back:
the audit trail's seals, and every stored file the database refers to. The scratch database is emptied
afterwards. A database that is not empty and was not marked by an earlier drill is refused, so pointing
this at the live one does nothing.
"""

from __future__ import annotations

import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from agentic_sdlc.audit import seals
from agentic_sdlc.core.encryption import envelope_from_settings
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.core.storage import LocalBackend, ObjectStorage
from agentic_sdlc.lifecycle.retention import referenced_objects
from agentic_sdlc.ops.backup import BackupError, restore_backup
from agentic_sdlc.orm import AuditEvent, Project, User, WorkflowRun

MARKER = "asw_restore_drill"


def newest(directory: Path) -> Path:
    found = sorted(directory.glob("asw-backup-*.tar"))
    if not found:
        raise BackupError(f"no backups in {directory}")
    return found[-1]  # the name holds the time


def _claim(engine: Engine) -> None:
    with engine.begin() as conn:
        tables = set(inspect(conn).get_table_names())
        if tables and MARKER not in tables:
            raise BackupError(
                "the drill database is not empty and no drill created what is in it; refusing to replace it"
            )
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))


def _release(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.execute(text(f"CREATE TABLE {MARKER} (finished_at timestamptz NOT NULL DEFAULT now())"))


def run(archive: Path, database_url: str, *, max_age: timedelta | None = None) -> dict[str, Any]:
    started = time.monotonic()
    problems: list[str] = []
    engine = create_engine(database_url)
    try:
        _claim(engine)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                data = Path(tmp) / "data"
                manifest = restore_backup(archive, database_url=database_url, data_dir=data)
                restored = time.monotonic() - started
                age = datetime.now(UTC) - datetime.fromisoformat(manifest["created_at"])
                if max_age is not None and age > max_age:
                    problems.append(f"the newest backup is {age.total_seconds() / 3600:.0f} hours old")
                with Session(engine) as db:
                    counts = {
                        m.__tablename__: db.scalar(select(func.count()).select_from(m)) or 0
                        for m in (Project, User, WorkflowRun, AuditEvent)
                    }
                    audit = seals.verify(db)
                    problems += [f"audit trail: {p}" for p in audit["problems"]]
                    files = _check_files(db, data, problems)
        finally:
            _release(engine)
    finally:
        engine.dispose()
    return {
        "ok": not problems,
        "backup": archive.name,
        "backup_age_hours": round(age.total_seconds() / 3600, 1),
        "app_version": manifest["app_version"],
        "schema_revision": manifest["schema_revision"],
        "restore_seconds": round(restored, 1),
        "rows": counts,
        "audit_events_verified": audit["events_checked"],
        "files_verified": files,
        "problems": problems,
    }


def _check_files(db: Session, data: Path, problems: list[str]) -> int | str:
    s = get_settings()
    if s.storage_backend != "local":
        return "stored in S3, not in the backup"
    storage = ObjectStorage(LocalBackend(data / s.objects_dir.name), envelope_from_settings(s))
    checked = 0
    for key in sorted(referenced_objects(db)):
        try:
            storage.get(key)  # also checks the content against its hash
            checked += 1
        except Exception as exc:
            problems.append(f"file {key[:12]}: {type(exc).__name__}")
    return checked
