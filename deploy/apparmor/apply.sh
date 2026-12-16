#!/usr/bin/env bash
# Load Posterra's copy of containerd's pod AppArmor profile on hosts whose
# kernel stacks it (see cri-containerd.apparmor.d). Does nothing elsewhere.
# Needs sudo. Used by deploy/install.sh (one Linux VM) and deploy/local/k3s-gpu.sh.
set -euo pipefail

restrict=/proc/sys/kernel/apparmor_restrict_unprivileged_unconfined
[[ -r "$restrict" && "$(<"$restrict")" == 1 ]] || exit 0
[[ "$(cat /sys/module/apparmor/parameters/enabled 2>/dev/null)" == Y ]] || exit 0
parser="$(command -v apparmor_parser || echo /usr/sbin/apparmor_parser)"
[[ -x "$parser" ]] || { echo 'AppArmor is on but apparmor_parser is missing: install the apparmor package, then run the installer again.' >&2; exit 1; }

profile=/etc/apparmor.d/cri-containerd.apparmor.d
source="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/cri-containerd.apparmor.d"
if ! sudo cmp -s "$source" "$profile"; then
  echo 'Letting processes inside a container signal each other on this kernel (AppArmor profile for k3s pods).' >&2
  sudo install -m 0644 "$source" "$profile"
fi
sudo "$parser" -r "$profile"
