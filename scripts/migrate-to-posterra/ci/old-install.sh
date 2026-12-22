#!/usr/bin/env bash
# The migration test's starting point (R3): an install under the old names, made by
# that release's own installer on this VM, the way a customer made it.
#
#   old-install.sh OLD_SOURCE_DIR DOMAIN ADMIN_PASSWORD_FILE
#
# HTTPS uses a certificate authority made for the run, given to the installer as an
# organisation's own authority would be (as the install test does). Then a small
# model in the cluster, so the test can call the gateway and run agents.
set -euo pipefail

src="$1" domain="$2" password_file="$3"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cd "$work"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=Migration test CA" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -keyout ca.key -out ca.crt 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=*.${domain}" -keyout tls.key -out tls.csr 2>/dev/null
printf 'subjectAltName=DNS:*.%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n' "$domain" > ext.cnf
openssl x509 -req -in tls.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 2 -extfile ext.cnf -out tls.crt 2>/dev/null
kubectl create namespace loom
kubectl -n loom create secret tls loom-tls --cert tls.crt --key tls.key
kubectl -n loom create secret generic loom-ca --from-file=ca.crt
sudo cp ca.crt /usr/local/share/ca-certificates/migration-test.crt
sudo update-ca-certificates >/dev/null

POSTERRA_TARGET=vm POSTERRA_ENDPOINT=127.0.0.1 POSTERRA_DOMAIN="$domain" POSTERRA_TLS_CA_SECRET=loom-ca \
  POSTERRA_PASSWORD_FILE="$password_file" "$src/deploy/install.sh" < /dev/null

helm upgrade loom "$src/deploy/helm/loom" -n loom --reuse-values -f "$here/old-models.yaml" --wait --timeout 20m
kubectl -n loom get pods
