"""Refuse oversized requests before they are read into memory, on every route, signed in or not."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from agentic_sdlc.core.settings import get_settings

Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

OVERHEAD = 1024 * 1024  # form fields and multipart framing around an upload


class _TooLarge(Exception):
    pass


class BodyLimitMiddleware:
    def __init__(self, app: Callable[[Any, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: MutableMapping[str, Any], receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = get_settings().max_upload_bytes + OVERHEAD
        declared = dict(scope["headers"]).get(b"content-length", b"")
        seen = 0
        started = exceeded = False

        async def counted() -> Message:
            nonlocal seen, exceeded
            message = await receive()
            seen += len(message.get("body", b"") or b"")
            if seen > limit:
                exceeded = True
                raise _TooLarge
            return message

        async def watched(message: Message) -> None:
            nonlocal started
            if exceeded and not started:
                return  # frameworks turn a failed read into an answer of their own
            started = True
            await send(message)

        try:
            if declared.isdigit() and int(declared) > limit:
                raise _TooLarge
            await self.app(scope, counted, watched)
            if exceeded and not started:
                raise _TooLarge
        except _TooLarge:
            if started:
                raise
            error = {"code": "payload_too_large", "message": "the request is too large", "details": {}}
            body = json.dumps({"error": {**error, "correlation_id": None}}).encode()
            headers = [(b"content-type", b"application/json"), (b"connection", b"close")]
            await send({"type": "http.response.start", "status": 413, "headers": headers})
            await send({"type": "http.response.body", "body": body})
