#!/usr/bin/env bash
# Guided Posterra install. See docs/install/guided.md.
set +x
set -euo pipefail
umask 077

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
chart="$root/deploy/helm/posterra"
namespace="${POSTERRA_NAMESPACE:-posterra}"
release=posterra
password_secret=posterra-initial-admin
tls_secret="${POSTERRA_TLS_SECRET:-posterra-tls}"
ca_secret="${POSTERRA_TLS_CA_SECRET:-}"
k3s_version=v1.33.13+k3s1
cert_manager_version=v1.19.6
helm_version=v3.19.0
hosts=(auth console studio gateway traces connectors grafana)
timeout="${POSTERRA_INSTALL_TIMEOUT:-20m}"

info() { printf '%s\n' "$*" >&2; }
fail() { info "$*"; exit 1; }
need() { command -v "$1" >/dev/null || fail "Install $1, then run this installer again."; }
ask() {
  local value
  read -r -p "$1: " value || fail "Input ended. Run the installer in a terminal or supply the documented environment variables."
  [[ -n "$value" ]] || fail "Enter a value and try again."
  printf '%s' "$value"
}
required_input() {
  if [[ -n "$1" ]]; then printf '%s' "$1"; else ask "$2"; fi
}

if [[ "${1:-}" == --help ]]; then
  printf '%s\n' 'Run ./deploy/install.sh to install Posterra on AKS, EKS, or a Linux VM.' \
    'For prerequisites and unattended installation, see docs/install/guided.md.'
  exit
fi
[[ $# == 0 ]] || fail "Use ./deploy/install.sh --help."
for tool in curl python3; do need "$tool"; done

if [[ -z "${POSTERRA_TARGET:-}" ]]; then
  info 'Where are you installing Posterra?'
  info '  1. Azure Kubernetes Service (AKS)'
  info '  2. Amazon Elastic Kubernetes Service (EKS)'
  info '  3. One Linux VM'
fi
case "$(required_input "${POSTERRA_TARGET:-}" 'Choose 1, 2, or 3')" in
  1|aks) target=aks ;;
  2|eks) target=eks ;;
  3|vm) target=vm ;;
  *) fail "Choose AKS, EKS, or Linux VM." ;;
esac

if [[ "$target" == vm ]]; then
  [[ "$(uname -s)" == Linux ]] || fail 'Run the VM installer on the Linux VM.'
  need sudo
else
  need kubectl
  need helm
fi

image_repository="${POSTERRA_IMAGE_REPOSITORY:-ghcr.io/capacityspclst/posterra/platform-api}"
image_tag="${POSTERRA_IMAGE_TAG:-$(awk '/^appVersion:/ {gsub(/"/, "", $2); print $2}' "$chart/Chart.yaml")}"
[[ "$image_repository" =~ ^[a-z0-9][a-z0-9./:_-]*$ && "$image_tag" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]] ||
  fail 'Enter a valid image repository and tag.'
if [[ "$image_repository" == ghcr.io/capacityspclst/posterra/platform-api ]]; then
  info "Checking the published Posterra image ($image_tag)."
  python3 - "$image_tag" <<'PYREG' || fail "The public registry did not serve Posterra $image_tag. Get a published installer bundle or ask your administrator for a matching image mirror."
import json
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen

repo = "capacityspclst/posterra/platform-api"
try:
    with urlopen(f"https://ghcr.io/token?service=ghcr.io&scope=repository:{repo}:pull", timeout=10) as response:
        token = json.load(response)["token"]
    request = Request(
        f"https://ghcr.io/v2/{repo}/manifests/{sys.argv[1]}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json",
        },
        method="HEAD",
    )
    with urlopen(request, timeout=10):
        pass
except (URLError, OSError, ValueError, KeyError) as error:
    sys.exit(f"Registry check failed: {error}")
PYREG
fi

domain="$(required_input "${POSTERRA_DOMAIN:-}" 'Posterra domain, for example posterra.example.com')"
endpoint="$(required_input "${POSTERRA_ENDPOINT:-}" 'Public IP address or DNS name of the VM or shared ingress')"
record_type="$(python3 - "$domain" "$endpoint" "$namespace" "$tls_secret,$ca_secret" <<'PY'
import ipaddress
import re
import sys

