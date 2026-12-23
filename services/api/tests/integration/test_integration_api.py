"""Idempotency keys, signed webhooks, secrets read from files, and seals over the audit trail."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from agentic_sdlc.audit import seals
from agentic_sdlc.audit import service as audit
from agentic_sdlc.core.db import SessionLocal, session_scope
from agentic_sdlc.core.secrets import get_secret
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.events import service as events
from agentic_sdlc.integrations import webhooks
from agentic_sdlc.orm import WorkflowJob
from agentic_sdlc.workflows.worker import drain
from tests.conftest import H


def _key(who: str = "owner", key: str | None = None) -> dict[str, str]:
    return {**H(who), "Idempotency-Key": key or f"k-{uuid.uuid4()}"}


# --- idempotency -------------------------------------------------------------------------------


def test_repeating_a_request_returns_the_first_answer_and_does_nothing_twice(client: TestClient) -> None:
    headers, body = _key(), {"name": f"Once {uuid.uuid4().hex[:6]}"}
    first = client.post("/api/v1/projects", json=body, headers=headers)
    again = client.post("/api/v1/projects", json=body, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    assert "idempotent-replayed" not in first.headers and again.headers["idempotent-replayed"] == "true"
    names = [p["name"] for p in client.get("/api/v1/projects", headers=H("owner")).json()["items"]]
    assert names.count(body["name"]) == 1


def test_a_key_cannot_be_reused_for_something_else_or_by_someone_else(client: TestClient) -> None:
    headers = _key()
    first = client.post("/api/v1/projects", json={"name": "Key A"}, headers=headers)
    other = client.post("/api/v1/projects", json={"name": "Key B"}, headers=headers)
    assert other.status_code == 422 and other.json()["error"]["code"] == "idempotency_key_reused"
    theirs = client.post(
        "/api/v1/projects", json={"name": "Key A"}, headers=_key("engineer", headers["Idempotency-Key"])
    )
    assert theirs.json().get("id") != first.json()["id"]
    unknown = {"Authorization": "Bearer nope", "Idempotency-Key": headers["Idempotency-Key"]}
    assert client.post("/api/v1/projects", json={"name": "Key A"}, headers=unknown).status_code == 401


def test_uploads_can_be_repeated(client: TestClient, project: dict) -> None:
    headers, url = _key("engineer"), f"/api/v1/projects/{project['id']}/documents"
    responses = [
        client.post(
            url,
            files={"file": ("a.md", b"# Notes\n\nThe system shall work.")},
            data={"kind": "brd"},
            headers=headers,
        )
        for _ in range(2)
    ]
    assert responses[0].status_code in (200, 201, 202), responses[0].text
    assert responses[1].headers["idempotent-replayed"] == "true"
    assert responses[1].json() == responses[0].json()


def test_simultaneous_repeats_do_the_work_once(client: TestClient) -> None:
    headers, name = _key(), f"Race {uuid.uuid4().hex[:6]}"
    codes: list[int] = []

    def go() -> None:
        codes.append(client.post("/api/v1/projects", json={"name": name}, headers=headers).status_code)

    threads = [threading.Thread(target=go) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert 201 in codes and set(codes) <= {201, 409}
    names = [p["name"] for p in client.get("/api/v1/projects", headers=H("owner")).json()["items"]]
    assert names.count(name) == 1


def test_a_refusal_is_not_remembered_and_tokens_are_never_stored(client: TestClient, project: dict) -> None:
    headers = _key("auditor")
    url = f"/api/v1/projects/{project['id']}/members"
    assert client.post(url, json={"email": "x@example.dev", "role": "qa"}, headers=headers).status_code == 403
    with SessionLocal() as db:
        count = text("SELECT count(*) FROM idempotency_keys WHERE key = :k")
        assert db.scalar(count, {"k": headers["Idempotency-Key"]}) == 0
    for h, path in ((_key(), "/api/v1/me/tokens"), (_key(key="short"), "/api/v1/projects")):
        r = client.post(path, json={"name": "t"}, headers=h)
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_idempotency_key"


# --- webhooks ----------------------------------------------------------------------------------


@pytest.fixture
def receiver(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    state: dict[str, Any] = {"requests": [], "status": 204}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state["requests"].append((dict(self.headers), body))
            self.send_response(state["status"])
            self.end_headers()

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s = get_settings()
    monkeypatch.setattr(s, "integrations_insecure_http_hosts", ["127.0.0.1"])
    monkeypatch.setenv("HOOK_SECRET", "s3cret")
    hook = {
        "name": "metrics",
        "url": f"http://127.0.0.1:{server.server_port}/in",
        "secret_env": "HOOK_SECRET",
        "events": ["webhooktest.*"],
    }
    monkeypatch.setattr(s, "webhooks", json.dumps([hook]))
    webhooks.load_webhooks.cache_clear()
    yield state
    webhooks.load_webhooks.cache_clear()
    server.shutdown()


def _emit(project: dict, type_: str) -> None:
    with session_scope() as db:
        events.emit(db, type=type_, project_id=uuid.UUID(project["id"]), payload={"n": 1})


def test_webhooks_are_signed_and_filtered(project: dict, receiver: dict[str, Any]) -> None:
    drain()
    _emit(project, "webhooktest.done")
    _emit(project, "something.else")
    drain()
    ((headers, body),) = receiver["requests"]
    sent = json.loads(body)
    assert sent["type"] == headers["X-ORQIVON-Event"] == "webhooktest.done"
    assert sent["id"] == headers["X-ORQIVON-Delivery"] and sent["data"] == {"n": 1}
    assert sent["project"]["id"] == project["id"]
    t, v1 = (part.split("=", 1)[1] for part in headers["X-ORQIVON-Signature"].split(","))
    assert hmac.compare_digest(v1, hmac.new(b"s3cret", f"{t}.".encode() + body, hashlib.sha256).hexdigest())


def test_a_failed_webhook_is_retried(project: dict, receiver: dict[str, Any]) -> None:
    receiver["status"] = 503
    _emit(project, "webhooktest.later")
    drain()
    with session_scope() as db:
        job = db.query(WorkflowJob).filter_by(kind="webhook.deliver", status="queued").one()
        assert "503" in (job.last_error or "")
        job.available_at = job.created_at
    receiver["status"] = 200
    drain()
    assert len(receiver["requests"]) == 2


def test_webhooks_need_https() -> None:
    with pytest.raises(ValidationError, match="https"):
        webhooks.Webhook(name="x", url="http://example.com/in", secret_env="S")


# --- secrets -----------------------------------------------------------------------------------


def test_secrets_come_from_files_and_follow_rotation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_TOKEN", "from-env")
    assert get_secret("SOME_TOKEN") == "from-env"
    monkeypatch.setenv("SECRETS_DIR", str(tmp_path))
    assert get_secret("SOME_TOKEN") == "from-env"
    (tmp_path / "SOME_TOKEN").write_text("one\n")
    assert get_secret("SOME_TOKEN") == "one"
    (tmp_path / "SOME_TOKEN").write_text("two\n")
    assert get_secret("SOME_TOKEN") == "two"
    # A file named explicitly is the only source, even when it is missing.
    monkeypatch.setenv("SOME_TOKEN_FILE", str(tmp_path / "gone"))
    assert get_secret("SOME_TOKEN") is None
    assert get_secret("../SOME_TOKEN") is None and get_secret(None) is None


def test_settings_read_the_secrets_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "MODEL_ENDPOINT_URL").write_text("http://model.internal/v1")
    monkeypatch.setenv("SECRETS_DIR", str(tmp_path))
    monkeypatch.delenv("MODEL_ENDPOINT_URL", raising=False)
    get_settings.cache_clear()
    try:
        assert get_settings().model_endpoint_url == "http://model.internal/v1"
    finally:
        get_settings.cache_clear()


# --- audit seals -------------------------------------------------------------------------------


def _record(action: str) -> None:
    with session_scope() as db:
        audit.record(db, action=action, actor_id=None, actor_type="system", details={"f": 1.5, "ü": [1]})


def test_a_changed_or_removed_audit_event_is_found(client: TestClient) -> None:
    for i in range(3):
        _record(f"seal.{i}")
    seals.seal()
    _record("seal.after")
    seals.seal()
    with SessionLocal() as db:
        good = seals.verify(db)
        assert good["ok"] and good["seals"] >= 2, good
        last, digest = db.execute(text("SELECT id, digest FROM audit_seals ORDER BY id DESC LIMIT 1")).one()
        assert seals.verify(db, expect={last: digest})["ok"]
        assert not seals.verify(db, expect={last: "0" * 64})["ok"]
        assert not seals.verify(db, expect={last + 1000: digest})["ok"]
        # What a database superuser could do, undone at the end by rolling back.
        db.execute(text("ALTER TABLE audit_events DISABLE TRIGGER audit_events_no_update_delete"))
        db.execute(text("UPDATE audit_events SET action = 'forged' WHERE action = 'seal.1'"))
        changed = seals.verify(db)
        assert len(changed["problems"]) == 1 and "were changed" in changed["problems"][0]
        db.execute(text("DELETE FROM audit_events WHERE action = 'forged'"))
        assert "were sealed" in seals.verify(db)["problems"][0]
        db.rollback()
        assert seals.verify(db)["ok"]


def test_seals_are_append_only(client: TestClient) -> None:
    _record("seal.fixed")
    seals.seal()
    with SessionLocal() as db, pytest.raises(Exception, match="append-only"):
        db.execute(text("DELETE FROM audit_seals"))


def test_nothing_is_sealed_past_an_event_that_may_still_commit(client: TestClient) -> None:
    """The later event's transaction is the OLDER one, which transaction ids alone do not reveal."""
    seals.seal()
    older, newer = SessionLocal(), SessionLocal()
    try:
        older.execute(text("SELECT pg_current_xact_id()"))
        low = audit.record(newer, action="late.low", actor_id=None, actor_type="system")
        newer.flush()
        high = audit.record(older, action="late.high", actor_id=None, actor_type="system")
        older.commit()
        assert high.id > low.id
        seals.seal()
        with SessionLocal() as db:
            assert (db.scalar(text("SELECT max(last_event_id) FROM audit_seals")) or 0) < low.id
        newer.commit()
    finally:
        older.close()
        newer.close()
    seals.seal()
    with SessionLocal() as db:
        assert db.scalar(text("SELECT max(last_event_id) FROM audit_seals")) >= high.id
        assert seals.verify(db)["ok"]


