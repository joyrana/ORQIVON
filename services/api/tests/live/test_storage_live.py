"""File storage against a real S3-compatible server (SeaweedFS) and a real Vault (scripts/services-test.sh)."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator

import boto3
import httpx
import pytest

from agentic_sdlc.core import storage
from agentic_sdlc.core.encryption import MAGIC, EncryptionError
from agentic_sdlc.core.settings import Settings, get_settings
from agentic_sdlc.core.storage import get_storage

S3, VAULT = os.environ.get("S3_LIVE_URL"), os.environ.get("VAULT_LIVE_URL")
pytestmark = pytest.mark.skipif(not (S3 and VAULT), reason="S3_LIVE_URL and VAULT_LIVE_URL are not set")


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    s = get_settings()
    for k, v in {
        "storage_backend": "s3",
        "storage_s3_bucket": "orqivon-live",
        "storage_s3_prefix": "files",
        "storage_s3_region": "us-east-1",
        "storage_s3_endpoint_url": S3,
        "storage_vault_url": VAULT,
    }.items():
        monkeypatch.setattr(s, k, v)
    s3 = boto3.client("s3", endpoint_url=S3, region_name="us-east-1")
    if not any(b["Name"] == "orqivon-live" for b in s3.list_buckets()["Buckets"]):
        s3.create_bucket(Bucket="orqivon-live")
    storage._s3_backend.cache_clear()
    yield s
    storage._s3_backend.cache_clear()


def vault(path: str, body: dict) -> None:
    r = httpx.post(f"{VAULT}/v1/{path}", json=body, headers={"X-Vault-Token": os.environ["VAULT_TOKEN"]})
    assert r.status_code < 300 or "already in use" in r.text, r.text


def test_files_are_stored_listed_renewed_and_deleted() -> None:
    files = get_storage()
    data = os.urandom(6 * 1024 * 1024)
    key = files.put(data)
    assert files.get(key) == data
    assert files.exists(key)
    assert not files.exists("0" * 64)
    with pytest.raises(FileNotFoundError):
        files.get("0" * 64)
    time.sleep(2)
    before_touch = time.time() - 1
    assert key in list(files.stale(before_touch))
    files.put(data)  # stored again: in use, so no longer stale
    assert key not in list(files.stale(before_touch))
    files.delete(key)
    assert not files.exists(key)


def test_vault_encrypts_files_and_can_rotate_its_key(monkeypatch: pytest.MonkeyPatch) -> None:
    vault("sys/mounts/transit", {"type": "transit"})
    vault("transit/keys/orqivon", {})
    plain = get_storage().put(b"stored before encryption " + os.urandom(8))
    monkeypatch.setattr(get_settings(), "storage_encryption", "vault")
    files = get_storage()
    data = b"a contract " + os.urandom(8)
    key = files.put(data)
    assert files.backend.read(key).startswith(MAGIC)
    assert data not in files.backend.read(key)
    vault("transit/keys/orqivon/rotate", {})
    assert files.get(key) == data
    assert files.reencrypt()["rewritten"] >= 1  # the file from before
    assert files.backend.read(plain).startswith(MAGIC)
    monkeypatch.setenv("VAULT_TOKEN", "not-a-token")
    with pytest.raises(EncryptionError, match="HTTPStatusError"):
        get_storage().get(key)
