"""TrustGraph client: wire format, retries, error classes, circuit breaker, auth."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from agentic_sdlc.core.settings import Settings
from agentic_sdlc.knowledge import trustgraph
from agentic_sdlc.knowledge.trustgraph import TrustGraphClient, TrustGraphError


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    trustgraph.reset_breakers()
    monkeypatch.setattr(trustgraph.time, "sleep", lambda s: None)
    yield
    trustgraph.reset_breakers()


def _client(handler: Callable[[httpx.Request], httpx.Response], **kw: Any) -> TrustGraphClient:
    values: dict[str, Any] = {
        "knowledge_backend": "trustgraph",
        "knowledge_trustgraph_url": "http://trustgraph:8088",
        "knowledge_trustgraph_workspace": "acme",
        "knowledge_trustgraph_flow": "orq-flow",
    }
    settings = Settings(**(values | kw))
    return TrustGraphClient(settings, transport=httpx.MockTransport(handler))


def test_bulk_import_uses_the_3x_wire_format(monkeypatch: pytest.MonkeyPatch) -> None:
    from websockets.sync.server import serve

    monkeypatch.setenv("TRUSTGRAPH_TOKEN", "s3cret&")
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(ws: Any) -> None:
        for message in ws:
            seen.append((ws.request.path, json.loads(message)))

    triple = {"s": {"t": "i", "i": "urn:a"}, "p": {"t": "i", "i": "urn:p"}, "o": {"t": "l", "v": "x"}}
    with serve(handler, "127.0.0.1", 0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.socket.getsockname()[1]
        c = _client(lambda _: httpx.Response(200), knowledge_trustgraph_url=f"http://127.0.0.1:{port}")
        c.import_triples("coll", [triple] * 3, batch=2)
        c.import_embeddings("coll", [{"entity": {"t": "i", "i": "urn:a"}, "vector": [0.1]}])
        server.shutdown()
    address, first = seen[0]
    assert address == "/api/v1/flow/orq-flow/import/triples?workspace=acme&token=s3cret%26"
    assert first == {"metadata": {"id": "coll", "root": "", "collection": "coll"}, "triples": [triple] * 2}
    assert [len(m.get("triples", [])) for _, m in seen] == [2, 1, 0]
    assert seen[2][0].startswith("/api/v1/flow/orq-flow/import/graph-embeddings?")
    assert seen[2][1]["entities"][0]["vector"] == [0.1]


def test_import_errors_never_show_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUSTGRAPH_TOKEN", "s3cret")
    c = _client(lambda _: httpx.Response(200), knowledge_trustgraph_url="http://127.0.0.1:1")
    with pytest.raises(TrustGraphError) as exc:
        c.import_triples("coll", [{}], batch=1)
    assert exc.value.retryable and "s3cret" not in str(exc.value) and exc.value.__cause__ is None


def test_flow_services_and_responses() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if req.url.path.endswith("/service/graph-rag"):
            assert body["collection"] == "c1" and body["query"] == "why?"
            return httpx.Response(200, json={"response": "because", "end-of-stream": True})
        if req.url.path.endswith("/service/embeddings"):
            return httpx.Response(200, json={"vectors": [[[1.0, 2.0]] for _ in body["texts"]]})
        raise AssertionError(req.url.path)

    c = _client(handler)
    assert c.graph_rag("why?", "c1") == "because"
    assert c.embeddings(["a", "b"]) == [[1.0, 2.0], [1.0, 2.0]]


def test_transient_failures_are_retried_then_succeed() -> None:
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("refused")
        if calls["n"] == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={"response": "ok"})

    assert _client(handler).graph_rag("q", "c") == "ok"
    assert calls["n"] == 3


def test_client_errors_and_application_errors_are_not_retried() -> None:
    calls = {"n": 0}

    def bad_request(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={})

    with pytest.raises(TrustGraphError) as exc:
        _client(bad_request).graph_rag("q", "c")
    assert exc.value.retryable is False and calls["n"] == 1

    def app_error(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"type": "x", "message": "no such flow"}})

    with pytest.raises(TrustGraphError, match="no such flow") as exc:
        _client(app_error).graph_rag("q", "c")
    assert exc.value.retryable is False


def test_breaker_opens_after_repeated_failures_and_probes_after_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = {"t": 1000.0}
    monkeypatch.setattr(trustgraph.time, "monotonic", lambda: now["t"])
    calls = {"n": 0, "healthy": False}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"response": "ok"}) if calls["healthy"] else httpx.Response(502)

    c = _client(
        handler, knowledge_max_retries=0, knowledge_breaker_threshold=2, knowledge_breaker_cooldown_s=30
    )
    for _ in range(2):
        with pytest.raises(TrustGraphError):
            c.graph_rag("q", "c")
    assert c.breaker.state == "open"
    with pytest.raises(TrustGraphError, match="circuit open"):
        c.graph_rag("q", "c")
    assert calls["n"] == 2  # failed fast, no request sent
    now["t"] += 31
    calls["healthy"] = True
    assert c.graph_rag("q", "c") == "ok"
    assert c.breaker.state == "closed"


def test_cleanup_ignores_missing_collections_but_not_outages() -> None:
    def missing(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"message": "collection not found"}})

    _client(missing).delete_collection("gone")  # no exception

    def down(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with pytest.raises(TrustGraphError):
        _client(down, knowledge_max_retries=0).delete_collection("x")


def test_production_requires_https_unless_listed_host() -> None:
    base = dict(
        app_env="production", dev_seed_users=False, public_base_url="https://a", web_base_url="https://b"
    )
    Settings(**base, knowledge_backend="trustgraph", knowledge_trustgraph_url="http://trustgraph:8088")
    Settings(**base, knowledge_backend="trustgraph", knowledge_trustgraph_url="https://tg.example.com")
    with pytest.raises(ValueError, match="https"):
        Settings(**base, knowledge_backend="trustgraph", knowledge_trustgraph_url="http://tg.example.com")
    with pytest.raises(ValueError, match="http"):
        Settings(knowledge_backend="trustgraph", knowledge_trustgraph_url="ftp://x")