# --- request limits ----------------------------------------------------------------------------


def test_oversized_requests_are_refused_before_sign_in(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 1000)
    big = b"x" * (2 * 1024 * 1024)
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    url = "/api/v1/auth/saml/adfs/acs"
    assert client.post(url, content=big, headers=form).status_code == 413

    def chunks() -> Iterator[bytes]:  # no Content-Length to go by
        for _ in range(4):
            yield big[: 1024 * 1024]

    r = client.post(url, content=chunks(), headers=form)
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"


def test_replayed_answers_count_against_the_rate_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentic_sdlc.api.deps import limiter

    headers, body = _key("qa"), {"name": f"Limited {uuid.uuid4().hex[:6]}"}
    assert client.post("/api/v1/projects", json=body, headers=headers).status_code == 201
    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 5)
    limiter.reset()
    try:
        codes = [client.post("/api/v1/projects", json=body, headers=headers).status_code for _ in range(8)]
    finally:
        limiter.reset()
    assert codes[0] == 201 and codes[-1] == 429


def test_metrics_are_not_public_through_the_ingress(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "app_env", "production")
    monkeypatch.delenv("METRICS_TOKEN", raising=False)
    assert client.get("/api/v1/metrics", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 404
    assert client.get("/api/v1/metrics").status_code == 200
