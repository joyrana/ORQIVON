"""Credentials named in configuration (`token_env: JIRA_API_TOKEN` and the like).

A credential NAME is looked up, on every use, in this order:

1. the file that the variable NAME_FILE points to,
2. the file SECRETS_DIR/NAME (one directory with a file per secret, as Kubernetes mounts them),
3. the variable NAME.

Files are read again each time, so a secret that a secrets manager rotates on disk takes effect without a
restart. Values from variables cannot change while a process runs.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from pathlib import Path

logger = logging.getLogger("agentic_sdlc.secrets")

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_BYTES = 64 * 1024


def _read(path: Path, name: str) -> str | None:
    try:
        if path.stat().st_size > _MAX_BYTES:
            logger.warning("secret %s: the file is too large to be a secret", name)
            return None
        return path.read_text().rstrip("\r\n") or None
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("secret %s: cannot read its file (%s)", name, type(exc).__name__)
        return None


def get_secret(name: str | None, env: Mapping[str, str] | None = None) -> str | None:
    if not name or not _NAME.match(name):
        return None
    env = os.environ if env is None else env
    if explicit := env.get(f"{name}_FILE"):
        # Named explicitly: never fall back to an older value from somewhere else.
        return _read(Path(explicit), name)
    if directory := env.get("SECRETS_DIR"):
        value = _read(Path(directory) / name, name)
        if value is not None:
            return value
    return env.get(name) or None
