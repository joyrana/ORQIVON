"""Single sign-on against a real Keycloak (scripts/services-test.sh). Skipped without one.

A person's browser is played by an HTTP client: it opens Keycloak's sign-in page, submits the form and
carries the answer back to ORQIVON.
"""

from __future__ import annotations

import html
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from agentic_sdlc.auth import identity
from agentic_sdlc.core.settings import get_settings

URL = os.environ.get("KEYCLOAK_LIVE_URL")
# One each: an account made by one provider is never handed to another just because the email matches.
PERSON = {"oidc": "sam", "saml": "kim"}
pytestmark = pytest.mark.skipif(not URL, reason="KEYCLOAK_LIVE_URL is not set")


@pytest.fixture(params=["oidc", "saml"])
def protocol(
    request: pytest.FixtureRequest, project: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[str]:
    realm = f"{URL}/realms/orqivon"
    provider: dict[str, Any] = {"name": "keycloak", "display_name": "Keycloak"}
    if request.param == "oidc":
        provider |= {
            "issuer": realm,
            "client_id": "orqivon-oidc",
            "client_secret_env": "KEYCLOAK_TEST_SECRET",
        }
    else:
        metadata = tmp_path / "idp.xml"
        metadata.write_text(httpx.get(f"{realm}/protocol/saml/descriptor").raise_for_status().text)
        provider |= {"idp_metadata_file": str(metadata)}
    s = get_settings()
    monkeypatch.setenv("KEYCLOAK_TEST_SECRET", "for-tests-only")
    monkeypatch.setattr(s, "public_base_url", "http://testserver")
    monkeypatch.setattr(s, "web_base_url", "http://web.test")
    monkeypatch.setattr(s, "oidc_insecure_http_issuers", [str(URL)])
    path = tmp_path / "identity.yaml"
    roles = [{"group": "dev", "project": project["key"], "role": "engineer"}]
    path.write_text(yaml.safe_dump({f"{request.param}_providers": [provider], "group_roles": roles}))
    monkeypatch.setattr(s, "identity_config_file", path)
    identity.identity_config.cache_clear()
    yield request.param
    identity.identity_config.cache_clear()


def fields(page: str) -> dict[str, str]:
    found = {}
    for tag in re.findall(r"<input[^>]*>", page, re.I):
        attrs = {k.lower(): html.unescape(v) for k, v in re.findall(r'(\w+)="([^"]*)"', tag)}
        if "name" in attrs:
            found[attrs["name"]] = attrs.get("value", "")
    return found


def sign_in(client: TestClient, protocol: str, typed: str | None = None) -> httpx.Response:
    """From ORQIVON to Keycloak and back; the last answer, from whichever of them gave it."""
    who = PERSON[protocol]
    started = client.get(
        f"/api/v1/auth/{protocol}/keycloak/login?return_to=/projects", follow_redirects=False
    )
    assert started.status_code == 302, started.text
    assert started.headers["location"].startswith(str(URL)), started.headers["location"]
    with httpx.Client(timeout=30) as browser:
        page = browser.get(started.headers["location"], follow_redirects=True)
        assert page.status_code == 200, page.text[:2000]
        action = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page.text)
        assert action, page.text[:2000]
        for cookie in browser.cookies.jar:
            cookie.secure = False  # browsers treat http://localhost as secure; this client does not
        answer = browser.post(html.unescape(action[1]), data={"username": who, "password": typed or who})
    if protocol == "oidc" and answer.status_code == 302:
        back = urlsplit(answer.headers["location"])
        return client.get(f"{back.path}?{back.query}", follow_redirects=False)
    if "SAMLResponse" in answer.text:
        return client.post("/api/v1/auth/saml/keycloak/acs", data=fields(answer.text), follow_redirects=False)
    return answer


def test_a_person_signs_in_and_gets_the_roles_of_their_group(
    client: TestClient, project: dict, protocol: str
) -> None:
    people = set()
    for _ in range(2):  # the second time finds the same person
        done = sign_in(client, protocol)
        final = urlsplit(done.headers["location"])
        result = {k: v[0] for k, v in parse_qs(final.fragment or final.query).items()}
        assert result.get("return_to") == "/projects", result
        me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {result['token']}"}).json()
        assert me["email"] == f"{PERSON[protocol]}@example.com"
        assert me["display_name"].lower().startswith(PERSON[protocol])
        assert me["project_roles"] == {project["id"]: ["engineer"]}
        people.add(me["id"])
    assert len(people) == 1


def test_a_wrong_password_never_comes_back_here(client: TestClient, protocol: str) -> None:
    answer = sign_in(client, protocol, typed="wrong")
    assert answer.status_code == 200
    assert "kc-form-login" in answer.text
