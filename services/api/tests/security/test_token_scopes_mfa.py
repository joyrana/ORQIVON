"""API tokens that do less than their owner, and approvals that need a recent second factor."""

from __future__ import annotations

import time
import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from agentic_sdlc.auth.oidc import mfa_time
from agentic_sdlc.core.db import session_scope, utcnow
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.orm import ApiToken, AuditEvent
from tests.conftest import EMAILS, H
from tests.security.conftest import sign_in
from tests.workflow.helpers import decide, pending, setup_project, start


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def create(client: TestClient, who: str = "owner", **body: Any) -> dict[str, Any]:
    r = client.post("/api/v1/me/tokens", json={"name": "ci", **body}, headers=H(who))
    assert r.status_code == 201, r.text
    return r.json()


def test_read_token_reads_and_nothing_else(client: TestClient, project: dict) -> None:
    pid = project["id"]
    h = bearer(create(client, scope="read")["token"])
    assert client.get(f"/api/v1/projects/{pid}", headers=h).status_code == 200
    assert client.get(f"/api/v1/projects/{pid}/audit", headers=h).status_code == 200
    for method, path, body in [
        ("POST", "/api/v1/projects", {"name": "x"}),
        ("PATCH", f"/api/v1/projects/{pid}", {"expected_version": 1, "name": "x"}),
        ("POST", f"/api/v1/projects/{pid}/deletion", {"confirm_key": project["key"]}),
        ("POST", f"/api/v1/projects/{pid}/knowledge/ask", {"question": "what?"}),
        ("POST", "/api/v1/me/tokens", {"name": "more", "scope": "write"}),
    ]:
        assert client.request(method, path, json=body, headers=h).status_code == 403, path


def test_write_token_works_on_artifacts_but_not_on_what_needs_a_person(
    client: TestClient, project: dict
) -> None:
    pid = project["id"]
    h = bearer(create(client, scope="write")["token"])
    r = client.patch(
        f"/api/v1/projects/{pid}", json={"expected_version": project["version"], "goals": "g"}, headers=h
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/projects/{pid}/members", json={"email": EMAILS["qa"], "role": "qa"}, headers=h)
    assert r.status_code == 403 and "scope" in r.json()["error"]["message"]
    assert (
        client.post(
            f"/api/v1/projects/{pid}/deletion", json={"confirm_key": project["key"]}, headers=h
        ).status_code
        == 403
    )
    assert client.get("/api/v1/me/tokens", headers=h).status_code == 403


def test_a_token_never_exceeds_its_owner(client: TestClient, project: dict) -> None:
    h = bearer(create(client, "auditor", scope="write")["token"])
    change = {"expected_version": 1, "name": "x"}
    r = client.patch(f"/api/v1/projects/{project['id']}", json=change, headers=h)
    assert r.status_code == 403


@pytest.mark.parametrize("who", ["owner", "admin"])
def test_project_token_sees_one_project(client: TestClient, project: dict, who: str) -> None:
    other = client.post(
        "/api/v1/projects", json={"name": f"Other {uuid.uuid4().hex[:6]}"}, headers=H("owner")
    ).json()
    if who == "admin":  # an administrator who is also a member here
        client.post(
            f"/api/v1/projects/{project['id']}/members",
            json={"email": "admin@example.dev", "role": "engineer"},
            headers=H("owner"),
        )
    h = bearer(create(client, who, scope="write", project_id=project["id"])["token"])
    assert client.get(f"/api/v1/projects/{project['id']}", headers=h).status_code == 200
    assert client.get(f"/api/v1/projects/{other['id']}", headers=h).status_code == 404
    listed = client.get("/api/v1/projects", headers=h).json()["items"]
    assert [p["id"] for p in listed] == [project["id"]]
    me = client.get("/api/v1/me", headers=h).json()
    assert list(me["project_roles"]) == [project["id"]] and me["is_admin"] is False
    assert client.post("/api/v1/projects", json={"name": "x"}, headers=h).status_code == 403
    assert client.get("/api/v1/audit/export", headers=h).status_code == 403


def test_cannot_make_a_token_for_a_project_you_are_not_in(client: TestClient, project: dict) -> None:
    other = client.post(
        "/api/v1/projects", json={"name": f"Other {uuid.uuid4().hex[:6]}"}, headers=H("owner")
    ).json()
    r = client.post("/api/v1/me/tokens", json={"name": "x", "project_id": other["id"]}, headers=H("engineer"))
    assert r.status_code == 404


def test_token_lifecycle(client: TestClient) -> None:
    made = create(client, "qa", scope="read", days=5)
    assert made["token"].startswith("asw_") and made["last_used_at"] is None
    assert client.get("/api/v1/me", headers=bearer(made["token"])).status_code == 200
    listed = client.get("/api/v1/me/tokens", headers=H("qa"))
    mine = next(t for t in listed.json() if t["id"] == made["id"])
    assert mine["last_used_at"] is not None
    assert made["token"] not in listed.text and "token" not in mine

    # Someone else's token looks like it does not exist.
    assert client.delete(f"/api/v1/me/tokens/{made['id']}", headers=H("owner")).status_code == 404
    assert client.delete(f"/api/v1/me/tokens/{made['id']}", headers=H("qa")).status_code == 204
    assert client.get("/api/v1/me", headers=bearer(made["token"])).status_code == 401
    assert made["id"] not in client.get("/api/v1/me/tokens", headers=H("qa")).text

    too_long = {"name": "x", "days": get_settings().api_token_max_days + 1}
    assert client.post("/api/v1/me/tokens", json=too_long, headers=H("qa")).status_code == 422
    assert (
        client.post("/api/v1/me/tokens", json={"name": "x", "scope": "full"}, headers=H("qa")).status_code
        == 422
    )


def test_create_token_cli(client: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    from agentic_sdlc.cli import main

    assert main(["create-token", EMAILS["qa"], "--scope", "full", "--hours", "1"]) == 0
    raw = capsys.readouterr().out.strip().splitlines()[-1]
    assert client.get("/api/v1/me", headers=bearer(raw)).json()["email"] == EMAILS["qa"]
    assert main(["create-token", "nobody@example.com"]) == 1


# ------------------------------------------------------------------ approvals


def test_api_tokens_cannot_approve(client: TestClient, project: dict) -> None:
    ctx = setup_project(client, project)
    start(client, ctx)
    req = pending(client, ctx["pid"], "reviewer")[0]
    h = bearer(create(client, "reviewer", scope="write")["token"])
    view = client.get(f"/api/v1/projects/{ctx['pid']}/approvals", headers=h).json()[0]
    assert view["can_decide"] is False
    r = client.post(
        f"/api/v1/projects/{ctx['pid']}/approvals/{req['id']}/decision",
        json={"decision": "approved"},
        headers=h,
    )
    assert r.status_code == 403 and "sign in" in r.json()["error"]["message"]


def test_approval_needs_a_recent_second_factor(
    client: TestClient, project: dict, idp: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "approval_mfa_gates", ["architecture"])
    fake = idp(group_roles=[{"group": "arch", "project": project["key"], "role": "reviewer"}])
    fake.user |= {"sub": "mfa-1", "email": f"mfa-{uuid.uuid4().hex[:6]}@example.com", "groups": ["arch"]}
    ctx = setup_project(client, project)
    start(client, ctx)
    pid = ctx["pid"]
    req = pending(client, pid, "reviewer")[0]
    assert req["can_decide"] is True and req["mfa_required"] is True
    r = decide(client, pid, req["id"], "approved", "reviewer")
    assert r.status_code == 403 and r.json()["error"]["code"] == "mfa_required"

    def attempt(decision: str = "approved") -> httpx.Response:
        _, p = sign_in(client)
        return client.post(
            f"/api/v1/projects/{pid}/approvals/{req['id']}/decision",
            json={"decision": decision, "comment": "ok"},
            headers=bearer(p["token"]),
        )

    now = int(time.time())
    for claims in (
        {"amr": ["pwd"], "auth_time": now},  # one factor
        {"amr": ["pwd", "mfa"]},  # no proof of when
        {"amr": ["pwd", "mfa"], "auth_time": now - 2 * 3600},  # too long ago
        {"amr": "mfa", "auth_time": now},  # malformed
    ):
        fake.token_overrides = claims
        assert attempt().json()["error"]["code"] == "mfa_required", claims
    fake.token_overrides = {"amr": ["pwd", "mfa"], "auth_time": now}
    r = attempt()
    assert r.status_code == 200, r.text
    with session_scope() as db:
        event = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "approval.approved", AuditEvent.target_id == req["id"]
            )
        )
        assert event is not None and event.details["mfa_at"]


