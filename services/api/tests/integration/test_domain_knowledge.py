"""Domain packs end to end: project opt-in, API, the BA agent's prompt, TrustGraph sync, questions."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from agentic_sdlc.core.db import session_scope
from agentic_sdlc.core.errors import PolicyViolation, ValidationFailed
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.knowledge import service, trustgraph
from agentic_sdlc.knowledge.trustgraph import TrustGraphClient
from agentic_sdlc.orm import KnowledgeDomainState, Project, WorkflowJob
from tests.conftest import H
from tests.contract.test_skill_runtime import _run, _valid_output, doc_version, mock_env  # noqa: F401
from tests.integration.test_knowledge import FakeTrustGraph


def _project(client: TestClient, **body: object) -> dict:  # type: ignore[type-arg]
    r = client.post("/api/v1/projects", json={"name": "Equities OMS", **body}, headers=H("owner"))
    assert r.status_code == 201, r.text
    return r.json()


def test_projects_opt_into_known_domains(client: TestClient) -> None:
    p = _project(client, domains=["equities", "equities"])
    assert p["domains"] == ["equities"]
    r = client.post("/api/v1/projects", json={"name": "x", "domains": ["crypto"]}, headers=H("owner"))
    assert r.status_code == 422 and "unknown domain pack 'crypto'" in r.text
    r = client.patch(
        f"/api/v1/projects/{p['id']}",
        json={"expected_version": p["version"], "domains": []},
        headers=H("owner"),
    )
    assert r.status_code == 200 and r.json()["domains"] == []


def test_domain_api(client: TestClient) -> None:
    listed = client.get("/api/v1/knowledge/domains", headers=H("engineer")).json()
    eq = next(d for d in listed if d["id"] == "equities")
    assert eq["concepts"] >= 60 and eq["sync"]["status"] == "disabled"
    detail = client.get("/api/v1/knowledge/domains/equities", headers=H("engineer")).json()
    assert any(f["id"] == "us-settlement-t1" and f["source"].startswith("https://") for f in detail["facts"])
    hit = client.get(
        "/api/v1/knowledge/domains/equities/lookup", params={"term": "IOC"}, headers=H("qa")
    ).json()
    assert [c["id"] for c in hit["concepts"]] == ["time-in-force"]
    r = client.get("/api/v1/knowledge/domains/equities/graph.nt", headers=H("qa"))
    assert r.status_code == 200 and int(r.headers["X-Triple-Count"]) > 500
    assert client.get("/api/v1/knowledge/domains/nope", headers=H("qa")).status_code == 404
    assert client.get("/api/v1/knowledge/domains").status_code == 401


# ---------------------------------------------------------------- BA agent


EQUITIES_BLOCKS = [
    {
        "block_id": "b0001",
        "kind": "paragraph",
        "ordinal": 1,
        "section_path": [],
        "text": "FR-001: The system shall export tasks as CSV.",
    },
    {
        "block_id": "b0002",
        "kind": "paragraph",
        "ordinal": 2,
        "section_path": [],
        "text": "Exports should be fast. Clients send limit orders, time in force DAY; trades settle T+1.",
    },
]


def _set_project(project_id: uuid.UUID, domains: list[str], blocks: list[dict] | None = None) -> None:  # type: ignore[type-arg]
    from agentic_sdlc.orm import DocumentVersion, SourceDocument

    with session_scope() as db:
        project = db.get(Project, project_id)
        assert project is not None
        project.domains = domains
        if blocks is not None:
            for v in db.scalars(
                select(DocumentVersion).join(SourceDocument).where(SourceDocument.project_id == project_id)
            ):
                v.normalized = {"blocks": blocks, "metadata": {}}


def _prompt(provider) -> tuple[str, str]:  # type: ignore[no-untyped-def]
    msgs = provider.calls[-1].messages
    return msgs[0].content, msgs[-1].content


def test_ba_extraction_gets_equities_reference(mock_env, doc_version) -> None:  # noqa: F811  # type: ignore[no-untyped-def]
    provider, models = mock_env
    project_id, _ = doc_version
    _set_project(project_id, ["equities"], EQUITIES_BLOCKS)
    provider.script(_valid_output())
    out, strategy, *_ = _run(models, *doc_version)
    assert strategy == "llm" and out["requirements"][0]["key"] == "FR-001"
    system, user = _prompt(provider)
    assert "<domain_reference>" in user and "Time in force" in user and "Settlement cycle" in user
    assert "[US, from 2024-05-28]" in user
    assert "never quote or cite it" in " ".join(system.split())


def test_ba_extraction_without_domains_is_unchanged(mock_env, doc_version) -> None:  # noqa: F811  # type: ignore[no-untyped-def]
    provider, models = mock_env
    _set_project(doc_version[0], [], EQUITIES_BLOCKS)
    provider.script(_valid_output())
    _run(models, *doc_version)
    system, user = _prompt(provider)
    assert "domain_reference" not in user and "domain_reference" not in system


def test_reference_can_be_turned_off(mock_env, doc_version, monkeypatch) -> None:  # noqa: F811  # type: ignore[no-untyped-def]
    provider, models = mock_env
    monkeypatch.setattr(get_settings(), "knowledge_domain_reference_chars", 0)
    _set_project(doc_version[0], ["equities"], EQUITIES_BLOCKS)
    provider.script(_valid_output())
    _run(models, *doc_version)
    assert "domain_reference" not in _prompt(provider)[1]


# ---------------------------------------------------------------- TrustGraph


@pytest.fixture
def tg(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[FakeTrustGraph, TrustGraphClient]]:
    monkeypatch.setattr(get_settings(), "knowledge_backend", "trustgraph")
    monkeypatch.setattr(get_settings(), "knowledge_batch_triples", 500)
    monkeypatch.setattr(trustgraph.time, "sleep", lambda s: None)
    trustgraph.reset_breakers()
    _clear_domain_state()
    fake = FakeTrustGraph()
    monkeypatch.setattr(trustgraph, "connect", fake.connect)
    c = TrustGraphClient(get_settings(), transport=httpx.MockTransport(fake))
    yield fake, c
    c.close()
    trustgraph.reset_breakers()
    _clear_domain_state()


def _clear_domain_state() -> None:
    """Domain sync state is global (one row per pack), so tests must not see each other's."""
    with session_scope() as db:
        db.execute(delete(KnowledgeDomainState))


