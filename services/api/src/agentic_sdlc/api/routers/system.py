from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select, text

from agentic_sdlc import __version__
from agentic_sdlc.api.deps import DB, CurrentPrincipal
from agentic_sdlc.api.schemas import DevUser, MeOut, SystemInfo
from agentic_sdlc.auth.custom import BUILT_IN_GATES, gate_rule
from agentic_sdlc.auth.policy import permissions_for, scope_allows
from agentic_sdlc.auth.service import Principal
from agentic_sdlc.core.errors import Forbidden
from agentic_sdlc.core.secrets import get_secret
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.orm import Membership
from agentic_sdlc.seed import DEV_USERS

router = APIRouter(tags=["system"])

_ROLE_HINTS = {
    "dev_admin": "global admin (no approval authority)",
    "dev_owner": "project owner of projects they create",
    "dev_engineer": "engineer when added to a project",
    "dev_reviewer": "reviewer when added to a project",
    "dev_qa": "qa when added to a project",
    "dev_approver": "release approver when added to a project",
    "dev_auditor": "auditor when added to a project",
}


@router.get("/health")
def health(db: DB) -> dict[str, str]:
    db.execute(text("select 1"))
    return {"status": "ok"}


@router.get("/ready")
def ready(db: DB) -> Any:
    """Readiness for load balancers and Kubernetes: database reachable, schema at the code's head,
    data directory writable. Workers are reported but do not gate API readiness."""
    from fastapi.responses import JSONResponse

    from agentic_sdlc.workflows.worker import live_workers

    checks: dict[str, Any] = {}
    try:
        db.execute(text("select 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"unreachable: {type(exc).__name__}"
    checks["schema"] = _schema_state(db) if checks["database"] == "ok" else "unknown"
    try:
        probe = get_settings().data_dir / ".ready-probe"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok")
        probe.unlink()
        checks["data_dir"] = "ok"
    except OSError as exc:
        checks["data_dir"] = f"not writable: {exc.strerror}"
    checks["storage"] = _storage_state()
    workers = live_workers(db) if checks["database"] == "ok" else []
    checks["workers"] = len(workers)
    ok = all(checks[k] == "ok" for k in ("database", "schema", "data_dir"))
    return JSONResponse(
        {"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503
    )


_storage_seen: tuple[float, str] = (0.0, "")


def _storage_state() -> str:
    """Whether object storage answers. Reported, not required: an outage there should not take every
    API pod out of service. Asked at most once a minute."""
    global _storage_seen
    import time

    from agentic_sdlc.core.storage import get_storage

    if time.monotonic() - _storage_seen[0] > 60 or not _storage_seen[1]:
        try:
            get_storage().exists("0" * 64)
            state = "ok"
        except Exception as exc:
            state = f"unreachable: {type(exc).__name__}"
        _storage_seen = (time.monotonic(), state)
    return _storage_seen[1]


def _schema_state(db: Any) -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    location = get_settings().migrations_dir
    if not location.is_dir():
        return f"cannot verify: migrations not found at {location} (set MIGRATIONS_DIR)"
    cfg = Config()
    cfg.set_main_option("script_location", str(location))
    heads = set(ScriptDirectory.from_config(cfg).get_heads())
    try:
        current = {r[0] for r in db.execute(text("select version_num from alembic_version"))}
    except Exception:
        return "not migrated"
    return "ok" if current == heads else f"at {sorted(current)}, code expects {sorted(heads)}: run migrations"


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics(
    db: DB,
    authorization: Annotated[str | None, Header()] = None,
    x_forwarded_for: Annotated[str | None, Header()] = None,
) -> Any:
    """Prometheus exposition. Requires `Authorization: Bearer $METRICS_TOKEN` when that is set."""
    import hmac

    from agentic_sdlc.core import metrics
    from agentic_sdlc.core.errors import NotFound, Unauthorized

    expected = get_secret(get_settings().metrics_token_env)
    if expected:
        given = (authorization or "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), expected.encode()):
            raise Unauthorized("metrics token required")
    elif get_settings().app_env == "production" and x_forwarded_for:
        # Without a token only a scraper that reaches the pod directly may read spending and activity.
        raise NotFound("set METRICS_TOKEN to read metrics through the ingress")
    return PlainTextResponse(metrics.render(db), media_type="text/plain; version=0.0.4")


@router.get("/system/workers")
def workers(db: DB, principal: CurrentPrincipal) -> list[dict[str, Any]]:
    """Live worker processes (heartbeat within 90 s) and their sandbox status. Administrators only."""
    from agentic_sdlc.workflows.worker import live_workers

    if not principal.is_admin:
        raise Forbidden("administrators only")
    return [
        {
            "worker_id": w.worker_id,
            "hostname": w.hostname,
            "version": w.version,
            "started_at": w.started_at.isoformat(),
            "seen_at": w.seen_at.isoformat(),
            "jobs_done": w.jobs_done,
            "sandbox": w.sandbox,
        }
        for w in live_workers(db)
    ]


@router.get("/audit/export", response_class=PlainTextResponse)
def export_audit(
    db: DB,
    principal: CurrentPrincipal,
    after: Annotated[int, Query(ge=0, description="Return events with a greater id")] = 0,
    limit: Annotated[int, Query(ge=1, le=10_000)] = 1000,
    project_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> PlainTextResponse:
    """The workspace's audit trail as JSON Lines, oldest first. Administrators only.

    To follow the trail, pass the `X-Next-After` response header as `after` in the next call.
    """
    from agentic_sdlc.audit import export

    if not principal.is_admin:
        raise Forbidden("administrators only")
    rows = export.export_page(db, after=after, limit=limit, project_id=project_id, since=since, until=until)
    return PlainTextResponse(
        export.to_jsonl(rows),
        media_type="application/x-ndjson",
        headers={"X-Next-After": str(rows[-1]["id"] if rows else after)},
    )


def _model_configured() -> bool:
    """Some non-mock model sits on a configured endpoint the privacy policy lets skills use."""
    from agentic_sdlc.models.registry import get_registry

    reg = get_registry()
    allow_external = get_settings().model_privacy_policy == "any"
    for e in reg.entries.values():
        ep = reg.endpoints.get(e.endpoint)
        if e.is_mock or ep is None or not ep.is_configured():
            continue
        if e.privacy != "external" or allow_external:
            return True
    return False


@router.get("/system/info", response_model=SystemInfo)
def info() -> SystemInfo:
    s = get_settings()
    return SystemInfo(
        version=__version__,
        app_env=s.app_env,
        auth_mode=s.auth_mode,
        dev_login_enabled=s.app_env in ("development", "test") and s.dev_seed_users,
        sandbox_backend=s.sandbox_backend,
        model_inference="configured" if _model_configured() else "unavailable",
        production_deploy_enabled=s.production_deploy_enabled,
    )


@router.get("/system/dev-users", response_model=list[DevUser])
def dev_users() -> list[DevUser]:
    """Development-only convenience for the sign-in screen. Returns 404 outside dev/test."""
    s = get_settings()
    if s.app_env not in ("development", "test") or not s.dev_seed_users:
        from agentic_sdlc.core.errors import NotFound

        raise NotFound("not available")
    return [
        DevUser(email=e, display_name=n, token=t, roles_hint=_ROLE_HINTS[t]) for e, n, _admin, t in DEV_USERS
    ]


def _permissions(principal: Principal, roles: set[str]) -> list[str]:
    allowed = {
        p for p in permissions_for(roles, is_admin=principal.is_admin) if scope_allows(principal.scope, p)
    }
    if principal.scope == "full":
        allowed |= {f"approve.{gate}" for gate in BUILT_IN_GATES if roles & set(gate_rule(gate).roles)}
    return sorted(allowed)


@router.get("/me", response_model=MeOut)
def me(db: DB, principal: CurrentPrincipal) -> MeOut:
    roles: dict[str, list[str]] = defaultdict(list)
    for m in db.scalars(select(Membership).where(Membership.user_id == principal.user_id)):
        if principal.only_project in (None, m.project_id):
            roles[str(m.project_id)].append(m.role)
    return MeOut(
        id=principal.user_id,
        email=principal.email,
        display_name=principal.display_name,
        is_admin=principal.is_admin,
        project_roles=dict(roles),
        project_permissions={pid: _permissions(principal, set(held)) for pid, held in roles.items()},
    )
