"""`Idempotency-Key` on POST requests: a repeated request returns the first one's answer.

A client that times out cannot tell whether its request worked. If it sends the same key again, the stored
response is returned and nothing is done twice. Keys belong to one user, last 24 hours, and are refused if
the request differs from the first.

Only definite outcomes are kept (2xx, and 4xx that depend on the request alone). After a server error the
key is free again.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable, MutableMapping
from datetime import timedelta
from typing import Any

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from agentic_sdlc.core.errors import DomainError
from agentic_sdlc.core.logging import correlation_id_var

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

KEY = re.compile(r"^[A-Za-z0-9_.:-]{8,128}$")
TTL = timedelta(hours=24)
# How long a request may hold its key without finishing before a retry may take over.
STUCK = timedelta(minutes=10)
MAX_RESPONSE = 1024 * 1024
# Answers that hold a secret are never stored.
SECRET_PATHS = ("/api/v1/me/tokens",)
REPLAYABLE_ERRORS = {400, 404, 409, 413, 415, 422}


class IdempotencyMiddleware:
    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = dict(scope.get("headers") or []) if scope["type"] == "http" else {}
        raw_key = headers.get(b"idempotency-key")
        path = scope.get("path", "")
        if raw_key is None or scope["method"] != "POST" or not path.startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return
        key = raw_key.decode("latin-1")
        if not KEY.match(key) or path in SECRET_PATHS:
            reason = (
                "this endpoint does not accept an Idempotency-Key"
                if path in SECRET_PATHS
                else "Idempotency-Key must be 8 to 128 letters, digits or . _ : -"
            )
            await _reply(send, 400, _error("invalid_idempotency_key", reason))
            return

        try:
            user_id = await run_in_threadpool(_user, headers.get(b"authorization"))
        except DomainError:
            await self.app(scope, receive, send)  # it will be refused with the usual answer
            return

        body = b""
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        content_type = headers.get(b"content-type", b"")
        if content_type.startswith(b"multipart/"):
            # The boundary is random, so the same upload sent again differs only there.
            boundary = content_type.partition(b"boundary=")[2].strip(b'"')
            hashed = body.replace(boundary, b"") if boundary else body
        else:
            hashed = body
        fingerprint = hashlib.sha256(
            b"\n".join([path.encode(), scope.get("query_string", b""), hashed])
        ).hexdigest()

        found = await run_in_threadpool(_claim, user_id, key, fingerprint)
        if found is not None:
            status, payload, replayed = found
            try:  # the app, which counts requests, is not reached
                await run_in_threadpool(_count_request, headers.get(b"authorization"))
            except DomainError as exc:
                status, payload, replayed = exc.status_code, _error(exc.code, exc.message), False
            await _reply(send, status, payload, replayed=replayed)
            return

        sent = False

        async def replay_receive() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        captured: dict[str, Any] = {"status": 0, "type": b"", "body": b"", "whole": True}

        async def capture(message: Message) -> None:
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
                captured["type"] = dict(message["headers"]).get(b"content-type", b"")
            elif message["type"] == "http.response.body":
                if len(captured["body"]) <= MAX_RESPONSE:
                    captured["body"] += message.get("body", b"")
                captured["whole"] = not message.get("more_body")
            await send(message)

        kept = False
        try:
            await self.app(scope, replay_receive, capture)
            status = captured["status"]
            definite = 200 <= status < 300 or status in REPLAYABLE_ERRORS
            is_json = captured["type"].startswith(b"application/json") or not captured["body"]
            if definite and is_json and captured["whole"] and len(captured["body"]) <= MAX_RESPONSE:
                await run_in_threadpool(_store, user_id, key, status, captured["body"].decode())
                kept = True
        finally:
            if not kept:
                await run_in_threadpool(_release, user_id, key)


def _error(code: str, message: str) -> str:
    return json.dumps(
        {
            "error": {
                "code": code,
                "message": message,
                "details": {},
                "correlation_id": correlation_id_var.get(),
            }
        }
    )


async def _reply(send: Send, status: int, body: str, *, replayed: bool = False) -> None:
    headers = [(b"content-type", b"application/json")]
    if replayed:
        headers.append((b"idempotent-replayed", b"true"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body.encode()})


def _user(authorization: bytes | None) -> str:
    """Who is asking. Also on a replay: a revoked token gets nothing."""
    from agentic_sdlc.auth.service import authenticate
    from agentic_sdlc.core.db import SessionLocal

    with SessionLocal() as db:
        principal = authenticate(db, authorization.decode("latin-1") if authorization else None)
        # A token limited to one project or scope must not read what a wider one was answered.
        limits = f"{principal.scope}:{principal.only_project or ''}"
        return f"{principal.user_id}:{limits}"


def _refused(status: int, code: str, message: str) -> tuple[int, str, bool]:
    return status, _error(code, message), False


def _count_request(authorization: bytes | None) -> None:
    from agentic_sdlc.api.deps import limiter
    from agentic_sdlc.auth.service import authenticate
    from agentic_sdlc.core.db import SessionLocal
    from agentic_sdlc.core.settings import get_settings

    with SessionLocal() as db:
        principal = authenticate(db, authorization.decode("latin-1") if authorization else None)
    limiter.check(str(principal.token_id or principal.user_id), get_settings().rate_limit_per_minute)


def _claim(owner: str, key: str, fingerprint: str) -> tuple[int, str, bool] | None:
    """None if the caller should go ahead; otherwise what to answer instead."""
    from agentic_sdlc.core.db import side_engine

    params = {"o": owner, "k": key, "f": fingerprint, "ttl": TTL, "stuck": STUCK}
    with side_engine().begin() as conn:
        claimed = conn.execute(
            text(
                "INSERT INTO idempotency_keys (owner, key, fingerprint, created_at) "
                "VALUES (:o, :k, :f, now()) ON CONFLICT (owner, key) DO UPDATE "
                "SET fingerprint = excluded.fingerprint, created_at = now(), status = NULL, body = NULL "
                "WHERE idempotency_keys.created_at < now() - :ttl "
                "OR (idempotency_keys.status IS NULL AND idempotency_keys.created_at < now() - :stuck) "
                "RETURNING key"
            ),
            params,
        ).first()
        if claimed:
            return None
        row = conn.execute(
            text("SELECT fingerprint, status, body FROM idempotency_keys WHERE owner = :o AND key = :k"),
            params,
        ).first()
    if row is None:
        return (
            409,
            _error("conflict", "the first request with this Idempotency-Key just failed; try again"),
            False,
        )
    if row.fingerprint != fingerprint:
        return (
            422,
            _error("idempotency_key_reused", "this Idempotency-Key was used for a different request"),
            False,
        )
    if row.status is None:
        return _refused(409, "conflict", "the first request with this Idempotency-Key is still running")
    return row.status, row.body, True


def _store(owner: str, key: str, status: int, body: str) -> None:
    from agentic_sdlc.core.db import side_engine

    with side_engine().begin() as conn:
        conn.execute(
            text("UPDATE idempotency_keys SET status = :s, body = :b WHERE owner = :o AND key = :k"),
            {"s": status, "b": body, "o": owner, "k": key},
        )


def _release(owner: str, key: str) -> None:
    from agentic_sdlc.core.db import side_engine

    with side_engine().begin() as conn:
        conn.execute(
            text("DELETE FROM idempotency_keys WHERE owner = :o AND key = :k AND status IS NULL"),
            {"o": owner, "k": key},
        )
