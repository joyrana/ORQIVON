"""Project deletion, retention, user erasure and export, audit export."""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update

from agentic_sdlc.core.db import SessionLocal, get_engine, session_scope, utcnow
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.lifecycle import projects as lifecycle
from agentic_sdlc.lifecycle import retention, users
from agentic_sdlc.orm import (
    AgentRun,
    ApiToken,
    AuditEvent,
    DirectoryGroup,
    DocumentVersion,
    KnowledgeSyncState,
    Membership,
    Project,
    SourceDocument,
    TokenUsage,
    User,
    WorkflowEvent,
    WorkflowJob,
    WorkflowRun,
)
from agentic_sdlc.workflows import jobs
from agentic_sdlc.workflows.worker import drain
from tests.conftest import EMAILS, H
from tests.integration.test_documents_requirements import upload, upload_sample_brd
from tests.workflow.helpers import setup_project


def request_deletion(client: TestClient, p: dict, who: str = "owner", key: str | None = None):
    return client.post(
        f"/api/v1/projects/{p['id']}/deletion", json={"confirm_key": key or p["key"]}, headers=H(who)
    )


def make_due(pid: str) -> uuid.UUID:
    with session_scope() as db:
        db.execute(
            update(Project)
            .where(Project.id == uuid.UUID(pid))
            .values(deletion_due_at=utcnow() - timedelta(minutes=1))
        )
    return uuid.UUID(pid)


def model_spend(client: TestClient) -> float:
    prefix = 'asw_model_cost_usd_total{estimated="false"} '
    lines = client.get("/api/v1/metrics").text.splitlines()
    return next(float(line.removeprefix(prefix)) for line in lines if line.startswith(prefix))


def project_tables() -> list[str]:
    with get_engine().connect() as c:
        return list(
            c.execute(
                text(
                    "SELECT table_name FROM information_schema.columns WHERE table_schema='public' "
                    "AND column_name='project_id' AND table_name <> 'audit_events'"
                )
            ).scalars()
        )


# ------------------------------------------------------------------ project deletion


def test_deletion_needs_the_right_role_and_the_typed_key(client: TestClient, project: dict) -> None:
    for who in ("engineer", "reviewer", "approver", "auditor"):
        assert request_deletion(client, project, who).status_code == 403
    assert request_deletion(client, project, key="NOPE").status_code == 422
    r = request_deletion(client, project)
    assert r.status_code == 202, r.text
    assert r.json()["deletion_due_at"]


def test_a_project_awaiting_deletion_is_read_only_until_it_is_cancelled(
    client: TestClient, project: dict
) -> None:
    pid = project["id"]
    assert request_deletion(client, project, "admin").status_code == 202
    assert client.get(f"/api/v1/projects/{pid}", headers=H("engineer")).status_code == 200
    assert client.get(f"/api/v1/projects/{pid}/audit", headers=H("auditor")).status_code == 200
    assert upload(client, pid, "a.md", b"# A\n\nThe system must work.").status_code == 409
    # Not due yet: the job finds nothing to do.
    assert lifecycle.purge(uuid.UUID(pid)) is False

    r = client.delete(f"/api/v1/projects/{pid}/deletion", headers=H("owner"))
    assert r.status_code == 200 and r.json()["deletion_due_at"] is None
    assert upload(client, pid, "a.md", b"# A\n\nThe system must work.").status_code == 202
    assert client.delete(f"/api/v1/projects/{pid}/deletion", headers=H("owner")).status_code == 409


