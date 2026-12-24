"""The knowledge graph against a real TrustGraph (scripts/trustgraph-test.sh). Skipped without one."""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agentic_sdlc.core.settings import Settings, get_settings
from agentic_sdlc.knowledge import service
from agentic_sdlc.knowledge.ontology import vocabulary
from agentic_sdlc.knowledge.trustgraph import TrustGraphClient, TrustGraphError, reset_breakers
from tests.conftest import H
from tests.integration.test_documents_requirements import upload_sample_brd

URL = os.environ.get("TRUSTGRAPH_LIVE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TRUSTGRAPH_LIVE_URL is not set")


@pytest.fixture(autouse=True)
def live(monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    s = get_settings()
    monkeypatch.setattr(s, "knowledge_backend", "trustgraph")
    monkeypatch.setattr(s, "knowledge_trustgraph_url", URL)
    monkeypatch.setattr(s, "knowledge_timeout_s", 300.0)
    reset_breakers()
    yield s
    reset_breakers()


def eventually(check: Callable[[], Any], seconds: float) -> Any:
    end = time.monotonic() + seconds
    while True:
        try:
            result = check()
            if result:
                return result
            seen: Any = result
        except TrustGraphError as exc:
            seen = exc
            reset_breakers()
        if time.monotonic() > end:
            raise AssertionError(f"not within {seconds:.0f} s; last seen: {seen}")
        time.sleep(5)


def test_a_project_graph_is_stored_queried_replaced_and_removed(client: TestClient, project: dict) -> None:
    pid = uuid.UUID(project["id"])
    with TrustGraphClient() as tg:
        # A cold start takes minutes: Cassandra, the queue, then the default flow.
        assert eventually(lambda: tg.health()["status"] == "ok", 900)
        (vector,) = eventually(lambda: tg.embeddings(["settlement cycle"]), 900)
        assert len(vector) > 10

        upload_sample_brd(client, str(pid))
        first = service.sync_project(pid)
        assert first["status"] == "synced", first
        assert service.sync_project(pid)["status"] == "unchanged"

        requirement = vocabulary().term("Requirement")
        query = f"SELECT ?s WHERE {{ ?s a <{requirement}> }}"
        rows = eventually(lambda: tg.sparql(query, first["collection"]).get("bindings"), 180)
        assert len(rows) >= 3, rows

        answer = eventually(lambda: service_ask(pid), 600)
        assert isinstance(answer, str) and answer.strip()

        r = client.patch(
            f"/api/v1/projects/{pid}",
            json={
                "expected_version": client.get(f"/api/v1/projects/{pid}", headers=H("owner")).json()[
                    "version"
                ],
                "name": "Renamed for the live test",
            },
            headers=H("owner"),
        )
        assert r.status_code == 200, r.text
        second = service.sync_project(pid, force=True)
        assert second["status"] == "synced"

        with service.session_scope() as db:
            state = service._state(db, pid)
            service.remove_project_graph(state, client=tg)
        collections = tg._post("collection-management", {"operation": "list-collections", "limit": 1000})
        names = {c.get("collection") for c in collections.get("collections") or []}
        assert second["collection"] not in names


def service_ask(pid: uuid.UUID) -> str:
    from agentic_sdlc.core.db import SessionLocal

    with SessionLocal() as db:
        return str(service.ask(db, pid, "Which requirement limits the length of task titles?")["answer"])
