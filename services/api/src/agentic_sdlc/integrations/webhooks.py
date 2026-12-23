"""Signed event webhooks: the operator's own systems hear about workflow events.

Declared by the operator beside the work-tool connections (`webhooks:` in INTEGRATIONS_FILE, or the
WEBHOOKS JSON list), never by project users:

    webhooks:
      - name: delivery-metrics
        url: https://hooks.acme.internal/orqivon
        secret_env: ORQIVON_WEBHOOK_SECRET
        events: ["run.*", "approval.*", "release.*"]     # or ["*"]
        projects: [PAY]                                  # project keys; leave out for all

An event is queued in the transaction that records it, so one that is rolled back is never sent, and is
posted with retries over about an hour. Delivery is at least once: receivers use the event id to ignore
repeats. Every request is signed (see `sign`).
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import re
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentic_sdlc.core.secrets import get_secret
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.integrations.worktools import IntegrationError, _insecure_ok
from agentic_sdlc.orm import Project, WorkflowEvent

ATTEMPTS = 12


class Webhook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    url: str
    secret_env: str
    events: list[str] = Field(default_factory=lambda: ["*"], min_length=1)
    projects: list[str] | None = None
    timeout_s: float = Field(default=10.0, gt=0, le=60)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", v):
            raise ValueError("name: lowercase letters, digits, - and _")
        return v

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        if not urlsplit(v).hostname or not (v.startswith("https://") or _insecure_ok(v)):
            raise ValueError("url must use https")
        return v

    def wants(self, event_type: str, project_key: str) -> bool:
        return (self.projects is None or project_key in self.projects) and any(
            fnmatch.fnmatchcase(event_type, pattern) for pattern in self.events
        )


@lru_cache(maxsize=1)
def load_webhooks() -> dict[str, Webhook]:
    s = get_settings()
    raw: list[dict[str, Any]] = []
    if s.integrations_file:
        raw += (yaml.safe_load(Path(s.integrations_file).read_text()) or {}).get("webhooks", [])
    if s.webhooks:
        raw += json.loads(s.webhooks)
    hooks = [Webhook.model_validate(w) for w in raw]
    if len({h.name for h in hooks}) != len(hooks):
        raise ValueError("duplicate webhook name")
    return {h.name: h for h in hooks}


def sign(secret: str, timestamp: int, body: bytes) -> str:
    """`t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<body>">`. The time lets a receiver refuse old
    requests that someone recorded and sends again."""
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def maybe_enqueue(db: Session, ev: WorkflowEvent) -> None:
    """Called by events.emit for every event; free when no webhook is declared."""
    hooks = load_webhooks()
    if not hooks:
        return
    project = db.get(Project, ev.project_id)
    if project is None:
        return
    from agentic_sdlc.workflows import jobs

    for hook in hooks.values():
        if hook.wants(ev.type, project.key):
            jobs.enqueue(
                db,
                kind="webhook.deliver",
                dedup_key=f"webhook:{ev.event_id}:{hook.name}",
                payload={"event_id": str(ev.event_id), "webhook": hook.name},
                max_attempts=ATTEMPTS,
            )


def body_of(ev: WorkflowEvent, project: Project) -> dict[str, Any]:
    return {
        "id": str(ev.event_id),
        "type": ev.type,
        "created_at": ev.ts.isoformat(),
        "project": {"id": str(project.id), "key": project.key, "name": project.name},
        "run_id": str(ev.run_id) if ev.run_id else None,
        "data": ev.payload or {},
    }


def deliver(db: Session, event_id: str, name: str) -> None:
    hook = load_webhooks().get(name)
    ev = db.scalar(select(WorkflowEvent).where(WorkflowEvent.event_id == uuid.UUID(event_id)))
    project = db.get(Project, ev.project_id) if ev else None
    if hook is None or ev is None or project is None:
        return  # the webhook, event or project was removed since
    secret = get_secret(hook.secret_env)
    if not secret:
        raise IntegrationError(f"webhook {name}: {hook.secret_env} is not set", retryable=True)
    body = json.dumps(body_of(ev, project), separators=(",", ":"), ensure_ascii=False).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "ORQIVON-Webhooks",
        "X-ORQIVON-Event": ev.type,
        "X-ORQIVON-Delivery": str(ev.event_id),
        "X-ORQIVON-Signature": sign(secret, int(time.time()), body),
    }
    try:
        with httpx.Client(timeout=hook.timeout_s, follow_redirects=False) as client:
            r = client.post(hook.url, content=body, headers=headers)
    except httpx.HTTPError as exc:
        raise IntegrationError(f"webhook {name}: {type(exc).__name__}") from None
    if r.status_code >= 300:
        # Retried whatever the code: receivers answer 404 or 401 while they are being deployed.
        raise IntegrationError(f"webhook {name}: HTTP {r.status_code}", status=r.status_code)