def test_purge_removes_every_trace_but_the_audit_trail(client: TestClient, project: dict) -> None:
    pid = project["id"]
    setup_project(client, project, transcript=True)
    item = client.get(f"/api/v1/projects/{pid}/backlog", headers=H("owner"))
    assert item.status_code == 200
    s = get_settings()
    staging = s.staging_dir / pid
    staging.mkdir(parents=True)
    with session_scope() as db:
        owner = db.scalar(select(Project.created_by).where(Project.id == uuid.UUID(pid)))
        run = WorkflowRun(
            project_id=uuid.UUID(pid),
            definition="delivery",
            status="completed",
            thread_id=f"run-{uuid.uuid4()}",
            created_by=owner,
        )
        db.add(run)
        db.flush()
        thread = run.thread_id
        db.add(
            TokenUsage(
                project_id=uuid.UUID(pid),
                run_id=run.id,
                model_id="m",
                input_tokens=7,
                cost_usd=123.0,
                is_estimated=False,
            )
        )
    write_checkpoint(thread)
    repos = client.get(f"/api/v1/projects/{pid}/repositories", headers=H("owner")).json()
    copies = [s.data_dir / "repositories" / r["id"] for r in repos]
    assert copies and all(c.exists() for c in copies)

    spend = model_spend(client)
    assert request_deletion(client, project).status_code == 202
    make_due(pid)
    with session_scope() as db:
        db.execute(
            update(WorkflowJob).where(WorkflowJob.kind == "project.purge").values(available_at=utcnow())
        )
    drain()

    assert client.get(f"/api/v1/projects/{pid}", headers=H("owner")).status_code == 404
    assert model_spend(client) == spend >= 123
    tables = project_tables()
    assert len(tables) > 15
    with get_engine().connect() as c:
        for t in tables:
            n = c.execute(text(f'SELECT count(*) FROM "{t}" WHERE project_id = :p'), {"p": pid}).scalar()  # noqa: S608
            assert n == 0, f"{t} still holds {n} rows"
        assert (
            c.execute(text("SELECT count(*) FROM checkpoints WHERE thread_id=:t"), {"t": thread}).scalar()
            == 0
        )
    assert not staging.exists() and not any(c.exists() for c in copies)
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.project_id == uuid.UUID(pid))))
    assert {
        "project.created",
        "document.uploaded",
        "project.deletion_requested",
        "project.deleted",
    } <= actions


def test_deletion_waits_for_active_runs(client: TestClient, project: dict) -> None:
    pid = uuid.UUID(project["id"])
    with session_scope() as db:
        owner = db.scalar(select(Project.created_by).where(Project.id == pid))
        db.add(
            WorkflowRun(
                project_id=pid,
                definition="delivery",
                status="awaiting_approval",
                thread_id=f"run-{uuid.uuid4()}",
                created_by=owner,
            )
        )
    r = request_deletion(client, project)
    assert r.status_code == 409 and "active runs" in r.text


