"""SAML 2.0 sign-in, as a service provider.

Only sign-ins that start here are accepted: the assertion must answer a request we made (InResponseTo),
that request is used once, and it is bound to the browser that started it. The library checks signatures,
issuer, audience, destination, validity times and the subject confirmation (strict mode); what it leaves
optional is checked here. Assertions must be signed, with SHA-256 or better.

From there on it is the same as OpenID Connect: see `oidc.finish_login`.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.errors import OneLogin_Saml2_Error, OneLogin_Saml2_ValidationError
from onelogin.saml2.idp_metadata_parser import OneLogin_Saml2_IdPMetadataParser
from onelogin.saml2.settings import OneLogin_Saml2_Settings
from onelogin.saml2.utils import OneLogin_Saml2_Utils
from onelogin.saml2.xml_utils import OneLogin_Saml2_XML
from sqlalchemy.orm import Session

from agentic_sdlc.auth import oidc
from agentic_sdlc.auth.identity import SamlProvider, identity_config
from agentic_sdlc.core.db import utcnow
from agentic_sdlc.core.errors import NotFound
from agentic_sdlc.core.secrets import get_secret
from agentic_sdlc.core.settings import get_settings

logger = logging.getLogger("agentic_sdlc.auth")

NS = {"saml": "urn:oasis:names:tc:SAML:2.0:assertion"}
TRANSIENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:transient"
REDIRECT = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"
POST = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"


def provider_or_404(name: str) -> SamlProvider:
    p = identity_config().saml(name)
    if p is None:
        raise NotFound("unknown sign-in provider")
    return p


def _base(p: SamlProvider) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/api/v1/auth/saml/{p.name}"


def _settings(p: SamlProvider) -> dict[str, Any]:
    if p.idp_metadata_file:
        idp = OneLogin_Saml2_IdPMetadataParser.parse(
            Path(p.idp_metadata_file).read_bytes(),
            required_sso_binding=REDIRECT,
            entity_id=p.idp_entity_id,
        ).get("idp", {})
    else:
        idp = {
            "entityId": p.idp_entity_id,
            "singleSignOnService": {"url": p.idp_sso_url, "binding": REDIRECT},
            "x509certMulti": {"signing": p.idp_certificates},
        }
    key = get_secret(p.sp_key_env) or ""
    return {
        "strict": True,
        "debug": False,
        "sp": {
            "entityId": p.sp_entity_id or f"{_base(p)}/metadata",
            "assertionConsumerService": {"url": f"{_base(p)}/acs", "binding": POST},
            "NameIDFormat": p.name_id_format,
            "x509cert": p.sp_certificate or "",
            "privateKey": key,
        },
        "idp": idp,
        "security": {
            "wantAssertionsSigned": True,
            "wantMessagesSigned": False,
            "wantNameId": True,
            "wantAssertionsEncrypted": p.require_encryption,
            "wantAttributeStatement": False,
            "authnRequestsSigned": bool(key),
            "signatureAlgorithm": "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256",
            "digestAlgorithm": "http://www.w3.org/2001/04/xmlenc#sha256",
            "rejectDeprecatedAlgorithm": True,
            "failOnAuthnContextMismatch": True,
            "requestedAuthnContext": False,
            "allowSingleLabelDomains": True,  # our own address may be an internal host name
        },
    }


def _auth(p: SamlProvider, *, post: dict[str, str] | None = None, mfa: bool = False) -> Any:
    settings = _settings(p)
    if mfa and p.mfa_contexts:
        settings["security"]["requestedAuthnContext"] = p.mfa_contexts
    # The address comes from our configuration, never from the request's Host header.
    acs = urlsplit(f"{_base(p)}/acs")
    request = {
        "https": "on" if acs.scheme == "https" else "off",
        "http_host": acs.netloc,
        "script_name": acs.path,
        "get_data": {},
        "post_data": post or {},
    }
    try:
        return OneLogin_Saml2_Auth(request, old_settings=settings)
    except OneLogin_Saml2_Error as exc:
        logger.error("SAML provider %s: %s", p.name, exc)
        raise oidc.SignInDenied("sign-in is misconfigured: check the SAML settings") from exc


def metadata(p: SamlProvider) -> str:
    raw = OneLogin_Saml2_Settings(_settings(p), sp_validation_only=True).get_sp_metadata()
    return raw.decode() if isinstance(raw, bytes) else str(raw)


def begin_login(
    db: Session, provider: str, return_to: str | None, *, browser: str, step_up: bool = False
) -> str:
    p = provider_or_404(provider)
    auth = _auth(p, mfa=step_up)
    state = oidc.new_state()
    url = auth.login(return_to=state, force_authn=step_up)
    oidc.remember(
        db, p.name, state, nonce=auth.get_last_request_id(), verifier="", return_to=return_to, browser=browser
    )
    return str(url)


def complete_login(
    db: Session, provider: str, response: str | None, relay_state: str | None, *, browser: str | None
) -> tuple[str, str]:
    p = provider_or_404(provider)
    if not response or not relay_state:
        raise oidc.SignInDenied("this sign-in did not start here; open ORQIVON and sign in")
    row = oidc.consume_state(db, p.name, relay_state, browser)
    auth = _auth(p, post={"SAMLResponse": response})
    try:
        auth.process_response(request_id=row.nonce)
    except (OneLogin_Saml2_Error, OneLogin_Saml2_ValidationError, ValueError) as exc:
        raise oidc.SignInDenied("the identity provider's answer could not be read") from exc
    if auth.get_errors() or not auth.is_authenticated():
        reason = str(auth.get_last_error_reason() or "not authenticated")
        raise oidc.SignInDenied(f"SAML response rejected: {reason[:200]}")
    assertion = _verified_assertion(auth)
    _check_binding(assertion, request_id=row.nonce, audience=auth.get_settings().get_sp_data()["entityId"])
    subject = str(auth.get_nameid() or "")
    if not subject or auth.get_nameid_format() == TRANSIENT:
        raise oidc.SignInDenied("the identity provider did not send a lasting identifier (NameID)")
    attributes: dict[str, list[Any]] = auth.get_attributes()

    def first(name: str | None) -> str:
        values = attributes.get(name or "") or []
        return str(values[0] or "") if values else ""

    email = first(p.email_attribute) or (subject if "@" in subject and not p.email_attribute else "")
    claims = {
        "sub": subject,
        "email": email,
        "name": first(p.name_attribute),
        "groups": [str(g) for g in attributes.get(p.groups_attribute or "") or []],
    }
    return oidc.finish_login(db, p, claims, mfa_at=_mfa_time(p, assertion), return_to=row.return_to)


def _verified_assertion(auth: Any) -> Any:
    """The assertion whose signature the library has just checked. There can be only one."""
    root = OneLogin_Saml2_XML.to_etree(auth.get_last_response_xml())
    found = list(root.iter(f"{{{NS['saml']}}}Assertion"))
    if len(found) != 1 or found[0].get("ID") != auth.get_last_assertion_id():
        raise oidc.SignInDenied("SAML response rejected: ambiguous assertion")
    return found[0]


def _check_binding(assertion: Any, *, request_id: str, audience: str) -> None:
    """What the library only checks when present, or only on the (often unsigned) envelope."""
    data = assertion.findall("saml:Subject/saml:SubjectConfirmation/saml:SubjectConfirmationData", NS)
    if not any(d.get("InResponseTo") == request_id for d in data):
        raise oidc.SignInDenied("SAML response does not answer this sign-in")
    audiences = assertion.findall("saml:Conditions/saml:AudienceRestriction/saml:Audience", NS)
    if audience not in {(a.text or "").strip() for a in audiences}:
        raise oidc.SignInDenied("SAML response is not addressed to ORQIVON")


def _mfa_time(p: SamlProvider, assertion: Any) -> datetime | None:
    statement = assertion.find("saml:AuthnStatement", NS)
    if statement is None:
        return None
    contexts = statement.findall("saml:AuthnContext/saml:AuthnContextClassRef", NS)
    if not {(c.text or "").strip() for c in contexts} & set(p.mfa_contexts):
        return None
    try:
        at = OneLogin_Saml2_Utils.parse_SAML_to_time(statement.get("AuthnInstant") or "")
        return min(datetime.fromtimestamp(at, UTC), utcnow())
    except (ValueError, TypeError, OverflowError):
        return None
