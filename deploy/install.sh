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
# input_with_default <value> <question> <default>: the value if set; otherwise ask,
# and Enter takes the default. Without a terminal, the default.
input_with_default() {
  local value
  if [[ -n "$1" ]]; then printf '%s' "$1"; return; fi
  if [[ -t 0 ]]; then
    read -r -p "$2 [$3]: " value || fail "Input ended. Run the installer in a terminal or supply the documented environment variables."
  fi
  printf '%s' "${value:-$3}"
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

# How people reach Posterra (docs/install/guided.md#how-people-reach-posterra):
# - public: a public name, with a Let's Encrypt certificate the installer gets
#   and renews (one VM; ports 80 and 443 open to the internet);
# - certificate: the organisation's own certificate, from files or a Secret;
# - internal: no public DNS or open ports; a certificate authority made on the
#   VM issues and renews the certificate, and the admin trusts its file.
access="${POSTERRA_ACCESS:-}"
if [[ -z "$access" && "$target" == vm ]]; then
  if [[ -t 0 ]]; then
    info 'How will people reach Posterra?'
    info "  1. A public name, with a free certificate from Let's Encrypt (ports 80 and 443 open to the internet)"
    info '  2. Our own certificate (you have its certificate and key files)'
    info '  3. Internal only: no public DNS or open ports, Posterra makes its own certificate authority'
    access="$(ask 'Choose 1, 2, or 3')"
  else
    access=public # Unattended installs from before 0.8 keep working.
  fi
fi
case "${access:-certificate}" in
  1|public) access=public ;;
  2|certificate) access=certificate ;;
  3|internal) access=internal ;;
  *) fail 'Choose public, certificate, or internal for POSTERRA_ACCESS.' ;;
esac
[[ "$target" == vm || "$access" == certificate ]] ||
  fail "On AKS and EKS your cloud team provides the certificate: leave POSTERRA_ACCESS unset or set it to certificate."

