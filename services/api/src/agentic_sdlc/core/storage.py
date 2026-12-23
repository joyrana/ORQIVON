"""Object storage for uploads and release artifacts, addressed by the sha256 of their content.

Two backends hold the bytes: a directory (`local`) or an S3-compatible bucket (`s3`). `ObjectStorage`
sits on top: it derives the key, encrypts if a key provider is configured (core.encryption), and checks
on every read that what came back is what was stored.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from agentic_sdlc.core.encryption import Envelope, envelope_from_settings, is_sealed
from agentic_sdlc.core.hashing import sha256_bytes
from agentic_sdlc.core.settings import Settings, get_settings


class StorageError(RuntimeError):
    """An object is missing, damaged or cannot be decrypted."""


def _checked(key: str) -> str:
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("invalid object key")
    return key


class Backend(Protocol):
    def write(self, key: str, data: bytes) -> None: ...
    def read(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def touch(self, key: str) -> None:
        """Mark as in use now, so that `stale` does not return it."""

    def delete(self, key: str) -> None: ...
    def stale(self, before: float) -> Iterator[str]:
        """Keys last written or touched before this Unix time."""


class LocalBackend:
    """Files at <root>/<aa>/<sha256>."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, key: str) -> Path:
        return self.root / _checked(key)[:2] / key

    def write(self, key: str, data: bytes) -> None:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # A name of its own: two processes may store the same content at once.
        tmp = path.with_name(f"{key}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_bytes(data)
        tmp.chmod(0o600)
        tmp.replace(path)

    def read(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self.path(key).exists()

    def touch(self, key: str) -> None:
        os.utime(self.path(key))

    def delete(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)

    def stale(self, before: float) -> Iterator[str]:
        for path in self.root.glob("??/*"):
            try:
                if not path.is_file() or path.stat().st_mtime >= before:
                    continue
                if len(path.name) != 64:
                    path.unlink()  # left by a write that was interrupted
                    continue
            except FileNotFoundError:
                continue
            yield path.name


class S3Backend:
    """Objects at <prefix>/<aa>/<sha256> in an S3-compatible bucket.

    Credentials come from the standard AWS chain: environment, IRSA or pod identity, instance profile.
    """

    def __init__(self, settings: Settings) -> None:
        import boto3
        from botocore.config import Config

        if not settings.storage_s3_bucket:
            raise StorageError("STORAGE_S3_BUCKET is required when STORAGE_BACKEND=s3")
        self.bucket = settings.storage_s3_bucket
        self.prefix = settings.storage_s3_prefix.strip("/")
        self.extra: dict[str, Any] = {}
        if settings.storage_s3_kms_key_id:
            self.extra = {
                "ServerSideEncryption": "aws:kms",
                "SSEKMSKeyId": settings.storage_s3_kms_key_id,
            }
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.storage_s3_endpoint_url,
            region_name=settings.storage_s3_region,
            config=Config(
                connect_timeout=5,
                read_timeout=60,
                retries={"max_attempts": 4, "mode": "standard"},
                s3={"addressing_style": "path" if settings.storage_s3_endpoint_url else "auto"},
                # Many S3-compatible stores reject the newer default checksums.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

    def name(self, key: str) -> str:
        path = f"{_checked(key)[:2]}/{key}"
        return f"{self.prefix}/{path}" if self.prefix else path

    def write(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=self.name(key), Body=data, **self.extra)

    def read(self, key: str) -> bytes:
        try:
            body: bytes = self.client.get_object(Bucket=self.bucket, Key=self.name(key))["Body"].read()
        except self.client.exceptions.NoSuchKey as exc:
            raise FileNotFoundError(key) from exc
        return body

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=self.name(key))
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                return False
            raise
        return True

    def touch(self, key: str) -> None:
        # S3 has no touch; writing the same bytes again renews LastModified.
        self.write(key, self.read(key))

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self.name(key))

    def stale(self, before: float) -> Iterator[str]:
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=f"{self.prefix}/" if self.prefix else ""
        )
        for page in pages:
            for item in page.get("Contents", []):
                key = item["Key"].rsplit("/", 1)[-1]
                # Never list, and so never sweep, anything that is not ours in a shared bucket.
                if len(key) != 64 or item["Key"] != self.name(key):
                    continue
                if item["LastModified"].timestamp() < before:
                    yield key


class ObjectStorage:
    def __init__(self, backend: Backend, envelope: Envelope | None = None) -> None:
        self.backend = backend
        self.envelope = envelope

    def put(self, data: bytes) -> str:
        """Store content and return its key. Storing the same content again is cheap."""
        key = sha256_bytes(data)
        if self.backend.exists(key):
            self.backend.touch(key)  # in use again: keeps lifecycle.retention.sweep_objects away
        else:
            self.backend.write(key, self.envelope.seal(key, data) if self.envelope else data)
        return key

    def get(self, key: str) -> bytes:
        raw = self.backend.read(key)
        if sha256_bytes(raw) == key:
            return raw  # stored without encryption (possibly before it was turned on)
        if not is_sealed(raw):
            raise StorageError(f"object {key[:12]} is damaged: its content does not match its key")
        if self.envelope is None:
            raise StorageError(f"object {key[:12]} is encrypted, but STORAGE_ENCRYPTION is not configured")
        data = self.envelope.open(key, raw)
        if sha256_bytes(data) != key:
            raise StorageError(f"object {key[:12]} is damaged: its content does not match its key")
        return data

    def exists(self, key: str) -> bool:
        return self.backend.exists(key)

    def delete(self, key: str) -> None:
        self.backend.delete(key)

    def stale(self, before: float) -> Iterator[str]:
        return self.backend.stale(before)

    def reencrypt(self) -> dict[str, int]:
        """Bring every object to the current encryption setting: encrypt what is not, and re-encrypt
        what is under a key that is no longer the primary one."""
        counts = {"rewritten": 0, "current": 0}
        for key in list(self.backend.stale(float("inf"))):
            raw = self.backend.read(key)
            sealed = sha256_bytes(raw) != key
            if (sealed and self.envelope and self.envelope.is_current(raw)) or (
                not sealed and self.envelope is None
            ):
                counts["current"] += 1
                continue
            data = self.get(key)
            self.backend.write(key, self.envelope.seal(key, data) if self.envelope else data)
            counts["rewritten"] += 1
        return counts


@lru_cache(maxsize=1)
def _s3_backend(_identity: tuple[Any, ...]) -> S3Backend:
    return S3Backend(get_settings())  # clients are slow to build and safe to share between threads


def get_storage() -> ObjectStorage:
    s = get_settings()
    backend: Backend
    if s.storage_backend == "s3":
        backend = _s3_backend((s.storage_s3_bucket, s.storage_s3_prefix, s.storage_s3_endpoint_url))
    else:
        backend = LocalBackend(s.objects_dir)
    return ObjectStorage(backend, envelope_from_settings(s))


def import_local() -> dict[str, int]:
    """Copy objects from the data directory into the configured S3 bucket. The files stay in place."""
    s = get_settings()
    if s.storage_backend != "s3":
        raise StorageError("set STORAGE_BACKEND=s3 first")
    source = ObjectStorage(LocalBackend(s.objects_dir), envelope_from_settings(s))
    target = get_storage()
    counts = {"copied": 0, "present": 0}
    for key in source.stale(float("inf")):
        if target.exists(key):
            counts["present"] += 1
        else:
            target.put(source.get(key))
            counts["copied"] += 1
    return counts
