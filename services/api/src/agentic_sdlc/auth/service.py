"""Authentication (token → principal) and authorization (principal, project, permission)."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentic_sdlc.auth.policy import permissions_for, scope_allows
from agentic_sdlc.core.db import utcnow
from agentic_sdlc.core.errors import Conflict, Forbidden, NotFound, Unauthorized
from agentic_sdlc.orm import ApiToken, Membership, Project, User

TOKEN_PREFIX = "asw_"  # noqa: S105 - a prefix, not a secret


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_token(
    db: Session,
    user: User,
    *,
    name: str,
    ttl: timedelta | None,
    raw: str | None = None,
    scope: str = "full",
    project_id: uuid.UUID | None = None,
    mfa_at: datetime | None = None,
) -> tuple[ApiToken, str]:
    """Create a token. `raw` lets development seeding use documented values; never used in production."""
    value = raw or TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = ApiToken(
        user_id=user.id,
        name=name,
        token_hash=hash_token(value),
        expires_at=(utcnow() + ttl) if ttl else None,
        scope=scope,
        project_id=project_id,
        mfa_at=mfa_at,
    )
    db.add(token)
    return token, value


@dataclass
class Principal:
    user_id: uuid.UUID
    email: str
    display_name: str
    is_admin: bool
    is_service_account: bool
    token_id: uuid.UUID | None = None
    # What the token used for this request allows; "full" for signed-in sessions and the worker.
    scope: str = "full"
    only_project: uuid.UUID | None = None
    mfa_at: datetime | None = None
    _roles: dict[uuid.UUID, set[str]] = field(default_factory=dict, repr=False)

    @property
    def actor_type(self) -> str:
        return "agent" if self.is_service_account else "human"

    def roles_in(self, db: Session, project_id: uuid.UUID) -> set[str]:
        if self.only_project is not None and project_id != self.only_project:
            return set()
        if project_id not in self._roles:
            rows = db.scalars(
                select(Membership.role).where(
                    Membership.project_id == project_id, Membership.user_id == self.user_id
                )
            ).all()
            self._roles[project_id] = set(rows)
        return self._roles[project_id]

    def invalidate_roles(self) -> None:
        self._roles.clear()


def principal_from_user(user: User, token: ApiToken | None = None) -> Principal:
    only_project = token.project_id if token else None
    return Principal(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        # A token for one project says nothing about the rest of the workspace.
        is_admin=user.is_admin and only_project is None,
        is_service_account=user.is_service_account,
        token_id=token.id if token else None,
        scope=token.scope if token else "full",
        only_project=only_project,
        mfa_at=token.mfa_at if token else None,
    )


def authenticate(db: Session, authorization: str | None) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Unauthorized("missing bearer token")
    raw = authorization.split(" ", 1)[1].strip()
    row = db.execute(
        select(ApiToken, User)
        .join(User, User.id == ApiToken.user_id)
        .where(ApiToken.token_hash == hash_token(raw))
    ).first()
    if row is None:
        raise Unauthorized("invalid token")
    token, user = row
    if token.revoked_at is not None or (token.expires_at is not None and token.expires_at < utcnow()):
        raise Unauthorized("token expired or revoked")
    if not user.is_active:
        raise Unauthorized("user disabled")
    if user.is_service_account:
        # Agents never call the public API; they act through the worker with internal principals.
        raise Unauthorized("service accounts cannot use the public API")
    return principal_from_user(user, token)


def authorize(db: Session, principal: Principal, project_id: uuid.UUID, permission: str) -> Project:
    """Return the project if `principal` holds `permission` in it.

    Non-members get 404 (no existence leak); members lacking the permission get 403.
    """
    project = db.get(Project, project_id)
    roles = principal.roles_in(db, project_id) if project else set()
    if project is None or (not roles and not principal.is_admin):
        raise NotFound("project not found")
    if permission not in permissions_for(roles, is_admin=principal.is_admin):
        raise Forbidden(f"missing permission '{permission}'", details={"permission": permission})
    if not scope_allows(principal.scope, permission):
        raise Forbidden(
            f"this API token's scope does not allow '{permission}'",
            details={"permission": permission, "scope": principal.scope},
        )
    if not permission.endswith(".read") and permission != "project.delete":
        ensure_writable(project)
    return project


def ensure_writable(project: Project) -> None:
    if project.deletion_due_at is not None:
        raise Conflict(
            "the project is scheduled for deletion and read-only; cancel the deletion first",
            details={"deletion_due_at": project.deletion_due_at.isoformat()},
        )
