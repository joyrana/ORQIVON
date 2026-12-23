"""A person's own API tokens."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from agentic_sdlc.api.deps import DB, CurrentPrincipal
from agentic_sdlc.api.schemas import ORMModel
from agentic_sdlc.auth import tokens
from agentic_sdlc.orm import ApiToken

router = APIRouter(tags=["auth"])


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scope: Literal["read", "write"] = "read"
    days: int = Field(default=90, ge=1)
    project_id: uuid.UUID | None = Field(default=None, description="Limit the token to one project")


class TokenOut(ORMModel):
    id: uuid.UUID
    name: str
    scope: str
    project_id: uuid.UUID | None
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None


class TokenCreated(TokenOut):
    token: str = Field(description="Shown once; it cannot be retrieved again")


@router.get("/me/tokens", response_model=list[TokenOut])
def list_tokens(db: DB, principal: CurrentPrincipal) -> list[ApiToken]:
    return tokens.list_tokens(db, principal)


@router.post("/me/tokens", response_model=TokenCreated, status_code=201)
def create_token(body: TokenCreate, db: DB, principal: CurrentPrincipal) -> TokenCreated:
    token, raw = tokens.create_token(
        db, principal, name=body.name, scope=body.scope, days=body.days, project_id=body.project_id
    )
    db.commit()
    return TokenCreated(**TokenOut.model_validate(token).model_dump(), token=raw)


@router.delete("/me/tokens/{token_id}", status_code=204)
def revoke_token(token_id: uuid.UUID, db: DB, principal: CurrentPrincipal) -> None:
    tokens.revoke_token(db, principal, token_id)
    db.commit()
