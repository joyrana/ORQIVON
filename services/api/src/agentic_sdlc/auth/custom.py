"""The operator's own roles and approval rules, from the file POLICY_FILE points to.

```yaml
roles:
  - name: security_lead
    title: Security lead
    permissions: [security.accept_risk, audit.read]   # every role can also read the project

approvals:
  architecture:
    roles: [reviewer, security_lead]
  release_production:
    roles: [release_approver]
    approvals: 2          # different people
```

Built-in roles stay as they are, and rules for a gate that is not mentioned do not change. What no file can
switch off: only signed-in people decide, a decision is bound to the exact content, and nobody approves
their own revision.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.orm.identity import ROLES

PERMISSIONS = frozenset(
    {
        "architecture.edit",
        "audit.read",
        "backlog.edit",
        "defect.edit",
        "document.upload",
        "project.delete",
        "project.members.manage",
        "project.update",
        "question.resolve",
        "repository.manage",
        "requirement.edit",
        "security.accept_risk",
        "security.manage",
        "workflow.cancel",
        "workflow.start",
    }
)

Gate = Literal["architecture", "implementation_scope", "release_staging", "release_production"]

BUILT_IN_GATES: dict[str, list[str]] = {
    "architecture": ["reviewer", "project_owner"],
    "implementation_scope": ["project_owner"],
    "release_staging": ["release_approver"],
    "release_production": ["release_approver"],
}


class CustomRole(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    title: str = ""
    permissions: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", v):
            raise ValueError("role names are lowercase letters, digits and _")
        if v in ROLES:
            raise ValueError(f"'{v}' is a built-in role and cannot be redefined")
        return v

    @field_validator("permissions")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        if unknown := sorted(set(v) - PERMISSIONS):
            raise ValueError(f"unknown permissions {unknown}; choose from {sorted(PERMISSIONS)}")
        return v


class GateRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: list[str] = Field(min_length=1)
    approvals: int = Field(default=1, ge=1, le=5)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: list[CustomRole] = Field(default_factory=list)
    approvals: dict[Gate, GateRule] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistent(self) -> Policy:
        names = [r.name for r in self.roles]
        if len(set(names)) != len(names):
            raise ValueError("duplicate role name")
        known = {*ROLES, *names}
        for gate, rule in self.approvals.items():
            if unknown := sorted(set(rule.roles) - known):
                raise ValueError(f"approvals.{gate}: unknown roles {unknown}")
        return self


@lru_cache(maxsize=1)
def custom_policy() -> Policy:
    path = get_settings().policy_file
    if not path:
        return Policy()
    return Policy.model_validate(yaml.safe_load(Path(path).read_text()) or {})


def role_names() -> tuple[str, ...]:
    return (*ROLES, *(r.name for r in custom_policy().roles))


def custom_permissions(role: str) -> frozenset[str] | None:
    return next((frozenset(r.permissions) for r in custom_policy().roles if r.name == role), None)


def gate_rule(gate: str) -> GateRule:
    configured = {str(k): v for k, v in custom_policy().approvals.items()}
    return configured.get(gate) or GateRule(roles=BUILT_IN_GATES[gate])
