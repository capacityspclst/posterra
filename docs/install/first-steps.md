# Getting started with Posterra

You have Posterra running and the `posterra-admin` password. This page takes you from an empty install to a published agent, in order. Allow about 30 minutes.

In the examples, `<domain>` is your base domain: `posterra.localtest.me` on a laptop.

## 1. Sign in and look around

1. Open the console URL printed by the installer and sign in as `posterra-admin`. Use the password you chose during setup. On a local development install, the URL is `http://console.<domain>`.
2. You land on **Home**: spend, compliance coverage, agents needing attention and platform health on one screen. A fresh install has little data, so most charts are empty until people use it.
3. At the top of Home, **Get Posterra ready for your organisation** lists the setup steps on this page. Each one ticks itself off when it's done, so you can follow it instead of this page. Skip any that don't apply; bring the list back from the account menu with **Setup checklist**.
   Its first step, **Apply the recommended setup**, turns on in one click what we recommend for a company of 50 to 500 people. Choose **Review and apply** to see each setting first. You can untick any of them, or change the budget, before you choose **Turn on**:
   - **Block secrets, in monitor mode.** Model calls, connector actions and coding-agent actions that contain an API key, token, private key or password are logged, not blocked. On **Governance → Policies**, check what it would have blocked, then switch it to **enforce**.
   - **Approval before publishing.** A reviewer approves each agent before it's first published, on **Approvals**.
   - **A budget per person.** Each person's key for coding tools starts with a spending limit, $50 every 30 days unless you change it. Keys people already have keep theirs.

   It only turns settings on, and each one changes later on its own page, as usual. Every change is in the audit log. Two more items arrive with later work: a break-glass key that keeps working during an emergency stop, and a backup schedule.

   To see what Posterra looks like when it's in use, choose **Show demo data** in the account menu. Every page fills with a sample organisation, in your browser only: nothing is written to this install, and other admins still see the real data. **Leave demo** on the banner returns to it.
4. Use the sidebar to open **Overview**, **Approvals**, **AI usage & costs**, **Governance**, **Platform settings**, and **Help**. Press **Ctrl K** (⌘ K on a Mac) to jump to any page by name.
5. The **Tools** menu in the top bar opens Studio, the gateway admin UI, Grafana, Langfuse and Keycloak's admin console, all with the same sign-in.

## 2. Check that everything is healthy

1. Open **Platform settings → Health**. Every service should show **Up**. If one doesn't, its tile says why; see [Troubleshooting](troubleshooting.md).
2. Open **Platform settings → Models**. If the installer configured a local model, it should show **Ready**. On a guided AKS, EKS, or Linux VM install, connect a model provider first (step 4).
3. Open **Platform settings → Gateway → Aliases and fallbacks** and click **Test** on your model alias, for example `agent-default`. You should get a short answer within a few seconds (the first call on a laptop can take up to a minute while the model loads).

## 3. Add people

1. Open **Platform settings → Users** and click **Add a user**.
2. Enter a username, email and name, then tick their roles:

   | Role | Can |
   |---|---|
   | Viewer | Use published agents and see their own use in **My usage & privacy** |
   | Builder | Build agents in Studio |
   | Workspace owner | Manage a workspace's agents and keys |
   | Reviewer | Review agents before they are published |
   | Platform admin | Everything in the console |
   | Compliance officer | Legal discovery (not included in platform admin) |

3. Click **Add user**. Posterra shows a **temporary password once**. Send it to the person; they choose their own at first sign-in.

With Entra ID, people sign in with their Microsoft account instead, and their Entra groups decide their roles. Set it up with the [Entra ID runbook](../runbooks/entra-id.md). Local accounts keep working for break-glass access.

To let Posterra read directory users and groups or discover AI apps, follow the [Microsoft Entra ID connection guide](../connectors/microsoft-graph.md). In the console, it is available under **Docs → Microsoft Entra ID**.

## 4. Connect a cloud model

The guided installer leaves model selection to the admin. Connect a cloud model here or, if your deployment already has a working local model, continue to building an agent.