domain, endpoint, namespace, secrets = sys.argv[1:]
label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
dns_name = rf"{label}(?:\.{label})+"
if len(domain) > 240 or not re.fullmatch(dns_name, domain):
    sys.exit("Enter a domain name without https://, a port, or a trailing dot.")
if not re.fullmatch(label, namespace) or not all(
    len(name) <= 253 and all(re.fullmatch(label, part) for part in name.split("."))
    for name in secrets.split(",") if name
):
    sys.exit("The namespace, TLS Secret or certificate authority Secret name is invalid.")
try:
    address = ipaddress.ip_address(endpoint)
except ValueError:
    if not re.fullmatch(dns_name, endpoint):
        sys.exit("Enter an IPv4 address, IPv6 address, or ingress hostname.")
    print("CNAME")
else:
    print("A" if address.version == 4 else "AAAA")
PY
)" || exit 1

# Add-ons (docs/install/add-ons.md). Essentials is the default. A choice here only
# turns add-ons on: the rest stay on auto, so running the installer again never
# removes one an install already has.
if [[ -z "${POSTERRA_ADDONS+set}" ]]; then
  info 'Posterra starts with Essentials: sign-in, the console, the model gateway and the database.'
  info 'Add-ons, each optional (you can add one later by running this installer again):'
  info '  1. Studio: the visual agent builder'
  info '  2. Traces: every agent run and model call, step by step (Langfuse)'
  info '  3. Dashboards: metrics, alerts and logs (Prometheus and Grafana)'
  read -r -p 'Add-ons to install, for example 1,3 (press Enter for none): ' POSTERRA_ADDONS ||
    fail 'Input ended. Set POSTERRA_ADDONS (for example studio,dashboards, or none) for an unattended install.'
fi
addon_flags=()
for addon in ${POSTERRA_ADDONS//,/ }; do
  case "$addon" in
    1|studio) addon_flags+=(--set langflow.enabled=true) ;;
    2|traces) addon_flags+=(--set langfuse.enabled=true) ;;
    3|dashboards) addon_flags+=(--set observability.enabled=true) ;;
    all) addon_flags+=(--set langflow.enabled=true --set langfuse.enabled=true --set observability.enabled=true) ;;
    none) ;;
    *) fail "Choose add-ons by number (1, 2, 3) or name (studio, traces, dashboards, all or none)." ;;
  esac
done

check_dns() {
  python3 - "$domain" "$endpoint" "${hosts[@]}" <<'PY'
import socket
import sys

domain, endpoint, *hosts = sys.argv[1:]
def addresses(name):
    try:
        return {item[4][0] for item in socket.getaddrinfo(name, None)}
    except socket.gaierror:
        return set()

expected = addresses(endpoint)
missing = []
for prefix in hosts:
    name = f"{prefix}.{domain}"
    actual = addresses(name)
    if not actual or not actual & expected:
        missing.append(name)
if missing:
    print("DNS is not pointing to the selected endpoint for: " + ", ".join(missing), file=sys.stderr)
    sys.exit(1)
PY
}

while ! check_dns; do
  info "In your DNS provider, add this record:"
  info "  Name: *.$domain"
  info "  Type: $record_type"
  info "  Value: $endpoint"
  info "Use the DNS provider's relative name if it appends the domain automatically."
  [[ -t 0 ]] || fail "Once DNS resolves, run the same installer again."
  read -r -p 'Press Enter to check again or Ctrl-C to exit. ' || exit 1
done

