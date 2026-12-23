# Install Posterra

Choose where Posterra will run. You’ll use the same installer for all three paths. It connects sign-in, the console, Studio, the AI gateway, monitoring and storage. You choose the initial admin password during setup.

- [Azure Kubernetes Service (AKS)](#azure-kubernetes-service-aks)
- [Amazon Elastic Kubernetes Service (EKS)](#amazon-elastic-kubernetes-service-eks)
- [One Linux VM](#one-linux-vm)

## Azure Kubernetes Service (AKS)

### Before you start

Send this to your Azure or platform team if you don’t manage the cluster yourself.

> Please give me kubectl access to the AKS cluster for Posterra and permission to install its Helm chart. I need a shared ingress address and its IngressClass, a default StorageClass, and a TLS Secret named `posterra-tls` in the `posterra` namespace for `*.posterra.example.com`. Please substitute our actual domain and tell me who can edit its DNS. The cluster needs to be able to pull the Posterra release images.

Use an ingress controller that accepts a Kubernetes TLS Secret and serves all Posterra hosts on the same address. The team can prepare the cluster using the [advanced Kubernetes guide](kubernetes.md).

Connect to the AKS cluster, then [run the installer](#run-the-installer) and choose **1. Azure Kubernetes Service (AKS)**.

## Amazon Elastic Kubernetes Service (EKS)

### Before you start

Send this to your AWS or platform team if you don’t manage the cluster yourself.

> Please give me kubectl access to the EKS cluster for Posterra and permission to install its Helm chart. I need a shared ingress address and its IngressClass, a default StorageClass for persistent volumes, and a TLS Secret named `posterra-tls` in the `posterra` namespace for `*.posterra.example.com`. Please substitute our actual domain and tell me who can edit its DNS. The cluster needs to be able to pull the Posterra release images.

A shared controller such as Traefik behind an AWS Network Load Balancer fits this path. For an AWS Application Load Balancer that terminates HTTPS with an ACM certificate, have your team customize the [advanced Helm installation](kubernetes.md) for its ingress setup.

Connect to the EKS cluster, then [run the installer](#run-the-installer) and choose **2. Amazon Elastic Kubernetes Service (EKS)**.

## One Linux VM

### Before you start

Use a dedicated Linux VM with systemd, sudo access, and a stable public IP address: at least 4 vCPU, 8 GB of memory and a 50 GB disk for Essentials, or 16 GB and 100 GB with add-ons ([sizing](sizing.md)). Have a domain you can edit and allow inbound TCP ports 80 and 443 so the installer can obtain and renew a certificate.

Open a terminal on the VM. The VM needs Bash, curl, Python 3, and standard Linux archive tools. The installer sets up k3s, uses its Kubernetes client if needed, downloads Helm if needed, and configures HTTPS with Let’s Encrypt. It asks for an email address for certificate notices. If you already have a wildcard certificate, your infrastructure team can put it in a Kubernetes TLS Secret instead.

[Run the installer](#run-the-installer) and choose **3. One Linux VM**.

## Run the installer

1. Download **Source code (tar.gz)** from the [Posterra release](https://github.com/capacityspclst/posterra/releases) your team has selected. Unpack it and open a terminal in that folder. On AKS and EKS, run this from the machine with your configured `kubectl` (1.32 or later) and Helm 3.
2. Start the installer.

   ```sh
   ./deploy/install.sh
   ```

3. Choose where you’re installing. Enter a base domain such as `posterra.example.com`, and the shared ingress IP or hostname for AKS or EKS, or the VM’s public IP address. On AKS or EKS, confirm the Kubernetes context the installer displays.
4. Choose add-ons, or press Enter for **Essentials**: sign-in, the console, the model gateway and the database. The add-ons are **1. Studio** (the agent builder), **2. Traces** and **3. Dashboards**; enter numbers such as `1,3`. You can add any of them later by running the installer again. See [Essentials and add-ons](add-ons.md).
5. If DNS isn’t ready, the installer shows the exact wildcard record to add. Add it or send it to your DNS administrator, then press Enter to check again. If you exit, run the same command when DNS is ready.
6. Set and confirm the `posterra-admin` password. The installer hides what you type. When a retry finds the original password Secret, it reuses it.
7. Wait for the service checks. The installer provides the console URL when the console and sign-in endpoints are reachable over HTTPS.

Use a release that contains `deploy/install.sh` and has a matching published image, or use a matching image mirror your team has configured. The installer verifies public image availability up front. [Posterra releases](https://github.com/capacityspclst/posterra/releases)

## Sign in and connect a model

Open the URL printed by the installer and sign in as `posterra-admin` with the password you chose. The console opens **Docs**. Follow [Getting started](first-steps.md) to connect a model provider, test an alias and run your first agent. You can also add an [Entra ID connection](../connectors/microsoft-graph.md) from the console.

## Unattended and customized installs

Set `POSTERRA_TARGET` to `aks`, `eks` or `vm`, plus `POSTERRA_DOMAIN`, `POSTERRA_ENDPOINT` and `POSTERRA_ADDONS`. On a VM with automatic HTTPS, also set `POSTERRA_CERT_EMAIL`. Set up DNS before running unattended.

Supply the initial password through a protected one-line file identified by `POSTERRA_PASSWORD_FILE`. On an existing cluster, you can instead create an Opaque Secret called `posterra-initial-admin` with the key `posterra-admin-password` in the target namespace before running the installer. This bootstraps the initial account. To rotate the password after installation, use Keycloak.

| Optional setting | What it controls |
|---|---|
| `POSTERRA_ADDONS` | Add-ons to turn on: a comma-separated list of `studio`, `traces` and `dashboards`, or `all` or `none`. Set it, even to `none`, for an unattended install. It only turns add-ons on; see [Essentials and add-ons](add-ons.md). |
| `POSTERRA_CONTEXT` | Kubernetes context for AKS or EKS. Defaults to the current context. |
| `POSTERRA_NAMESPACE` | Namespace. Defaults to `posterra`. |
| `POSTERRA_INGRESS_CLASS` | Shared IngressClass for AKS or EKS if the installer can’t select it unambiguously. |
| `POSTERRA_STORAGE_CLASS` | StorageClass when the cluster has no single default. |
| `POSTERRA_TLS_SECRET` | Kubernetes TLS Secret. Defaults to `posterra-tls`. |
| `POSTERRA_TLS_CA_SECRET` | If your organisation's own certificate authority issued the TLS certificate: a Secret in the namespace with that authority's certificate as `ca.crt`. Posterra's sign-in proxies and Langfuse trust it when they call the sign-in address. |
| `POSTERRA_IMAGE_REPOSITORY`, `POSTERRA_IMAGE_TAG` | Compatible prebuilt image from a registry your cluster can pull from. The tag defaults to the chart’s app version. |
| `POSTERRA_INSTALL_TIMEOUT` | Time to wait for Helm. Defaults to `20m`. |

See the [advanced Kubernetes guide](kubernetes.md) for managed data services, custom ingress, and other chart settings.
