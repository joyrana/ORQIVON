"""Command line entry point: `agentic-sdlc <command>`."""

from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentic-sdlc")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="seed agent accounts and (in development) dev users")
    api = sub.add_parser("api", help="run the API server")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    api.add_argument("--reload", action="store_true", help="restart when source files change (development)")
    w = sub.add_parser("worker", help="run the workflow worker")
    w.add_argument("--once", action="store_true", help="process available jobs then exit")
    sub.add_parser("openapi", help="print the OpenAPI document")
    wh = sub.add_parser("worker-health", help="exit 0 if a worker on this host sent a heartbeat recently")
    wh.add_argument("--max-age", type=int, default=90)
    models = sub.add_parser("models", help="inspect and check the configured models")
    msub = models.add_subparsers(dest="models_cmd", required=True)
    msub.add_parser("list", help="list models, their endpoints and availability")
    chk = msub.add_parser("check", help="send a synthetic structured-output probe to each model")
    chk.add_argument("--model", help="check only this model_id")
    chk.add_argument("--timeout", type=float, default=60)
    bk = sub.add_parser("backup", help="write a consistent backup (database and data directory)")
    bk.add_argument("--out", default="backups", help="directory to write the backup file into")
    vf = sub.add_parser("verify-backup", help="check a backup's checksums and contents")
    vf.add_argument("archive")
    rs = sub.add_parser("restore", help="restore a backup into this installation")
    rs.add_argument("archive")
    rs.add_argument("--force", action="store_true", help="replace a non-empty database and data directory")
    rd = sub.add_parser("restore-drill", help="prove that the newest backup can be restored")
    rd.add_argument("path", help="a directory of backups, or one backup")
    rd.add_argument(
        "--database-url-env",
        default="RESTORE_DRILL_DATABASE_URL",
        metavar="NAME",
        help="variable holding the URL of an empty scratch database (never the live one)",
    )
    rd.add_argument("--max-age-hours", type=float, help="fail if the backup is older than this")
    sub.add_parser("maintenance", help="apply retention now (workers do this daily)")
    xu = sub.add_parser("export-user", help="print everything held about a person (JSON)")
    xu.add_argument("user", help="email or user id")
    eu = sub.add_parser("erase-user", help="permanently remove a person's identity")
    eu.add_argument("user", help="email or user id")
    eu.add_argument("--yes", action="store_true", help="confirm: this cannot be undone")
    ax = sub.add_parser("audit-export", help="print the audit trail as JSON Lines")
    ax.add_argument("--after", type=int, default=0, help="only events with a greater id")
    av = sub.add_parser("audit-verify", help="check that no sealed audit event was changed or removed")
    av.add_argument(
        "--expect", action="append", default=[], metavar="ID=DIGEST", help="a seal kept outside the database"
    )
    ct = sub.add_parser("create-token", help="issue a token for a person (first administrator, break-glass)")
    ct.add_argument("user", help="email or user id")
    ct.add_argument("--scope", choices=("read", "write", "full"), default="read")
    ct.add_argument("--hours", type=int, default=8, help="lifetime (default: 8)")
    st = sub.add_parser("storage", help="move or re-encrypt stored files")
    st.add_argument(
        "action",
        choices=("import-local", "reencrypt"),
        help="copy files from the data directory to S3, or apply the current encryption key to all files",
    )
    adv = sub.add_parser("advisories", help="mirror OSV advisories for offline dependency scanning")
    asub = adv.add_subparsers(dest="advisories_cmd", required=True)
    syn = asub.add_parser("sync", help="download and swap in the advisory exports")
    syn.add_argument("--dest", help="mirror directory (default: SECURITY_ADVISORY_DIR)")
    syn.add_argument("--ecosystem", action="append", help="repeatable; default: PyPI npm Go Maven NuGet")
    syn.add_argument("--source", help="base URL of an OSV export mirror")
    kg = sub.add_parser("knowledge", help="the knowledge graph (ontology, TrustGraph sync)")
    ksub = kg.add_subparsers(dest="knowledge_cmd", required=True)
    ksub.add_parser("ontology", help="print the ORQIVON SDLC ontology (Turtle)")
    ksub.add_parser("check", help="check TrustGraph is reachable with the configured settings")
    ks = ksub.add_parser("sync", help="push project graphs to TrustGraph now")
    ks.add_argument("--project", action="append", help="project key or id (repeatable); default: all")
    ks.add_argument("--force", action="store_true", help="push even if the graph is unchanged")
    ksub.add_parser("domains", help="list and validate domain packs")
    kd = ksub.add_parser("sync-domain", help="push a domain pack to TrustGraph now")
    kd.add_argument("domain", help="domain pack id, e.g. equities")
    kd.add_argument("--force", action="store_true")
    ke = ksub.add_parser("export", help="print a project's graph as N-Triples")
    ke.add_argument("project", help="project key or id")
    args = parser.parse_args(argv)

    if args.cmd == "knowledge":
        return _knowledge(args)

    if args.cmd in {"maintenance", "export-user", "erase-user", "audit-export", "audit-verify"}:
        return _lifecycle(args)

    if args.cmd == "storage":
        from agentic_sdlc.core import storage

        try:
            result = (
                storage.import_local() if args.action == "import-local" else storage.get_storage().reencrypt()
            )
        except RuntimeError as err:  # StorageError, EncryptionError
            print(f"error: {err}", file=sys.stderr)
            return 1
        print(json.dumps(result))
        return 0

    if args.cmd == "create-token":
        return _create_token(args)

    if args.cmd == "advisories":
        from pathlib import Path

        from agentic_sdlc.core.settings import get_settings
        from agentic_sdlc.security import advisories

        dest = args.dest or get_settings().security_advisory_dir
        if not dest:
            print("error: pass --dest or set SECURITY_ADVISORY_DIR", file=sys.stderr)
            return 2
        try:
            counts = advisories.sync(
                Path(dest),
                tuple(args.ecosystem or advisories.DEFAULT_ECOSYSTEMS),
                args.source or advisories.DEFAULT_SOURCE,
            )
        except (ValueError, OSError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        except Exception as err:  # network errors: report, keep the previous mirror
            print(f"error: {type(err).__name__}: {err}", file=sys.stderr)
            return 1
        for eco, n in counts.items():
            print(f"{eco}: {n} advisories")
        return 0

    if args.cmd == "restore-drill":
        return _restore_drill(args)

    if args.cmd in {"backup", "verify-backup", "restore"}:
        from pathlib import Path

        from agentic_sdlc.ops.backup import BackupError, create_backup, restore_backup, verify_backup

        try:
            if args.cmd == "backup":
                print(create_backup(Path(args.out)))
            elif args.cmd == "verify-backup":
                print(json.dumps(verify_backup(Path(args.archive)), indent=2))
            else:
                m = restore_backup(Path(args.archive), force=args.force)
                print(
                    f"restored backup from {m['created_at']} (schema {m['schema_revision']}); "
                    "now run: alembic upgrade head"
                )
        except BackupError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        return 0

    if args.cmd == "seed":
        from agentic_sdlc.core.db import session_scope
        from agentic_sdlc.seed import seed_agents, seed_dev_users

        with session_scope() as db:
            seed_agents(db)
            users = seed_dev_users(db)
        for user, token in users:
            print(f"{user.email:28} token={token}")
        return 0
    if args.cmd == "api":
        from pathlib import Path

        import uvicorn

        from agentic_sdlc.core.settings import get_settings

        src = Path(__file__).resolve().parent
        uvicorn.run(
            "agentic_sdlc.api.main:app",
            host=args.host,
            port=args.port,
            reload=args.reload,
            reload_dirs=[str(src)] if args.reload else None,
            log_level=get_settings().log_level.lower(),
            access_log=False,  # the API's own middleware logs every request, with its correlation id
        )
        return 0
    if args.cmd == "worker":
        from agentic_sdlc.workflows.worker import run_worker

        run_worker(once=args.once)
        return 0
    if args.cmd == "worker-health":
        import socket
        from datetime import timedelta

        from sqlalchemy import select

        from agentic_sdlc.core.db import session_scope, utcnow
        from agentic_sdlc.orm import WorkerHeartbeat

        with session_scope() as db:
            row = db.scalar(
                select(WorkerHeartbeat)
                .where(
                    WorkerHeartbeat.hostname == socket.gethostname(),
                    WorkerHeartbeat.seen_at >= utcnow() - timedelta(seconds=args.max_age),
                )
                .limit(1)
            )
        if row is None:
            print(
                f"no heartbeat from a worker on {socket.gethostname()} in {args.max_age} s", file=sys.stderr
            )
            return 1
        problems = row.sandbox.get("problems") or []
        if problems:
            print("sandbox problems: " + "; ".join(problems), file=sys.stderr)
            return 1
        print(f"ok: {row.worker_id}, last seen {row.seen_at.isoformat()}")
        return 0
    if args.cmd == "models":
        from agentic_sdlc.models.registry import get_registry

        reg = get_registry()
        if args.models_cmd == "list":
            for e in sorted(reg.entries.values(), key=lambda e: e.model_id):
                ep = reg.endpoints.get(e.endpoint)
                print(
                    f"{e.model_id:32} endpoint={e.endpoint:16} "
                    f"configured={bool(ep and ep.is_configured()) or e.is_mock!s:5} "
                    f"available={reg.is_available(e)!s:5} privacy={e.privacy} mock={e.is_mock}"
                )
            return 0
        from agentic_sdlc.models.check import check_models

        results = check_models(reg, only=args.model, timeout_s=args.timeout)
        json.dump(results, sys.stdout, indent=2)
        print()
        if not results:
            print("no non-mock models configured", file=sys.stderr)
            return 2
        return 0 if all(r["ok"] for r in results) else 1
    if args.cmd == "openapi":
        from agentic_sdlc.api.app import create_app

        json.dump(create_app().openapi(), sys.stdout, indent=2)
        return 0
    return 1


def _knowledge(args: argparse.Namespace) -> int:
    import contextlib
    import uuid

    from sqlalchemy import or_, select

    from agentic_sdlc.core.db import session_scope
    from agentic_sdlc.knowledge import projection, service
    from agentic_sdlc.knowledge.ontology import ontology_turtle
    from agentic_sdlc.knowledge.trustgraph import TrustGraphClient, TrustGraphError
    from agentic_sdlc.orm import Project

    def project_ids(refs: list[str] | None) -> list[uuid.UUID]:
        with session_scope() as db:
            stmt = select(Project.id)
            if refs:
                ids = []
                for r in refs:
                    with contextlib.suppress(ValueError):
                        ids.append(uuid.UUID(r))
                stmt = stmt.where(or_(Project.key.in_(refs), Project.id.in_(ids)))
            return list(db.scalars(stmt.order_by(Project.key)))

    if args.knowledge_cmd == "ontology":
        print(ontology_turtle(), end="")
        return 0
    if args.knowledge_cmd == "domains":
        from agentic_sdlc.knowledge import domains

        try:
            packs = domains.available()
        except domains.PackInvalid as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        for pack in packs.values():
            print(json.dumps(pack.summary()))
            if pack.stale():
                print(f"warning: {pack.id} was last checked on {pack.as_of}; review it", file=sys.stderr)
        return 0
    if args.knowledge_cmd == "export":
        found = project_ids([args.project])
        if not found:
            print(f"error: no project {args.project}", file=sys.stderr)
            return 1
        with session_scope() as db:
            print(projection.build(db, found[0]).graph.ntriples(), end="")
        return 0
    if not service.enabled():
        print("error: KNOWLEDGE_BACKEND is not 'trustgraph'", file=sys.stderr)
        return 2
    if args.knowledge_cmd == "check":
        try:
            with TrustGraphClient() as client:
                print(json.dumps(client.health()))
        except TrustGraphError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        return 0
    if args.knowledge_cmd == "sync-domain":
        try:
            print(json.dumps({"domain": args.domain, **service.sync_domain(args.domain, force=args.force)}))
        except TrustGraphError as err:
            print(json.dumps({"domain": args.domain, "status": "error", "error": str(err)}))
            return 1
        return 0
    failed = 0
    for pid in project_ids(args.project):
        try:
            print(json.dumps({"project_id": str(pid), **service.sync_project(pid, force=args.force)}))
        except TrustGraphError as err:
            failed += 1
            print(json.dumps({"project_id": str(pid), "status": "error", "error": str(err)}))
    return 1 if failed else 0


def _create_token(args: argparse.Namespace) -> int:
    from datetime import timedelta

    from agentic_sdlc.audit import service as audit
    from agentic_sdlc.auth.service import issue_token
    from agentic_sdlc.core.db import session_scope
    from agentic_sdlc.core.errors import DomainError
    from agentic_sdlc.lifecycle.users import find_user

    if args.hours < 1:
        print("error: --hours must be at least 1", file=sys.stderr)
        return 2
    try:
        with session_scope() as db:
            user = find_user(db, args.user)
            if user.is_service_account or not user.is_active:
                print("error: that account cannot sign in", file=sys.stderr)
                return 1
            token, raw = issue_token(db, user, name="cli", ttl=timedelta(hours=args.hours), scope=args.scope)
            db.flush()
            audit.record(
                db,
                action="token.created",
                actor_id=None,
                actor_type="system",
                target_type="api_token",
                target_id=token.id,
                details={"for": str(user.id), "scope": args.scope, "hours": args.hours, "via": "cli"},
            )
    except DomainError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(raw)
    return 0


def _restore_drill(args: argparse.Namespace) -> int:
    from datetime import timedelta
    from pathlib import Path

    from agentic_sdlc.core.secrets import get_secret
    from agentic_sdlc.ops import drill
    from agentic_sdlc.ops.backup import BackupError

    url = get_secret(args.database_url_env)
    if not url:
        print(f"error: set {args.database_url_env} to an empty scratch database", file=sys.stderr)
        return 2
    path = Path(args.path)
    max_age = timedelta(hours=args.max_age_hours) if args.max_age_hours else None
    try:
        result = drill.run(drill.newest(path) if path.is_dir() else path, url, max_age=max_age)
    except BackupError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0 if result["ok"] else 1


def _lifecycle(args: argparse.Namespace) -> int:
    from agentic_sdlc.audit import export, seals
    from agentic_sdlc.core.db import session_scope
    from agentic_sdlc.core.errors import DomainError
    from agentic_sdlc.lifecycle import retention, users

    if args.cmd == "maintenance":
        print(json.dumps(retention.run_maintenance()))
        return 0
    if args.cmd == "audit-export":
        after = args.after
        while True:
            with session_scope() as db:
                rows = export.export_page(db, after=after, limit=5000)
            if not rows:
                return 0
            sys.stdout.write(export.to_jsonl(rows))
            after = rows[-1]["id"]
    if args.cmd == "audit-verify":
        try:
            expect = {int(i): digest for i, digest in (e.split("=", 1) for e in args.expect)}
        except ValueError:
            print("error: --expect takes ID=DIGEST", file=sys.stderr)
            return 2
        seals.seal()
        with session_scope() as db:
            result = seals.verify(db, expect=expect)
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    if args.cmd == "erase-user" and not args.yes:
        print("error: erasure cannot be undone; pass --yes to confirm", file=sys.stderr)
        return 2
    try:
        with session_scope() as db:
            user = users.find_user(db, args.user)
            result = users.export_user(db, user) if args.cmd == "export-user" else users.erase_user(db, user)
    except DomainError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
