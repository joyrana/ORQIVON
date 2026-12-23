"""API tokens people create for scripts and integrations.

A token never does more than its owner can, and is limited further by its scope and, optionally, to one
project. Approvals and other decisions that need a person always need a signed-in session.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agentic_sdlc.audit import service as audit
from agentic_sdlc.auth.service import Principal, authorize, issue_token
from agentic_sdlc.core.db import utcnow
from agentic_sdlc.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.orm import ApiToken, User

MAX_ACTIVE = 25


def _require_session(principal: Principal) -> None:
    if principal.scope != "full":
        raise Forbidden("sign in to manage tokens; an API token cannot create or revoke others")


def list_tokens(db: Session, principal: Principal) -> list[ApiToken]:
    _require_session(principal)
    return list(
        db.scalars(
            select(ApiToken)
            .where(
                ApiToken.user_id == principal.user_id,
                ApiToken.scope != "full",
                ApiToken.revoked_at.is_(None),
                or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > utcnow()),
            )
            .order_by(ApiToken.created_at.desc())
        )
    )


def create_token(
    db: Session,
    principal: Principal,
    *,
    name: str,
    scope: str,
    days: int,
    project_id: uuid.UUID | None = None,
) -> tuple[ApiToken, str]:
    """Returns the token's record and its value, which is shown once and never stored."""
    _require_session(principal)
    if scope not in ("read", "write"):
        raise ValidationFailed("scope must be read or write")
    limit = get_settings().api_token_max_days
    if not 1 <= days <= limit:
        raise ValidationFailed(f"tokens can last 1 to {limit} days")
    if not name.strip():
        raise ValidationFailed("name is required")
    if project_id is not None:
        authorize(db, principal, project_id, "project.read")
    # Serialises this person's creations, so parallel requests cannot pass the limit together.
    user = db.scalar(select(User).where(User.id == principal.user_id).with_for_update())
    assert user is not None
    active = db.scalar(
        select(func.count())
        .select_from(ApiToken)
        .where(
            ApiToken.user_id == user.id,
            ApiToken.scope != "full",
            ApiToken.revoked_at.is_(None),
            ApiToken.expires_at > utcnow(),
        )
    )
    if (active or 0) >= MAX_ACTIVE:
        raise Conflict(f"you already have {MAX_ACTIVE} active tokens; revoke one first")
    token, raw = issue_token(
        db, user, name=name.strip(), ttl=timedelta(days=days), scope=scope, project_id=project_id
    )
    db.flush()
    audit.record(
        db,
        action="token.created",
        actor_id=principal.user_id,
        actor_type="human",
        project_id=project_id,
        target_type="api_token",
        target_id=token.id,
        details={"name": token.name, "scope": scope, "days": days},
    )
    return token, raw


def revoke_token(db: Session, principal: Principal, token_id: uuid.UUID) -> None:
    _require_session(principal)
    token = db.get(ApiToken, token_id)
    if token is None or token.user_id != principal.user_id or token.scope == "full":
        raise NotFound("token not found")
    if token.revoked_at is not None:
        return
    token.revoked_at = utcnow()
    audit.record(
        db,
        action="token.revoked",
        actor_id=principal.user_id,
        actor_type="human",
        project_id=token.project_id,
        target_type="api_token",
        target_id=token.id,
        details={"name": token.name},
    )
