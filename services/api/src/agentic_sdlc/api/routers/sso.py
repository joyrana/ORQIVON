"""Single sign-on endpoints (public: they establish the session)."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Annotated
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Cookie, Form, Header, Query
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentic_sdlc.api.deps import DB
from agentic_sdlc.auth import oidc, saml
from agentic_sdlc.auth.identity import identity_config
from agentic_sdlc.auth.service import authenticate, hash_token
from agentic_sdlc.core.db import utcnow
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.orm import ApiToken, OidcLoginState

router = APIRouter(tags=["auth"])


class SignInProvider(BaseModel):
    name: str
    display_name: str
    login_url: str


class SignInOptions(BaseModel):
    providers: list[SignInProvider]
    token_sign_in: bool  # API tokens can be pasted (automation, break-glass)


@router.get("/auth/providers", response_model=SignInOptions)
def providers() -> SignInOptions:
    return SignInOptions(
        providers=[
            SignInProvider(
                name=p.name, display_name=p.display_name, login_url=f"/api/v1/auth/oidc/{p.name}/login"
            )
            for p in identity_config().oidc_providers
        ]
        + [
            SignInProvider(
                name=p.name, display_name=p.display_name, login_url=f"/api/v1/auth/saml/{p.name}/login"
            )
            for p in identity_config().saml_providers
        ],
        token_sign_in=True,
    )


def _web(path: str, *, fragment: dict[str, str] | None = None, query: dict[str, str] | None = None) -> str:
    url = get_settings().web_base_url.rstrip("/") + path
    if query:
        url += "?" + urlencode(query)
    if fragment:
        url += "#" + urlencode(fragment, quote_via=quote)
    return url


COOKIE = "asw_signin"


def _redirect(url: str) -> RedirectResponse:
    response = RedirectResponse(url, status_code=302)
    # The address can carry a sign-in state or a session token.
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _begin(
    begin: Callable[..., str],
    db: Session,
    provider: str,
    return_to: str | None,
    step_up: bool,
    cookie: str | None,
    *,
    cross_site_post: bool,
) -> RedirectResponse:
    # Kept if there is one already, so sign-ins started in two tabs both finish.
    browser = cookie or secrets.token_urlsafe(32)
    try:
        url = begin(db, provider, return_to, browser=browser, step_up=step_up)
    except oidc.SignInDenied as exc:
        return _redirect(_web("/", query={"sso_error": exc.message}))
    db.commit()
    response = _redirect(url)
    secure = get_settings().public_base_url.startswith("https://")
    response.set_cookie(
        COOKIE,
        browser,
        max_age=int(oidc.STATE_TTL.total_seconds()),
        path="/api/v1/auth",
        httponly=True,
        secure=secure,
        # A SAML answer is posted here from the provider's page, which only SameSite=None allows.
        samesite="none" if cross_site_post and secure else "lax",
    )
    return response


def _finish(
    db: Session, provider: str, state: str | None, complete: Callable[[], tuple[str, str]]
) -> RedirectResponse:
    from agentic_sdlc.audit import service as audit

    try:
        session, return_to = complete()
    except oidc.SignInDenied as exc:
        db.rollback()
        audit.record(
            db,
            action="auth.sso_denied",
            actor_id=None,
            actor_type="system",
            target_type="sign_in",
            target_id=None,
            details={"provider": provider, "reason": exc.message[:300]},
        )
        # The consumed state must stay consumed even though sign-in failed.
        if state:
            row = db.get(OidcLoginState, hash_token(state))
            if row is not None:
                db.delete(row)
        db.commit()
        return _redirect(_web("/", query={"sso_error": exc.message}))
    db.commit()
    # The session token travels in the fragment: browsers never send it to a server or log it.
    return _redirect(_web("/auth/callback", fragment={"token": session, "return_to": return_to}))


ReturnTo = Annotated[str | None, Query(max_length=500)]
StepUp = Annotated[bool, Query(description="Authenticate again, with a second factor")]
SignInCookie = Annotated[str | None, Cookie(alias=COOKIE, include_in_schema=False)]


@router.get("/auth/oidc/{provider}/login")
def login(
    provider: str, db: DB, return_to: ReturnTo = None, step_up: StepUp = False, cookie: SignInCookie = None
) -> RedirectResponse:
    return _begin(oidc.begin_login, db, provider, return_to, step_up, cookie, cross_site_post=False)


@router.get("/auth/oidc/{provider}/callback")
def callback(
    provider: str,
    db: DB,
    code: Annotated[str | None, Query(max_length=4096)] = None,
    state: Annotated[str | None, Query(max_length=512)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
    cookie: SignInCookie = None,
) -> RedirectResponse:
    return _finish(
        db,
        provider,
        state,
        lambda: oidc.complete_login(db, provider, code, state, error, browser=cookie),
    )


@router.get("/auth/saml/{provider}/login")
def saml_login(
    provider: str, db: DB, return_to: ReturnTo = None, step_up: StepUp = False, cookie: SignInCookie = None
) -> RedirectResponse:
    return _begin(saml.begin_login, db, provider, return_to, step_up, cookie, cross_site_post=True)


@router.post("/auth/saml/{provider}/acs", status_code=302)
def saml_acs(
    provider: str,
    db: DB,
    response: Annotated[str | None, Form(alias="SAMLResponse", max_length=512 * 1024)] = None,
    relay_state: Annotated[str | None, Form(alias="RelayState", max_length=512)] = None,
    cookie: SignInCookie = None,
) -> RedirectResponse:
    return _finish(
        db,
        provider,
        relay_state,
        lambda: saml.complete_login(db, provider, response, relay_state, browser=cookie),
    )


@router.get("/auth/saml/{provider}/metadata")
def saml_metadata(provider: str) -> Response:
    """What to give the identity provider's administrator."""
    return Response(saml.metadata(saml.provider_or_404(provider)), media_type="application/samlmetadata+xml")


@router.post("/auth/logout", status_code=204)
def logout(db: DB, authorization: Annotated[str | None, Header()] = None) -> None:
    """Revoke the token this request is made with (signing out of an SSO session ends it).

    The fixed development tokens (dev_admin, dev_owner, ...) are not revoked: they are public, and
    revoking one would lock that development account out until the database is re-seeded.
    """
    from agentic_sdlc.seed import is_dev_token

    principal = authenticate(db, authorization)
    token = db.scalar(select(ApiToken).where(ApiToken.id == principal.token_id))
    if token is not None and token.revoked_at is None and not is_dev_token(token.token_hash):
        token.revoked_at = utcnow()
    db.commit()
