#!/usr/bin/env bash
# Install the API's Python dependencies exactly as locked in services/api/uv.lock into a virtualenv.
#   scripts/sync-python.sh [extra...]        e.g. scripts/sync-python.sh dev
# VENV (default .venv) must exist or is created with $PYTHON. Every install path (CI, setup.sh,
# make setup, the container images) uses the lock, so a new upstream release can't change a build.
# To move versions: cd services/api && uv lock --upgrade (or merge a Dependabot pull request).
set -Eeuo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
VENV=${VENV:-$ROOT/.venv}
[[ $VENV == /* ]] || VENV=$PWD/$VENV
UV_VERSION=0.11.32   # keep in step with infrastructure/docker/api.Dockerfile

[[ -x $VENV/bin/python ]] || "${PYTHON:-python3}" -m venv "$VENV"
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check "uv==$UV_VERSION"
extras=()
for e in "$@"; do extras+=(--extra "$e"); done
# --frozen: use the lock as committed. --inexact: leave uv and pip themselves in the environment.
UV_PROJECT_ENVIRONMENT=$VENV UV_PYTHON_DOWNLOADS=never \
  "$VENV/bin/uv" sync --project "$ROOT/services/api" --frozen --inexact ${extras[@]+"${extras[@]}"}
