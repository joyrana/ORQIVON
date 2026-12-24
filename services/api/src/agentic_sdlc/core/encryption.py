"""Envelope encryption of stored objects.

Each object is encrypted with its own random AES-256-GCM key. That key is stored beside the object,
wrapped by a master key that a provider holds:

- `local`: a key from the STORAGE_ENCRYPTION_KEYS variable (put there by a secrets manager),
- `vault`: HashiCorp Vault's transit engine; the master key never leaves Vault,
- `aws_kms`: AWS KMS; the master key never leaves KMS.

The object's storage key is bound in as associated data, so objects cannot be swapped for one another.

Layout: MAGIC, a 4-byte header length, a JSON header, the ciphertext.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from typing import Any, Protocol

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from agentic_sdlc.core.secrets import get_secret
from agentic_sdlc.core.settings import Settings

MAGIC = b"ORQENC1\n"


class EncryptionError(RuntimeError):
    pass


def is_sealed(raw: bytes) -> bool:
    return raw.startswith(MAGIC)


class KeyProvider(Protocol):
    @property
    def primary(self) -> str:
        """Identifies the master key used for new objects."""

    def wrap(self, data_key: bytes) -> tuple[str, str]:
        """(id of the master key used, wrapped key)"""

    def unwrap(self, key_id: str, wrapped: str) -> bytes: ...


class LocalKeys:
    """`STORAGE_ENCRYPTION_KEYS=2027a:<base64>,2026a:<base64>`: the first encrypts, all decrypt."""

    def __init__(self, spec: str) -> None:
        self.keys: dict[str, bytes] = {}
        for part in filter(None, (p.strip() for p in spec.split(","))):
            name, _, value = part.partition(":")
            try:
                key = base64.b64decode(value, validate=True)
            except binascii.Error as exc:
                raise EncryptionError(f"storage encryption key '{name}' is not valid base64") from exc
            if not name or len(key) != 32:
                raise EncryptionError("each storage encryption key must be <id>:<32 bytes in base64>")
            if name in self.keys:
                raise EncryptionError(f"storage encryption key '{name}' is listed twice")
            self.keys[name] = key
        if not self.keys:
            raise EncryptionError("no storage encryption key is configured")

    @property
    def primary(self) -> str:
        return next(iter(self.keys))

    def wrap(self, data_key: bytes) -> tuple[str, str]:
        nonce = os.urandom(12)
        name = self.primary
        sealed = nonce + AESGCM(self.keys[name]).encrypt(nonce, data_key, name.encode())
        return name, base64.b64encode(sealed).decode()

    def unwrap(self, key_id: str, wrapped: str) -> bytes:
        if key_id not in self.keys:
            raise EncryptionError(f"storage encryption key '{key_id}' is not configured")
        raw = base64.b64decode(wrapped)
        return AESGCM(self.keys[key_id]).decrypt(raw[:12], raw[12:], key_id.encode())


class VaultTransit:
    def __init__(self, url: str, mount: str, key: str, token: str) -> None:
        self.base, self.key, self.token = f"{url.rstrip('/')}/v1/{mount.strip('/')}", key, token

    @property
    def primary(self) -> str:
        return f"vault:{self.key}"

    def _call(self, op: str, body: dict[str, str]) -> dict[str, Any]:
        try:
            r = httpx.post(
                f"{self.base}/{op}/{self.key}", json=body, headers={"X-Vault-Token": self.token}, timeout=10
            )
            r.raise_for_status()
            data: dict[str, Any] = r.json()["data"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            # Never the response body or request: they can hold key material.
            raise EncryptionError(f"Vault could not {op} a data key: {type(exc).__name__}") from exc
        return data

    def wrap(self, data_key: bytes) -> tuple[str, str]:
        out = self._call("encrypt", {"plaintext": base64.b64encode(data_key).decode()})
        return self.primary, str(out["ciphertext"])

    def unwrap(self, key_id: str, wrapped: str) -> bytes:
        return base64.b64decode(self._call("decrypt", {"ciphertext": wrapped})["plaintext"])


class AwsKms:
    def __init__(self, key: str, region: str | None, endpoint_url: str | None = None) -> None:
        import boto3

        self.key = key
        self.client = boto3.client("kms", region_name=region, endpoint_url=endpoint_url)

    @property
    def primary(self) -> str:
        return f"aws:{self.key}"

    def _call(self, op: str, **kwargs: Any) -> dict[str, Any]:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            out: dict[str, Any] = getattr(self.client, op)(**kwargs)
        except (BotoCoreError, ClientError) as exc:
            raise EncryptionError(f"AWS KMS could not {op} a data key: {type(exc).__name__}") from exc
        return out

    def wrap(self, data_key: bytes) -> tuple[str, str]:
        out = self._call("encrypt", KeyId=self.key, Plaintext=data_key)
        return self.primary, base64.b64encode(out["CiphertextBlob"]).decode()

    def unwrap(self, key_id: str, wrapped: str) -> bytes:
        # The key named in the header, so objects survive a change of the configured key.
        out = self._call(
            "decrypt", KeyId=key_id.removeprefix("aws:"), CiphertextBlob=base64.b64decode(wrapped)
        )
        plain: bytes = out["Plaintext"]
        return plain


class Envelope:
    def __init__(self, provider: KeyProvider) -> None:
        self.provider = provider

    def seal(self, name: str, data: bytes) -> bytes:
        data_key, nonce = AESGCM.generate_key(256), os.urandom(12)
        key_id, wrapped = self.provider.wrap(data_key)
        header = json.dumps({"k": key_id, "w": wrapped, "n": base64.b64encode(nonce).decode()}).encode()
        body = AESGCM(data_key).encrypt(nonce, data, name.encode() + header)
        return MAGIC + len(header).to_bytes(4, "big") + header + body

    @staticmethod
    def _header(raw: bytes) -> tuple[bytes, dict[str, str], bytes]:
        start = len(MAGIC) + 4
        size = int.from_bytes(raw[len(MAGIC) : start], "big")
        header = raw[start : start + size]
        try:
            fields = json.loads(header)
            return header, {k: str(fields[k]) for k in ("k", "w", "n")}, raw[start + size :]
        except (ValueError, KeyError, TypeError) as exc:
            raise EncryptionError("the encrypted object has a damaged header") from exc

    def open(self, name: str, raw: bytes) -> bytes:
        header, fields, body = self._header(raw)
        try:
            data_key = self.provider.unwrap(fields["k"], fields["w"])
            return AESGCM(data_key).decrypt(base64.b64decode(fields["n"]), body, name.encode() + header)
        except (InvalidTag, ValueError) as exc:
            raise EncryptionError("the encrypted object failed its integrity check") from exc

    def is_current(self, raw: bytes) -> bool:
        return self._header(raw)[1]["k"] == self.provider.primary


def envelope_from_settings(s: Settings) -> Envelope | None:
    if s.storage_encryption == "none":
        return None
    if s.storage_encryption == "local":
        return Envelope(LocalKeys(s.storage_encryption_keys or ""))
    if s.storage_encryption == "vault":
        token = get_secret(s.storage_vault_token_env) or ""
        if not (s.storage_vault_url and token):
            raise EncryptionError(f"STORAGE_VAULT_URL and {s.storage_vault_token_env} are required")
        return Envelope(VaultTransit(s.storage_vault_url, s.storage_vault_mount, s.storage_vault_key, token))
    if not s.storage_kms_key_id:
        raise EncryptionError("STORAGE_KMS_KEY_ID is required")
    return Envelope(_kms(s.storage_kms_key_id, s.storage_s3_region))


_KMS: dict[tuple[str, str | None], AwsKms] = {}


def _kms(key: str, region: str | None) -> AwsKms:
    if (key, region) not in _KMS:
        _KMS[(key, region)] = AwsKms(key, region)
    return _KMS[(key, region)]
