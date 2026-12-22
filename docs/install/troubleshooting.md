# Troubleshooting an install

Start with these three commands. They answer most questions:

```bash
kubectl -n posterra get pods                      # which pod is not Running or not READY
kubectl -n posterra describe pod <pod-name>       # why: the Events at the bottom
kubectl -n posterra logs deploy/posterra-platform-api # the console's view of everything
```

In the console, **Operations → Health** shows the same thing with an explanation per service.

## During install

**`port is already allocated` or `bind: address already in use` on port 80.**
Something else is listening on port 80. Find it with `sudo lsof -iTCP:80 -sTCP:LISTEN`, stop it, then run `make down && make up`. On a Spark, use `K3D_HTTP_BIND=<address>` to publish on one address only.

**`Docker is not running, or this user cannot reach it`.**
Start Docker Desktop, or on Linux run `sudo usermod -aG docker $USER`, then log out and back in.

**The install stops at `Installing Posterra` and times out.**
Usually a pod can't start because of memory. Run `kubectl -n posterra get pods` in a second terminal:

- `Pending` with `Insufficient memory` in `describe`: give Docker Desktop more memory, or use the [smaller-machine settings](local.md#smaller-machines).
- `OOMKilled` or `CrashLoopBackOff`: same cause. On a shared Spark, check `free -g`.
- `ImagePullBackOff`: the machine can't reach the image registry. Check internet access and any proxy.

Running the script again is always safe. It continues where it stopped.

**On one Linux VM, `posterra-postgres-0` restarts and logs `could not signal for checkpoint: Permission denied`.**
Newer Ubuntu kernels (`kernel.apparmor_restrict_unprivileged_unconfined=1`) stack AppArmor profiles, and the pod profile in current k3s releases then blocks every signal inside a container ([k3s#15079](https://github.com/k3s-io/k3s/issues/15079)). `sudo dmesg | grep DENIED` shows `operation="signal"` and `peer="cri-containerd.apparmor.d//&unconfined"`. The guided installer loads a corrected profile on such hosts (`deploy/apparmor/`). If k3s was installed another way, run `deploy/apparmor/apply.sh`, delete the PostgreSQL volume of the failed first install, and run the installer again. On AKS and EKS, the node image's container runtime decides this; ask your cloud team if you see the same denial.

**`The cluster cannot reach Ollama at host.k3d.internal:11434`.**
On Linux, Ollama listens on localhost only. Follow [step 3 of the laptop guide](local.md#step-3-make-ollama-reachable-from-the-cluster-linux-only).

**On a Spark: `k3s did not detect the NVIDIA runtime` or `the node does not advertise nvidia.com/gpu`.**
Check that `nvidia-smi` works and that `nvidia-container-runtime` is installed (DGX OS ships both). Then follow the command in the message.

## After install

**The browser says the site can't be reached.**
- On a laptop, use the `posterra.localtest.me` URLs on the same machine. They don't work from other machines.
- From another machine, install with `POSTERRA_BASE_DOMAIN=<ip-with-dashes>.sslip.io`, and check that the machine can reach that IP (for example that both are on Tailscale).
- Some company DNS servers block `sslip.io` or `localtest.me`. Try another network, or use your own domain.

**Sign-in loops back to the sign-in page, or shows `Invalid redirect`.**
The base domain changed after install. Run the install again with the same `POSTERRA_BASE_DOMAIN` as the first time. Keycloak keeps the realm from the first install.

**I lost the passwords.**

For a guided install, the initial admin password is stored in the `posterra-initial-admin` Secret. A later password change in Keycloak does not update the bootstrap Secret. If the password was changed, have another realm admin reset it in Keycloak.

For installations that use chart-generated credentials:

```bash
kubectl -n posterra get secret posterra-secrets -o jsonpath='{.data.posterra-admin-password}' | base64 -d; echo
```

Replace `posterra-admin-password` with `posterra-builder-password` or `langflow-superuser-password` for the others.

**A model test fails, or agents answer with an error.**
1. In the console, **Build → Models**: is the model **Ready**?
2. **Build → Gateway → Aliases and fallbacks**: click **Test** on the alias. The error says which model failed and why.
3. Local model on a laptop: is Ollama running (`ollama list`)? The first call can take a minute while the model loads.
4. Shared Spark: is the vLLM container running (`docker ps`), and is it on the network you passed as `K3D_NETWORK`? If you got the network wrong, `make down` and install again with the right one. Data is kept.
5. Cloud model: **Build → Models → Cloud providers** shows whether the key still works.

**The console's pages are mostly empty.**
That is normal on a new install: the charts fill as people use Posterra. To see every page populated, choose **Show demo data** in the account menu (it only changes what your browser shows), or follow the [connections demo](../runbooks/demo-connections.md) to create real records.

**`helm test` fails only on the model call.**
On an enterprise install with no local model, connect a cloud model first, then run `helm test` again.

**The console looks slightly different (different font).**
The console loads its fonts from Google Fonts. Without internet access it uses the system font. Nothing else is affected.

**A change in the values file didn't take effect.**
Two kinds of settings are only read on the first install: gateway model aliases (change them in the console instead) and the Keycloak realm (change it in Keycloak's admin console, from the console's **Tools** menu).

## Getting help

When you report a problem, include:

```bash
helm list -n posterra
kubectl -n posterra get pods -o wide
kubectl -n posterra get events --sort-by=.lastTimestamp | tail -30
kubectl -n posterra logs deploy/posterra-platform-api --tail=200
```

These contain no passwords or prompts. Open an issue at https://github.com/capacityspclst/posterra/issues.
