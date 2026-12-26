// Docs: links to Posterra's documentation on GitHub, by topic.

import { useEffect } from "react";
import { Card, PageHeader } from "../ui";

const docs = "https://github.com/capacityspclst/posterra/blob/main/docs";

/** The Docs page. */
export default function Docs() {
  useEffect(() => {
    document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
  }, []);

  return (
    <>
      <PageHeader title="Docs" />
      <div className="stack">
        <nav className="row" aria-label="On this page">
          <a href="#install">Install Posterra</a>
          <a href="#getting-started">Getting started</a>
          <a href="#guardrails-fallbacks">Guardrails and fallbacks</a>
          <a href="#entra">Microsoft Entra ID</a>
          <a href="#add-ons">Add-ons</a>
        </nav>
        <Card id="install" title="Install Posterra">
          <h3>Before you start</h3>
          <ul>
            <li><strong>Azure Kubernetes Service (AKS).</strong> Ask your Azure team for cluster access, the shared ingress address and class, a default StorageClass, and a wildcard TLS Secret.</li>
            <li><strong>Amazon Elastic Kubernetes Service (EKS).</strong> Ask your AWS team for the same inputs. Use a shared ingress controller that reads Kubernetes TLS Secrets, such as Traefik behind a Network Load Balancer.</li>
            <li><strong>One Linux VM.</strong> Use a dedicated Linux VM with sudo access. Choose how people reach it: a public name (a public address and ports 80 and 443 open, for a free Let’s Encrypt certificate), your own certificate, or internal only, with no public DNS or open ports. The installer sets up k3s and HTTPS.</li>
          </ul>
          <h3>Run the installer</h3>
          <ol>
            <li>Run <code>curl -fsSLO https://github.com/capacityspclst/posterra/releases/latest/download/get-posterra.sh &amp;&amp; bash get-posterra.sh</code>. It checks the release’s checksum and signature, then starts the installer. For releases before 0.8.0, run <code>./deploy/install.sh</code> from the release’s source archive.</li>
            <li>Choose your deployment target and, on a VM, how people reach Posterra. Enter the Posterra domain and the address. Internal only can use an automatic name for the VM’s address.</li>
            <li>If DNS needs updating, add the record the installer shows, then press Enter to check again.</li>
            <li>Choose add-ons, or press Enter for Essentials. You can add any of them later. See <a href="#add-ons">Add-ons</a>.</li>
            <li>Set and confirm your admin password. When the service checks pass, open the printed console URL and sign in as <code>posterra-admin</code>. Internal only: first trust the <code>posterra-ca.crt</code> file the installer saved, on each computer that opens Posterra (<a href={`${docs}/install/guided.md#trust-the-certificate-authority`}>how</a>).</li>
          </ol>
          <p><a href="#getting-started">Continue to Getting started</a></p>
        </Card>
        <Card id="getting-started" title="Getting started">
          <ol>
            <li><a href="#install">Install Posterra</a> and sign in with the admin password you chose.</li>
            <li>Check <strong>Operations → Health</strong>. If your install has no model yet, connect one in <strong>Build → Models → Cloud providers</strong>, then test its alias in <strong>Build → Gateway → Aliases and fallbacks</strong>.</li>
            <li>Add users under <strong>Operations → Users</strong>. For Microsoft work-account sign-in, follow the <a href={`${docs}/runbooks/entra-id.md`}>Entra sign-in runbook</a>.</li>
            <li>If Studio is on, open it, run the <strong>Posterra starter agent</strong> in Playground, then publish when it’s ready. If your workspace requires approval, submit it for review first.</li>
          </ol>
          <p><a href={`${docs}/install/first-steps.md`}>Full walkthrough after installation</a></p>
        </Card>
        <Card id="guardrails-fallbacks" title="Guardrails and fallbacks">
          <h3>Set up a guardrail</h3>
          <p>Open <a href="/policies">Governance → Policies</a> and choose a guardrail template such as <strong>Block secrets</strong>. Create a draft, try it on sample text, and replay it on past calls. Publish to monitor before enforcing so you can review what it would block or redact.</p>
          <h3>Use a local model when the cloud route fails</h3>
          <p>Open <a href="/gateway">Build → Gateway → Aliases and fallbacks</a> and choose <strong>Set up local fallback</strong>. Pick a cloud chat alias and a ready local chat model, then save. Users and agents keep using the cloud alias. The gateway can take the local route when the provider reports exhausted quota as a retryable error.</p>
          <p>Use <strong>Test</strong> on the local alias to verify that it responds. Posterra key budgets still apply. For keys limited to specific aliases, confirm they can use the local fallback alias. Test with your application’s key and check <strong>Recent calls</strong> to see which model served the request.</p>
        </Card>
        <Card id="add-ons" title="Add-ons">
          <p>Posterra starts with <strong>Essentials</strong>: sign-in, this console, the model gateway with its keys, budgets and policies, and the database. Three add-ons come from the same release, each optional:</p>
          <ul>
            <li><strong>Studio</strong>: the visual agent builder, for making, testing and publishing agents.</li>
            <li><strong>Traces</strong>: every agent run and model call, step by step, in Langfuse.</li>
            <li><strong>Dashboards</strong>: metrics, alerts and logs in Prometheus and Grafana, and sending telemetry and alerts to your own tools.</li>
          </ul>
          <p>To add one, run the installer again and choose it, or set <code>langflow.enabled</code>, <code>langfuse.enabled</code> or <code>observability.enabled</code> to <code>true</code> in the Helm values. Your data and settings stay. Upgrades keep the add-ons an install already runs. Each add-on needs more memory and disk: see the sizing guide.</p>
          <p><a href={`${docs}/install/add-ons.md`}>Add-ons guide</a></p>
        </Card>
        <Card id="entra" title="Connect Microsoft Entra ID">
          <ol>
            <li>In the Microsoft Entra admin center, open <strong>App registrations → New registration</strong>. Create a single-tenant app and copy its <strong>Directory (tenant) ID</strong> and <strong>Application (client) ID</strong>.</li>
            <li>Under <strong>API permissions → Add a permission → Microsoft Graph → Application permissions</strong>, add the permissions you need. Have a tenant administrator with authority to grant Microsoft Graph application permissions grant admin consent.</li>
            <li>Under <strong>Certificates &amp; secrets → Client secrets</strong>, create a secret and copy its <strong>Value</strong> when it appears. Paste that value into Posterra’s <strong>Client secret</strong> field.</li>
            <li>In <a href="/connections">Connections</a>, choose <strong>Add a connection → Microsoft Entra ID</strong>. Enter the two IDs and secret, choose <strong>Connect and test</strong>, then review the connection status. Use <strong>Test connection</strong> to retry.</li>
          </ol>
          <h3>Microsoft Graph permissions</h3>
          <ul>
            <li><strong>People and groups:</strong> <code>User.Read.All</code> and <code>GroupMember.Read.All</code>.</li>
            <li><strong>AI estate discovery:</strong> <code>Application.Read.All</code> and <code>DelegatedPermissionGrant.Read.All</code>. Add <code>AuditLog.Read.All</code> for sign-in logs if your tenant has Entra ID P1 or P2.</li>
            <li><strong>Optional write actions:</strong> <code>GroupMember.ReadWrite.All</code> for group membership changes or <code>Application.ReadWrite.All</code> to block enterprise app sign-in. Enable only the corresponding actions and allow changes in Posterra.</li>
          </ul>
          <p>The connection test calls Microsoft Graph’s <code>/users</code> endpoint and needs <code>User.Read.All</code> even if you only plan to scan AI estate. Verify discovery permissions by running <strong>Visibility → AI estate → Scan Entra ID</strong>.</p>
          <p>The connection uses app credentials and needs no redirect URI. Configure interactive login separately in the <strong>Entra ID sign-in</strong> tab.</p>
          <p><a href={`${docs}/connectors/microsoft-graph.md`}>Complete Entra connector guide and troubleshooting</a></p>
        </Card>
        <Card title="More documentation">
          <ul>
            <li><a href={`${docs}/connectors/README.md`}>Connector setup guides</a></li>
            <li><a href={`${docs}/runbooks/cloud-providers-and-keys.md`}>Cloud model providers and keys</a></li>
            <li><a href={`${docs}/install/troubleshooting.md`}>Installation troubleshooting</a></li>
          </ul>
        </Card>
      </div>
    </>
  );
}
