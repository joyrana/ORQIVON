#!/usr/bin/env bash
# Try ORQIVON on your machine. Needs only Docker.
#   ./try.sh                            start it, with a finished sample delivery to explore
#   ./try.sh --model qwen2.5-coder:7b   the same, with a local Ollama model doing the agents' work
#   ./try.sh --stop                     stop it (your projects are kept)
#   ./try.sh --reset                    stop it and delete everything it stored
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
URL=http://localhost:8080
MODEL=""
CONTEXT=${MODEL_CONTEXT_WINDOW:-16384}

say() { printf '\n==> %s\n' "$*"; }
die() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case $1 in
    --model) MODEL=${2:-}; [ -n "$MODEL" ] || die "--model needs a name, for example qwen2.5-coder:7b"; shift 2 ;;
    --stop) docker compose down; exit ;;
    --reset) docker compose down --volumes; exit ;;
    -h | --help) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit ;;
    *) die "unknown option $1 (see ./try.sh --help)" ;;
  esac
done

command -v docker > /dev/null || die "Docker is needed: https://docs.docker.com/get-docker/"
docker info > /dev/null 2>&1 || die "Docker is installed but not running. Start it and try again."
docker compose version > /dev/null 2>&1 || die "Docker Compose v2 is needed: https://docs.docker.com/compose/install/"

if [ -n "$MODEL" ]; then
  command -v ollama > /dev/null || die "--model uses Ollama: https://ollama.com/download"
  curl -sf http://localhost:11434/api/version > /dev/null || die "Ollama is installed but not running. Start it and try again."
  say "Getting $MODEL"
  ollama pull "$MODEL"
  # Ollama cuts long prompts to a small default context without saying so. Give this model a larger one.
  name="orqivon-$(printf '%s' "$MODEL" | tr -c 'a-zA-Z0-9.\n' '-')"
  file=$(mktemp)
  printf 'FROM %s\nPARAMETER num_ctx %s\n' "$MODEL" "$CONTEXT" > "$file"
  ollama create "$name" -f "$file" > /dev/null
  rm -f "$file"
  export MODEL_NAME=$name:latest MODEL_CONTEXT_WINDOW=$CONTEXT
  export MODEL_ENDPOINT_URL=http://host.docker.internal:11434/v1
fi

say "Building and starting ORQIVON (a few minutes the first time)"
docker compose up -d --build
for _ in $(seq 1 90); do
  curl -sf "$URL/api/v1/ready" > /dev/null && ready=1 && break
  sleep 2
done
[ -n "${ready:-}" ] || die "it did not start. See: docker compose logs"

in_api() { docker compose exec -T api "$@"; }
if [ -n "$MODEL" ]; then
  say "Checking that ORQIVON can use $MODEL"
  in_api agentic-sdlc models check --model "$MODEL_NAME" --timeout 300 || die \
    "the containers cannot use the model. On Linux, let Ollama listen on all interfaces (OLLAMA_HOST=0.0.0.0),
behind a firewall, and restart it. See docs/operations/models.md."
elif [ -z "${MODEL_ENDPOINT_URL:-}${ANTHROPIC_API_KEY:-}" ] && ! grep -qsE '^(MODEL_ENDPOINT_URL|ANTHROPIC_API_KEY)=.' .env; then
  say "Running a sample delivery, with every approval given by a demo person"
  docker compose run --rm --no-deps -T -v "$PWD:/repo:ro" api \
    python /repo/scripts/smoke_slice.py --base-url http://web:8080 --once --name "Sample delivery: task titles"
fi

say "ORQIVON is ready: $URL"
echo "Pick a demo person on the sign-in page. Olu Owner sees every project."
if [ -n "$MODEL" ]; then
  echo "Create a project, register the sample repository in Settings, and upload"
  echo "samples/documents/task-title-validation-brd.docx under Sources."
else
  echo "The sample's code changes are scripted, and labelled so. To see a model work: ./try.sh --model qwen2.5-coder:7b"
fi
echo "Stop it with ./try.sh --stop"
if [ -t 1 ]; then
  if command -v open > /dev/null; then open "$URL"; elif command -v xdg-open > /dev/null; then xdg-open "$URL" || true; fi
fi