1. Open **Platform settings → Models → Cloud providers** and pick a provider (Anthropic, OpenAI, Azure OpenAI, AWS Bedrock, Google Vertex AI and others).
2. Paste the API key or credentials, click **Test connection**, then **Connect**.
3. Tick the models you want and give each an alias. Use `agent-default` for the first chat model if you plan to try the starter agent.
4. On **Gateway → Aliases and fallbacks**, test the alias. If you have a ready local chat model, choose **Set up local fallback**, select the cloud alias and local model, then save. This can cover provider quota errors reported as retryable failures. Posterra key budgets and model permissions still apply. Use **Test** next to the local alias to confirm it responds. Test with the actual application key and check which model served the request in **Recent calls**.

Details for every provider: [Cloud providers and keys](../runbooks/cloud-providers-and-keys.md).

## 5. Build and publish a first agent

1. Sign in to the console as `builder` or another user with the builder role. In **My workspace → My agents**, select **Create an agent**. Studio opens with the first-agent guide and uses the same sign-in.
2. Open the ready-made flow **Posterra starter agent** and click **Playground**. Ask "What is 17 × 23, and what day is it?". The agent uses its calculator and date tools.
3. For something more useful, click **New agent** and pick **Ask your documents**. Upload a PDF or Word document in **Read File** and ask a question about it in the Playground.
4. Select **Submit for review** if approval is required. Follow the decision in **My workspace → My agents**, then reopen the approved draft. Select **Publish agent** and confirm. The dialog shows the endpoint, the API key (shown once), a curl example and embed code. See [Approvals](../approvals.md).
5. Run the curl example. You get the same answer as in the Playground.

Back in the console as `posterra-admin`, the agent now appears in **Governance → Agents** with its owner and risk score, and its key appears in **Gateway → Keys and budgets**, where you can set a budget.

### Bot templates with observability

Select **Observable chat bot** for one gateway-backed model call, or
**Draft and review bot** to see two model calls from a single run. Both use
the Posterra Model component and start with the approved `agent-default` alias.

1. Try a synthetic request in the Playground. Publish the flow in the intended
   workspace and complete any required review.
2. Call the published endpoint once with a unique `session_id`. Use **Agents**
   and **Gateway → Keys and budgets** to confirm the published agent's key
   recorded its calls, tokens and estimated cost.
3. Use **Langfuse** to inspect model traces and **Grafana** for latency and
   failures when those backends are enabled. The draft-and-review flow's
   recommendation is returned to the caller for human review.

If the installation uses a saved Studio catalog, a platform administrator
can approve these two templates under **Studio → Templates** after rollout.

## 6. Put guardrails in place

These pages fill up as people use Posterra. Set them up early so the records start from day one.

| Page | First thing to do |
|---|---|
| **Governance → Policies** | Under **Start with a guardrail**, pick a template such as **Block secrets**, try it on sample text, and **Replay** it on past calls. Publish to monitor before enforcing. See [Policies](../policies.md) |
| **Governance → Compliance** | See which EU AI Act, ISO/IEC 42001 and NIST AI RMF controls are already met, and which gaps to close first. See [Compliance](../compliance.md) |
| **AI usage & costs → AI ledger** | Add cost centres, so spend is charged back from the start. See [AI ledger](../ai-ledger.md) |
| **AI usage & costs → AI estate** | Connect your identity provider or proxy logs to find AI apps people already use. See [AI estate](../ai-estate.md) |
| **Governance → Approvals** | Turn on approval before publishing, so a reviewer checks each new agent before it goes live. See [Approvals](../approvals.md) |
| **Overview → Executive report** | Each month, save it as a PDF for leadership: cost, risk, compliance and the decisions waiting, on one page |
| **Platform settings → Observability** | Add a destination so alerts reach people: Microsoft Teams, PagerDuty, ServiceNow or a webhook, or your monitoring tool (Splunk, Datadog, Azure Monitor, Dynatrace, any OTLP backend). See [AIOps destinations](../observability/destinations.md) |

## 7. Try a fuller demo

To see the connectors and a help desk agent working against mock ServiceNow, Workday, Salesforce and Entra ID (all included in the laptop and Spark profiles), follow [Demo: connect Posterra to enterprise systems](../runbooks/demo-connections.md). For the full walkthrough of building, publishing, switching models and failover, follow the [Phase 1 demo](../runbooks/demo-phase1.md).
