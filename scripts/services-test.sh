#!/usr/bin/env bash
# Run ORQIVON against real services in Docker: single sign-on with Keycloak (OpenID Connect and SAML), file
# storage in SeaweedFS (the S3 API), and encryption with HashiCorp Vault.
#
#   scripts/services-test.sh            start them, test, remove them again
#   KEEP=1 scripts/services-test.sh     leave them running
#
# Needs DATABASE_URL pointing at a PostgreSQL for tests.
set -euo pipefail
cd "$(dirname "$0")/.."

names=(orqivon-keycloak orqivon-s3 orqivon-vault)
finish() {
  status=$?
  if [ $status -ne 0 ]; then
    for n in "${names[@]}"; do echo "--- $n"; docker logs --tail 40 "$n" 2>&1 || true; done
  fi
  [ -n "${KEEP:-}" ] || docker rm -f "${names[@]}" >/dev/null 2>&1 || true
}
trap finish EXIT

wait_for() {
  for _ in $(seq 1 90); do curl -sf -o /dev/null "$1" && return; sleep 2; done
  echo "no answer from $1"; return 1
}

docker run -d --name orqivon-keycloak -p 127.0.0.1:8081:8080 \
  -v "$PWD/services/api/tests/live/keycloak-realm.json:/opt/keycloak/data/import/realm.json:ro" \
  "${KEYCLOAK_IMAGE:-quay.io/keycloak/keycloak:26.4}" start-dev --import-realm >/dev/null
docker run -d --name orqivon-s3 -p 127.0.0.1:8333:8333 \
  -e AWS_ACCESS_KEY_ID=live-test -e AWS_SECRET_ACCESS_KEY=live-test-only \
  "${S3_IMAGE:-chrislusf/seaweedfs:latest}" server -s3 -dir=/data >/dev/null
docker run -d --name orqivon-vault -p 127.0.0.1:8200:8200 --cap-add IPC_LOCK \
  -e VAULT_DEV_ROOT_TOKEN_ID=live-test -e VAULT_DEV_LISTEN_ADDRESS=0.0.0.0:8200 \
  "${VAULT_IMAGE:-hashicorp/vault:latest}" >/dev/null

wait_for http://localhost:8333/healthz
wait_for http://localhost:8200/v1/sys/health
wait_for http://localhost:8081/realms/orqivon/.well-known/openid-configuration
for n in "${names[@]}"; do docker inspect --format '{{.Name}} {{.Config.Image}}' "$n"; done

export KEYCLOAK_LIVE_URL=http://localhost:8081 S3_LIVE_URL=http://localhost:8333 VAULT_LIVE_URL=http://localhost:8200
export AWS_ACCESS_KEY_ID=live-test AWS_SECRET_ACCESS_KEY=live-test-only VAULT_TOKEN=live-test
cd services/api
../../.venv/bin/python -m pytest tests/live/test_keycloak_live.py tests/live/test_storage_live.py -v -rs
