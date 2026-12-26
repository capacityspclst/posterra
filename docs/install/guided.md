# Install Posterra

Choose where Posterra will run. One command downloads a release, checks it, and starts the same guided installer for all three paths. It sets up sign-in, the console, the AI gateway and the database, plus any [add-ons](add-ons.md) you choose. You choose the initial admin password during setup.

- [Azure Kubernetes Service (AKS)](#azure-kubernetes-service-aks)
- [Amazon Elastic Kubernetes Service (EKS)](#amazon-elastic-kubernetes-service-eks)
- [One Linux VM](#one-linux-vm)

## Azure Kubernetes Service (AKS)

### Before you start

Send this to your Azure or platform team if you don’t manage the cluster yourself.

> Please give me kubectl access to the AKS cluster for Posterra and permission to install its Helm chart. I need a shared ingress address and its IngressClass, a default StorageClass, and a TLS certificate for `*.posterra.example.com`, either as the certificate and key files or as a TLS Secret named `posterra-tls` in the `posterra` namespace. Please substitute our actual domain and tell me who can edit its DNS. The cluster needs to be able to pull the Posterra release images.

Use an ingress controller that accepts a Kubernetes TLS Secret and serves all Posterra hosts on the same address. The team can prepare the cluster using the [advanced Kubernetes guide](kubernetes.md).

Connect to the AKS cluster, then [run the installer](#run-the-installer) and choose **1. Azure Kubernetes Service (AKS)**.

## Amazon Elastic Kubernetes Service (EKS)

### Before you start

Send this to your AWS or platform team if you don’t manage the cluster yourself.

> Please give me kubectl access to the EKS cluster for Posterra and permission to install its Helm chart. I need a shared ingress address and its IngressClass, a default StorageClass for persistent volumes, and a TLS certificate for `*.posterra.example.com`, either as the certificate and key files or as a TLS Secret named `posterra-tls` in the `posterra` namespace. Please substitute our actual domain and tell me who can edit its DNS. The cluster needs to be able to pull the Posterra release images.

A shared controller such as Traefik behind an AWS Network Load Balancer fits this path. For an AWS Application Load Balancer that terminates HTTPS with an ACM certificate, have your team customize the [advanced Helm installation](kubernetes.md) for its ingress setup.

Connect to the EKS cluster, then [run the installer](#run-the-installer) and choose **2. Amazon Elastic Kubernetes Service (EKS)**.

## One Linux VM

### Before you start

Use a dedicated Linux VM with systemd and sudo access: at least 4 vCPU, 8 GB of memory and a 50 GB disk for Essentials, or 16 GB and 100 GB with add-ons ([sizing](sizing.md)). Then choose how people will reach Posterra ([more below](#how-people-reach-posterra)):

- **A public name.** A stable public IP address, a domain you can edit, and inbound TCP ports 80 and 443 open to the internet. The installer gets a free certificate from Let’s Encrypt and renews it.
- **Your own certificate.** The certificate for `*.your-domain` and its private key, as files on the VM, and a name in your DNS that points at the VM.
- **Internal only.** Nothing open to the internet and no public DNS. People reach the VM on your network. Posterra makes its own certificate authority, and you trust its file on the computers that open Posterra.

Open a terminal on the VM. The VM needs Bash, curl, Python 3 and standard Linux archive tools, plus OpenSSL if you use your own certificate. Whichever way you choose, the VM must be able to reach the internet to download Posterra and its images. The installer sets up k3s, uses its Kubernetes client if needed, and downloads Helm if needed.

[Run the installer](#run-the-installer) and choose **3. One Linux VM**.

## Run the installer

1. On the VM, or on AKS or EKS from the machine with your configured `kubectl` (1.32 or later) and Helm 3, run:

   ```sh
   curl -fsSLO https://github.com/capacityspclst/posterra/releases/latest/download/get-posterra.sh && bash get-posterra.sh
   ```

   It downloads the latest release into a `posterra-<version>` folder, checks its checksum, and checks that Posterra’s release workflow signed it for that release. Then it starts the installer. If a check fails, nothing is unpacked or run.
   - **A particular release:** use the link attached to that release (`…/releases/download/v0.8.0/get-posterra.sh`), or set `POSTERRA_VERSION`.
   - **To look before you run it:** add `--download-only`, then run `posterra-<version>/deploy/install.sh` yourself.
   - **Releases before 0.8.0** don’t have this script. Download **Source code (tar.gz)** from the [release](https://github.com/capacityspclst/posterra/releases), unpack it, and run `./deploy/install.sh` in that folder.
2. Choose where you’re installing. On a VM, choose how people will reach Posterra: **1.** a public name, **2.** your own certificate or **3.** internal only. On AKS or EKS, confirm the Kubernetes context the installer displays.
3. Answer the questions for your choice:
   - **A public name:** the base domain, such as `posterra.example.com`; the VM’s public IP address; and an email address for certificate notices.
   - **Your own certificate:** the base domain; the address people use to reach the VM; then the certificate file, its key file, and your organisation’s certificate authority file if that authority issued it.
   - **Internal only:** the address people use to reach the VM (press Enter for the one the installer finds), then a domain from your internal DNS. Or press Enter for an automatic name that points at that address, such as `10-0-0-5.sslip.io`.
   - **AKS or EKS:** the base domain and the shared ingress IP address or hostname. Then give the certificate and key files, or press Enter if your cloud team created the TLS Secret.
4. Choose add-ons, or press Enter for **Essentials**: sign-in, the console, the model gateway and the database. The add-ons are **1. Studio** (the agent builder), **2. Traces** and **3. Dashboards**; enter numbers such as `1,3`. You can add any of them later by running the installer again. See [Essentials and add-ons](add-ons.md).
5. If DNS isn’t ready, the installer shows the exact wildcard record to add. Add it, or send it to your DNS administrator, then press Enter to check again. If you exit, run the same command when DNS is ready. The automatic name needs no record.
6. Set and confirm the `posterra-admin` password. The installer hides what you type. When a retry finds the original password Secret, it reuses it.
7. Wait for the service checks. The installer prints the console URL when the console and sign-in endpoints are reachable over HTTPS. **Internal only:** it also saves `posterra-ca.crt` in the folder you ran it from. [Trust that file](#trust-the-certificate-authority) on the computers that open Posterra.

Use a release that contains `deploy/install.sh` and has a matching published image, or use a matching image mirror your team has configured. The installer checks up front that the image is available. [Posterra releases](https://github.com/capacityspclst/posterra/releases)

## How people reach Posterra

### A public name

The installer installs cert-manager and gets a certificate from Let’s Encrypt for each Posterra name. Let’s Encrypt checks over port 80 that you control the domain. The certificate is renewed automatically before it expires, as long as port 80 stays open to the internet.

### Your own certificate

Give the installer PEM files:
- **The certificate.** List any intermediate certificates after it in the same file.
- **Its private key.** It must not be protected by a password.
- **Your organisation’s certificate authority.** Only if that authority issued the certificate. Posterra’s sign-in proxies and Langfuse trust it when they call the sign-in address. Your organisation’s computers probably trust it already.

Use a wildcard certificate for `*.your-domain`. At the least, it must cover `auth`, `console`, `gateway` and `connectors`. Add `studio`, `traces` and `grafana` for the add-ons. Before it installs anything, the installer checks that:
- the key belongs to the certificate;
- the certificate covers those names and is valid for at least another day;
- the authority you gave issued it.

**To replace the certificate before it expires,** run the installer again with the new files. Use the same domain.

### Internal only

Nobody outside your network can reach Posterra, and nothing is published in public DNS.

- **The name.** Use a domain from your internal DNS, with one wildcard record that points at the VM. Or press Enter for the automatic name, which uses [sslip.io](https://sslip.io): `console.10-0-0-5.sslip.io` answers with `10.0.0.5`, on every network that can look up public names. Only that DNS lookup leaves your network.
  - Some networks block public DNS answers that point at private addresses. If yours does, the installer says so; use a name from your internal DNS instead.
  - The automatic name contains the VM’s address, so give the VM a fixed address, such as a DHCP reservation.
- **The certificate.** cert-manager makes a certificate authority for this installation, valid for 10 years. It issues Posterra’s HTTPS certificate and renews it automatically before it expires. The authority’s private key stays in the cluster, in Secret `posterra-internal-ca`, and is never replaced, so computers that trust it keep trusting it. If you rebuild the VM, it gets a new authority, which computers must trust again.
- **Get the file again** on the VM:

  ```sh
  sudo k3s kubectl -n posterra get secret posterra-internal-ca -o jsonpath='{.data.tls\.crt}' | base64 -d > posterra-ca.crt
  ```

### Trust the certificate authority

Until a computer trusts `posterra-ca.crt`, browsers warn that the connection isn’t private, and tools refuse to connect. The file holds only the authority’s certificate, not its key, so it is safe to send by email or to put on a file share.

| On | Do this |
|---|---|
| Many computers | Push it as a trusted root certificate from your device management: an Intune trusted certificate profile, Group Policy (**Computer Configuration → Windows Settings → Security Settings → Public Key Policies → Trusted Root Certification Authorities**), or a Jamf certificate payload. |
| Windows | In an administrator terminal: `certutil -addstore -f Root posterra-ca.crt` |
| macOS | `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain posterra-ca.crt` |
| Ubuntu or Debian | `sudo cp posterra-ca.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates` |
| Fedora or RHEL | `sudo cp posterra-ca.crt /etc/pki/ca-trust/source/anchors/ && sudo update-ca-trust` |
| iPhone or iPad | Open the file to install it as a profile, then turn it on in **Settings → General → About → Certificate Trust Settings**. |
| Android | **Settings → Security → Encryption & credentials → Install a certificate → CA certificate.** |

Firefox may keep its own list of authorities. Import the file under **Settings → Privacy & Security → Certificates → View Certificates → Authorities**, or turn on `security.enterprise_roots.enabled` so Firefox uses the computer’s list. Command-line tools and SDKs that call the gateway may also have their own list. For Node.js tools, set `NODE_EXTRA_CA_CERTS` to the file’s path.

## Sign in and connect a model

Open the URL printed by the installer and sign in as `posterra-admin` with the password you chose. The console opens **Docs**. Follow [Getting started](first-steps.md) to connect a model provider, test an alias and run your first agent. You can also add an [Entra ID connection](../connectors/microsoft-graph.md) from the console.

## Unattended and customized installs

Set `POSTERRA_TARGET` to `aks`, `eks` or `vm`, plus `POSTERRA_DOMAIN`, `POSTERRA_ENDPOINT` and `POSTERRA_ADDONS`. On a VM, also set `POSTERRA_ACCESS`:
- for `public`, which is the default when nothing is set, add `POSTERRA_CERT_EMAIL`;
- for `certificate`, add the certificate files below;
- for `internal`, you can leave out `POSTERRA_ENDPOINT` and `POSTERRA_DOMAIN` to use the VM’s address and the automatic name.

Set up DNS before running unattended.

Supply the initial password through a protected one-line file identified by `POSTERRA_PASSWORD_FILE`. On an existing cluster, you can instead create an Opaque Secret called `posterra-initial-admin` with the key `posterra-admin-password` in the target namespace before running the installer. This bootstraps the initial account. To rotate the password after installation, use Keycloak.

| Optional setting | What it controls |
|---|---|
| `POSTERRA_ADDONS` | Add-ons to turn on: a comma-separated list of `studio`, `traces` and `dashboards`, or `all` or `none`. Set it, even to `none`, for an unattended install. It only turns add-ons on; see [Essentials and add-ons](add-ons.md). |
| `POSTERRA_ACCESS` | How people reach Posterra on a VM: `public`, `certificate` or `internal` ([details](#how-people-reach-posterra)). AKS and EKS use `certificate`. |
| `POSTERRA_TLS_CERT_FILE`, `POSTERRA_TLS_KEY_FILE` | Your certificate (with any intermediates) and its private key, as PEM files. Required for `certificate` on a VM. On AKS or EKS, they’re an alternative to having the cloud team create the TLS Secret. The installer loads them into the TLS Secret; run it again with new files to replace them. |
| `POSTERRA_TLS_CA_FILE` | Your organisation’s certificate authority, as a PEM file, if it issued the certificate. The installer loads it as Secret `posterra-ca`, or under the name in `POSTERRA_TLS_CA_SECRET`. |
| `POSTERRA_VERSION`, `POSTERRA_DIR` | For `get-posterra.sh`: the release to install, and the folder to unpack it into. By default, the release the script is attached to (or the latest) and `./posterra-<version>`. |
| `POSTERRA_CONTEXT` | Kubernetes context for AKS or EKS. Defaults to the current context. |
| `POSTERRA_NAMESPACE` | Namespace. Defaults to `posterra`. |
| `POSTERRA_INGRESS_CLASS` | Shared IngressClass for AKS or EKS if the installer can’t select it unambiguously. |
| `POSTERRA_STORAGE_CLASS` | StorageClass when the cluster has no single default. |
| `POSTERRA_TLS_SECRET` | Kubernetes TLS Secret. Defaults to `posterra-tls`. |
| `POSTERRA_TLS_CA_SECRET` | If your organisation’s own certificate authority issued the TLS certificate: a Secret in the namespace with that authority’s certificate as `ca.crt`, which you create yourself (or that `POSTERRA_TLS_CA_FILE` creates). Posterra’s sign-in proxies and Langfuse trust it when they call the sign-in address. |
| `POSTERRA_IMAGE_REPOSITORY`, `POSTERRA_IMAGE_TAG` | Compatible prebuilt image from a registry your cluster can pull from. The tag defaults to the chart’s app version. |
| `POSTERRA_INSTALL_TIMEOUT` | Time to wait for Helm. Defaults to `20m`. |

See the [advanced Kubernetes guide](kubernetes.md) for managed data services, custom ingress, and other chart settings.
