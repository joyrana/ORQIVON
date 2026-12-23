"""Role → permission policy. Deny by default: a permission not listed for a role is not granted.

Operators can add roles (see `auth.custom`). Approval decisions are *not* in this table: which roles decide
a gate is in `auth.custom`, and deciding always needs a human principal.
"""

from __future__ import annotations

from typing import Final

from agentic_sdlc.auth.custom import custom_permissions

READ_ALL: Final = {
    "project.read",
    "document.read",
    "requirement.read",
    "backlog.read",
    "architecture.read",
    "workflow.read",
    "quality.read",
    "release.read",
}

ROLE_PERMISSIONS: Final[dict[str, frozenset[str]]] = {
    "project_owner": frozenset(
        READ_ALL
        | {
            "project.update",
            "project.delete",
            "project.members.manage",
            "repository.manage",
            "document.upload",
            "requirement.edit",
            "question.resolve",
            "backlog.edit",
            "architecture.edit",
            "workflow.start",
            "workflow.cancel",
            "audit.read",
            "security.manage",
            "security.accept_risk",
        }
    ),
    "engineer": frozenset(
        READ_ALL
        | {
            "document.upload",
            "requirement.edit",
            "question.resolve",
            "backlog.edit",
            "architecture.edit",
            "workflow.start",
        }
    ),
    "reviewer": frozenset(READ_ALL | {"requirement.edit", "question.resolve"}),
    "qa": frozenset(READ_ALL | {"defect.edit"}),
    # Accepting a security finding as a risk is a release-level decision, recorded with a reason.
    "release_approver": frozenset(READ_ALL | {"security.accept_risk"}),
    "auditor": frozenset(READ_ALL | {"audit.read"}),
}

# Global administrators manage users and memberships and can read everything for support,
# but they gain no approval authority and no write access to delivery artifacts. They can delete a
# project (after a grace period, and the audit trail stays), for when its owners have left.
ADMIN_PERMISSIONS: Final = frozenset(READ_ALL | {"project.members.manage", "project.delete", "audit.read"})


def permissions_for(roles: set[str], *, is_admin: bool) -> frozenset[str]:
    granted: set[str] = set()
    for role in roles:
        custom = custom_permissions(role)
        granted |= ROLE_PERMISSIONS.get(role, frozenset()) if custom is None else READ_ALL | custom
    if is_admin:
        granted |= ADMIN_PERMISSIONS
    return frozenset(granted)


# What needs a person at a signed-in session, whatever the token's owner may do.
SESSION_ONLY: Final = frozenset({"project.members.manage", "project.delete", "security.accept_risk"})


def scope_allows(scope: str, permission: str) -> bool:
    if scope == "full":
        return True
    if scope == "write":
        return permission not in SESSION_ONLY
    return scope == "read" and permission.endswith(".read")
