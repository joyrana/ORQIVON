"""Object storage: S3 backend, encryption, key rotation, damage and tampering."""

from __future__ import annotations

import base64
import json
import os
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from agentic_sdlc.core import storage
from agentic_sdlc.core.db import SessionLocal, utcnow
from agentic_sdlc.core.encryption import MAGIC, EncryptionError, LocalKeys
from agentic_sdlc.core.settings import Settings, get_settings
from agentic_sdlc.core.storage import LocalBackend, StorageError, get_storage
from agentic_sdlc.lifecycle import retention
from tests.integration.test_documents_requirements import upload_sample_brd


def key(name: str) -> str:
    return f"{name}:{base64.b64encode(os.urandom(32)).decode()}"


@pytest.fixture
def cfg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    s = get_settings()

    def apply(**values: Any) -> Settings:
        for k, v in values.items():
            monkeypatch.setattr(s, k, v)
        return s

    apply(data_dir=tmp_path)
    return apply


@pytest.fixture
def s3(cfg: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    with mock_aws():
        storage._s3_backend.cache_clear()
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="files")
        cfg(storage_backend="s3", storage_s3_bucket="files", storage_s3_region="us-east-1")
        yield client
        storage._s3_backend.cache_clear()


@pytest.fixture
def vault() -> Iterator[tuple[str, list[str]]]:
    """Vault's transit API: 'encrypts' by reversing, and requires the token."""
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(self.path)
            if self.headers["X-Vault-Token"] != "t0ken":
                self.send_response(403)
                self.end_headers()
                return
            if "/encrypt/" in self.path:
                data = {"ciphertext": "vault:v1:" + body["plaintext"][::-1]}
            else:
                data = {"plaintext": body["ciphertext"].removeprefix("vault:v1:")[::-1]}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"data": data}).encode())

        def log_message(self, *_: object) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", seen
    server.shutdown()


def test_s3_round_trip(s3: Any) -> None:
    store = get_storage()
    k = store.put(b"hello")
    assert store.get(k) == b"hello" and store.exists(k) and not store.exists("0" * 64)
    assert store.put(b"hello") == k
    names = [o["Key"] for o in s3.list_objects_v2(Bucket="files")["Contents"]]
    assert names == [f"orqivon/{k[:2]}/{k}"]
    with pytest.raises(FileNotFoundError):
        store.get("0" * 64)
    for bad in ("../../etc/passwd", "A" * 64, "0" * 63):
        with pytest.raises(ValueError):
            store.get(bad)
    store.delete(k)
    assert not store.exists(k)


def test_uploads_and_sweeping_work_on_s3(client: TestClient, project: dict, s3: Any) -> None:
    upload_sample_brd(client, project["id"])  # goes through the API and the worker
    store = get_storage()
    with SessionLocal() as db:
        used = retention.referenced_objects(db)
    mine = {k for k in used if len(k) == 64 and store.exists(k)}  # other tests leave odd keys
    assert mine
    orphan = store.put(os.urandom(20))
    s3.put_object(Bucket="files", Key="orqivon/someone-elses-file", Body=b"x")
    s3.put_object(Bucket="files", Key="0" * 64, Body=b"x")  # outside our prefix
    assert retention.sweep_objects() == 0  # everything is recent

    later = time.time() + 3 * 86400
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(retention.time, "time", lambda: later)
        assert retention.sweep_objects() == 1
    assert not store.exists(orphan) and all(store.exists(k) for k in mine)
    left = {o["Key"] for o in s3.list_objects_v2(Bucket="files")["Contents"]}
    assert {"orqivon/someone-elses-file", "0" * 64} <= left


