# Runbook: enable Microsoft Entra ID sign-in

Posterra apps trust only Keycloak. Entra ID is added as an identity provider *inside* Keycloak, so no app changes are needed. Local accounts keep working (use them for break-glass admin access).

## 1. Register an app in Entra ID

1. Entra admin center → **App registrations** → **New registration**. Name: `Posterra`. Single tenant.
2. Redirect URI (Web): `https://auth.<baseDomain>/realms/posterra/broker/entra/endpoint`
   (local test: `http://auth.posterra.localtest.me/realms/posterra/broker/entra/endpoint`).
3. **Certificates & secrets** → new client secret. Copy the value.
4. **Token configuration** → **Add groups claim** → Security groups, emitted as **Group ID** in the ID token.
   For users in more than 200 groups, assign groups to the app and use "Groups assigned to the application".
5. **API permissions**: `openid`, `profile`, `email` (Microsoft Graph, delegated). Grant admin consent.
6. Note the **Directory (tenant) ID** and **Application (client) ID**.

## 2. Map Entra groups to Posterra groups

Create (or reuse) Entra security groups and map their object IDs:

| Posterra group | Roles |
|---|---|
| `posterra-viewers` | viewer |
| `posterra-builders` | viewer, builder |
| `posterra-workspace-owners` | viewer, builder, workspace owner |
| `posterra-reviewers` | viewer, reviewer |
| `posterra-platform-admins` | all roles |

## 3. Configure Posterra

Store the client secret in the `entra-client-secret` key of the Posterra secret:

```bash
kubectl -n posterra patch secret posterra-secrets --type merge \
  -p "{\"data\":{\"entra-client-secret\":\"$(printf '%s' "$SECRET" | base64 -w0)\"}}"
```

(Enterprise: put it in Key Vault and let External Secrets Operator sync it.)

Add to your values:

```yaml
keycloak:
  entraId:
    enabled: true
    tenantId: <tenant id>
    clientId: <application id>
    groupMappings:
      - { entraGroupId: <object id>, posterraGroup: posterra-builders }
      - { entraGroupId: <object id>, posterraGroup: posterra-platform-admins }
```

Then `helm upgrade` (or re-run `bootstrap.sh` with `EXTRA_VALUES=my-entra.yaml`).

### New install vs existing realm

Keycloak imports the realm only if it does not exist yet.

- **New install:** the Entra provider and group mappers are created automatically.
- **Existing install:** either add the provider in the Keycloak admin console (`/admin` → realm `posterra` → Identity providers → OpenID Connect v1.0, using the values in the rendered realm JSON: `helm template ... --show-only templates/keycloak.yaml`), or, for a disposable local install, delete the realm in the admin console and restart the Keycloak pod to re-import it.

A declarative realm sync (keycloak-config-cli) is planned so that values changes always apply.

## 4. Test

1. Open the builder URL in a private window. The Keycloak page shows **Microsoft Entra ID**.
2. Sign in with an Entra user in a mapped group. You land in Langflow.
3. A user in no mapped group signs in to Keycloak but gets 403 from the builder.
4. In Keycloak → Users, the user shows the mapped group, synced on every login (`syncMode: FORCE`).

Optional: to skip the Keycloak page and go straight to Entra ID, set the realm's browser flow "Identity Provider Redirector" default to `entra` in the admin console.
