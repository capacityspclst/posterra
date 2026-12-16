# containerd's default AppArmor profile for k3s pods, with the fix from
# containerd 2.4.3 (containerd/containerd#14487): processes in a container
# may signal and trace each other when the kernel stacks the profile.
#
# On kernels with kernel.apparmor_restrict_unprivileged_unconfined=1 (newer
# Ubuntu kernels), container processes are labelled
# "cri-containerd.apparmor.d//&unconfined", which the profile in current k3s
# releases doesn't match: every signal inside a container is denied, and
# PostgreSQL can't start (k3s-io/k3s#15079). deploy/apparmor/apply.sh loads
# this file on such hosts; containerd doesn't load its own profile when one
# with this name is already loaded. Remove once the pinned k3s ships
# containerd 2.4.3 or later.
#include <tunables/global>

profile cri-containerd.apparmor.d flags=(attach_disconnected,mediate_deleted) {
  #include <abstractions/base>

  network,
  capability,
  file,
  umount,
  # Host (privileged) processes may send signals to container processes.
  signal (receive) peer=unconfined,
  # runc may send signals to container processes.
  signal (receive) peer=runc,
  # crun may send signals to container processes.
  signal (receive) peer=crun,
  # Container processes may send signals amongst themselves.
  signal (send,receive) peer=cri-containerd.apparmor.d,
  # Allow the same for the stacked label used on kernels where
  # apparmor_restrict_unprivileged_unconfined=1 converts the on-exec
  # transition into a stack (cri-containerd.apparmor.d//&unconfined).
  signal (send,receive) peer=cri-containerd.apparmor.d//&unconfined,

  deny @{PROC}/* w,   # deny write for all files directly in /proc (not in a subdir)
  deny @{PROC}/{[^1-9/],[^1-9/][^0-9/],[^1-9s/][^0-9y/][^0-9s/],[^1-9/][^0-9/][^0-9/][^0-9/]*}/** w,
  deny @{PROC}/sys/[^k]** w,  # deny /proc/sys except /proc/sys/k* (effectively /proc/sys/kernel)
  deny @{PROC}/sys/kernel/{?,??,[^s][^h][^m]**} w,  # deny everything except shm* in /proc/sys/kernel/
  deny @{PROC}/sysrq-trigger rwklx,
  deny @{PROC}/kcore rwklx,

  deny mount,

  deny /sys/[^f]*/** wklx,
  deny /sys/f[^s]*/** wklx,
  deny /sys/fs/[^c]*/** wklx,
  deny /sys/fs/c[^g]*/** wklx,
  deny /sys/fs/cg[^r]*/** wklx,
  deny /sys/firmware/** rwklx,
  deny /sys/devices/virtual/powercap/** rwklx,
  deny /sys/kernel/security/** rwklx,

  # allow processes within the container to trace each other,
  # provided all other LSM and yama setting allow it.
  ptrace (trace,tracedby,read,readby) peer=cri-containerd.apparmor.d,
  ptrace (trace,tracedby,read,readby) peer=cri-containerd.apparmor.d//&unconfined,
}