@pytest.mark.parametrize("provider", ["local", "vault", "aws_kms"])
def test_encrypted_round_trip(
    s3: Any,
    cfg: Any,
    vault: tuple[str, list[str]],
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VAULT_TOKEN", "t0ken")
    cfg(
        storage_encryption=provider,
        storage_encryption_keys=key("a"),
        storage_vault_url=vault[0],
        storage_kms_key_id=boto3.client("kms", region_name="us-east-1").create_key()["KeyMetadata"]["KeyId"],
    )
    store = get_storage()
    secret = b"client data " * 50
    k = store.put(secret)
    raw = store.backend.read(k)
    assert raw.startswith(MAGIC) and b"client data" not in raw
    assert store.get(k) == secret
    # The same content is the same object, however it is encrypted.
    assert store.put(secret) == k


def test_tampering_and_swapping_are_detected(cfg: Any) -> None:
    cfg(storage_encryption="local", storage_encryption_keys=key("a"))
    store = get_storage()
    a, b = store.put(b"contract A"), store.put(b"contract B")
    raw_a, raw_b = store.backend.read(a), store.backend.read(b)
    store.backend.write(a, raw_b)
    with pytest.raises(EncryptionError):
        store.get(a)
    store.backend.write(a, raw_a[:-1] + bytes([raw_a[-1] ^ 1]))
    with pytest.raises(EncryptionError):
        store.get(a)
    store.backend.write(a, MAGIC + b"\xff\xff\xff\xffgarbage")
    with pytest.raises(EncryptionError):
        store.get(a)
    store.backend.write(a, b"replaced with something unencrypted")
    with pytest.raises(StorageError, match="damaged"):
        store.get(a)
    # A document that happens to look encrypted is still just a document.
    cfg(storage_encryption="none")
    k = get_storage().put(MAGIC + b"not really")
    assert get_storage().get(k) == MAGIC + b"not really"


def test_turning_encryption_on_and_rotating_keys(cfg: Any) -> None:
    first, second = key("2026"), key("2027")
    plain = get_storage().put(b"from before")
    cfg(storage_encryption="local", storage_encryption_keys=first)
    old = get_storage().put(b"under the first key")
    assert get_storage().get(plain) == b"from before"

    cfg(storage_encryption_keys=f"{second},{first}")
    assert get_storage().get(old) == b"under the first key"
    assert get_storage().reencrypt() == {"rewritten": 2, "current": 0}
    assert get_storage().reencrypt() == {"rewritten": 0, "current": 2}
    cfg(storage_encryption_keys=second)  # the old key can go now
    assert get_storage().get(old) == b"under the first key"
    assert get_storage().get(plain) == b"from before"

    cfg(storage_encryption_keys=first)
    with pytest.raises(EncryptionError, match="'2027' is not configured"):
        get_storage().get(old)
    cfg(storage_encryption="none")
    with pytest.raises(StorageError, match="not configured"):
        get_storage().get(old)


def test_import_local_files_into_s3(s3: Any, cfg: Any, capsys: pytest.CaptureFixture[str]) -> None:
    from agentic_sdlc.cli import main

    cfg(storage_backend="local")
    keys = [get_storage().put(uuid.uuid4().bytes) for _ in range(3)]
    assert main(["storage", "import-local"]) == 1
    cfg(storage_backend="s3")
    capsys.readouterr()
    assert main(["storage", "import-local"]) == 0
    assert json.loads(capsys.readouterr().out) == {"copied": 3, "present": 0}
    assert all(get_storage().exists(k) for k in keys)
    assert storage.import_local() == {"copied": 0, "present": 3}


def test_interrupted_local_writes_are_cleaned_up(cfg: Any, tmp_path: Path) -> None:
    backend = LocalBackend(tmp_path / "objects")
    k = get_storage().put(b"x")
    leftover = backend.path(k).with_name(f"{k}.abc.tmp")
    leftover.write_bytes(b"half")
    past = (utcnow() - timedelta(days=3)).timestamp()
    os.utime(leftover, (past, past))
    assert list(backend.stale(time.time() - 86400)) == []
    assert not leftover.exists() and get_storage().get(k) == b"x"


@pytest.mark.parametrize(
    "spec",
    ["", "nokey", "a:!!!", "a:" + base64.b64encode(b"short").decode(), key("a") + ",a:" + "A" * 43 + "="],
)
def test_bad_keys_are_refused(spec: str) -> None:
    with pytest.raises(EncryptionError):
        LocalKeys(spec)


def test_vault_errors_do_not_leak(cfg: Any, vault: tuple[str, list[str]], monkeypatch: Any) -> None:
    monkeypatch.setenv("VAULT_TOKEN", "wrong")
    cfg(storage_encryption="vault", storage_vault_url=vault[0])
    with pytest.raises(EncryptionError) as err:
        get_storage().put(b"x" * 10)
    assert "wrong" not in str(err.value) and "HTTPStatusError" in str(err.value)


def test_production_needs_tls_to_storage() -> None:
    base = {
        "app_env": "production",
        "dev_seed_users": False,
        "public_base_url": "https://a",
        "web_base_url": "https://b",
        "storage_backend": "s3",
        "storage_s3_bucket": "b",
        "storage_s3_endpoint_url": "http://minio:9000",
    }
    with pytest.raises(ValueError, match="storage_s3_endpoint_url must be https"):
        Settings(**base)
    Settings(**base, storage_s3_http_hosts=["minio"])
    with pytest.raises(ValueError, match="storage_s3_bucket"):
        Settings(storage_backend="s3")
