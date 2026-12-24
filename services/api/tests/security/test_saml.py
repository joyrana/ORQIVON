"""SAML sign-in against a signing identity provider: what is accepted, and what must be refused."""

from __future__ import annotations

import base64
import uuid
import zlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from lxml import etree
from onelogin.saml2.utils import OneLogin_Saml2_Utils
from pydantic import ValidationError

from agentic_sdlc.auth import identity
from agentic_sdlc.core.settings import get_settings

ACS = "http://testserver/api/v1/auth/saml/adfs/acs"
SP = "http://testserver/api/v1/auth/saml/adfs/metadata"
IDP = "https://idp.example.com/metadata"
MFA = "https://refeds.org/profile/mfa"
PASSWORD = "urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport"
SHA256 = ("http://www.w3.org/2001/04/xmldsig-more#rsa-sha256", "http://www.w3.org/2001/04/xmlenc#sha256")
SHA1 = ("http://www.w3.org/2000/09/xmldsig#rsa-sha1", "http://www.w3.org/2000/09/xmldsig#sha1")


def key_pair() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=2))
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return pem.decode(), cert.public_bytes(serialization.Encoding.PEM).decode()


KEY, CERT = key_pair()


@pytest.fixture
def saml(tmp_path: Path) -> Iterator[Any]:
    s = get_settings()
    saved = (s.identity_config_file, s.public_base_url, s.web_base_url)
    s.public_base_url, s.web_base_url = "http://testserver", "http://web.test"

    def configure(group_roles: list[dict[str, Any]] | None = None, **overrides: Any) -> None:
        provider = {
            "name": "adfs",
            "display_name": "ADFS",
            "idp_entity_id": IDP,
            "idp_sso_url": "https://idp.example.com/sso",
            "idp_certificates": [CERT],
            **overrides,
        }
        path = tmp_path / f"{uuid.uuid4().hex}.yaml"
        path.write_text(yaml.safe_dump({"saml_providers": [provider], "group_roles": group_roles or []}))
        s.identity_config_file = path
        identity.identity_config.cache_clear()

    configure()
    yield configure
    s.identity_config_file, s.public_base_url, s.web_base_url = saved
    identity.identity_config.cache_clear()


def begin(client: TestClient, query: str = "") -> tuple[str, str, bytes]:
    """(request id, relay state, the AuthnRequest)."""
    r = client.get(f"/api/v1/auth/saml/adfs/login?return_to=/projects{query}", follow_redirects=False)
    assert r.status_code == 302, r.text
    assert "SAMLRequest" in r.headers["location"], r.headers["location"]
    sent = parse_qs(urlsplit(r.headers["location"]).query)
    xml = zlib.decompress(base64.b64decode(sent["SAMLRequest"][0]), -15)
    return etree.fromstring(xml).get("ID"), sent["RelayState"][0], xml


def assertion(request_id: str | None, **o: Any) -> str:
    now = datetime.now(UTC)

    def at(minutes: float) -> str:
        return (now + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    answer = f'InResponseTo="{request_id}"' if request_id else ""
    audience = o.get("audience", SP)
    restriction = (
        f"<saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction>"
        if audience
        else ""
    )
    groups = "".join(f"<saml:AttributeValue>{g}</saml:AttributeValue>" for g in o.get("groups", ["dev"]))
    return f"""<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_{uuid.uuid4().hex}"
 Version="2.0" IssueInstant="{at(0)}"><saml:Issuer>{o.get("issuer", IDP)}</saml:Issuer><saml:Subject>
<saml:NameID Format="{o.get("format", "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent")}">{
        o.get("subject", "s-1")
    }</saml:NameID>
<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer"><saml:SubjectConfirmationData
 {answer} NotOnOrAfter="{at(o.get("ends", 5))}" Recipient="{ACS}"/></saml:SubjectConfirmation></saml:Subject>
<saml:Conditions NotBefore="{at(-5)}" NotOnOrAfter="{at(o.get("ends", 5))}">{restriction}</saml:Conditions>
<saml:AuthnStatement AuthnInstant="{at(-1)}"><saml:AuthnContext><saml:AuthnContextClassRef>{
        o.get("context", PASSWORD)
    }</saml:AuthnContextClassRef></saml:AuthnContext></saml:AuthnStatement>
<saml:AttributeStatement><saml:Attribute Name="email"><saml:AttributeValue>{
        o.get("email", "sam@example.com")
    }</saml:AttributeValue></saml:Attribute><saml:Attribute Name="name"><saml:AttributeValue>Sam Lee
</saml:AttributeValue></saml:Attribute><saml:Attribute Name="groups">{groups}</saml:Attribute>
</saml:AttributeStatement></saml:Assertion>"""


def signed(xml: str, key: str = KEY, cert: str = CERT, algorithms: tuple[str, str] = SHA256) -> str:
    out = OneLogin_Saml2_Utils.add_sign(xml, key, cert, False, *algorithms)
    return out.decode() if isinstance(out, bytes) else out


def envelope(inner: str, request_id: str | None) -> str:
    answer = f'InResponseTo="{request_id}"' if request_id else ""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"""<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"
 xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_{uuid.uuid4().hex}" Version="2.0"
 IssueInstant="{now}" Destination="{ACS}" {answer}><saml:Issuer>{IDP}</saml:Issuer><samlp:Status>
<samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>
{inner}</samlp:Response>"""


def answer(client: TestClient, xml: str, state: str | None) -> dict[str, str]:
    data = {"SAMLResponse": base64.b64encode(xml.encode()).decode()}
    if state:
        data["RelayState"] = state
    r = client.post("/api/v1/auth/saml/adfs/acs", data=data, follow_redirects=False)
    assert r.status_code == 302, r.text
    final = urlsplit(r.headers["location"])
    return {k: v[0] for k, v in parse_qs(final.fragment or final.query).items()}


def me(client: TestClient, token: str) -> dict[str, Any]:
    return client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).json()


