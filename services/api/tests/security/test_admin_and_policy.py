"""Administration of people and tokens, custom roles, and approvals by several people."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentic_sdlc.auth import custom
from agentic_sdlc.auth.service import issue_token
from agentic_sdlc.core.db import session_scope
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.orm import User
from tests.conftest import EMAILS, H
from tests.security.conftest import sign_in
from tests.workflow.helpers import decide, pending, setup_project, start


def person(*, admin: bool = False) -> tuple[str, str, dict[str, str]]:
    """(id, email, session headers) of someone new."""
    email = f"p-{uuid.uuid4().hex[:8]}@example.dev"
    with session_scope() as db:
        user = User(email=email, display_name="Some One", is_admin=admin, groups=[])
        db.add(user)
        db.flush()
        _, raw = issue_token(db, user, name="session", ttl=None)
        return str(user.id), email, {"Authorization": f"Bearer {raw}"}


def test_only_administrators_get_in(client: TestClient) -> None:
    for path in ("users", "tokens", "audit"):
        assert client.get(f"/api/v1/admin/{path}", headers=H("owner")).status_code == 403
        assert client.get(f"/api/v1/admin/{path}").status_code == 401
    # An administrator's API token can look, but not change anything.
    uid, _, session = person(admin=True)
    made = client.post("/api/v1/me/tokens", json={"name": "t", "scope": "write"}, headers=session).json()
    token = {"Authorization": f"Bearer {made['token']}"}
    assert client.get("/api/v1/admin/users", headers=token).status_code == 200
    r = client.patch(f"/api/v1/admin/users/{uid}", json={"is_admin": False}, headers=token)
    assert r.status_code == 403


def test_find_deactivate_and_reactivate_a_person(client: TestClient, project: dict) -> None:
    uid, email, session = person()
    client.post(
        f"/api/v1/projects/{project['id']}/members", json={"email": email, "role": "qa"}, headers=H("owner")
    )
    found = client.get("/api/v1/admin/users", params={"q": email[:9].upper()}, headers=H("admin")).json()
    assert [(u["id"], u["projects"]) for u in found["items"]] == [(uid, 1)]
    detail = client.get(f"/api/v1/admin/users/{uid}", headers=H("admin")).json()
    assert detail["active_sessions"] == 1 and detail["memberships"][0]["role"] == "qa"

    url = f"/api/v1/admin/users/{uid}"
    assert client.patch(url, json={"is_active": False}, headers=H("admin")).json()["active_sessions"] == 0
    assert client.get("/api/v1/me", headers=session).status_code == 401
    assert client.patch(url, json={"is_active": True}, headers=H("admin")).json()["is_active"] is True
    # Sessions that were ended stay ended.
    assert client.get("/api/v1/me", headers=session).status_code == 401
    log = client.get("/api/v1/admin/audit", params={"action": "user."}, headers=H("admin")).json()
    mine = [e["action"] for e in log if e["target_id"] == uid]
    assert mine == ["user.activated", "user.deactivated"] and log[0]["actor_email"] == EMAILS["admin"]
    older = client.get("/api/v1/admin/audit", params={"before": log[0]["id"]}, headers=H("admin")).json()
    assert all(e["id"] < log[0]["id"] for e in older)


def test_nobody_removes_their_own_access_or_overrides_the_directory(client: TestClient) -> None:
    uid, _, session = person(admin=True)
    url = f"/api/v1/admin/users/{uid}"
    for change in ({"is_admin": False}, {"is_active": False}):
        assert client.patch(url, json=change, headers=session).status_code == 409
    with session_scope() as db:
        user = db.get(User, uuid.UUID(uid))
        assert user is not None
        user.admin_source, user.scim_managed = "directory", True
    assert client.patch(url, json={"is_admin": False}, headers=H("admin")).status_code == 409
    assert client.patch(url, json={"is_active": False}, headers=H("admin")).status_code == 200
    assert client.patch(url, json={"is_active": True}, headers=H("admin")).status_code == 409


def test_an_administrator_can_revoke_anyones_token(client: TestClient) -> None:
    _, email, session = person()
    made = client.post("/api/v1/me/tokens", json={"name": "ci"}, headers=session).json()
    token = {"Authorization": f"Bearer {made['token']}"}
    listed = client.get("/api/v1/admin/tokens", params={"limit": 200}, headers=H("admin")).json()["items"]
    assert (made["id"], email) in [(t["id"], t["owner_email"]) for t in listed]
    assert "token" not in listed[0]
    assert client.delete(f"/api/v1/admin/tokens/{made['id']}", headers=H("admin")).status_code == 204
    assert client.get("/api/v1/me", headers=token).status_code == 401
    assert client.get("/api/v1/me", headers=session).status_code == 200


def test_linking_an_identity_lets_an_existing_person_sign_in(client: TestClient, idp: Any) -> None:
    uid, email, _ = person()
    fake = idp()
    fake.user.update({"sub": f"sub-{uid}", "email": email})
    assert "already exists" in sign_in(client)[1]["sso_error"]
    url = f"/api/v1/admin/users/{uid}/identities"
    link = {"provider": "corp", "subject": f"sub-{uid}"}
    assert client.post(url, json={**link, "provider": "nope"}, headers=H("admin")).status_code == 422
    detail = client.post(url, json=link, headers=H("admin")).json()
    assert client.post(url, json=link, headers=H("admin")).status_code == 409
    token = sign_in(client)[1]["token"]
    who = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/me", headers=who).json()["id"] == uid
    r = client.delete(f"{url}/{detail['identities'][0]['id']}", headers=H("admin"))
    assert r.json()["identities"] == []
    assert client.get("/api/v1/me", headers=who).status_code == 401


def test_a_sign_in_cannot_be_finished_in_another_browser(client: TestClient, idp: Any) -> None:
    idp()
    r = client.get("/api/v1/auth/oidc/corp/login", follow_redirects=False)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    back = httpx.get(r.headers["location"], follow_redirects=False).headers["location"]
    client.cookies.clear()
    done = client.get(back.removeprefix("http://testserver"), follow_redirects=False)
    assert "token=" not in done.headers["location"] and "another+browser" in done.headers["location"]


# --- custom roles and approval rules -----------------------------------------------------------


@pytest.fixture
def policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def write(data: dict[str, Any]) -> None:
        path = tmp_path / "policy.yaml"
        path.write_text(yaml.safe_dump(data))
        monkeypatch.setattr(get_settings(), "policy_file", path)
        custom.custom_policy.cache_clear()

    yield write
    custom.custom_policy.cache_clear()


@pytest.fixture(autouse=True)
def _fresh_policy() -> Iterator[None]:
    yield
    custom.custom_policy.cache_clear()


def test_a_custom_role_grants_exactly_what_it_says(client: TestClient, project: dict, policy: Any) -> None:
    policy({"roles": [{"name": "planner", "title": "Planner", "permissions": ["audit.read"]}]})
    _, email, session = person()
    members = f"/api/v1/projects/{project['id']}/members"
    assert (
        client.post(members, json={"email": email, "role": "planner"}, headers=H("owner")).status_code == 201
    )
    assert client.get(f"/api/v1/projects/{project['id']}", headers=session).status_code == 200
    add = client.post(members, json={"email": email, "role": "project_owner"}, headers=session)
    assert add.status_code == 403
    listed = client.get("/api/v1/access-policy", headers=session).json()["roles"]
    planner = next(r for r in listed if r["name"] == "planner")
    assert (
        planner["title"] == "Planner" and not planner["built_in"] and "audit.read" in planner["permissions"]
    )
    # Taking the role out of the file takes the access away.
    policy({})
    assert client.get(f"/api/v1/projects/{project['id']}", headers=session).status_code == 403


def test_two_people_must_approve_when_the_policy_says_so(
    client: TestClient, project: dict, policy: Any
) -> None:
    policy({"approvals": {"architecture": {"roles": ["reviewer", "project_owner"], "approvals": 2}}})
    ctx = setup_project(client, project)
    start(client, ctx)
    (req,) = pending(client, ctx["pid"])
    assert (req["required_approvals"], req["approvals_given"]) == (2, 0)
    first = decide(client, ctx["pid"], req["id"], "approved", "reviewer").json()
    assert first["status"] == "pending" and first["approvals_given"] == 1 and first["decision"] is None
    assert decide(client, ctx["pid"], req["id"], "approved", "reviewer").status_code == 409
    allowed = client.get("/api/v1/me", headers=H("reviewer")).json()["project_permissions"][ctx["pid"]]
    assert "approve.architecture" in allowed and "approve.release_staging" not in allowed
    (seen,) = pending(client, ctx["pid"], "reviewer")
    assert not seen["can_decide"] and "already approved" in seen["cannot_decide_reason"]
    second = decide(client, ctx["pid"], req["id"], "approved", "owner").json()
    assert second["status"] == "approved" and second["approvals_given"] == 2


def test_one_refusal_is_enough(client: TestClient, project: dict, policy: Any) -> None:
    policy({"approvals": {"architecture": {"roles": ["reviewer", "project_owner"], "approvals": 2}}})
    ctx = setup_project(client, project)
    start(client, ctx)
    (req,) = pending(client, ctx["pid"])
    decide(client, ctx["pid"], req["id"], "approved", "reviewer")
    r = decide(client, ctx["pid"], req["id"], "rejected", "owner", "not this way").json()
    assert r["status"] == "rejected" and r["decision"]["comment"] == "not this way"


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        ({"roles": [{"name": "engineer"}]}, "built-in"),
        ({"roles": [{"name": "x1", "permissions": ["everything"]}]}, "unknown permissions"),
        ({"roles": [{"name": "x1"}, {"name": "x1"}]}, "duplicate"),
        ({"approvals": {"architecture": {"roles": ["ghost"]}}}, "unknown roles"),
        ({"approvals": {"architecture": {"roles": []}}}, "at least 1"),
        ({"approvals": {"everything": {"roles": ["qa"]}}}, "approvals"),
    ],
)
def test_policy_mistakes_are_caught(data: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValidationError, match=problem):
        custom.Policy.model_validate(data)