password=''
get_password() {
  if [[ -n "${POSTERRA_PASSWORD_FILE:-}" ]]; then
    [[ -f "$POSTERRA_PASSWORD_FILE" && -r "$POSTERRA_PASSWORD_FILE" ]] || fail "Cannot read POSTERRA_PASSWORD_FILE."
    password="$(<"$POSTERRA_PASSWORD_FILE")"
  else
    local confirmation
    IFS= read -r -s -p 'Set the posterra-admin password (at least 12 characters): ' password || fail 'A password is required.'
    info ''
    IFS= read -r -s -p 'Confirm the password: ' confirmation || fail 'Password confirmation is required.'
    info ''
    [[ "$password" == "$confirmation" ]] || fail 'The passwords did not match. Run the installer again.'
  fi
  [[ ${#password} -ge 12 && "$password" != *$'\n'* && "$password" != *$'\r'* ]] ||
    fail 'Use a password with at least 12 characters on one line.'
}

temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
if [[ "$target" == vm ]]; then
  auto_tls=1
  "$root/deploy/apparmor/apply.sh" || fail 'Could not load the AppArmor profile for k3s pods.'
  if ! command -v k3s >/dev/null; then
    get_password
    info "Installing k3s $k3s_version. You may be asked for your Linux password."
    curl -fsSL https://get.k3s.io -o "$temp/k3s-install.sh"
    sudo env INSTALL_K3S_VERSION="$k3s_version" sh "$temp/k3s-install.sh" --write-kubeconfig-mode 0600
  else
    sudo systemctl is-active --quiet k3s || fail 'The existing k3s server is stopped. Start it with sudo systemctl start k3s.'
  fi
  # shellcheck disable=SC2024  # Read the root-owned file into a private user file.
  sudo cat /etc/rancher/k3s/k3s.yaml > "$temp/kubeconfig"
  export KUBECONFIG="$temp/kubeconfig"
  if ! command -v kubectl >/dev/null; then
    cat > "$temp/kubectl" <<'WRAPPER'
#!/bin/sh
exec sudo k3s kubectl "$@"
WRAPPER
    chmod 700 "$temp/kubectl"
  fi
  if ! command -v helm >/dev/null; then
    case "$(uname -m)" in
      x86_64) arch=amd64 ;;
      aarch64) arch=arm64 ;;
      *) fail 'The VM installer supports amd64 and arm64.' ;;
    esac
    archive="helm-$helm_version-linux-$arch.tar.gz"
    info "Downloading Helm $helm_version."
    curl -fsSL "https://get.helm.sh/$archive" -o "$temp/$archive"
    curl -fsSL "https://get.helm.sh/$archive.sha256sum" -o "$temp/$archive.sha256sum"
    (cd "$temp" && sha256sum -c "$archive.sha256sum")
    tar -xzf "$temp/$archive" -C "$temp" "linux-$arch/helm"
    mv "$temp/linux-$arch/helm" "$temp/helm"
  fi
  export PATH="$temp:$PATH"
  context="$(kubectl config current-context)"
  ingress_class=traefik
else
  auto_tls=0
  context="${POSTERRA_CONTEXT:-$(kubectl config current-context 2>/dev/null || true)}"
  [[ -n "$context" ]] || fail 'Connect kubectl to your AKS or EKS cluster first.'
  ingress_class="${POSTERRA_INGRESS_CLASS:-}"
fi

kube=(kubectl --context "$context")
hel=(helm --kube-context "$context")
info "Installing to Kubernetes context $context, namespace $namespace."
if [[ -t 0 && "$target" != vm ]]; then
  read -r -p 'Press Enter to continue with this cluster or Ctrl-C to exit. ' || exit 1
fi
if [[ "$target" == vm ]]; then
  "${kube[@]}" wait --for=create node --all --timeout=90s >/dev/null ||
    fail "k3s has not registered its node. Check sudo journalctl -u k3s and retry."
fi
"${kube[@]}" wait --for=condition=Ready nodes --all --timeout=180s >/dev/null ||
  fail "The selected cluster has no ready nodes or could not be reached."

if [[ -z "$ingress_class" ]]; then
  ingress_class="$("${kube[@]}" get ingressclass -o json | python3 -c '
import json, sys
items = json.load(sys.stdin)["items"]
preferred = [i for i in items if i["metadata"].get("annotations", {}).get("ingressclass.kubernetes.io/is-default-class") == "true"]
choices = preferred or items
if len(choices) == 1:
    print(choices[0]["metadata"]["name"])
')"
  ingress_class="$(required_input "$ingress_class" 'Shared Kubernetes IngressClass name')"
