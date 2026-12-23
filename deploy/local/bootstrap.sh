#!/usr/bin/env bash
# Posterra one-command local install.
#
#   ./deploy/local/bootstrap.sh            # auto-detects the profile
#   PROFILE=dgx-spark ./deploy/local/bootstrap.sh
#   PROFILE=personal  ./deploy/local/bootstrap.sh
#
# Creates the cluster (if missing), points in-cluster DNS at Traefik, installs
# the Posterra Helm chart, and prints the URLs and sign-in details.
#
#   personal   k3d cluster (k3s in Docker); models from Ollama on the host.
#   dgx-spark  k3s directly on DGX OS with GPU scheduling (k3s-gpu.sh); vLLM and
#              Ollama run as GPU pods. The first install downloads the models.
#   dgx-spark-shared
#              k3d on a Spark whose GPU is already used by a vLLM server in
#              Docker (for example an existing gpt-oss-120b stack). No sudo.
#              The gateway calls that vLLM; Ollama runs as a small CPU pod.
#
# Environment:
#   PROFILE         personal | dgx-spark | dgx-spark-shared (default: auto)
#   CLUSTER_TYPE    k3d | k3s (default: k3s for dgx-spark, k3d otherwise)
#   CLUSTER_NAME    k3d cluster name (default: posterra)
#   NAMESPACE       Kubernetes namespace (default: posterra)
#   POSTERRA_DATA_DIR   host folder for persistent volumes (default: ~/.posterra/storage)
#   PULL_MODELS     1 to pull missing Ollama models on the host (default: 1)
#   EXTRA_VALUES    extra values file(s), space separated
#   HELM_TIMEOUT    helm --timeout (default: 20m, 60m for dgx-spark)
#   POSTERRA_BASE_DOMAIN  public base domain (default: the one the release already uses, else posterra.localtest.me).
#                   For access from other machines use <ip-with-dashes>.sslip.io.
#   K3D_HTTP_BIND   host address for Traefik's port 80 (personal default: 127.0.0.1).
#                   Set it to a Tailscale or LAN IP to limit who can reach Posterra.
#   K3D_HTTPS       1 to also publish port 443 (default: 1)
#   K3D_NETWORK     existing Docker network to put the k3d node on, so pods
#                   can reach containers there (dgx-spark-shared needs this)
#   BUILD_IMAGES    1 to build the Posterra images locally and load them into the
#                   cluster (default: 1). Set 0 when they come from a registry.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CHART="$ROOT/deploy/helm/posterra"
CLUSTER_NAME="${CLUSTER_NAME:-posterra}"
NAMESPACE="${NAMESPACE:-posterra}"
RELEASE="${RELEASE:-posterra}"
POSTERRA_DATA_DIR="${POSTERRA_DATA_DIR:-$HOME/.posterra/storage}"
PULL_MODELS="${PULL_MODELS:-1}"
OLLAMA_LOCAL="${OLLAMA_LOCAL:-http://127.0.0.1:11434}"

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
info() { printf '  %s\n' "$*"; }
warn() { printf '\033[33m  ! %s\033[0m\n' "$*"; }
die()  { printf '\033[31m  x %s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- profile
if [[ -z "${PROFILE:-}" ]]; then
  PROFILE=personal
  if [[ "$(uname -m)" == "aarch64" ]] && command -v nvidia-smi >/dev/null 2>&1 \
     && nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | grep -qi "GB10"; then
    PROFILE=dgx-spark
  fi
fi
VALUES=(-f "$CHART/values-personal.yaml")
case "$PROFILE" in
  personal)  CLUSTER_TYPE="${CLUSTER_TYPE:-k3d}"; HELM_TIMEOUT="${HELM_TIMEOUT:-20m}" ;;
  dgx-spark) CLUSTER_TYPE="${CLUSTER_TYPE:-k3s}"; HELM_TIMEOUT="${HELM_TIMEOUT:-60m}"
             VALUES+=(-f "$CHART/values-dgx-spark.yaml") ;;
  dgx-spark-shared)
             CLUSTER_TYPE="${CLUSTER_TYPE:-k3d}"; HELM_TIMEOUT="${HELM_TIMEOUT:-30m}"
             VALUES+=(-f "$CHART/values-dgx-spark-shared.yaml") ;;
  *) die "Unknown PROFILE '$PROFILE' (use personal, dgx-spark or dgx-spark-shared)" ;;