def test_project_sync_also_pushes_its_domain_pack_once(tg, client: TestClient) -> None:  # type: ignore[no-untyped-def]
    fake, c = tg
    pid = uuid.UUID(_project(client, domains=["equities"])["id"])
    first = service.sync_project(pid, client=c)
    assert first["status"] == "synced" and first["domains"] == {"equities": "synced"}
    with session_scope() as db:
        st = db.get(KnowledgeDomainState, "equities")
        assert st is not None and st.status == "synced" and st.pack_version == "1.0.0"
        coll = st.active_collection
    assert coll and coll.startswith("orqivon-domain-equities-") and fake.triples(coll) == st.triple_count
    # a second project using the same pack shares the collection: nothing is re-pushed
    other = uuid.UUID(_project(client, name="Algo desk", domains=["equities"])["id"])
    puts = fake.calls.count("import triples")
    assert service.sync_project(other, client=c)["domains"] == {"equities": "unchanged"}
    assert fake.calls.count("import triples") == puts + 1  # only the new project's own graph


def test_enabling_a_domain_queues_a_sync(tg, client: TestClient) -> None:  # type: ignore[no-untyped-def]
    p = _project(client)
    r = client.patch(
        f"/api/v1/projects/{p['id']}",
        json={"expected_version": p["version"], "domains": ["equities"]},
        headers=H("owner"),
    )
    assert r.status_code == 200
    with session_scope() as db:
        jobs = db.scalars(
            select(WorkflowJob).where(
                WorkflowJob.kind == "knowledge.sync", WorkflowJob.payload["project_id"].astext == p["id"]
            )
        ).all()
    assert jobs


def test_domain_ask(tg, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    _fake, c = tg
    pid = uuid.UUID(_project(client, domains=["equities"])["id"])
    bare = uuid.UUID(_project(client, name="No domains")["id"])
    with session_scope() as db, pytest.raises(ValidationFailed, match="not been synced"):
        service.domain_ask(db, pid, "What is T+1?", client=c)
    service.sync_domain("equities", client=c)
    with session_scope() as db:
        out = service.domain_ask(db, pid, "What is T+1?", client=c)
        assert out["domain"] == "equities" and out["answer"].startswith(
            "answer from orqivon-domain-equities-"
        )
        with pytest.raises(ValidationFailed, match="uses no domain packs"):
            service.domain_ask(db, bare, "What is T+1?", client=c)
        with pytest.raises(ValidationFailed, match="does not use"):
            service.domain_ask(db, pid, "q", domain="payments", client=c)
    monkeypatch.setattr(get_settings(), "knowledge_trustgraph_model_privacy", "external")
    with session_scope() as db, pytest.raises(PolicyViolation):
        service.domain_ask(db, pid, "What is T+1?", client=c)


def test_domain_ask_api_is_audited(tg, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    _fake, c = tg
    pid = _project(client, domains=["equities"])["id"]
    service.sync_domain("equities", client=c)
    monkeypatch.setattr(service, "TrustGraphClient", lambda settings=None: c)
    monkeypatch.setattr(c, "close", lambda: None)
    r = client.post(
        f"/api/v1/projects/{pid}/knowledge/domain-ask", json={"question": "Explain IOC"}, headers=H("owner")
    )
    assert r.status_code == 200, r.text
    log = client.get(f"/api/v1/projects/{pid}/audit", headers=H("owner"))
    assert log.status_code == 200 and "knowledge.domain_asked" in json.dumps(log.json())