def test_sign_in_maps_attributes_and_groups(client: TestClient, project: dict, saml: Any) -> None:
    saml(group_roles=[{"group": "dev", "project": project["key"], "role": "engineer"}])
    request_id, state, xml = begin(client)
    assert ACS.encode() in xml and b"ForceAuthn" not in xml
    done = answer(client, envelope(signed(assertion(request_id)), request_id), state)
    assert done["return_to"] == "/projects", done
    who = me(client, done["token"])
    assert (who["email"], who["display_name"]) == ("sam@example.com", "Sam Lee")
    assert who["project_roles"] == {project["id"]: ["engineer"]}
    names = [p["name"] for p in client.get("/api/v1/auth/providers").json()["providers"]]
    assert names == ["adfs"]
    assert SP in client.get("/api/v1/auth/saml/adfs/metadata").text


def _swapped(xml: str) -> str:
    """Signature wrapping: the signed assertion moved aside, a forged one in its place."""
    root = etree.fromstring(xml.encode())
    ns = "{urn:oasis:names:tc:SAML:2.0:assertion}"
    genuine = root.find(f"{ns}Assertion")
    forged = etree.fromstring(etree.tostring(genuine))
    forged.set("ID", "_forged")
    forged.remove(forged.find("{http://www.w3.org/2000/09/xmldsig#}Signature"))
    forged.find(f"{ns}Subject/{ns}NameID").text = "administrator"
    root.replace(genuine, forged)
    etree.SubElement(root, "{urn:oasis:names:tc:SAML:2.0:protocol}Extensions").append(genuine)
    return etree.tostring(root).decode()


OTHER = key_pair()