esac
USER_VALUES=()
for f in ${EXTRA_VALUES:-}; do USER_VALUES+=(-f "$f"); done
[[ -n "${POSTERRA_BASE_DOMAIN:-}" ]] && USER_VALUES+=(--set "global.baseDomain=$POSTERRA_BASE_DOMAIN")
bold "Profile: $PROFILE on $CLUSTER_TYPE ($(uname -s) $(uname -m))"

# ---------------------------------------------------------------- prerequisites
bold "Checking prerequisites"
need() {
  command -v "$1" >/dev/null 2>&1 || die "$1 is not installed. $2"
  info "$1: found"
}
need kubectl "Install: https://kubernetes.io/docs/tasks/tools/"
need helm    "Install: https://helm.sh/docs/intro/install/"
case "$CLUSTER_TYPE" in
  k3d)
    need docker "Install Docker Engine or Docker Desktop."
    need k3d    "Install: curl -s https://raw.githubusercontent.com/k3d-io/k3d/main/install.sh | bash"
    docker info >/dev/null 2>&1 || die "Docker is not running, or this user cannot reach it (try: sudo usermod -aG docker \$USER, then log in again)." ;;
  k3s) ;;
  *) die "Unknown CLUSTER_TYPE '$CLUSTER_TYPE' (use k3d or k3s)" ;;
esac

# Render the gateway config once to learn which Ollama models the profile uses.
OLLAMA_MODELS="$(helm template "$RELEASE" "$CHART" --kube-version 1.33.0 "${VALUES[@]}" "${USER_VALUES[@]}" --set platform.enabled=false \
  --show-only templates/litellm.yaml 2>/dev/null \
  | sed -n 's#^ *model: ollama\(_chat\)\{0,1\}/\(.*\)$#\2#p' | sort -u || true)"
OLLAMA_MODE="$(helm template "$RELEASE" "$CHART" --kube-version 1.33.0 "${VALUES[@]}" "${USER_VALUES[@]}" --set platform.enabled=false \
  --show-only templates/litellm.yaml 2>/dev/null | grep -c 'host.k3d.internal:11434' || true)"

# ---------------------------------------------------------------- Ollama on the host
if [[ "$OLLAMA_MODE" != "0" ]]; then
  bold "Checking Ollama on the host"
  if curl -fsS --max-time 3 "$OLLAMA_LOCAL/api/version" >/dev/null 2>&1; then
    info "Ollama is running ($(curl -fsS "$OLLAMA_LOCAL/api/version"))"
    if [[ "$PULL_MODELS" == "1" ]] && command -v ollama >/dev/null 2>&1; then
      present="$(ollama list 2>/dev/null | awk 'NR>1 {print $1}')"
      for m in $OLLAMA_MODELS; do
        if grep -qx -e "$m" -e "$m:latest" <<<"$present"; then
          info "model $m: present"
        else
          info "model $m: pulling (this can take a while)"
          ollama pull "$m"
        fi
      done
    else
      info "Models the profile expects: ${OLLAMA_MODELS//$'\n'/ }"
    fi
  else
    warn "Ollama is not reachable at $OLLAMA_LOCAL."
    warn "Install it (https://ollama.com/download) and pull: ${OLLAMA_MODELS//$'\n'/ }"
    warn "Continuing: the stack installs, model calls fail until Ollama is up."
  fi
fi

# ---------------------------------------------------------------- cluster
if [[ "$CLUSTER_TYPE" == "k3s" ]]; then
  bold "Cluster: k3s with NVIDIA GPU scheduling"
  "$ROOT/deploy/local/k3s-gpu.sh"
  export KUBECONFIG="${KUBECONFIG_OUT:-$HOME/.kube/posterra-k3s.yaml}"