fi
"${kube[@]}" wait --for=create "ingressclass/$ingress_class" --timeout=120s >/dev/null ||
  fail "Ingress class $ingress_class was not found. Ask your cloud team for the shared ingress class."
controller="$("${kube[@]}" get ingressclass "$ingress_class" -o jsonpath='{.spec.controller}')"
[[ "$controller" != */alb ]] ||
  fail 'This IngressClass uses an AWS ALB. Use a shared controller that reads Kubernetes TLS Secrets, or follow the advanced Helm guide for ACM.'
storage_class="${POSTERRA_STORAGE_CLASS:-}"
if [[ -n "$storage_class" ]]; then
  "${kube[@]}" get storageclass "$storage_class" >/dev/null || fail "Storage class $storage_class was not found."
else
  defaults="$("${kube[@]}" get storageclass -o json | python3 -c '
import json, sys
print(sum(i["metadata"].get("annotations", {}).get("storageclass.kubernetes.io/is-default-class") == "true" for i in json.load(sys.stdin)["items"]))
')"
  [[ "$defaults" == 1 ]] || fail 'Ask your cloud team for one default StorageClass or set POSTERRA_STORAGE_CLASS to its name.'
fi

# A release created by the guided installer retains its initial password on retry.
# helm status finds the release in any state, with Helm 3 and Helm 4.
installed=''
if "${hel[@]}" status "$release" -n "$namespace" >/dev/null 2>&1; then installed="$release"; fi
if [[ "$installed" == "$release" ]]; then
  state="$("${hel[@]}" get values "$release" -n "$namespace" -o json | python3 -c '
import json, sys
v = json.load(sys.stdin) or {}
print(v.get("keycloak", {}).get("users", {}).get("admin", {}).get("bootstrapPasswordSecret", ""))
print(v.get("global", {}).get("baseDomain", ""))
')"
  [[ "$state" == "$password_secret"$'\n'"$domain" ]] ||
    fail 'This namespace already has a Posterra release with different settings. Use its original installer or an unused namespace.'
fi

"${kube[@]}" get namespace "$namespace" >/dev/null 2>&1 ||
  "${kube[@]}" create namespace "$namespace" >/dev/null
secret="$("${kube[@]}" -n "$namespace" get secret "$password_secret" --ignore-not-found -o name)"
if [[ -z "$secret" ]]; then
  [[ -z "$installed" ]] || fail "The initial admin Secret is missing. Restore $password_secret before retrying."
  [[ -n "$password" ]] || get_password
  printf '%s' "$password" | "${kube[@]}" -n "$namespace" create secret generic "$password_secret" \
    --from-file=posterra-admin-password=/dev/stdin >/dev/null
else
  info 'Using the initial admin password already saved for this installation.'
fi
unset password

if [[ "$auto_tls" == 1 ]] && ! "${kube[@]}" -n "$namespace" get certificate posterra-https >/dev/null 2>&1 &&
  "${kube[@]}" -n "$namespace" get secret "$tls_secret" >/dev/null 2>&1; then
  auto_tls=0
fi
if [[ "$auto_tls" == 1 ]]; then
  email="$(required_input "${POSTERRA_CERT_EMAIL:-}" 'Email for certificate notices')"
  [[ "$email" =~ ^[[:alnum:].+_-]+@[[:alnum:].-]+\.[[:alpha:]]{2,}$ ]] || fail 'Enter a valid certificate contact email.'
  if ! "${kube[@]}" get crd certificates.cert-manager.io >/dev/null 2>&1; then
    info 'Installing cert-manager to obtain and renew HTTPS certificates.'
    "${hel[@]}" upgrade --install cert-manager oci://quay.io/jetstack/charts/cert-manager \
      -n cert-manager --create-namespace --version "$cert_manager_version" --set crds.enabled=true --wait --timeout 5m
  fi
  cat > "$temp/tls.yaml" <<MANIFEST
apiVersion: cert-manager.io/v1
kind: Issuer
metadata:
  name: posterra-https
spec:
  acme:
    email: "$email"
    server: https://acme-v02.api.letsencrypt.org/directory
    privateKeySecretRef:
      name: posterra-https-account
    solvers:
      - http01:
          ingress:
            ingressClassName: "$ingress_class"
            serviceType: ClusterIP