@pytest.mark.parametrize(
    ("make", "why"),
    [
        (lambda r: envelope(assertion(r), r), "unsigned"),
        (lambda r: envelope(signed(assertion(r), *OTHER), r), "signed by someone else"),
        (lambda r: envelope(signed(assertion(r), algorithms=SHA1), r), "SHA-1"),
        (lambda r: signed(envelope(assertion(r), r)), "only the envelope is signed"),
        (lambda r: envelope(signed(assertion(r, audience="https://other.example")), r), "other audience"),
        (lambda r: envelope(signed(assertion(r, audience="")), r), "no audience"),
        (lambda r: envelope(signed(assertion(r, issuer="https://evil.example")), r), "other issuer"),
        (lambda r: envelope(signed(assertion(r, ends=-10)), r), "expired"),
        (lambda r: envelope(signed(assertion("_other")), r), "assertion for another request"),
        (lambda r: envelope(signed(assertion(None)), r), "assertion for no request in particular"),
        (lambda r: envelope(signed(assertion(r)), "_other"), "answer to another request"),
        (lambda r: envelope(signed(assertion(r)), r).replace("sam@", "ceo@"), "changed after signing"),
        (lambda r: _swapped(envelope(signed(assertion(r)), r)), "signature wrapping"),
        (lambda r: envelope(signed(assertion(r)) + signed(assertion(r, subject="x")), r), "two assertions"),
        (
            lambda r: envelope(
                signed(assertion(r, format="urn:oasis:names:tc:SAML:2.0:nameid-format:transient")), r
            ),
            "identifier that changes every time",
        ),
        (lambda r: "<not-saml/>", "not SAML"),
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)
def test_refused(client: TestClient, saml: Any, make: Any, why: str) -> None:
    request_id, state, _ = begin(client)
    done = answer(client, make(request_id), state)
    assert "token" not in done and done.get("sso_error"), why


def test_an_answer_works_once_and_only_where_it_was_asked_for(client: TestClient, saml: Any) -> None:
    request_id, state, _ = begin(client)
    xml = envelope(signed(assertion(request_id)), request_id)
    assert "did not start here" in answer(client, xml, None)["sso_error"]
    cookies = dict(client.cookies)
    client.cookies.clear()
    assert "another browser" in answer(client, xml, state)["sso_error"]
    client.cookies.update(cookies)
    request_id, state, _ = begin(client)
    xml = envelope(signed(assertion(request_id)), request_id)
    assert "token" in answer(client, xml, state)
    assert "already used" in answer(client, xml, state)["sso_error"]


def test_second_factor_is_taken_from_the_authentication_context(client: TestClient, saml: Any) -> None:
    from sqlalchemy import select

    from agentic_sdlc.auth.service import hash_token
    from agentic_sdlc.core.db import SessionLocal
    from agentic_sdlc.orm import ApiToken

    def mfa_at(context: str, query: str = "") -> datetime | None:
        request_id, state, xml = begin(client, query)
        assert (b'ForceAuthn="true"' in xml and MFA.encode() in xml) == bool(query)
        done = answer(client, envelope(signed(assertion(request_id, context=context)), request_id), state)
        with SessionLocal() as db:
            return db.scalar(select(ApiToken.mfa_at).where(ApiToken.token_hash == hash_token(done["token"])))

    assert mfa_at(PASSWORD) is None
    at = mfa_at(MFA, "&step_up=true")
    assert at is not None and datetime.now(UTC) - at < timedelta(minutes=2)


def test_encrypted_assertions(client: TestClient, saml: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    key, cert = key_pair()
    monkeypatch.setenv("SAML_KEY", key)
    saml(sp_certificate=cert, sp_key_env="SAML_KEY", require_encryption=True)
    request_id, state, _ = begin(client)
    plain = envelope(signed(assertion(request_id, subject="enc-1", email="enc@example.com")), request_id)
    assert "sso_error" in answer(client, plain, state)
    request_id, state, _ = begin(client)
    import xmlsec

    root = etree.fromstring(
        envelope(signed(assertion(request_id, subject="enc-1", email="enc@example.com")), request_id).encode()
    )
    ns = "urn:oasis:names:tc:SAML:2.0:assertion"
    inner = root.find(f"{{{ns}}}Assertion")
    data = xmlsec.template.encrypted_data_create(
        root, xmlsec.Transform.AES256, type=xmlsec.EncryptionType.ELEMENT, ns="xenc"
    )
    xmlsec.template.encrypted_data_ensure_cipher_value(data)
    info = xmlsec.template.encrypted_data_ensure_key_info(data, ns="dsig")
    wrapped = xmlsec.template.add_encrypted_key(info, xmlsec.Transform.RSA_OAEP)
    xmlsec.template.encrypted_data_ensure_cipher_value(wrapped)
    manager = xmlsec.KeysManager()
    manager.add_key(xmlsec.Key.from_memory(cert, xmlsec.KeyFormat.CERT_PEM, None))
    context = xmlsec.EncryptionContext(manager)
    context.key = xmlsec.Key.generate(xmlsec.KeyData.AES, 256, xmlsec.KeyDataType.SESSION)
    encrypted = context.encrypt_xml(data, inner)
    holder = etree.SubElement(root, f"{{{ns}}}EncryptedAssertion")
    holder.append(encrypted)
    done = answer(client, etree.tostring(root).decode(), state)
    assert me(client, done.get("token", ""))["email"] == "enc@example.com", done


def test_configuration_mistakes_are_caught() -> None:
    base = {"name": "x", "display_name": "X"}
    for extra, problem in (
        ({}, "idp_metadata_file"),
        ({"idp_metadata_file": "m.xml", "sp_key_env": "K"}, "go together"),
        ({"idp_metadata_file": "m.xml", "require_encryption": True}, "require_encryption"),
        ({"idp_entity_id": "e", "idp_sso_url": "http://idp/sso", "idp_certificates": ["c"]}, "https"),
    ):
        with pytest.raises(ValidationError, match=problem):
            identity.SamlProvider(**base, **extra)
