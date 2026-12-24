#!/usr/bin/env bash
# Install the Helm chart on a real Kubernetes cluster (kind, three nodes) and drive a whole delivery through
# it: with one volume shared by one API and one worker; with several of each and no shared disk, files in S3;
# and that again with the workers in gVisor.
#
#   scripts/kind-test.sh                build images, create a cluster, test, delete it
#   KEEP=1 scripts/kind-test.sh         leave the cluster for a look around
#   GVISOR= scripts/kind-test.sh        skip gVisor
#
# Needs docker, kind, kubectl and helm.
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER=orqivon NS=agentic-sdlc GVISOR=${GVISOR-1}
k() { kubectl --context "kind-$CLUSTER" -n "$NS" "$@"; }
finish() {
  status=$?
  [ -z "${forward:-}" ] || kill "$forward" 2>/dev/null || true
  if [ $status -ne 0 ]; then
    k get pods,pvc,jobs -o wide || true
    k get events --sort-by=.lastTimestamp | tail -30 || true
    k logs deploy/s3 --tail 20 || true
    for c in api worker web migrate; do
      echo "--- $c"; k logs -l "app.kubernetes.io/component=$c" --tail 60 || true
    done
  fi
  [ -n "${KEEP:-}" ] || kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true
}
trap finish EXIT

docker build -q -f infrastructure/docker/api.Dockerfile --target api -t orqivon-api:kind .
docker build -q -f infrastructure/docker/api.Dockerfile --target worker -t orqivon-worker:kind .
docker build -q -f infrastructure/docker/web.Dockerfile -t orqivon-web:kind .
kind create cluster --name "$CLUSTER" --wait 180s --config - <<'YAML'
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes: [{ role: control-plane }, { role: worker }, { role: worker }]
YAML
kind load docker-image --name "$CLUSTER" orqivon-api:kind orqivon-worker:kind orqivon-web:kind

kubectl --context "kind-$CLUSTER" create namespace "$NS"
k create deployment postgres --image=postgres:16 --port=5432
k set env deployment/postgres POSTGRES_USER=asw POSTGRES_PASSWORD=asw POSTGRES_DB=asw
k expose deployment postgres --port=5432
k rollout status deployment/postgres --timeout=180s
k create secret generic agentic-sdlc-secrets \
  --from-literal=DATABASE_URL='postgresql+psycopg://asw:asw@postgres:5432/asw' \
  --from-literal=AWS_ACCESS_KEY_ID=live-test --from-literal=AWS_SECRET_ACCESS_KEY=live-test-only
for _ in $(seq 1 30); do k exec deploy/postgres -- pg_isready -h 127.0.0.1 -U asw && break; sleep 2; done

install() {
  helm upgrade --install asw infrastructure/helm/agentic-sdlc --kube-context "kind-$CLUSTER" -n "$NS" \
    -f infrastructure/kind/values.yaml "$@" --wait --timeout 6m
}
deliver() {
  # Not through k(): killing a function in the background leaves its kubectl running.
  kubectl --context "kind-$CLUSTER" -n "$NS" port-forward svc/asw-agentic-sdlc-web 18080:8080 >/dev/null & forward=$!
  for _ in $(seq 1 30); do curl -sf localhost:18080/api/v1/ready && break; sleep 2; done
  python3 scripts/smoke_slice.py --base-url http://localhost:18080 --timeout 600
  kill "$forward"; wait "$forward" 2>/dev/null || true; forward=
}

install
k exec deploy/asw-agentic-sdlc-api -- agentic-sdlc seed >/dev/null
echo; echo "== Delivery on Kubernetes"; deliver

# The API must not be reachable from an unrelated pod: the chart's network policy.
if k run probe --image=orqivon-api:kind --restart=Never --rm -i --quiet --command -- \
  python -c "import urllib.request as u; u.urlopen('http://asw-agentic-sdlc-api:8000/api/v1/health', timeout=5)" \
  >/dev/null 2>&1; then
  echo "network policy: an unrelated pod reached the API"; exit 1
fi
echo "Network policy holds: an unrelated pod cannot reach the API"

k apply -f infrastructure/kind/s3.yaml
k expose deployment s3 --port=8333
k rollout status deployment/s3 --timeout=180s
k exec -i deploy/asw-agentic-sdlc-api -- timeout 120 python - <<'PY'
import sys, time, boto3
from botocore.config import Config
quick = Config(connect_timeout=3, read_timeout=10, retries={"max_attempts": 1})
s3 = boto3.client("s3", endpoint_url="http://s3:8333", region_name="us-east-1", config=quick)
for attempt in range(20):
    try:
        s3.create_bucket(Bucket="files")
        sys.exit(0)
    except Exception as exc:
        print("waiting for S3:", str(exc)[:200], flush=True)
        time.sleep(2)
sys.exit("S3 never answered")
PY
separate=(-f infrastructure/kind/separate-disks.yaml)
install "${separate[@]}"
k get pods -o wide
echo "== Delivery with 2 API pods, 3 workers and no shared disk"; deliver
echo "== The same after every pod is replaced by an empty one"
k rollout restart deploy/asw-agentic-sdlc-api deploy/asw-agentic-sdlc-worker
k rollout status deploy/asw-agentic-sdlc-api --timeout=300s
k rollout status deploy/asw-agentic-sdlc-worker --timeout=300s
deliver

[ -n "$GVISOR" ] || exit 0
base=https://storage.googleapis.com/gvisor/releases/release/${GVISOR_RELEASE:-latest}/$(uname -m)
work=$(mktemp -d)
curl -fsSL --remote-name-all --output-dir "$work" "$base/gvisor.tar.bz2" "$base/gvisor.tar.bz2.sha512"
(cd "$work" && sha512sum -c gvisor.tar.bz2.sha512)
mkdir "$work/bin" && tar -xjf "$work/gvisor.tar.bz2" -C "$work/bin"
for node in $(kind get nodes --name "$CLUSTER"); do
  docker cp -q "$work/bin/." "$node:/usr/local/bin/"   # runsc, its containerd shim and helper programs
  docker exec "$node" bash -c '
  if grep -q "^version = 3" /etc/containerd/config.toml; then plugin=io.containerd.cri.v1.runtime
  else plugin=io.containerd.grpc.v1.cri; fi
  printf "\n[plugins.\"%s\".containerd.runtimes.runsc]\n  runtime_type = \"io.containerd.runsc.v1\"\n" "$plugin" \
    >> /etc/containerd/config.toml
  systemctl restart containerd'
done
kubectl --context "kind-$CLUSTER" wait --for=condition=Ready node --all --timeout=120s
kubectl --context "kind-$CLUSTER" apply -f - <<'YAML'
apiVersion: node.k8s.io/v1
kind: RuntimeClass
metadata: { name: gvisor }
handler: runsc
YAML
install "${separate[@]}" --set worker.runtimeClassName=gvisor
k rollout status deploy/asw-agentic-sdlc-worker --timeout=300s
k exec deploy/asw-agentic-sdlc-worker -- dmesg 2>/dev/null | head -3 || true
kernel=$(k exec deploy/asw-agentic-sdlc-worker -- cat /proc/version)
echo "Worker kernel: $kernel"
[[ $kernel == *gVisor* || $kernel != "$(docker exec "$node" cat /proc/version)" ]]
echo "== Delivery with the worker in gVisor"; deliver