---
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: posterra-https
spec:
  secretName: "$tls_secret"
  issuerRef:
    name: posterra-https
    kind: Issuer
  dnsNames:
MANIFEST
  for host in "${hosts[@]}"; do printf '    - "%s.%s"\n' "$host" "$domain"; done >> "$temp/tls.yaml"
  "${kube[@]}" -n "$namespace" apply -f "$temp/tls.yaml"
  if ! "${kube[@]}" -n "$namespace" wait --for=condition=Ready certificate/posterra-https --timeout=5m; then
    "${kube[@]}" -n "$namespace" get certificate,order,challenge
    fail "HTTPS is pending. Check DNS and that port 80 is reachable from the internet, then run the same installer again."
  fi
fi
[[ "$("${kube[@]}" -n "$namespace" get secret "$tls_secret" --ignore-not-found -o jsonpath='{.type}')" == kubernetes.io/tls ]] ||
  fail "Ask your cloud team to provide a TLS certificate for *.$domain as Secret $tls_secret in namespace $namespace, then retry."
if [[ -n "$ca_secret" ]]; then
  [[ -n "$("${kube[@]}" -n "$namespace" get secret "$ca_secret" --ignore-not-found -o jsonpath='{.data.ca\.crt}')" ]] ||
    fail "Secret $ca_secret in namespace $namespace needs the certificate authority's certificate as ca.crt."
fi

if [[ "$target" == vm ]]; then
  # In-cluster callers use the HTTPS issuer name without taking a round trip
  # through the VM's public NAT address.
  domain_regex="${domain//./\\\\.}"
  sed "s#\${POSTERRA_BASE_DOMAIN_REGEX}#$domain_regex#" "$root/deploy/local/coredns-custom.yaml" |
    "${kube[@]}" apply -f - >/dev/null
  "${kube[@]}" -n kube-system rollout restart deployment/coredns >/dev/null
  "${kube[@]}" -n kube-system rollout status deployment/coredns --timeout=120s >/dev/null
fi

info 'Installing Posterra. The cluster will pull the release images.'
"${hel[@]}" upgrade --install "$release" "$chart" -n "$namespace" --wait --timeout "$timeout" \
  --set-string "global.baseDomain=$domain,global.tls.secretName=$tls_secret,global.tls.caSecret=$ca_secret,global.storageClass=$storage_class" \
  --set-string "platform.image.repository=$image_repository,platform.image.tag=$image_tag" \
  --set-string "ingress.className=$ingress_class,keycloak.users.admin.bootstrapPasswordSecret=$password_secret" \
  --set global.tls.enabled=true,models.ollama.mode=disabled,models.vllm.mode=disabled,smokeTest.chatCompletion=false \
  "${addon_flags[@]}" ||
  fail "The install is incomplete. Check pods with kubectl --context $context -n $namespace get pods, then run the installer again."
"${hel[@]}" test "$release" -n "$namespace" --logs --timeout 5m ||
  fail 'Posterra did not pass the service checks. Review the smoke test output and retry.'

console="https://console.$domain"
issuer="https://auth.$domain/realms/posterra"
if ! curl -fsS --retry 4 --retry-connrefused --max-time 15 "$issuer/.well-known/openid-configuration" > "$temp/oidc.json" ||
  ! python3 -c 'import json, sys; sys.exit(json.load(sys.stdin).get("issuer") != sys.argv[1])' "$issuer" < "$temp/oidc.json"; then
  fail "The deployed sign-in endpoint is not reachable over HTTPS at $issuer. Check ingress and the TLS certificate."
fi
console_status="$(curl -fsSL --max-redirs 10 --max-time 30 -o /dev/null -w '%{http_code}' "$console/docs")" ||
  fail "The console is not reachable over HTTPS at $console. Check ingress and the TLS certificate."
[[ "$console_status" == 200 ]] || fail "The console sign-in flow returned HTTP $console_status."
info ''
info 'Posterra is ready to sign in.'
info "Open $console/docs and sign in as posterra-admin with your chosen password."
info 'In Getting started, connect a model provider before running your first agent.'