auto_name=''
if [[ "$access" == internal ]]; then
  # The VM's own address on its network, from the route it uses to leave it.
  default_ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") {print $(i + 1); exit}}' || true)"
  [[ -n "$default_ip" ]] || default_ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
  if [[ -n "$default_ip" ]]; then
    endpoint="$(input_with_default "${POSTERRA_ENDPOINT:-}" 'Address people on your network will use to reach this VM' "$default_ip")"
  else
    endpoint="$(required_input "${POSTERRA_ENDPOINT:-}" 'Address people on your network will use to reach this VM')"
  fi
  if [[ "$endpoint" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    # sslip.io answers <a-b-c-d>.sslip.io, and any name under it, with a.b.c.d.
    auto_name="${endpoint//./-}.sslip.io"
    domain="$(input_with_default "${POSTERRA_DOMAIN:-}" "Domain for Posterra in your internal DNS, or Enter for an automatic name that points at $endpoint" "$auto_name")"
  else
    domain="$(required_input "${POSTERRA_DOMAIN:-}" 'Domain for Posterra in your internal DNS, for example posterra.corp.example.com')"
  fi
  [[ "$domain" == "$auto_name" ]] || auto_name=''
else
  domain="$(required_input "${POSTERRA_DOMAIN:-}" 'Posterra domain, for example posterra.example.com')"
  case "$target/$access" in
    vm/public) question='Public IP address of this VM' ;;
    vm/*) question='IP address or DNS name people will use to reach this VM' ;;
    *) question='IP address or DNS name of the shared ingress' ;;
  esac
  endpoint="$(required_input "${POSTERRA_ENDPOINT:-}" "$question")"
fi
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

# The organisation's own certificate, from files. Checked here, before anything
# is installed; loaded into the cluster once it exists. On AKS and EKS the cloud
# team can instead create the Secret, as before.
cert_file="${POSTERRA_TLS_CERT_FILE:-}"
key_file="${POSTERRA_TLS_KEY_FILE:-}"
ca_file="${POSTERRA_TLS_CA_FILE:-}"
if [[ "$access" == certificate && -z "$cert_file" && -t 0 ]]; then
  if [[ "$target" == vm ]]; then
    cert_file="$(ask "Certificate file (PEM, for *.$domain, with any intermediate certificates)")"
  else
    read -r -p "Certificate file for *.$domain (PEM), or Enter if your cloud team created Secret $tls_secret: " cert_file ||
      fail 'Input ended. Set POSTERRA_TLS_CERT_FILE and POSTERRA_TLS_KEY_FILE, or create the Secret, for an unattended install.'
  fi
  if [[ -n "$cert_file" ]]; then
    key_file="$(required_input "$key_file" 'Private key file (PEM)')"
    if [[ -z "$ca_file" ]]; then
      read -r -p "Your organisation's certificate authority file, if it issued the certificate (Enter if a public authority did): " ca_file ||
        fail 'Input ended. Set POSTERRA_TLS_CA_FILE, or leave it unset for a public certificate authority.'
    fi
  fi
fi
[[ "$access" != certificate || "$target" != vm || -n "$cert_file" ]] ||
  fail 'Set POSTERRA_TLS_CERT_FILE and POSTERRA_TLS_KEY_FILE to your certificate and key files.'
if [[ -n "$cert_file" ]]; then
  need openssl
  [[ -n "$key_file" ]] || fail 'Set POSTERRA_TLS_KEY_FILE to the private key for the certificate.'
  for file in "$cert_file" "$key_file" ${ca_file:+"$ca_file"}; do
    [[ -f "$file" && -r "$file" ]] || fail "Cannot read $file."
  done
  openssl x509 -in "$cert_file" -noout 2>/dev/null || fail "$cert_file is not a PEM certificate."
  openssl x509 -in "$cert_file" -noout -checkend 86400 >/dev/null ||
    fail "The certificate in $cert_file has expired or expires within a day."
  [[ "$(openssl x509 -in "$cert_file" -noout -pubkey | openssl sha256)" == "$(openssl pkey -in "$key_file" -pubout 2>/dev/null | openssl sha256)" ]] ||
    fail "The private key in $key_file doesn't belong to the certificate in $cert_file."
  # Essentials needs these names. The add-ons' names (studio, traces, grafana) are
  # warned about, so a certificate made only for Essentials still installs.
  for host in "${hosts[@]}"; do
    if [[ "$(openssl x509 -in "$cert_file" -noout -checkhost "$host.$domain")" != *'does match'* ]]; then
      case "$host" in
        auth|console|gateway|connectors) fail "The certificate doesn't cover $host.$domain. Use one for *.$domain." ;;
        *) info "Note: the certificate doesn't cover $host.$domain, which an add-on uses." ;;
      esac
    fi
  done
  if [[ -n "$ca_file" ]]; then
    openssl verify -CAfile "$ca_file" -untrusted "$cert_file" "$cert_file" >/dev/null 2>&1 ||
      fail "The certificate in $cert_file was not issued by the authority in $ca_file."
  fi
fi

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

if [[ -n "$auto_name" ]] && ! check_dns; then
  fail "This network's DNS doesn't answer for $auto_name. Run the installer again and enter a domain from your internal DNS, or set POSTERRA_DOMAIN."
fi
while ! check_dns; do
  if [[ "$access" == internal ]]; then
    info "In your internal DNS, add this record:"
  else
    info "In your DNS provider, add this record:"
  fi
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

# HTTPS. The installer manages the certificate with cert-manager for public and
# internal access; Certificate posterra-https marks a certificate it manages.
has_certificate() {
  "${kube[@]}" get crd certificates.cert-manager.io >/dev/null 2>&1 &&
    "${kube[@]}" -n "$namespace" get certificate posterra-https >/dev/null 2>&1
}
ensure_cert_manager() {
  if ! "${kube[@]}" get crd certificates.cert-manager.io >/dev/null 2>&1; then
    info 'Installing cert-manager to issue and renew HTTPS certificates.'
    "${hel[@]}" upgrade --install cert-manager oci://quay.io/jetstack/charts/cert-manager \
      -n cert-manager --create-namespace --version "$cert_manager_version" --set crds.enabled=true --wait --timeout 5m
  fi
}
# certificate_for <issuer>: Certificate posterra-https for every Posterra name.
certificate_for() {
  cat <<MANIFEST
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: posterra-https
spec:
  secretName: "$tls_secret"
  issuerRef:
    name: "$1"
    kind: Issuer
  dnsNames:
MANIFEST
  for host in "${hosts[@]}"; do printf '    - "%s.%s"\n' "$host" "$domain"; done
}

auto_tls=0
if [[ "$access" == public ]]; then
  auto_tls=1
  # A Secret someone made without the installer (before 0.8, the way to use your
  # own certificate on a VM) is kept.
  if ! has_certificate && "${kube[@]}" -n "$namespace" get secret "$tls_secret" >/dev/null 2>&1; then auto_tls=0; fi
fi
if [[ -n "$cert_file" ]]; then
  # Your own certificate: run the installer again with new files to replace it.
  if has_certificate; then "${kube[@]}" -n "$namespace" delete certificate posterra-https >/dev/null; fi
  "${kube[@]}" -n "$namespace" create secret tls "$tls_secret" --cert "$cert_file" --key "$key_file" \
    --dry-run=client -o yaml | "${kube[@]}" -n "$namespace" apply -f - >/dev/null
  if [[ -n "$ca_file" ]]; then
    ca_secret="${ca_secret:-posterra-ca}"
    "${kube[@]}" -n "$namespace" create secret generic "$ca_secret" --from-file=ca.crt="$ca_file" \
      --dry-run=client -o yaml | "${kube[@]}" -n "$namespace" apply -f - >/dev/null
  fi
  info "Loaded your certificate into Secret $tls_secret."
elif [[ "$auto_tls" == 1 ]]; then
  email="$(required_input "${POSTERRA_CERT_EMAIL:-}" 'Email for certificate notices')"
  [[ "$email" =~ ^[[:alnum:].+_-]+@[[:alnum:].-]+\.[[:alpha:]]{2,}$ ]] || fail 'Enter a valid certificate contact email.'
  ensure_cert_manager
  {
    cat <<MANIFEST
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
MANIFEST
    certificate_for posterra-https
  } > "$temp/tls.yaml"
  "${kube[@]}" -n "$namespace" apply -f "$temp/tls.yaml"
  if ! "${kube[@]}" -n "$namespace" wait --for=condition=Ready certificate/posterra-https --timeout=5m; then
    "${kube[@]}" -n "$namespace" get certificate,order,challenge
    fail "HTTPS is pending. Check DNS and that port 80 is reachable from the internet, then run the same installer again."
  fi
elif [[ "$access" == internal ]]; then
  # A certificate authority of this installation's own, kept in Secret
  # posterra-internal-ca (its key never leaves the cluster, and is never
  # replaced, so devices that trust it keep trusting it). It issues the HTTPS
  # certificate, which cert-manager renews before it expires.
  ensure_cert_manager
  {
    cat <<MANIFEST
apiVersion: cert-manager.io/v1
kind: Issuer
metadata:
  name: posterra-internal-root
spec:
  selfSigned: {}
---
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: posterra-internal-ca
spec:
  isCA: true
  commonName: "Posterra certificate authority for $domain"
  secretName: posterra-internal-ca
  duration: 87600h # 10 years
  privateKey:
    algorithm: ECDSA
    size: 256
    rotationPolicy: Never
  issuerRef:
    name: posterra-internal-root
    kind: Issuer
---
apiVersion: cert-manager.io/v1
kind: Issuer
metadata:
  name: posterra-internal
spec:
  ca:
    secretName: posterra-internal-ca
---
MANIFEST
    certificate_for posterra-internal
  } > "$temp/tls.yaml"
  "${kube[@]}" -n "$namespace" apply -f "$temp/tls.yaml" >/dev/null
  if ! "${kube[@]}" -n "$namespace" wait --for=condition=Ready certificate/posterra-internal-ca certificate/posterra-https --timeout=5m; then
    "${kube[@]}" -n "$namespace" get certificate,certificaterequest
    fail "The internal certificate is pending. Check the cert-manager pods, then run the same installer again."
  fi
  # The issued certificate's Secret carries the authority as ca.crt (and not its
  # key), for the parts of Posterra that call the sign-in address.
  ca_secret="${ca_secret:-$tls_secret}"
  ca_out="$PWD/posterra-ca.crt"
  "${kube[@]}" -n "$namespace" get secret posterra-internal-ca -o jsonpath='{.data.tls\.crt}' | base64 -d > "$temp/ca.crt"
  [[ -s "$temp/ca.crt" ]] || fail 'Could not read the certificate authority. Run the same installer again.'
  if ! install -m 0644 "$temp/ca.crt" "$ca_out" 2>/dev/null; then
    ca_out="$HOME/posterra-ca.crt"
    install -m 0644 "$temp/ca.crt" "$ca_out"
  fi
  ca_file="$temp/ca.crt"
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
trust=()
if [[ -n "$ca_file" ]]; then trust=(--cacert "$ca_file"); fi
if ! curl "${trust[@]}" -fsS --retry 4 --retry-connrefused --max-time 15 "$issuer/.well-known/openid-configuration" > "$temp/oidc.json" ||
  ! python3 -c 'import json, sys; sys.exit(json.load(sys.stdin).get("issuer") != sys.argv[1])' "$issuer" < "$temp/oidc.json"; then
  fail "The deployed sign-in endpoint is not reachable over HTTPS at $issuer. Check ingress and the TLS certificate."
fi
console_status="$(curl "${trust[@]}" -fsSL --max-redirs 10 --max-time 30 -o /dev/null -w '%{http_code}' "$console/docs")" ||
  fail "The console is not reachable over HTTPS at $console. Check ingress and the TLS certificate."
[[ "$console_status" == 200 ]] || fail "The console sign-in flow returned HTTP $console_status."
info ''
info 'Posterra is ready to sign in.'
if [[ "$access" == internal ]]; then
  info ''
  info "Posterra made its own certificate authority. Trust it on each computer that opens Posterra,"
  info "the way you trust your organisation's own authority: $ca_out"
  info 'See "Trust the certificate authority" in docs/install/guided.md. Until then, browsers warn about the certificate.'
  info ''
fi
info "Open $console/docs and sign in as posterra-admin with your chosen password."
info 'In Getting started, connect a model provider before running your first agent.'
