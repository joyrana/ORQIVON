"""Client for TrustGraph's REST gateway (`/api/v1`), written against trustgraph-base 3.1.

Resilience, because TrustGraph is an optional sibling service and must never stall delivery:
- every call has a timeout;
- transport errors, 429 and 5xx are retried with capped exponential backoff and jitter;
- other 4xx and application errors (`{"error": ...}` in a 200 body) are not retried;
- a per-endpoint circuit breaker fails fast after repeated failures and probes again after a
  cooldown, so a down TrustGraph costs one quick error rather than a timeout per call.

Wire format notes (3.x): RDF terms are `{"t": "i", "i": iri}` / `{"t": "l", "v": value, "dt": ...}`;
knowledge cores are stored with `put-kg-core` and made queryable in a flow with `load-kg-core`.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from agentic_sdlc.core.secrets import get_secret
from agentic_sdlc.core.settings import Settings, get_settings

logger = logging.getLogger("agentic_sdlc.knowledge.trustgraph")

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class TrustGraphError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class _Breaker:
    threshold: int
    cooldown_s: float
    failures: int = 0
    opened_at: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def before(self) -> None:
        with self.lock:
            if self.opened_at is None:
                return
            if time.monotonic() - self.opened_at < self.cooldown_s:
                raise TrustGraphError("TrustGraph circuit open after repeated failures", retryable=True)
            # half-open: let this call through as a probe

    def success(self) -> None:
        with self.lock:
            self.failures = 0
            self.opened_at = None

    def failure(self) -> None:
        with self.lock:
            self.failures += 1
            if self.failures >= self.threshold:
                self.opened_at = time.monotonic()

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "open" if time.monotonic() - self.opened_at < self.cooldown_s else "half_open"


_breakers: dict[str, _Breaker] = {}
_breakers_lock = threading.Lock()


def _breaker(settings: Settings) -> _Breaker:
    key = settings.knowledge_trustgraph_url
    with _breakers_lock:
        b = _breakers.get(key)
        if b is None:
            b = _breakers[key] = _Breaker(
                settings.knowledge_breaker_threshold, settings.knowledge_breaker_cooldown_s
            )
        return b


def reset_breakers() -> None:
    with _breakers_lock:
        _breakers.clear()


class TrustGraphClient:
    def __init__(
        self, settings: Settings | None = None, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.settings = settings or get_settings()
        s = self.settings
        token = get_secret(s.knowledge_trustgraph_token_env) or None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(
            base_url=s.knowledge_trustgraph_url.rstrip("/") + "/api/v1/",
            headers=headers,
            timeout=httpx.Timeout(s.knowledge_timeout_s, connect=min(10.0, s.knowledge_timeout_s)),
            transport=transport,
            follow_redirects=False,
        )
        self.workspace = s.knowledge_trustgraph_workspace
        self.flow = s.knowledge_trustgraph_flow
        self.breaker = _breaker(s)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> TrustGraphClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ transport

    def _post(self, path: str, body: dict[str, Any], *, retries: int | None = None) -> dict[str, Any]:
        body = {"workspace": self.workspace, **body}
        attempts = 1 + (self.settings.knowledge_max_retries if retries is None else retries)
        last: TrustGraphError | None = None
        for attempt in range(attempts):
            self.breaker.before()
            try:
                resp = self._http.post(path, json=body)
            except httpx.TransportError as exc:
                last = TrustGraphError(f"TrustGraph unreachable: {type(exc).__name__}", retryable=True)
            else:
                if resp.status_code in RETRYABLE_STATUS:
                    last = TrustGraphError(f"TrustGraph returned HTTP {resp.status_code}", retryable=True)
                elif resp.status_code != 200:
                    self.breaker.success()  # the service answered; the request was wrong
                    raise TrustGraphError(
                        f"TrustGraph returned HTTP {resp.status_code} for {path}", retryable=False
                    )
                else:
                    self.breaker.success()
                    try:
                        data = resp.json()
                    except ValueError:
                        raise TrustGraphError(
                            f"TrustGraph sent a non-JSON response for {path}", retryable=False
                        ) from None
                    err = data.get("error") if isinstance(data, dict) else None
                    if err:
                        msg = err.get("message", err) if isinstance(err, dict) else err
                        raise TrustGraphError(f"TrustGraph {path}: {str(msg)[:500]}", retryable=False)
                    return data if isinstance(data, dict) else {"response": data}
            self.breaker.failure()
            if attempt + 1 < attempts:
                time.sleep(min(8.0, 0.5 * 2**attempt) * (0.5 + random.random()))  # noqa: S311 - jitter
        assert last is not None
        raise last

    def _service(self, service: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._post(f"flow/{self.flow}/service/{service}", body)

    def _cleanup(self, path: str, body: dict[str, Any]) -> None:
        """Best-effort operations (unload/delete): a missing core or collection is fine."""
        try:
            self._post(path, body, retries=1)
        except TrustGraphError as exc:
            if exc.retryable:
                raise
            logger.info("trustgraph cleanup ignored: %s", exc)

    # ------------------------------------------------------------------ API

    def health(self) -> dict[str, Any]:
        data = self._post("collection-management", {"operation": "list-collections", "limit": 1}, retries=0)
        return {"status": "ok", "breaker": self.breaker.state, "collections_listed": "collections" in data}

    def ensure_collection(self, collection: str, *, name: str, description: str, tags: Sequence[str]) -> None:
        self._post(
            "collection-management",
            {
                "operation": "update-collection",
                "collection": collection,
                "name": name,
                "description": description,
                "tags": list(tags),
            },
        )

    def delete_collection(self, collection: str) -> None:
        self._cleanup("collection-management", {"operation": "delete-collection", "collection": collection})

    def put_core(
        self,
        core_id: str,
        collection: str,
        triples: list[dict[str, Any]],
        embeddings: list[dict[str, Any]] | None = None,
    ) -> None:
        body: dict[str, Any] = {
            "operation": "put-kg-core",
            "id": core_id,
            "triples": {
                "metadata": {"id": core_id, "root": "", "collection": collection},
                "triples": triples,
            },
        }
        if embeddings:
            body["graph-embeddings"] = {
                "metadata": {"id": core_id, "root": "", "collection": collection},
                "entities": embeddings,
            }
        self._post("knowledge", body)

    def load_core(self, core_id: str, collection: str) -> None:
        self._post(
            "knowledge",
            {"operation": "load-kg-core", "id": core_id, "flow": self.flow, "collection": collection},
        )

    def unload_core(self, core_id: str) -> None:
        self._cleanup("knowledge", {"operation": "unload-kg-core", "id": core_id, "flow": self.flow})

    def delete_core(self, core_id: str) -> None:
        self._cleanup("knowledge", {"operation": "delete-kg-core", "id": core_id})

    def embeddings(self, texts: list[str]) -> list[list[float]]:
        data = self._service("embeddings", {"texts": texts})
        vectors = data.get("vectors") or []
        if len(vectors) != len(texts):
            raise TrustGraphError(
                "TrustGraph embeddings returned a different number of vectors", retryable=False
            )
        # 3.x returns one list of vectors per text; older builds return one vector per text.
        return [v[0] if v and isinstance(v[0], list) else v for v in vectors]

    def graph_rag(
        self, query: str, collection: str, *, entity_limit: int = 50, max_path_length: int = 2
    ) -> str:
        data = self._service(
            "graph-rag",
            {
                "query": query,
                "collection": collection,
                "entity-limit": entity_limit,
                "triple-limit": 30,
                "max-subgraph-size": 1000,
                "max-path-length": max_path_length,
                "streaming": False,
            },
        )
        return str(data.get("response") or "")

    def sparql(self, query: str, collection: str, *, limit: int = 1000) -> dict[str, Any]:
        return self._service("sparql-query", {"query": query, "collection": collection, "limit": limit})