else
  bold "Cluster: k3d '$CLUSTER_NAME'"
  if k3d cluster list "$CLUSTER_NAME" >/dev/null 2>&1; then
    info "exists, starting it if stopped"
    k3d cluster start "$CLUSTER_NAME" >/dev/null 2>&1 || true
  else
    mkdir -p "$POSTERRA_DATA_DIR"
    k3d_config="$(mktemp)"
    if [[ "$PROFILE" == personal ]]; then
      K3D_HTTP_BIND="${K3D_HTTP_BIND:-127.0.0.1}"
    fi
    bind="${K3D_HTTP_BIND:+$K3D_HTTP_BIND:}"
    sed -e "s#- port: 80:80#- port: ${bind}80:80#" -e "s#- port: 443:443#- port: ${bind}443:443#" \
      "$ROOT/deploy/local/k3d-cluster.yaml" > "$k3d_config"
    if [[ "${K3D_HTTPS:-1}" != "1" ]]; then
      sed -i "/- port: .*443:443/,+1d" "$k3d_config"
    fi
    k3d cluster create "$CLUSTER_NAME" --config "$k3d_config" \
      ${K3D_NETWORK:+--network "$K3D_NETWORK"} \
      --volume "$POSTERRA_DATA_DIR:/var/lib/rancher/k3s/storage@server:0"
    rm -f "$k3d_config"
  fi
  kubectl config use-context "k3d-$CLUSTER_NAME" >/dev/null
fi
kubectl wait --for=condition=Ready node --all --timeout=180s >/dev/null

# On an upgrade, keep the base domain the release already uses (for example
# one set by an earlier EXTRA_VALUES file), so re-running this script never
# moves Posterra back to the default address. EXTRA_VALUES and POSTERRA_BASE_DOMAIN
# still win because they come after it.
if helm status "$RELEASE" -n "$NAMESPACE" >/dev/null 2>&1; then
  prev_domain="$(helm get values "$RELEASE" -n "$NAMESPACE" -a -o yaml 2>/dev/null \
    | awk '/^global:/{g=1;next} /^[^ ]/{g=0} g && /^  baseDomain:/{print $2; exit}' | tr -d "\"'")"
  if [[ -n "$prev_domain" ]]; then
    prev_values="$(mktemp)"
    trap 'rm -f "$prev_values"' EXIT
    printf 'global:\n  baseDomain: "%s"\n' "$prev_domain" > "$prev_values"
    VALUES+=(-f "$prev_values")
    info "Upgrade: keeping base domain $prev_domain"
  fi
fi
VALUES+=("${USER_VALUES[@]}")

# In-cluster DNS: *.<baseDomain> -> Traefik, so pods can use the public URLs.
BASE_DOMAIN="$(helm template "$RELEASE" "$CHART" --kube-version 1.33.0 "${VALUES[@]}" \
  --show-only templates/keycloak.yaml 2>/dev/null | sed -n 's#^ *- host: "auth\.\(.*\)"$#\1#p' | head -1)"
BASE_DOMAIN="${BASE_DOMAIN:-posterra.localtest.me}"
DOMAIN_REGEX="${BASE_DOMAIN//./\\\\.}"
sed "s#\${POSTERRA_BASE_DOMAIN_REGEX}#$DOMAIN_REGEX#" "$ROOT/deploy/local/coredns-custom.yaml" | kubectl apply -f - >/dev/null
kubectl -n kube-system rollout restart deployment coredns >/dev/null
kubectl -n kube-system rollout status deployment coredns --timeout=120s >/dev/null
info "DNS: *.$BASE_DOMAIN -> Traefik inside the cluster"

# ---------------------------------------------------------------- Posterra images
# The Platform API image (with the admin console) is built from this checkout
# and loaded straight into the cluster: no registry needed.
PLATFORM_IMAGE="$(helm template "$RELEASE" "$CHART" --kube-version 1.33.0 "${VALUES[@]}" \
  --show-only templates/platform.yaml 2>/dev/null | sed -n 's#^ *image: "\{0,1\}\([^"]*platform-api[^"]*\)"\{0,1\}$#\1#p' | head -1)"
