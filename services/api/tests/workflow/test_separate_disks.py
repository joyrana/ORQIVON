"""Servers that share no disk (DATA_DIR_SHARED=false): every job runs on "another server", with a data
directory of its own, and the API has yet another one."""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from agentic_sdlc.core import storage
from agentic_sdlc.core.db import session_scope
from agentic_sdlc.core.settings import Settings, get_settings
from agentic_sdlc.lifecycle.retention import referenced_objects
from agentic_sdlc.orm import ProjectRepository, RepositoryBranch
from agentic_sdlc.projects import repositories
from agentic_sdlc.workflows import worker
from agentic_sdlc.workflows.worker import drain
from tests.conftest import H
from tests.git_server import FakeHost
from tests.integration.test_remote_git import connections, github, host  # noqa: F401 - fixtures
from tests.model_server import FakeOpenAI
from tests.workflow.helpers import decide, pending, run, setup_project, start
from tests.workflow.test_llm_delivery import model_server  # noqa: F401 - fixture
from tests.workflow.test_remote_delivery import _deliver_to_ci, fast_ci, poll  # noqa: F401 - fixture

pytestmark = pytest.mark.skipif(
    os.geteuid() != 0 or not shutil.which("unshare") or not Path(get_settings().sandbox_python).exists(),
    reason="needs the namespace sandbox",
)


@pytest.fixture(params=[1, 2, 100])
def servers(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """Workers take jobs in turn. With one or two, copies grow stale; with 100, every job starts empty."""
    s = get_settings()
    base = Path("/var/tmp") / f"asw-disks-{uuid.uuid4().hex[:8]}"
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setattr(s, "data_dir_shared", False)
    monkeypatch.setattr(s, "data_dir", base / "api")
    real, turn = worker.process_one, iter(range(10**6))

    def on_the_next_server() -> bool:
        s.data_dir = base / f"worker-{next(turn) % request.param}"
        try:
            return real()
        finally:
            s.data_dir = base / "api"

    monkeypatch.setattr(worker, "process_one", on_the_next_server)
    with mock_aws():
        storage._s3_backend.cache_clear()
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="files")
        for k, v in {"backend": "s3", "s3_bucket": "files", "s3_region": "us-east-1"}.items():
            monkeypatch.setattr(s, f"storage_{k}", v)
        yield request.param
        storage._s3_backend.cache_clear()
    shutil.rmtree(base, ignore_errors=True)


def test_sample_delivery_with_a_repair_reaches_staging(
    client: TestClient, project: dict, servers: int
) -> None:
    ctx = setup_project(client, project)
    pid = ctx["pid"]
    run_id = start(client, ctx)
    for who in ("reviewer", "owner", "approver"):
        gate = pending(client, pid, who)[0]
        assert decide(client, pid, gate["id"], "approved", who).status_code == 200
        drain()
    r = run(client, pid, run_id)
    assert r["status"] == "completed", r["outcome"].get("escalation")
    assert r["counters"]["repairs"] == 1
    with session_scope() as db:
        branches = {
            b.branch: b for b in db.query(RepositoryBranch).all() if str(b.repository_id) == ctx["repo_id"]
        }
        assert len(branches) == 2 and "main" in branches
        assert {b.bundle_key for b in branches.values()} <= referenced_objects(db)


def test_a_remote_repository_keeps_only_what_the_remote_lacks(
    client: TestClient,
    project: dict,
    host: FakeHost,  # noqa: F811
    connections: Any,  # noqa: F811
    model_server: FakeOpenAI,  # noqa: F811
    fast_ci: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    servers: int,
) -> None:
    pid, run_id, _ = _deliver_to_ci(client, project, host, connections, monkeypatch)
    r = run(client, pid, run_id)
    assert r["status"] != "escalated", r["outcome"].get("escalation")
    published = r["outcome"]["head_commit"]
    assert host.head("acme/tasks", f"asw/run-{run_id[:8]}") == published
    with session_scope() as db:
        (branch,) = [
            b
            for b in db.query(RepositoryBranch).all()
            if str(db.get(ProjectRepository, b.repository_id).project_id) == pid  # type: ignore[union-attr]
        ]
        assert branch.base == r["outcome"]["base_commit"] and branch.head == published


def test_copies_of_deleted_repositories_are_removed(servers: int) -> None:
    root = get_settings().data_dir / "repositories"
    gone = root / f"{uuid.uuid4()}.git"
    gone.mkdir(parents=True)
    (root / "something-else").mkdir()
    with session_scope() as db:
        assert repositories.forget_deleted_copies(db) == 1
    assert not gone.exists()
    assert (root / "something-else").exists()


def test_separate_disks_need_object_storage() -> None:
    with pytest.raises(ValueError, match="needs STORAGE_BACKEND=s3"):
        Settings(data_dir_shared=False, storage_backend="local")


def test_a_shared_disk_stores_no_bundles(client: TestClient, project: dict) -> None:
    ctx = setup_project(client, project)
    with session_scope() as db:
        assert not [b for b in db.query(RepositoryBranch).all() if str(b.repository_id) == ctx["repo_id"]]
    assert client.get(f"/api/v1/projects/{ctx['pid']}/repositories", headers=H("owner")).status_code == 200
