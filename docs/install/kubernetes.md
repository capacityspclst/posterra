# Install on AKS or another Kubernetes cluster

This is for a shared install your organisation runs: on Azure Kubernetes Service (the reference), or any conformant cluster (EKS, GKE, OpenShift, on-premises). You use Helm directly instead of the bootstrap script.

> The enterprise profile is the starting point for a production install, not a finished product. Read [Known gaps](../../deploy/README.md#known-gaps) before you plan a rollout.

**Time:** half a day, most of it preparing DNS, certificates, databases and Entra ID.

## Step 1. Gather what you need

| Item | Example | Notes |
|---|---|---|
| A Kubernetes cluster | AKS 1.31+ | 3 nodes with 8 vCPU and 32 GB each is a comfortable start |
| An ingress controller | AKS application routing add-on | Any controller works. Note its IngressClass name |
| A base domain | `posterra.example.com` | Posterra uses `auth.`, `studio.`, `console.`, `gateway.`, `traces.`, `connectors.` and `grafana.` under it |
| A wildcard DNS record | `*.posterra.example.com` → ingress IP | |
| A wildcard TLS certificate | from cert-manager | Stored as a Secret named `posterra-tls` in the `posterra` namespace |
| A container registry (optional) | `myorg.azurecr.io` | Only if the cluster can't pull from `ghcr.io` |
| PostgreSQL 16+ (optional) | Azure Database for PostgreSQL Flexible Server | Or keep the in-cluster one |
| Redis (optional) | Azure Cache for Redis | Or keep the in-cluster Valkey |
| S3-compatible storage (optional) | any S3 API | For trace payloads. Or keep the in-cluster SeaweedFS |
| A GPU node pool (optional) | `Standard_NC24ads_A100_v4` | For local models. Without one, connect cloud models in the console |
| An Entra ID app registration | | See [Entra ID runbook](../runbooks/entra-id.md) |

Tools on your workstation: `kubectl`, `helm`, `docker` and `git`, signed in to the cluster (`kubectl get nodes` works) and the registry (`docker login`).

## Step 2. Get the chart and the image

From release 0.5.0, every release publishes two things to GitHub Container Registry. Both are signed with Sigstore, and the image comes with an SBOM:

| What | Where |
|---|---|
| The Helm chart | `oci://ghcr.io/capacityspclst/posterra/charts/posterra` |
| The console and Platform API image, for amd64 and arm64 | `ghcr.io/capacityspclst/posterra/platform-api:<version>` |

The chart already points at the published image, so there is nothing to build. Download the chart to get its values files:

```bash
VERSION=0.5.0
helm pull oci://ghcr.io/capacityspclst/posterra/charts/posterra --version $VERSION --untar
ls posterra/values-*.yaml     # values-enterprise.yaml is your starting point
```

**Check the signatures** (optional, recommended), with [cosign](https://docs.sigstore.dev/cosign/system_config/installation/):

```bash
cosign verify ghcr.io/capacityspclst/posterra/platform-api:$VERSION \
  --certificate-identity-regexp 'https://github.com/capacityspclst/posterra/.github/workflows/release.yml@refs/tags/v.*' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

**If the cluster can't reach ghcr.io**, copy the image into your own registry, and set `platform.image.repository` to it in step 5:

```bash
docker buildx imagetools create -t myorg.azurecr.io/posterra/platform-api:$VERSION \
  ghcr.io/capacityspclst/posterra/platform-api:$VERSION
```

(If your registry is ACR and the cluster is attached to it, nothing else is needed. Otherwise add a pull secret under `global.imagePullSecrets`.)

<details>
<summary>Release 0.4.0 and earlier: build the image yourself</summary>

```bash
git clone https://github.com/capacityspclst/posterra && cd posterra
git checkout v0.4.0
REG=myorg.azurecr.io
docker buildx build --platform linux/amd64,linux/arm64 \
  -f platform-api/Dockerfile -t $REG/posterra/platform-api:0.4.0 --push .
```

Then use `deploy/helm/posterra` from that checkout as the chart, and set `platform.image.repository: myorg.azurecr.io/posterra/platform-api` in step 5.

</details>

## Step 3. Prepare the databases (only if you use managed PostgreSQL)

Create one database and one owner for each service, all with the same names, and allow the `vector` extension:

```sql
CREATE USER keycloak      WITH PASSWORD '...'; CREATE DATABASE keycloak      OWNER keycloak;
CREATE USER langflow      WITH PASSWORD '...'; CREATE DATABASE langflow      OWNER langflow;
CREATE USER litellm       WITH PASSWORD '...'; CREATE DATABASE litellm       OWNER litellm;
CREATE USER langfuse      WITH PASSWORD '...'; CREATE DATABASE langfuse      OWNER langfuse;
CREATE USER posterra_platform WITH PASSWORD '...'; CREATE DATABASE posterra_platform OWNER posterra_platform;
\c langflow
CREATE EXTENSION IF NOT EXISTS vector;
```

On Azure, add `VECTOR` to the server's `azure.extensions` parameter first.

## Step 4. Create the secret

On a laptop, Posterra generates every password itself. In an enterprise install you supply them, usually from Key Vault through External Secrets Operator, as one Secret called `posterra-secrets` in the `posterra` namespace. Its keys are listed in [`templates/secrets.yaml`](../../deploy/helm/posterra/templates/secrets.yaml). The database passwords must match step 3, and `entra-client-secret` holds the Entra app's client secret.

For a first trial you can let Helm generate everything instead: add `secrets: { existingSecret: "" }` to your values file in step 5 and skip creating the Secret, then copy the generated Secret into your vault afterwards.

```bash
kubectl create namespace posterra
# with ESO: apply your ExternalSecret that produces posterra-secrets
kubectl -n posterra get secret posterra-secrets   # must exist before step 6, unless Helm generates it
```

## Step 5. Write your values file

Start from `posterra/values-enterprise.yaml` from step 2 (also in the repository as [`values-enterprise.yaml`](../../deploy/helm/posterra/values-enterprise.yaml)) and override every `CHANGE ME` in your own file, for example `my-org.yaml`:

```yaml
global:
  baseDomain: posterra.example.com
  tls:
    enabled: true
    secretName: posterra-tls

ingress:
  className: webapprouting.kubernetes.azure.com

# Only if you copied the image into your own registry (step 2):
# platform:
#   image:
#     repository: myorg.azurecr.io/posterra/platform-api

keycloak:
  entraId:
    enabled: true
    tenantId: <directory (tenant) id>
    clientId: <application (client) id>
    groupMappings:
      - { entraGroupId: <object id>, posterraGroup: posterra-platform-admins }
      - { entraGroupId: <object id>, posterraGroup: posterra-builders }
      - { entraGroupId: <object id>, posterraGroup: posterra-viewers }

postgres:
  external:
    host: posterra-pg.postgres.database.azure.com
valkey:
  external:
    host: posterra-cache.redis.cache.windows.net
langfuse:
  s3:
    external:
      endpoint: https://s3.example.com

# No GPU nodes? Turn off local models and connect cloud models in the console.
models:
  vllm:
    mode: disabled
  aliases: []
```

To keep a data service in the cluster instead, set its `enabled: true` (for example `postgres.enabled: true`).

## Step 6. Install

```bash
helm upgrade --install posterra oci://ghcr.io/capacityspclst/posterra/charts/posterra --version $VERSION -n posterra \
  -f posterra/values-enterprise.yaml -f my-org.yaml \
  --wait --timeout 30m
```

(For 0.4.0, use `deploy/helm/posterra` and `deploy/helm/posterra/values-enterprise.yaml` from your checkout instead.)

Then check:

```bash
kubectl -n posterra get pods,ingress
helm test posterra -n posterra --logs
```

If you have no local model, the model call in `helm test` fails until you connect a cloud provider (see [First steps](first-steps.md#4-connect-a-cloud-model)). Run it again afterwards.

## Step 7. First sign-in

Keycloak creates a local `posterra-admin` account for break-glass use. Read its password with:

```bash
kubectl -n posterra get secret posterra-secrets -o jsonpath='{.data.posterra-admin-password}' | base64 -d; echo
```

Open `https://console.posterra.example.com`. Sign in either with Microsoft (if your Entra group is mapped to `posterra-platform-admins`) or as `posterra-admin`.

Continue with [First steps](first-steps.md).

## Production checklist

- [ ] TLS on every hostname, and HTTP redirected to HTTPS
- [ ] Passwords in your vault, not generated by Helm
- [ ] Managed PostgreSQL with backups and point-in-time restore
- [ ] Entra ID sign-in working, and `posterra-admin` kept for break-glass only
- [ ] Console fonts: the console loads its fonts from Google Fonts. Behind a strict egress proxy it falls back to system fonts, which is harmless
- [ ] A named person in `posterra-compliance-officers` if you use legal discovery
- [ ] Alerts sent somewhere people read (console **Observability**)