def test_purge_stops_if_the_knowledge_graph_cannot_be_removed(
    client: TestClient, project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentic_sdlc.knowledge import service as knowledge
    from agentic_sdlc.knowledge.trustgraph import TrustGraphError

    pid = uuid.UUID(project["id"])
    assert request_deletion(client, project).status_code == 202
    make_due(project["id"])
    with session_scope() as db:
        state = db.get(KnowledgeSyncState, pid) or KnowledgeSyncState(project_id=pid)
        state.active_collection, state.core_ids = "orqivon-x", ["core-1"]
        db.add(state)

    calls: list[str] = []

    class Client:
        fail = True

        def __init__(self, *_: object) -> None: ...
        def unload_core(self, c: str) -> None:
            calls.append(f"unload {c}")

        def delete_core(self, c: str) -> None:
            calls.append(f"delete {c}")

        def delete_collection(self, c: str) -> None:
            if Client.fail:
                raise TrustGraphError("down", retryable=True)
            calls.append(f"collection {c}")

        def close(self) -> None: ...

    monkeypatch.setattr(knowledge, "TrustGraphClient", Client)
    with pytest.raises(TrustGraphError):
        lifecycle.purge(pid)
    with SessionLocal() as db:
        assert db.get(Project, pid) is not None
    Client.fail = False
    assert lifecycle.purge(pid) is True
    assert calls[-3:] == ["unload core-1", "delete core-1", "collection orqivon-x"]


# ------------------------------------------------------------------ retention


def write_checkpoint(thread_id: str) -> None:
    from langgraph.checkpoint.base import empty_checkpoint

    from agentic_sdlc.workflows.checkpoint import checkpointer

    with checkpointer() as saver:
        saver.put({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}, empty_checkpoint(), {}, {})


def has_checkpoint(thread_id: str) -> bool:
    with get_engine().connect() as c:
        return bool(
            c.execute(text("SELECT count(*) FROM checkpoints WHERE thread_id=:t"), {"t": thread_id}).scalar()
        )


def test_maintenance_ages_out_working_data_and_keeps_the_rest(
    client: TestClient, project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "retention_agent_traces_days", 30)
    monkeypatch.setattr(s, "retention_events_days", 30)
    pid = uuid.UUID(project["id"])
    old = utcnow() - timedelta(days=100)
    with session_scope() as db:
        owner = db.scalar(select(Project.created_by).where(Project.id == pid))
        made = {}
        for name, status in (("old", "completed"), ("live", "awaiting_approval")):
            run = WorkflowRun(
                project_id=pid,
                definition="delivery",
                status=status,
                thread_id=f"{name}-{uuid.uuid4()}",
                created_by=owner,
                updated_at=old,
            )
            db.add(run)
            db.flush()
            agent = AgentRun(
                project_id=pid,
                run_id=run.id,
                agent="developer",
                skill_id="x",
                skill_version="1",
                strategy="mock",
                status="succeeded",
                finished_at=old if name == "old" else utcnow(),
                input_summary={"text": "client data"},
            )
            db.add(agent)
            db.flush()
            db.add(
                TokenUsage(project_id=pid, run_id=run.id, agent_run_id=agent.id, model_id="m", cost_usd=1.5)
            )
            db.add(WorkflowEvent(type="x", project_id=pid, run_id=run.id, ts=old))
            job = jobs.enqueue(db, kind="x", dedup_key=f"t:{run.id}", run_id=run.id)
            db.flush()
            db.execute(
                update(WorkflowJob).where(WorkflowJob.id == job.id).values(status="done", updated_at=old)
            )
            made[name] = (run.id, run.thread_id, agent.id, job.id)
        user = db.get(User, owner)
        dead = ApiToken(user_id=user.id, name="dead", token_hash=uuid.uuid4().hex, revoked_at=old)
        db.add(dead)
        db.flush()
        dead_id = dead.id
    for name in made:
        write_checkpoint(made[name][1])

    retention.run_maintenance()

    with SessionLocal() as db:
        run_id, thread, agent_id, job_id = made["old"]
        assert not has_checkpoint(thread)
        assert db.get(WorkflowJob, job_id) is None
        assert db.get(AgentRun, agent_id).input_summary == {}
        assert db.scalar(select(func.sum(TokenUsage.cost_usd)).where(TokenUsage.run_id == run_id)) == 1.5
        assert not db.scalar(
            select(func.count()).select_from(WorkflowEvent).where(WorkflowEvent.run_id == run_id)
        )
        assert db.get(ApiToken, dead_id) is None

        run_id, thread, agent_id, job_id = made["live"]
        assert has_checkpoint(thread)
        assert db.get(WorkflowJob, job_id) is not None
        assert db.get(AgentRun, agent_id).input_summary == {"text": "client data"}
        assert db.scalar(
            select(func.count()).select_from(WorkflowEvent).where(WorkflowEvent.run_id == run_id)
        )


def test_daily_maintenance_is_queued_once(client: TestClient) -> None:
    with session_scope() as db:
        retention.enqueue_daily(db)
        retention.enqueue_daily(db)
        key = f"maintenance:{utcnow().date().isoformat()}"
        assert (
            db.scalar(select(func.count()).select_from(WorkflowJob).where(WorkflowJob.dedup_key == key)) == 1
        )
    drain()


def test_sweep_removes_only_old_objects_nobody_refers_to(client: TestClient, project: dict) -> None:
    from agentic_sdlc.core.storage import LocalBackend, get_storage

    store = get_storage()
    path = LocalBackend(get_settings().objects_dir).path
    upload_sample_brd(client, project["id"])
    with session_scope() as db:
        used = db.scalar(
            select(DocumentVersion.storage_key)
            .join(SourceDocument, SourceDocument.id == DocumentVersion.document_id)
            .where(SourceDocument.project_id == uuid.UUID(project["id"]))
        )
        suite = store.put(b"suite " + uuid.uuid4().bytes)
        owner = db.scalar(select(Project.created_by).where(Project.id == uuid.UUID(project["id"])))
        db.add(
            WorkflowRun(
                project_id=uuid.UUID(project["id"]),
                definition="delivery",
                status="completed",
                thread_id=f"run-{uuid.uuid4()}",
                created_by=owner,
                outcome={"acceptance_suite": {"files": {"a.py": suite}}},
            )
        )
    orphan, fresh, again = (store.put(uuid.uuid4().bytes) for _ in range(3))
    reused = uuid.uuid4().bytes
    reput = store.put(reused)
    past = time.time() - 3 * 86400
    for key in (used, suite, orphan, again, reput):
        os.utime(path(key), (past, past))
    store.put(reused)  # uploaded again: must survive although nothing refers to it yet

    retention.sweep_objects()

    assert store.exists(used) and store.exists(suite) and store.exists(fresh) and store.exists(reput)
    assert not store.exists(orphan) and not store.exists(again)


# ------------------------------------------------------------------ people


def test_export_and_erase_a_person(client: TestClient, project: dict) -> None:
    pid = uuid.UUID(project["id"])
    email = f"leaver_{uuid.uuid4().hex[:8]}@example.com"
    lookalike = email.replace("_", "x")
    with session_scope() as db:
        u = User(email=email, display_name="Lea Ver", groups=["eng"], external_id="ext-1")
        db.add(u)
        db.flush()
        uid = u.id
        db.add(Membership(project_id=pid, user_id=uid, role="engineer"))
        db.add(ApiToken(user_id=uid, name="cli", token_hash=uuid.uuid4().hex))
        db.add(DirectoryGroup(display_name=f"g-{uid}", members=[str(uid), "someone-else"]))
        run = WorkflowRun(
            project_id=pid,
            definition="delivery",
            status="cancelled",
            thread_id=f"run-{uuid.uuid4()}",
            created_by=uid,
            outcome={"cancelled": {"by": email, "reason": "x"}, "other": lookalike},
        )
        db.add(run)
        db.flush()
        run_id = run.id

    with session_scope() as db:
        data = users.export_user(db, users.find_user(db, email.upper()))
    assert data["user"]["email"] == email and data["memberships"][0]["role"] == "engineer"
    assert "token_hash" not in json.dumps(data)

    with session_scope() as db:
        result = users.erase_user(db, users.find_user(db, email))
    assert result["rewritten"]["workflow_runs.outcome"] == 1

    with SessionLocal() as db:
        u = db.get(User, uid)
        assert (u.display_name, u.is_active, u.groups, u.external_id) == ("Erased user", False, [], None)
        assert not db.scalar(select(func.count()).select_from(Membership).where(Membership.user_id == uid))
        assert not db.scalar(select(func.count()).select_from(ApiToken).where(ApiToken.user_id == uid))
        group = db.scalar(select(DirectoryGroup).where(DirectoryGroup.display_name == f"g-{uid}"))
        assert group.members == ["someone-else"]
        outcome = db.get(WorkflowRun, run_id).outcome
        assert outcome == {"cancelled": {"by": u.email, "reason": "x"}, "other": lookalike}
    with session_scope() as db:
        assert users.erase_user(db, users.find_user(db, str(uid)))["already_erased"]


def test_erase_cli_needs_confirmation(client: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    from agentic_sdlc.cli import main

    assert main(["erase-user", EMAILS["qa"]]) == 2
    assert main(["export-user", "nobody@example.com"]) == 1
    capsys.readouterr()
    assert main(["export-user", EMAILS["qa"]]) == 0
    assert json.loads(capsys.readouterr().out)["user"]["email"] == EMAILS["qa"]


# ------------------------------------------------------------------ audit export


def test_audit_export_is_admin_only_and_pages_forward(client: TestClient, project: dict) -> None:
    assert client.get("/api/v1/audit/export", headers=H("owner")).status_code == 403
    seen, after = [], 0
    while True:
        r = client.get(
            "/api/v1/audit/export",
            params={"after": after, "limit": 2, "project_id": project["id"]},
            headers=H("admin"),
        )
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
        rows = [json.loads(line) for line in r.text.splitlines()]
        if not rows:
            assert int(r.headers["X-Next-After"]) == after
            break
        seen += rows
        after = int(r.headers["X-Next-After"])
    ids = [e["id"] for e in seen]
    assert ids == sorted(set(ids)) and len(ids) == 6  # created + five members
    assert seen[0]["action"] == "project.created" and seen[0]["actor_email"] == "owner@example.dev"


def test_audit_export_never_steps_over_an_uncommitted_event(client: TestClient, project: dict) -> None:
    from agentic_sdlc.audit import service as audit
    from agentic_sdlc.audit.export import export_page

    pid = uuid.UUID(project["id"])
    slow = SessionLocal()
    try:
        first = audit.record(slow, action="slow", actor_id=None, actor_type="system", project_id=pid)
        slow.flush()
        with session_scope() as db:
            second = audit.record(db, action="fast", actor_id=None, actor_type="system", project_id=pid)
        assert second.id > first.id
        with SessionLocal() as db:
            assert "fast" not in {r["action"] for r in export_page(db, project_id=pid)}
        slow.commit()
    finally:
        slow.close()
    with SessionLocal() as db:
        assert [r["action"] for r in export_page(db, project_id=pid)][-2:] == ["slow", "fast"]
