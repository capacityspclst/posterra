#!/usr/bin/env bash
# Single-node k3s with NVIDIA GPU scheduling, for the DGX Spark (or any Linux
# machine with an NVIDIA GPU and the NVIDIA Container Toolkit).
#
# Called by bootstrap.sh when CLUSTER_TYPE=k3s (the default for PROFILE=dgx-spark).
# Needs sudo for the k3s install. Safe to re-run.
#
# What it does:
#   1. Installs k3s (pinned) with the NVIDIA container runtime as the default runtime.
#   2. Copies the kubeconfig to ~/.kube/posterra-k3s.yaml for the current user.
#   3. Installs the NVIDIA device plugin with time-slicing, so vLLM and Ollama
#      pods can share the one GB10 GPU (memory is budgeted in values-dgx-spark.yaml).
set -euo pipefail

K3S_VERSION="${K3S_VERSION:-v1.33.13+k3s1}"
DEVICE_PLUGIN_VERSION="${DEVICE_PLUGIN_VERSION:-0.17.1}"
GPU_SLICES="${GPU_SLICES:-4}"
KUBECONFIG_OUT="${KUBECONFIG_OUT:-$HOME/.kube/posterra-k3s.yaml}"

info() { printf '  %s\n' "$*"; }
die()  { printf '\033[31m  x %s\033[0m\n' "$*" >&2; exit 1; }

command -v nvidia-smi >/dev/null 2>&1 || die "nvidia-smi not found: this script needs an NVIDIA GPU and driver."
command -v nvidia-container-runtime >/dev/null 2>&1 \
  || die "NVIDIA Container Toolkit not found (DGX OS ships it). Install: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html"

"$(dirname "${BASH_SOURCE[0]}")/../apparmor/apply.sh"
if command -v k3s >/dev/null 2>&1; then
  info "k3s already installed ($(k3s --version | head -1))"
else
  info "installing k3s $K3S_VERSION (sudo)"
  curl -sfL https://get.k3s.io | sudo env INSTALL_K3S_VERSION="$K3S_VERSION" sh -s - \
    --default-runtime nvidia \
    --write-kubeconfig-mode 0600
fi

mkdir -p "$(dirname "$KUBECONFIG_OUT")"
# shellcheck disable=SC2024  # read as root, write as the current user
sudo cat /etc/rancher/k3s/k3s.yaml > "$KUBECONFIG_OUT"
chmod 600 "$KUBECONFIG_OUT"
export KUBECONFIG="$KUBECONFIG_OUT"
kubectl wait --for=condition=Ready node --all --timeout=180s >/dev/null
info "kubeconfig: $KUBECONFIG_OUT"

# k3s detects the NVIDIA runtime and creates RuntimeClass "nvidia"; check it.
kubectl get runtimeclass nvidia >/dev/null 2>&1 || die "k3s did not detect the NVIDIA runtime. Check: sudo grep -i nvidia /var/lib/rancher/k3s/agent/etc/containerd/config.toml"

info "installing NVIDIA device plugin $DEVICE_PLUGIN_VERSION with $GPU_SLICES time slices"
helm repo add nvdp https://nvidia.github.io/k8s-device-plugin >/dev/null 2>&1 || true
helm repo update nvdp >/dev/null
cat > /tmp/posterra-nvdp-values.yaml <<EOF
runtimeClassName: nvidia
config:
  map:
    default: |-
      version: v1
      sharing:
        timeSlicing:
          resources:
            - name: nvidia.com/gpu
              replicas: ${GPU_SLICES}
EOF
helm upgrade --install nvdp nvdp/nvidia-device-plugin -n nvidia-device-plugin --create-namespace \
  --version "$DEVICE_PLUGIN_VERSION" -f /tmp/posterra-nvdp-values.yaml --wait --timeout 5m >/dev/null

for _ in $(seq 1 30); do
  gpus="$(kubectl get nodes -o jsonpath='{.items[0].status.allocatable.nvidia\.com/gpu}' 2>/dev/null || true)"
  if [[ -n "$gpus" && "$gpus" != "0" ]]; then info "GPU slices allocatable: $gpus"; exit 0; fi
  sleep 5
done
die "the node does not advertise nvidia.com/gpu; check: kubectl -n nvidia-device-plugin logs ds/nvdp-nvidia-device-plugin"
