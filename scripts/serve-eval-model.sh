#!/usr/bin/env bash
# Serve one open model with Ollama on port 11434, for .github/workflows/models.yml or your own machine.
#   scripts/serve-eval-model.sh qwen3:4b-instruct
set -Eeuo pipefail
MODEL=${1:?usage: serve-eval-model.sh <ollama model>}
# Pinned, so that a result can be repeated: Ollama 0.40.25.
IMAGE=${OLLAMA_IMAGE:-ollama/ollama@sha256:d77166071334b4e4f1047054cbf9492e444b2d34dcd4b4dea571ef3aeeed896d}

docker run -d --name ollama -p 127.0.0.1:11434:11434 \
  -e OLLAMA_CONTEXT_LENGTH=16384 -e OLLAMA_NUM_PARALLEL=1 -e OLLAMA_KEEP_ALIVE=-1 "$IMAGE" > /dev/null
for _ in $(seq 1 60); do curl -sf localhost:11434/api/version && break; sleep 1; done
docker exec ollama ollama pull "$MODEL" > /dev/null 2>&1 || docker exec ollama ollama pull "$MODEL"
echo; docker exec ollama ollama list
docker image inspect --format '{{index .RepoDigests 0}}' "$IMAGE"
