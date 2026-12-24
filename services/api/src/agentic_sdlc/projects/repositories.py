"""Registered repositories: the local origin agents work from, mirror sync and branch publishing.

Agents never touch a remote. Every repository has a platform-managed *local origin*:

- `fixture` repositories: a git repository materialized from a shipped sample;
- `git` repositories: a bare mirror under `DATA_DIR/repositories/<id>.git`, refreshed from the
  remote with the repository's connection credential.

Servers that share no disk (DATA_DIR_SHARED=false) each keep their own copy of a local origin. An agent
branch is then also saved to object storage as a git bundle, and `local_origin` brings this server's copy up
to date from the remote and those bundles before anyone reads it.

Agent workspaces clone the local origin and push their branches back to it. Publishing a verified
branch to the remote and opening a pull request is a separate, audited platform operation.
"""

from __future__ import annotations

import fcntl
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from agentic_sdlc.core.db import utcnow
from agentic_sdlc.core.errors import ValidationFailed
from agentic_sdlc.core.gitenv import git_env
from agentic_sdlc.core.logging import redact
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.core.storage import get_storage
from agentic_sdlc.execution import repo_reader
from agentic_sdlc.integrations.git_hosting import (
    GitConnection,
    GitHostingError,
    RepoRef,
    credential,
    get_connection,
    git_auth_env,
    parse_clone_url,
)
from agentic_sdlc.orm import ProjectRepository, RepositoryBranch

NETWORK_TIMEOUT_S = 600


def mirror_path(repo: ProjectRepository) -> Path:
    return get_settings().data_dir / "repositories" / f"{repo.id}.git"


def local_origin(repo: ProjectRepository) -> Path:
    """The platform-managed git repository agents clone from."""
    if not get_settings().data_dir_shared:
        return _own_copy(repo)
    if repo.kind == "fixture":
        return Path(repo.location)
    path = mirror_path(repo)
    if not (path / "HEAD").is_file() or not (repo.sync_status or {}).get("head"):
        raise ValidationFailed("this repository has not been synchronised yet")
    return path


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """One process on this server at a time changes a copy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(f".{path.name}.lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _has(path: Path, commit: str) -> bool:
    proc = subprocess.run(
        ["git", "-c", "safe.directory=*", "cat-file", "-e", f"{commit}^{{commit}}"],
        cwd=path,
        env=git_env(),
        capture_output=True,
        timeout=60,
        check=False,
    )
    return proc.returncode == 0


def _own_copy(repo: ProjectRepository) -> Path:
    """This server's copy of the repository, brought up to what the database says it should hold."""
    db = object_session(repo)
    head = (repo.sync_status or {}).get("head")
    if repo.kind == "git" and not head:
        raise ValidationFailed("this repository has not been synchronised yet")
    if db is None:
        raise ValidationFailed("the repository must be loaded from the database")
    branches = db.scalars(select(RepositoryBranch).where(RepositoryBranch.repository_id == repo.id)).all()
    path = mirror_path(repo)
    with _locked(path):
        _forget_deleted(db)
        if not (path / "HEAD").is_file():
            path.mkdir(parents=True, exist_ok=True)
            _git_local(["init", "--bare", "-q", "-b", repo.default_branch], path)
        needed = [c for c in (head, *(b.base for b in branches)) if c]
        if any(not _has(path, c) for c in needed):
            _fetch(repo, path, ALL_REFS)
            for commit in needed:
                if not _has(path, commit):  # the remote's history was rewritten: ask for the commit itself
                    _fetch(repo, path, [commit])
        refs = dict(
            line.split(" ", 1)
            for line in _git_local(["for-each-ref", "--format=%(refname) %(objectname)"], path).splitlines()
        )
        for b in branches:
            if refs.get(f"refs/heads/{b.branch}") != b.head:
                _restore(path, b)
        if head and refs.get(f"refs/heads/{repo.default_branch}") != head:
            _git_local(["update-ref", f"refs/heads/{repo.default_branch}", head], path)
    return path


def _restore(path: Path, branch: RepositoryBranch) -> None:
    with tempfile.NamedTemporaryFile(suffix=".bundle", dir=path.parent) as f:
        f.write(get_storage().get(branch.bundle_key))
        f.flush()
        spec = f"+refs/heads/{branch.branch}:refs/heads/{branch.branch}"
        allow = "protocol.file.allow=always"
        _git_local(["-c", allow, "fetch", "--quiet", "--no-write-fetch-head", f.name, spec], path)


def save_branch(db: Session, repo: ProjectRepository, origin: Path, branch: str, base: str | None) -> None:
    """Keep an agent's branch where other servers can get it. Nothing to do when they share this disk."""
    if get_settings().data_dir_shared:
        return
    ref = f"refs/heads/{branch}"
    head = _git_local(["rev-parse", "--verify", ref], origin)
    with tempfile.TemporaryDirectory(dir=origin.parent) as tmp:
        file = Path(tmp) / "branch.bundle"
        _git_local(["bundle", "create", "--quiet", str(file), ref, *([f"^{base}"] if base else [])], origin)
        key = get_storage().put(file.read_bytes())
    row = db.scalar(
        select(RepositoryBranch).where(
            RepositoryBranch.repository_id == repo.id, RepositoryBranch.branch == branch
        )
    )
    if row is None:
        db.add(RepositoryBranch(repository_id=repo.id, branch=branch, head=head, base=base, bundle_key=key))
    else:
        row.head, row.base, row.bundle_key = head, base, key
    db.flush()


