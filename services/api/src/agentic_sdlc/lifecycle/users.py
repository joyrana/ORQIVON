"""Data-subject requests: export what is held about a person, or erase their identity.

Decisions and authorship must stay attributable to *someone* for the audit trail to mean anything, so
erasure pseudonymises: the user row survives with no name, email or directory identity, and every
record that referred to it by id now refers to an anonymous one.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import Text, cast, delete, func, select, text
from sqlalchemy.orm import Session

from agentic_sdlc.audit import service as audit
from agentic_sdlc.core.db import utcnow
from agentic_sdlc.core.errors import NotFound, ValidationFailed
from agentic_sdlc.orm import (
    ApiToken,
    ApprovalDecision,
    ArtifactRevision,
    AuditEvent,
    DirectoryGroup,
    ExternalIdentity,
    Membership,
    User,
)

# Text the platform itself wrote with a person's email in it ("edited by ...", "cancelled by ...").
_EMAIL_COLUMNS = (
    ("artifact_revisions", "reason", "text"),
    ("workflow_runs", "outcome", "jsonb"),
    ("workflow_events", "payload", "jsonb"),
    ("deployments", "rollback", "jsonb"),
)


def find_user(db: Session, ref: str) -> User:
    try:
        user = db.get(User, uuid.UUID(ref))
    except ValueError:
        user = db.scalar(select(User).where(func.lower(User.email) == ref.strip().lower()))
    if user is None:
        raise NotFound("user not found")
    return user


def export_user(db: Session, user: User) -> dict[str, Any]:
    """Everything held about the person, as JSON-serialisable data. Token hashes are left out."""

    def rows(model: Any, where: Any, fields: tuple[str, ...]) -> list[dict[str, Any]]:
        return [{f: getattr(r, f) for f in fields} for r in db.scalars(select(model).where(where))]

    data = {
        "exported_at": utcnow(),
        "user": {
            f: getattr(user, f)
            for f in ("id", "email", "display_name", "is_admin", "is_active", "groups", "external_id")
        }
        | {"created_at": user.created_at},
        "identities": rows(
            ExternalIdentity,
            ExternalIdentity.user_id == user.id,
            tuple(c.key for c in ExternalIdentity.__table__.columns),
        ),
        "memberships": rows(
            Membership, Membership.user_id == user.id, ("project_id", "role", "source", "created_at")
        ),
        "tokens": rows(
            ApiToken, ApiToken.user_id == user.id, ("name", "created_at", "expires_at", "revoked_at")
        ),
        "approval_decisions": rows(
            ApprovalDecision,
            ApprovalDecision.approver_id == user.id,
            ("request_id", "approver_role", "decision", "comment", "created_at"),
        ),
        "artifact_revisions": rows(
            ArtifactRevision,
            ArtifactRevision.author_id == user.id,
            ("artifact_type", "artifact_id", "version", "reason", "created_at"),
        ),
        "audit_events": rows(
            AuditEvent,
            (AuditEvent.actor_id == user.id)
            | ((AuditEvent.target_type == "user") & (AuditEvent.target_id == str(user.id))),
            ("id", "ts", "action", "project_id", "target_type", "target_id", "details"),
        ),
    }
    out: dict[str, Any] = json.loads(json.dumps(data, default=str))
    return out


def erase_user(db: Session, user: User) -> dict[str, Any]:
    """Remove the person's identity from the workspace. Irreversible; safe to run again."""
    if user.is_service_account:
        raise ValidationFailed("agent accounts hold no personal data")
    old_email = user.email
    alias = f"erased-{user.id}@erased.invalid"
    if old_email == alias:
        return {"user_id": str(user.id), "already_erased": True}

    replaced: dict[str, int] = {}
    old_json, new_json = json.dumps(old_email)[1:-1], json.dumps(alias)[1:-1]
    for table, column, kind in _EMAIL_COLUMNS:
        to_type = "::jsonb" if kind == "jsonb" else ""
        a, b = (old_json, new_json) if kind == "jsonb" else (old_email, alias)
        # Table and column names come from the constant above.
        # `strpos`, not LIKE: an email may contain "_" and "%".
        result = db.execute(
            text(
                f"UPDATE {table} SET {column} = replace({column}::text, :old, :new){to_type} "  # noqa: S608
                f"WHERE strpos({column}::text, :old) > 0"
            ),
            {"old": a, "new": b},
        )
        replaced[f"{table}.{column}"] = int(getattr(result, "rowcount", 0) or 0)

    uid = str(user.id)
    for group in db.scalars(select(DirectoryGroup).where(DirectoryGroup.members.contains([uid]))):
        group.members = [m for m in group.members if m != uid]
    for model in (ExternalIdentity, ApiToken, Membership):
        db.execute(delete(model).where(model.user_id == user.id))
    user.email = alias
    user.display_name = "Erased user"
    user.is_active = False
    user.is_admin = False
    user.admin_source = None
    user.groups = []
    user.scim_managed = False
    user.external_id = None

    # The audit trail cannot be edited. Say how many of its entries quote the address.
    in_audit = (
        db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(func.strpos(cast(AuditEvent.details, Text), old_json) > 0)
        )
        or 0
    )
    audit.record(
        db,
        action="user.erased",
        actor_id=None,
        actor_type="system",
        target_type="user",
        target_id=user.id,
        details={"records_rewritten": sum(replaced.values())},
    )
    return {"user_id": uid, "rewritten": replaced, "audit_events_quoting_email": in_audit}
