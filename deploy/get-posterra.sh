#!/usr/bin/env bash
# Install Posterra with one command (docs/install/guided.md):
#
#   curl -fsSLO https://github.com/capacityspclst/posterra/releases/latest/download/get-posterra.sh && bash get-posterra.sh
#
# Downloads a Posterra release's source archive, checks its checksum and its
# Sigstore signature, unpacks it next to this script's working folder, and runs
# the guided installer from it (deploy/install.sh). The signature must come from
# Posterra's release workflow for that very tag, so an archive changed after the
# release, or built anywhere else, is refused before anything runs.
#
# Which release: the one this copy is attached to (the release workflow writes
# it into `release` below), or POSTERRA_VERSION, or else the latest release.
# Settings for an unattended install (POSTERRA_TARGET and the rest, see the
# guide) pass through to the installer.
#
#   bash get-posterra.sh                  download, check, unpack and install
#   bash get-posterra.sh --download-only  download, check and unpack only
set +x
set -euo pipefail

release=""
repo=capacityspclst/posterra
cosign_version=v2.6.6
# SHA-256 of the cosign binaries, from cosign's own release checksums.
cosign_sha256() {
  case "$1" in
    linux-amd64) echo 5fa3aa8eb78b8bdb29f129ee080a7581b411fa2240e270174f8b0ce18ef78905 ;;
    linux-arm64) echo 542d347f063b024a68bdf6f84927f5093b9684c843021a04b0ecdf2fef9e39d7 ;;
    darwin-amd64) echo 0e7ec41153e375c4c3a6f56d79553463ac5ddf4ba62fc43a577875e096686208 ;;
    darwin-arm64) echo 0f2d189dcedbd5da8025072ab7ba27d76687164bf5f60ea3601050cc173363e4 ;;
    *) return 1 ;;
  esac
}

info() { printf '%s\n' "$*" >&2; }
fail() { info "$*"; exit 1; }
need() { command -v "$1" >/dev/null || fail "Install $1, then run this again."; }
sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | awk '{print $1}'; }

# Everything runs from main, which is only called on the script's last line: with
# `curl ... | bash`, Bash has then read the whole script before it starts.
main() {
  local download_only=0
  case "${1:-}" in
    "") ;;
    --download-only) download_only=1 ;;
    --help) sed -n '2,18p' "${BASH_SOURCE[0]:-/dev/null}" 2>/dev/null | sed 's/^# \{0,1\}//'; exit ;;
    *) fail 'Use: bash get-posterra.sh [--download-only]' ;;
  esac
  for tool in curl tar python3; do need "$tool"; done

  local version="${POSTERRA_VERSION:-$release}"
  version="${version#v}"
  if [[ -z "$version" ]]; then
    version="$(curl -fsSL "https://api.github.com/repos/$repo/releases/latest" |
      python3 -c 'import json, sys; print(json.load(sys.stdin)["tag_name"])')" ||
      fail 'Could not find the latest Posterra release. Set POSTERRA_VERSION, for example 0.8.0.'
    version="${version#v}"
  fi
  [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Not a Posterra release: $version"
  local tag="v$version"
  local base="${POSTERRA_DOWNLOAD_URL:-https://github.com/$repo/releases/download}/$tag"
  local archive="posterra-$version.tar.gz"
  local dir="${POSTERRA_DIR:-$PWD/posterra-$version}"
  if [[ -e "$dir" && ! -f "$dir/deploy/install.sh" ]]; then
    fail "$dir already exists and isn't a Posterra release. Move it, or set POSTERRA_DIR to another folder."
  fi

  local temp
  temp="$(mktemp -d)"
  # shellcheck disable=SC2064  # Expand now: temp is local to main.
  trap "rm -rf '$temp'" EXIT

  info "Downloading Posterra $version."
  for file in "$archive" "$archive.sigstore.json" SHA256SUMS; do
    curl -fsSL --retry 3 -o "$temp/$file" "$base/$file" ||
      fail "Could not download $base/$file. Check the version and that this machine can reach github.com."
  done

  local expected
  expected="$(awk -v f="$archive" '$2 == f || $2 == "*" f {print $1}' "$temp/SHA256SUMS")"
  [[ -n "$expected" && "$(sha256 "$temp/$archive")" == "$expected" ]] ||
    fail "The download doesn't match the release's checksum. Nothing was installed. Try again; if it keeps failing, report it."
  info 'Checksum matches.'

  local cosign="${POSTERRA_COSIGN:-}"
  if [[ -z "$cosign" ]]; then
    local os arch platform sum
    os="$(uname -s | tr '[:upper:]' '[:lower:]')"
    case "$(uname -m)" in
      x86_64 | amd64) arch=amd64 ;;
      aarch64 | arm64) arch=arm64 ;;
      *) fail "There's no signature checker for $(uname -m) here. Use an amd64 or arm64 machine." ;;
    esac
    platform="$os-$arch"
    sum="$(cosign_sha256 "$platform")" || fail "There's no signature checker for $platform here. Use Linux or macOS."
    cosign="$temp/cosign"
    curl -fsSL --retry 3 -o "$cosign" "https://github.com/sigstore/cosign/releases/download/$cosign_version/cosign-$platform" ||
      fail 'Could not download the signature checker (cosign) from github.com.'
    [[ "$(sha256 "$cosign")" == "$sum" ]] || fail "The signature checker (cosign) doesn't match its published checksum. Nothing was installed."
    chmod 700 "$cosign"
  fi
  "$cosign" verify-blob "$temp/$archive" \
    --bundle "$temp/$archive.sigstore.json" \
    --certificate-identity "https://github.com/$repo/.github/workflows/release.yml@refs/tags/$tag" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com >/dev/null 2>"$temp/verify.log" || {
    cat "$temp/verify.log" >&2
    fail "The download isn't signed by Posterra's release workflow for $tag. Nothing was installed."
  }
  info "Signed by Posterra's release workflow for $tag."

  mkdir -p "$dir"
  tar -xzf "$temp/$archive" -C "$dir" --strip-components=1
  rm -rf "$temp"
  trap - EXIT
  info "Unpacked to $dir."
  if [[ "$download_only" == 1 ]]; then
    info "To install, run: $dir/deploy/install.sh"
    return
  fi

  # The installer runs from this folder, so the files it writes (an internal
  # install's certificate authority) land here. With `curl ... | bash`, standard
  # input is this script: answer the installer's questions from the terminal
  # instead. Without a terminal (an unattended install), leave it as it is.
  if [[ ! -t 0 ]] && { : < /dev/tty; } 2>/dev/null; then
    exec "$dir/deploy/install.sh" < /dev/tty
  fi
  exec "$dir/deploy/install.sh"
}

main "$@"
