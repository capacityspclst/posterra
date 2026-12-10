# Microsoft Entra ID (Microsoft Graph)

Use this connection to look up directory users and groups, or to scan Entra ID for enterprise AI apps. Posterra authenticates as an Entra app through the OAuth client credentials flow. A redirect URI is only needed if you also configure interactive sign-in.

## Register the app in Entra ID

1. In the [Microsoft Entra admin center](https://entra.microsoft.com/), select the tenant you want to connect. Open **App registrations → New registration** and create a single-tenant app, for example `Posterra Graph`.
2. On **Overview**, copy the **Directory (tenant) ID** and **Application (client) ID**.
3. Open **API permissions → Add a permission → Microsoft Graph → Application permissions**. Add the permissions for the features you plan to use.

   | Feature | Microsoft Graph application permissions |
   | --- | --- |
   | Test connection and look up people | `User.Read.All` |
   | Read groups and membership | `GroupMember.Read.All` |
   | Discover enterprise apps and consent grants in AI estate | `Application.Read.All`, `DelegatedPermissionGrant.Read.All` |
   | Include sign-in logs in AI estate | `AuditLog.Read.All` and Entra ID P1 or P2 |
   | Add or remove group members | `GroupMember.ReadWrite.All` |
   | Block an enterprise app’s sign-in from AI estate | `Application.ReadWrite.All` |

4. Have a tenant administrator with authority to grant Microsoft Graph application permissions select **Grant admin consent** for your tenant. Confirm the permissions show as granted. [Microsoft’s admin consent guide](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent)
5. In **Certificates & secrets → Client secrets**, create a secret and copy its **Value** while it’s visible. Posterra needs that value. The **Secret ID** identifies the credential in Entra. Keep track of its expiration so you can rotate it before it expires.

## Create and test the connection in Posterra

1. As a platform admin, open **Build → Connections → Add a connection → Microsoft Entra ID**.
2. Enter a connection name, the two IDs and the secret value. For Microsoft’s public cloud, use the default **Graph URL** and **Sign-in URL**.
3. Choose **Connect and test** and review the connection status. Use **Test connection** to retry. This reads one entry from Microsoft Graph’s `/users` endpoint and requires `User.Read.All`. A successful test confirms token issuance and user-read access.
4. Select the workspaces and actions that may use the connection. Enable **Allow actions that make changes** only when you intend to use an approved write action and have granted the corresponding permission.
5. To verify AI estate discovery separately, open **Visibility → AI estate → Scan Entra ID**, select the connection, and review the results for enterprise apps, consent grants and sign-in logs. [AI estate guide](../ai-estate.md)

## Troubleshoot

- **Token request fails.** Check that both IDs belong to the same app registration and tenant. Verify that the client secret is its current, unexpired **Value**.
- **Microsoft Graph returns 403.** Check that the relevant permission is listed under **Application permissions** and admin consent has been granted. For a failed connection test, check `User.Read.All` first.
- **AI estate is missing sign-in logs.** Check `AuditLog.Read.All` and the tenant’s Entra ID P1 or P2 license.

## Optional Entra ID sign-in

The **Entra ID sign-in** tab on **Connections** configures user sign-in through Keycloak. You can use a separate app registration or select **Same as the Entra ID connection**. Add the redirect URI shown in the tab as a **Web** redirect URI, configure the groups claim and map Entra group object IDs to Posterra roles. [Entra ID sign-in runbook](../runbooks/entra-id.md)