def test_second_factor_goes_stale_during_a_session(
    client: TestClient, project: dict, idp: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentic_sdlc.approvals.service import mfa_missing
    from agentic_sdlc.auth.service import authenticate, hash_token

    monkeypatch.setattr(get_settings(), "approval_mfa_gates", ["release_production"])
    fake = idp()
    fake.token_overrides = {"amr": ["mfa"], "auth_time": int(time.time())}
    _, p = sign_in(client)
    with session_scope() as db:
        principal = authenticate(db, f"Bearer {p['token']}")
        assert not mfa_missing(principal, "release_production")
        db.execute(
            update(ApiToken)
            .where(ApiToken.token_hash == hash_token(p["token"]))
            .values(mfa_at=utcnow() - timedelta(minutes=61))
        )
    with session_scope() as db:
        principal = authenticate(db, f"Bearer {p['token']}")
        assert mfa_missing(principal, "release_production")
        assert not mfa_missing(principal, "architecture")  # gate not configured


def test_step_up_asks_the_provider_to_authenticate_again(client: TestClient, idp: Any) -> None:
    idp(mfa_acr_values=["phr"])
    r = client.get("/api/v1/auth/oidc/corp/login?step_up=true&return_to=/x", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["prompt"] == ["login"] and q["max_age"] == ["0"] and q["acr_values"] == ["phr"]
    r = client.get("/api/v1/auth/oidc/corp/login?return_to=/x", follow_redirects=False)
    assert "prompt" not in parse_qs(urlsplit(r.headers["location"]).query)


def test_acr_counts_only_when_configured(idp: Any) -> None:
    from agentic_sdlc.auth.oidc import provider_or_404

    now = int(time.time())
    idp()
    assert mfa_time(provider_or_404("corp"), {"acr": "phr", "auth_time": now}) is None
    idp(mfa_acr_values=["phr"])
    p = provider_or_404("corp")
    assert mfa_time(p, {"acr": "phr", "auth_time": now}) is not None
    # A clock ahead of ours cannot buy extra time.
    assert mfa_time(p, {"acr": "phr", "auth_time": now + 10**6}) <= utcnow()
    assert mfa_time(p, {"acr": "phr", "auth_time": 10**30}) is None