if [[ "${BUILD_IMAGES:-1}" == "1" && -n "$PLATFORM_IMAGE" ]]; then
  bold "Building $PLATFORM_IMAGE"
  command -v docker >/dev/null 2>&1 || die "docker is needed to build the Posterra images (or set BUILD_IMAGES=0 and use a registry)."
  docker build -q -f "$ROOT/platform-api/Dockerfile" -t "$PLATFORM_IMAGE" "$ROOT" >/dev/null
  # The tag stays the same, so pass the build's ID: helm rolls the Platform API,
  # Connector Hub and mock SaaS pods only when the image really changed.
  VALUES+=(--set-string "platform.image.buildId=$(docker image inspect -f '{{.Id}}' "$PLATFORM_IMAGE")")
  if [[ "$CLUSTER_TYPE" == "k3d" ]]; then
    k3d image import "$PLATFORM_IMAGE" -c "$CLUSTER_NAME" >/dev/null
  else
    docker save "$PLATFORM_IMAGE" | sudo k3s ctr images import - >/dev/null
  fi
  info "loaded into the cluster"
fi

# ---------------------------------------------------------------- install
bold "Installing Posterra (helm, timeout $HELM_TIMEOUT)"
[[ "$PROFILE" == "dgx-spark" ]] && info "First install downloads the vLLM and Ollama models; follow with: kubectl -n $NAMESPACE logs -f deploy/posterra-vllm"
helm upgrade --install "$RELEASE" "$CHART" -n "$NAMESPACE" --create-namespace \
  "${VALUES[@]}" --wait --timeout "$HELM_TIMEOUT"

# ---------------------------------------------------------------- model reachability
if [[ "$OLLAMA_MODE" != "0" ]]; then
  bold "Checking that the cluster can reach Ollama on the host"
  if kubectl -n "$NAMESPACE" run posterra-ollama-check --rm -i --restart=Never --quiet \
       --image=docker.io/curlimages/curl:8.17.0 --command -- \
       curl -fsS --max-time 5 http://host.k3d.internal:11434/api/version >/dev/null 2>&1; then
    info "reachable"
  else
    warn "The cluster cannot reach Ollama at host.k3d.internal:11434."
    warn "On Linux Ollama listens on 127.0.0.1 only. Make it listen on the Docker bridge:"
    warn "  sudo systemctl edit ollama   # add: [Service]  Environment=\"OLLAMA_HOST=0.0.0.0:11434\""
    warn "  sudo systemctl restart ollama"
    warn "Then block port 11434 from your network (for example: sudo ufw deny in on <lan-if> to any port 11434)."
  fi
fi

# ---------------------------------------------------------------- summary
bold "Posterra is up"
# Studio and traces are add-ons (docs/install/add-ons.md): list only what's installed.
workloads=$(kubectl -n "$NAMESPACE" get deploy -o name)
has() { grep -q -- "-$1\$" <<<"$workloads"; }
has langflow && info "Studio (builders):       http://studio.$BASE_DOMAIN"
info "Admin console:           http://console.$BASE_DOMAIN"
info "Gateway admin (LiteLLM): http://gateway.$BASE_DOMAIN/ui   (break-glass)"
has langfuse-web && info "Traces (Langfuse):       http://traces.$BASE_DOMAIN"
info "Sign-in (Keycloak):      http://auth.$BASE_DOMAIN/realms/posterra/account"
has langflow || info "Studio, traces and dashboards are add-ons: see docs/install/add-ons.md"
echo
keys="posterra-admin-password posterra-builder-password"
has langflow && keys="$keys langflow-superuser-password"
for key in $keys; do
  info "Retrieve $key privately: kubectl -n $NAMESPACE get secret $RELEASE-secrets -o jsonpath='{.data.$key}' | base64 -d"
done
info "Gateway UI       admin      / (master key) kubectl -n $NAMESPACE get secret $RELEASE-secrets -o jsonpath='{.data.litellm-master-key}' | base64 -d"
echo
[[ "$CLUSTER_TYPE" == "k3s" ]] && info "kubectl access:  export KUBECONFIG=$KUBECONFIG"
info "Run the end-to-end check:  helm test $RELEASE -n $NAMESPACE --logs"
