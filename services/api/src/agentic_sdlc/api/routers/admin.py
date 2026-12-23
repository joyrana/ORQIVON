"""Workspace administration: people, their access, API tokens and the audit trail.

Administrators only. Changes need a signed-in session, never an API token, and each one is audited. Nobody
can lock themselves out, and there is always at least one administrator.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from agentic_sdlc.api.deps import DB, CurrentPrincipal
from agentic_sdlc.api.schemas import ORMModel, Page
from agentic_sdlc.audit import service as audit
from agentic_sdlc.auth.custom import BUILT_IN_GATES, custom_policy, gate_rule
from agentic_sdlc.auth.identity import identity_config
from agentic_sdlc.auth.policy import permissions_for
from agentic_sdlc.auth.service import Principal
from agentic_sdlc.core.db import utcnow
from agentic_sdlc.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from agentic_sdlc.orm import ApiToken, AuditEvent, ExternalIdentity, Membership, Project, User
from agentic_sdlc.orm.identity import ROLES

router = APIRouter(tags=["admin"])


def _reader(principal: CurrentPrincipal) -> Principal:
    if not principal.is_admin:
        raise Forbidden("administrators only")
    return principal


def _writer(principal: Annotated[Principal, Depends(_reader)]) -> Principal:
    if principal.scope != "full":
        raise Forbidden("sign in to administer the workspace; an API token cannot")
    return principal


Reader = Annotated[Principal, Depends(_reader)]
Writer = Annotated[Principal, Depends(_writer)]


class AdminUser(ORMModel):
    id: uuid.UUID
    email: str
    display_name: str
    is_admin: bool
    is_active: bool
    scim_managed: bool
    admin_source: str | None
    created_at: datetime
    projects: int = 0


class AdminMembership(BaseModel):
    project_id: uuid.UUID
    project_key: str
    project_name: str
    role: str
    source: str


class AdminIdentity(ORMModel):
    id: uuid.UUID
    provider: str
    subject: str
    created_at: datetime


class AdminUserDetail(AdminUser):
    groups: list[str]
    memberships: list[AdminMembership]
    identities: list[AdminIdentity]
    active_sessions: int
    active_tokens: int


class UserChange(BaseModel):
    is_active: bool | None = None
    is_admin: bool | None = None


class IdentityLink(BaseModel):
    provider: str = Field(max_length=40)
    subject: str = Field(min_length=1, max_length=255, description="The provider's identifier for the person")


class AdminToken(BaseModel):
    id: uuid.UUID
    name: str
    scope: str
    project_id: uuid.UUID | None
    owner_id: uuid.UUID
    owner_email: str
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None


class AuditEntry(BaseModel):
    id: int
    ts: datetime
    action: str
    actor_type: str
    actor_email: str | None
    project_id: uuid.UUID | None
    target_type: str | None
    target_id: str | None
    details: dict[str, Any]


class RoleOut(BaseModel):
    name: str
    title: str
    built_in: bool
    permissions: list[str]


class GateOut(BaseModel):
    gate: str
    roles: list[str]
    approvals: int


class AccessPolicy(BaseModel):
    roles: list[RoleOut]
    gates: list[GateOut]


def _person(db: Session, user_id: uuid.UUID, *, lock: bool = False) -> User:
    user = db.get(User, user_id, with_for_update=lock)
    if user is None or user.is_service_account:
        raise NotFound("user not found")
    return user


def _live(stmt: Any) -> Any:
    return stmt.where(
        ApiToken.revoked_at.is_(None), or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > utcnow())
    )


def _record(db: Session, principal: Principal, action: str, user: User, details: dict[str, Any]) -> None:
    audit.record(
        db,
        action=action,
        actor_id=principal.user_id,
        actor_type="human",
        target_type="user",
        target_id=user.id,
        details=details,
    )


@router.get("/access-policy", response_model=AccessPolicy)
def access_policy(principal: CurrentPrincipal) -> AccessPolicy:
    """The roles people can hold, and who decides at each approval gate."""
    titles = {r.name: r.title for r in custom_policy().roles}
    return AccessPolicy(
        roles=[
            RoleOut(
                name=name,
                title=titles.get(name) or name.replace("_", " ").capitalize(),
                built_in=name in ROLES,
                permissions=sorted(permissions_for({name}, is_admin=False)),
            )
            for name in (*ROLES, *titles)
        ],
        gates=[
            GateOut(gate=g, roles=gate_rule(g).roles, approvals=gate_rule(g).approvals)
            for g in BUILT_IN_GATES
        ],
    )


@router.get("/admin/users", response_model=Page[AdminUser])
def list_users(
    db: DB,
    _: Reader,
    q: Annotated[str, Query(max_length=200, description="Part of a name or email")] = "",
    status: Literal["all", "active", "inactive", "admins"] = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[AdminUser]:
    where: list[ColumnElement[bool]] = [User.is_service_account.is_(False)]
    if q.strip():
        needle = q.strip().lower()
        where.append(
            or_(
                func.lower(User.email).contains(needle, autoescape=True),
                func.lower(User.display_name).contains(needle, autoescape=True),
            )
        )
    if status == "admins":
        where.append(User.is_admin.is_(True))
    elif status != "all":
        where.append(User.is_active.is_(status == "active"))
    projects = (
        select(func.count(func.distinct(Membership.project_id)))
        .where(Membership.user_id == User.id)
        .correlate(User)
        .scalar_subquery()
    )
    rows = db.execute(
        select(User, projects).where(*where).order_by(User.email).limit(limit).offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(User).where(*where)) or 0
    items = [AdminUser.model_validate(u).model_copy(update={"projects": n}) for u, n in rows]
    return Page(items=items, total=total, limit=limit, offset=offset)


def _detail(db: Session, user: User) -> AdminUserDetail:
    memberships = db.execute(
        select(Membership, Project)
        .join(Project, Project.id == Membership.project_id)
        .where(Membership.user_id == user.id)
        .order_by(Project.key, Membership.role)
    ).all()
    scopes = db.scalars(_live(select(ApiToken.scope).where(ApiToken.user_id == user.id))).all()
    identities = db.scalars(
        select(ExternalIdentity)
        .where(ExternalIdentity.user_id == user.id)
        .order_by(ExternalIdentity.created_at)
    ).all()
    return AdminUserDetail(
        **AdminUser.model_validate(user)
        .model_copy(update={"projects": len({p.id for _, p in memberships})})
        .model_dump(),
        groups=[str(g) for g in user.groups or []],
        memberships=[
            AdminMembership(
                project_id=p.id, project_key=p.key, project_name=p.name, role=m.role, source=m.source
            )
            for m, p in memberships
        ],
        identities=[AdminIdentity.model_validate(i) for i in identities],
        active_sessions=sum(x == "full" for x in scopes),
        active_tokens=sum(x != "full" for x in scopes),
    )


@router.get("/admin/users/{user_id}", response_model=AdminUserDetail)
def get_user(user_id: uuid.UUID, db: DB, _: Reader) -> AdminUserDetail:
    return _detail(db, _person(db, user_id))


def _revoke_all(db: Session, user: User) -> int:
    tokens = db.scalars(_live(select(ApiToken).where(ApiToken.user_id == user.id))).all()
    for t in tokens:
        t.revoked_at = utcnow()
    return len(tokens)


@router.patch("/admin/users/{user_id}", response_model=AdminUserDetail)
def change_user(user_id: uuid.UUID, body: UserChange, db: DB, principal: Writer) -> AdminUserDetail:
    # Locked in a fixed order, so two administrators removing each other cannot both succeed.
    db.scalars(select(User.id).where(User.is_admin.is_(True)).order_by(User.id).with_for_update()).all()
    actor = db.get(User, principal.user_id, populate_existing=True)
    if actor is None or not (actor.is_admin and actor.is_active):
        raise Forbidden("administrators only")
    user = _person(db, user_id, lock=True)
    changes = {k: v for k, v in body.model_dump(exclude_none=True).items() if getattr(user, k) != v}
    loses_access = changes.get("is_active") is False or changes.get("is_admin") is False
    if loses_access and user.id == principal.user_id:
        raise Conflict("you cannot remove your own access; ask another administrator")
    if "is_admin" in changes and user.admin_source == "directory":
        raise Conflict("a directory group makes this person an administrator; change the group")
    if changes.get("is_active") and user.scim_managed:
        raise Conflict("this account is managed by your directory; activate it there")
    if changes.get("is_active") and user.email.endswith("@erased.invalid"):
        raise Conflict("this person's data was erased")
    for k, v in changes.items():
        setattr(user, k, v)
    if changes.get("is_active") is False:
        _record(
            db, principal, "user.deactivated", user, {"source": "admin", "revoked": _revoke_all(db, user)}
        )
    elif changes.get("is_active"):
        _record(db, principal, "user.activated", user, {"source": "admin"})
    if "is_admin" in changes:
        user.admin_source = None
        action = "user.admin_granted" if changes["is_admin"] else "user.admin_revoked"
        _record(db, principal, action, user, {"source": "admin"})
    db.commit()
    return _detail(db, user)


@router.post("/admin/users/{user_id}/revoke-access", response_model=AdminUserDetail)
def revoke_access(user_id: uuid.UUID, db: DB, principal: Writer) -> AdminUserDetail:
    """End every session and API token of a person. They can sign in again if their account is active."""
    user = _person(db, user_id)
    _record(db, principal, "user.access_revoked", user, {"revoked": _revoke_all(db, user)})
    db.commit()
    return _detail(db, user)


@router.post("/admin/users/{user_id}/identities", response_model=AdminUserDetail, status_code=201)
def link_identity(user_id: uuid.UUID, body: IdentityLink, db: DB, principal: Writer) -> AdminUserDetail:
    """Let an existing person sign in with an identity provider account."""
    config = identity_config()
    if config.provider(body.provider) is None and config.saml(body.provider) is None:
        raise ValidationFailed("unknown sign-in provider")
    user = _person(db, user_id)
    taken = db.scalar(
        select(ExternalIdentity).where(
            ExternalIdentity.provider == body.provider, ExternalIdentity.subject == body.subject
        )
    )
    if taken is not None:
        raise Conflict("that account is already linked")
    db.add(ExternalIdentity(provider=body.provider, subject=body.subject, user_id=user.id))
    _record(db, principal, "user.identity_linked", user, body.model_dump())
    db.commit()
    return _detail(db, user)


@router.delete("/admin/users/{user_id}/identities/{identity_id}", response_model=AdminUserDetail)
def unlink_identity(user_id: uuid.UUID, identity_id: uuid.UUID, db: DB, principal: Writer) -> AdminUserDetail:
    user = _person(db, user_id)
    link = db.get(ExternalIdentity, identity_id)
    if link is None or link.user_id != user.id:
        raise NotFound("identity not found")
    db.delete(link)
    details = {"provider": link.provider, "subject": link.subject, "revoked": _revoke_all(db, user)}
    _record(db, principal, "user.identity_unlinked", user, details)
    db.commit()
    return _detail(db, user)


@router.get("/admin/tokens", response_model=Page[AdminToken])
def list_tokens(
    db: DB,
    _: Reader,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[AdminToken]:
    """Everyone's active API tokens (not sessions)."""
    base = _live(
        select(ApiToken, User).join(User, User.id == ApiToken.user_id).where(ApiToken.scope != "full")
    )
    rows = db.execute(
        base.order_by(ApiToken.created_at.desc(), ApiToken.id).limit(limit).offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(base.with_only_columns(ApiToken.id).subquery())) or 0
    return Page(
        items=[
            AdminToken(
                id=t.id,
                name=t.name,
                scope=t.scope,
                project_id=t.project_id,
                owner_id=u.id,
                owner_email=u.email,
                created_at=t.created_at,
                expires_at=t.expires_at,
                last_used_at=t.last_used_at,
            )
            for t, u in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete("/admin/tokens/{token_id}", status_code=204)
def revoke_token(token_id: uuid.UUID, db: DB, principal: Writer) -> None:
    token = db.get(ApiToken, token_id)
    if token is None or token.scope == "full":
        raise NotFound("token not found")
    if token.revoked_at is None:
        token.revoked_at = utcnow()
        audit.record(
            db,
            action="token.revoked",
            actor_id=principal.user_id,
            actor_type="human",
            project_id=token.project_id,
            target_type="api_token",
            target_id=token.id,
            details={"name": token.name, "owner_id": str(token.user_id), "source": "admin"},
        )
    db.commit()


@router.get("/admin/audit", response_model=list[AuditEntry])
def recent_audit(
    db: DB,
    _: Reader,
    before: Annotated[int | None, Query(ge=1, description="Only events with a smaller id")] = None,
    action: Annotated[str, Query(max_length=80, description="Start of the action, e.g. approval.")] = "",
    actor: Annotated[str, Query(max_length=320, description="Email of who did it")] = "",
    project_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[AuditEntry]:
    """The workspace's audit trail, newest first. To copy it elsewhere, use `/audit/export`."""
    stmt = select(AuditEvent, User.email).outerjoin(User, User.id == AuditEvent.actor_id)
    if before is not None:
        stmt = stmt.where(AuditEvent.id < before)
    if action.strip():
        stmt = stmt.where(AuditEvent.action.startswith(action.strip(), autoescape=True))
    if actor.strip():
        stmt = stmt.where(func.lower(User.email) == actor.strip().lower())
    if project_id is not None:
        stmt = stmt.where(AuditEvent.project_id == project_id)
    return [
        AuditEntry(
            id=e.id,
            ts=e.ts,
            action=e.action,
            actor_type=e.actor_type,
            actor_email=email,
            project_id=e.project_id,
            target_type=e.target_type,
            target_id=e.target_id,
            details=e.details,
        )
        for e, email in db.execute(stmt.order_by(AuditEvent.id.desc()).limit(limit))
    ]
