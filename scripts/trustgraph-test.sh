#!/usr/bin/env bash
# Run ORQIVON's TrustGraph integration against a real TrustGraph in Docker Compose.
#
#   scripts/trustgraph-test.sh            start TrustGraph, test, remove it again
#   KEEP=1 scripts/trustgraph-test.sh     leave it running (http://localhost:8088)
#
# Needs Docker with about 12 GB of memory, and DATABASE_URL pointing at a PostgreSQL for tests. The compose
# file comes from TrustGraph's own templates, at the commit below; the images are TrustGraph's release.
set -euo pipefail
cd "$(dirname "$0")/.."

TEMPLATES_COMMIT=${TEMPLATES_COMMIT:-d68f94276050b430484f24f59d74eec3b6c226a2}
TEMPLATE=${TEMPLATE:-3.2}
MODEL=${MODEL:-qwen2.5:1.5b}
work=${WORK:-$(mktemp -d)}
export IAM_BOOTSTRAP_TOKEN=${IAM_BOOTSTRAP_TOKEN:-tg_$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')}
export OLLAMA_HOST=http://ollama:11434

python3 -m venv "$work/venv"
"$work/venv/bin/pip" -q install "git+https://github.com/trustgraph-ai/trustgraph-templates@$TEMPLATES_COMMIT"
"$work/venv/bin/tg-build-deployment" --template "$TEMPLATE" --platform docker-compose \
  --input infrastructure/trustgraph/components.json --output "$work/deploy.zip" >/dev/null
mkdir -p "$work/deploy"
python3 -m zipfile -e "$work/deploy.zip" "$work/deploy"
# The flow asks for the templates' default model; use the one we pull.
python3 - "$work/deploy/trustgraph/config.json" "$MODEL" <<'PY'
import json, sys
path, model = sys.argv[1:]
config = json.load(open(path))
raw = config["parameter-type"]["llm-model"]
spec = json.loads(raw) if isinstance(raw, str) else raw
spec["default"] = model
spec["enum"] = [{"id": model, "description": model}]
config["parameter-type"]["llm-model"] = json.dumps(spec) if isinstance(raw, str) else spec
json.dump(config, open(path, "w"))
PY

compose() {
  docker compose -p orqivon-trustgraph --project-directory "$work/deploy" \
    -f "$work/deploy/docker-compose.yaml" -f infrastructure/trustgraph/override.yaml "$@"
}
finish() {
  status=$?
  if [ $status -ne 0 ]; then
    compose ps -a || true
    compose logs --tail 60 api-gateway control rag triples embeddings text-completion || true
  fi
  [ -n "${KEEP:-}" ] || compose down -v --remove-orphans >/dev/null 2>&1 || true
}
trap finish EXIT

compose up -d --quiet-pull
compose exec -T ollama ollama pull "$MODEL" >/dev/null 2>&1

export TRUSTGRAPH_LIVE_URL=http://localhost:8088 TRUSTGRAPH_TOKEN=$IAM_BOOTSTRAP_TOKEN
cd services/api
../../.venv/bin/python -m pytest tests/live/test_trustgraph_live.py -v -rs