_next_cleanup = 0.0


def _forget_deleted(db: Session) -> None:
    """Remove this server's copies of repositories that were deleted, at most once an hour. A purge runs on
    one server; the others find out here."""
    global _next_cleanup
    if time.monotonic() < _next_cleanup:
        return
    _next_cleanup = time.monotonic() + 3600
    forget_deleted_copies(db)


def forget_deleted_copies(db: Session) -> int:
    root = get_settings().data_dir / "repositories"
    known = set(db.scalars(select(ProjectRepository.id)))
    removed = 0
    for path in [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []:
        try:
            gone = uuid.UUID(path.stem) not in known
        except ValueError:
            continue
        if gone:
            shutil.rmtree(path, ignore_errors=True)
            path.with_name(f".{path.name}.lock").unlink(missing_ok=True)
            removed += 1
    return removed


def remote(repo: ProjectRepository) -> tuple[GitConnection, RepoRef]:
    if repo.kind != "git":
        raise ValidationFailed("this repository has no remote")
    conn = get_connection(repo.connection)
    return conn, parse_clone_url(repo.location, conn)


def _protocol_args(ref: RepoRef) -> list[str]:
    scheme = ref.url.split("://", 1)[0]
    return [
        "-c",
        "protocol.allow=never",
        "-c",
        f"protocol.{scheme}.allow=always",
        "-c",
        "http.followRedirects=false",
        "-c",
        "credential.helper=",
        "-c",
        "core.askPass=",
    ]


def _git_network(args: list[str], cwd: Path, ref: RepoRef, conn: GitConnection) -> str:
    cred = credential(conn, ref)
    env = git_env(**git_auth_env(ref, cred), GIT_ASKPASS="/bin/false", SSH_ASKPASS="/bin/false")
    try:
        proc = subprocess.run(
            ["git", *_protocol_args(ref), *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=NETWORK_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitHostingError(f"git {args[0]} timed out") from exc
    if proc.returncode != 0:
        secret = cred.secret if cred else None
        msg = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
        text = redact(" ".join(msg))
        if secret:
            text = text.replace(secret, "[REDACTED]")
        raise GitHostingError(f"git {args[0]} failed: {text[:400]}")
    return proc.stdout


def _git_local(args: list[str], cwd: Path) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, env=git_env(), capture_output=True, text=True, timeout=120, check=True
    )
    return proc.stdout.strip()


ALL_REFS = ["+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*"]


def _fetch(repo: ProjectRepository, path: Path, refs: list[str]) -> None:
    conn, ref = remote(repo)
    _git_network(["fetch", "--quiet", "--no-write-fetch-head", ref.url, *refs], path, ref, conn)


def sync(repo: ProjectRepository) -> dict[str, Any]:
    """Fetch the remote's branches and tags into the mirror; record the outcome on the repository.

    Branches are fetched without pruning, so platform branches that were never published survive.
    """
    conn, _ = remote(repo)
    if not conn.allows("read"):
        raise ValidationFailed(f"connection '{conn.name}' is not allowed to read repositories")
    path = mirror_path(repo)
    status: dict[str, Any] = {"last_attempt_at": utcnow().isoformat()}
    try:
        if not (path / "HEAD").is_file():
            path.mkdir(parents=True, exist_ok=True)
            _git_local(["init", "--bare", "-q", "-b", repo.default_branch], path)
        _fetch(repo, path, ALL_REFS)
        try:
            head = repo_reader.head_commit(path, repo.default_branch)
        except Exception as exc:
            raise GitHostingError(f"the remote has no branch '{repo.default_branch}'") from exc
        _git_local(["symbolic-ref", "HEAD", f"refs/heads/{repo.default_branch}"], path)
        status.update(state="ok", head=head, last_synced_at=utcnow().isoformat(), error=None)
    except GitHostingError as exc:
        status.update(state="error", error=str(exc))
    repo.sync_status = {**(repo.sync_status or {}), **status}
    return repo.sync_status


def publish_branch(repo: ProjectRepository, branch: str, sha: str) -> None:
    """Push one commit from the mirror to `refs/heads/<branch>` on the remote. Never forced."""
    conn, ref = remote(repo)
    if not conn.allows("push"):
        raise GitHostingError(f"connection '{conn.name}' is not allowed to push branches")
    if not branch.startswith("asw/"):
        raise GitHostingError("the platform only publishes branches in the asw/ namespace")
    _git_network(
        ["push", "--quiet", "--no-verify", ref.url, f"{sha}:refs/heads/{branch}"],
        local_origin(repo),
        ref,
        conn,
    )


def tree_reader(repo: ProjectRepository) -> tuple[str, list[str], Callable[[str], str | None]]:
    """(head commit, file paths, reader) for the repository's default branch."""
    origin = local_origin(repo)
    commit = repo_reader.head_commit(origin, repo.default_branch)
    files = [f["path"] for f in repo_reader.list_files(origin, commit)]

    def read(path: str) -> str | None:
        try:
            return repo_reader.read_file(origin, path, commit)
        except Exception:
            return None

    return commit, files, read
