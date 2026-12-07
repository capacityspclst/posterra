# Agent inventory: every agent, its risk, its owner and a kill switch

The **Agents** page in the Posterra Admin Console lists every agent that acts for the company, wherever it was built. Each agent has a **risk score** with its reasons, an **owner** who confirms it every quarter, and a **kill switch**. When Workday or Entra ID shows that an owner has left, Posterra **freezes** their agents until someone else takes them over. This is roadmap item 5 (release 0.5).

## What's in the list

| Kind | Where Posterra finds it | Identified by |
|---|---|---|
| **Studio agent** | Published (and retired) Studio agents | Its flow |
| **App with a Posterra key** | Service and workspace keys on the Keys page: an outside app calling the gateway | The key and its rotations (one entry per key lineage) |
| **MCP client** | People whose MCP clients (Claude Desktop, Cursor and the like) used a Posterra connection in the last 90 days | The person |
| **Copilot Studio**, **Salesforce Agentforce**, **Databricks**, **ServiceNow AI agents** | Read from the platform every 6 hours ([Connect a platform](#reading-agents-from-the-platforms-where-theyre-built)), or imported | The platform's own id |
| **Azure AI Foundry**, other (Oracle, Workday, Bedrock, Vertex AI, ...) | Imported from an export (below) | The platform's own id |

A person's own key isn't an agent and isn't listed. Posterra refreshes the list whenever the page loads. Entries whose source is gone are marked **retired** and are hidden unless you tick **Retired**.

The owner starts as the person who published the agent (Studio), created the key (apps) or uses the MCP client. An admin can change it on the agent's page.

## Agent flow in Fleet

Select an agent in **Agent Fleet** and open **Workflow** to see its saved Studio steps and their connections. Model calls are labeled separately from model configuration. Select a step to see its incoming and outgoing connections. The diagram shows the workflow captured when the agent was published. Branches and model calls can vary from run to run.

Platform admins can see the published workflow summary in Fleet. The summary contains component labels, connections and recognized gateway aliases. Component settings and prompt text stay in Studio. If an older agent has no summary, its owner can publish it again.

Open **Run** and select a local `trace.json` report to see the recorded model calls in order, with model, duration and token counts when the report provides them. The report stays in your browser. When only gateway records are available, Fleet shows recent calls across runs.

## Risk score

The score runs from 0 to 100, with high at 60 and above and medium at 30 and above. It adds up these signals from the last 30 days:

| Signal | Points |
|---|---|
| Changed data through a connector (writes in the call log) | 25, or 15 if it only *can* write (a writable connection is shared with its workspace) |
| Reaches HR, customer, financial or health records | 15, or 5 for other data |
| Sends prompts to cloud models (from the prompt record's providers) | 10 |
| Spend | 15 at $500 or more, 8 at $100 or more |
| No spending limit on its key | 5 |
| Failures across model calls and actions (at least 10 calls) | 15 at 20% or more, 7 at 5% or more |
| Policy blocks or flags | 10 |
| No owner | 20 |
| Owner has left | 25; not found in HR, 10 |
| Owner attestation overdue | 10 |

The page shows each agent's reasons and points. The signals come from the prompt record, the Connector Hub's call log, the connections the agent can reach and the policy decisions, never from prompt text. For imported agents they come from the export.

## Kill switch

**Switch off** asks for a reason, which goes in the audit log, and then acts on the agent:

- **Studio agent:** its gateway key is blocked in LiteLLM, and the Connector Hub refuses its actions.
- **App:** every live key in its lineage is blocked.
- **MCP client:** the Connector Hub refuses that person's MCP calls. Their own gateway keys aren't touched.
- **Imported agent:** Posterra records the decision only, because the agent runs outside Posterra. Turn it off in Foundry or Copilot Studio as well.

**Switch back on** unblocks exactly the keys Posterra blocked.

## Owners: attestation and leavers

**Attestation.** Every 90 days (configurable from 7 to 366), the owner confirms that the agent is still needed and still theirs:

- Owners who aren't admins see **Agents you own** when they open the console, with **Still needed** and **Not needed, switch off**.
- Admins can confirm for them.
- Answering "not needed" switches the agent off.
- An overdue attestation adds to the risk score, and the page counts overdue agents.

**Leavers.** Under **Owner checks**, choose one or more Workday or Microsoft Entra ID connections as HR sources. Once a day, and whenever you press **Check owners now**, Posterra looks up every owner's email:

- **Workday** (find workers by work email): a termination date on or before today means the owner has left.
- **Entra ID** (`GET /users/{email}`): a disabled account means the owner has left. No account at all is reported as *not found*.

If any source says an owner left, their active agents are **frozen**. A frozen agent is handled like a killed one: its keys are blocked and its Connector Hub actions are refused. Giving the agent a new owner unfreezes it and starts a new attestation period.

The lookups run in the Connector Hub, like every call to a business system, and are logged as one `people_status` call without the names. Owners known only by a username are looked up as `username@<email domain>`, using the domain set under Owner checks. You can also set an owner's email by hand.

## Reading agents from the platforms where they're built

Agents built in Copilot Studio, Agentforce, Databricks, ServiceNow, Amazon Bedrock, Google Vertex AI or Azure AI Foundry run on those platforms, so their calls never pass through Posterra. Each platform does keep a definition of every agent: who built it, its models, its tools and knowledge, and who can talk to it. **Connect a platform** on the Agents page reads those definitions when you connect and then every 6 hours, or when you press **Read now**. New agents appear on their own, and agents deleted on the platform are retired. Owners set by an admin, attestations and kill decisions are kept. **Disconnect** stops reading and keeps the agents as retired.

| Platform | What Posterra reads | Needs |
|---|---|---|
| **Microsoft Copilot Studio** | Each environment's Dataverse Web API: `GET /api/data/v9.2/bots` (with the creator's email), and each agent's `botcomponents` for its actions (connector, flow and HTTP actions) and knowledge sources | An Entra ID app with a client secret, added as an application user with read access to the Copilot and Copilot component tables in each environment; the tenant ID and the environment URLs |
| **Salesforce Agentforce** | `SELECT FIELDS(STANDARD) FROM BotDefinition` over the REST query API, and the creators' emails from `User` | A connected app with the client credentials flow and a run-as user who can view setup, or an access token; the My Domain URL |
| **Databricks** | Mosaic AI agent endpoints from `GET /api/2.0/serving-endpoints`: endpoints whose task starts with `agent/`, whose name starts with `agents_` (as the Agent Framework names them), or that have an `agent` tag. Their served models and external providers, and whether AI Gateway logs them to an inference table | A service principal's OAuth secret (client ID and secret) or a personal access token; the workspace URL |
| **ServiceNow** | AI Agent Studio agents from `sn_aia_agent` and their tools from `sn_aia_agent_tool_m2m`, over the Table API | An integration user with read access to those tables; the instance URL |
| **Amazon Bedrock** | Bedrock Agents in each region (`ListAgents`, then `GetAgent` for the model and `ListAgentActionGroups` on the draft for enabled action groups), and AgentCore runtimes (`ListAgentRuntimes`). The owner comes from an `owner` tag (`ListTagsForResource`). Requests are signed with AWS Signature Version 4 | An IAM user's access key with read-only access: `bedrock:ListAgents`, `bedrock:GetAgent`, `bedrock:ListAgentActionGroups`, `bedrock:ListTagsForResource` and `bedrock-agentcore:ListAgentRuntimes`; the regions |
| **Google Vertex AI** | Agent Engine agents (`GET /v1/projects/{project}/locations/{location}/reasoningEngines`) with their framework. The owner comes from an `owner` label, written like `dee_at_acme_dot_com` because labels can't hold `@` or `.` | A service account with the Vertex AI Viewer role and its JSON key; the project ID and locations (default `us-central1`) |
| **Azure AI Foundry** | Each project's agents (`GET {project endpoint}/agents?api-version=v1`), their model and tools. Tools other than file search, code interpreter and grounding count as actions. The owner comes from an `owner` metadata key | An Entra ID app with a client secret and the Azure AI User role on each project; the tenant ID and the project endpoints |

**How much Posterra knows.** Each agent says where its data comes from:

- **Full**: Studio agents, apps and MCP clients. Posterra records every call.
- **Platform logs**: the platform keeps call logs that Posterra doesn't read, such as a Databricks inference table.
- **Definition only**: the score uses what the agent *can* do, not what it did. That covers its tools (writes), its data, its models' providers, an agent open to anyone without signing in (+15), and its owner and attestation.
- **Imported**: only as current as the last import.

The agent's page shows a link back to it on its platform.

**Field names.** Copilot Studio's columns, the Salesforce and ServiceNow tables, the Vertex AI agent fields and the shape of Foundry's agent list are read defensively. A column the platform doesn't return leaves that detail empty instead of failing the read, and an app that can't read components or tools still lists the agents. Try each platform with **Read now** and check its message.

**Oracle and Workday.** Oracle AI Agent Studio and Workday agents don't have a documented API for listing agents yet. Export the agent list from their admin pages and use **Import agents** with **Oracle Fusion AI agents** or **Workday agents**, so they get their own label and count. **Another platform** covers anything else.

## Importing Foundry and Copilot Studio agents

**Import agents** takes a CSV export or a JSON list.

| Column | Accepted names |
|---|---|
| Id | `id`, `botid`, `schemaname`, `assistant_id` |
| Name | `name`, `displayName` |
| Owner | `owner`, `owner_email`, `createdBy` |
| Environment | `environment`, `project` |
| Model | `model` or `models` |
| Providers | `providers` |
| Write access | `writes_to` (comma-separated systems it can change) |
| Data | `data_classes` |
| Optional | `spend_usd_30d`, `error_rate` |

- **Copilot Studio:** export the agents (the Dataverse `bot` table) from the Power Platform admin center.
- **Foundry:** export the project's agent list.
- **Retire missing agents:** tick "Retire this platform's agents that aren't in this import" to retire that platform's agents that are no longer in the export.

Imported agents can be removed from the inventory. The others are retired where they live: Studio or Keys.

## API

| Call | Who | What |
|---|---|---|
| `GET /api/inventory` | Admins | The list, a summary, settings and the HR sources to pick from |
| `GET /api/inventory/mine` | Anyone signed in | The agents you own |
| `GET /api/inventory/{id}` | Admins and the owner | One agent |
| `POST /api/inventory/{id}/attest` | Admins and the owner | `{still_needed, note}` |
| `PUT /api/inventory/{id}` | Admins | `{owner, owner_email, description}` |
| `POST /api/inventory/{id}/kill`, `/restore` | Admins | Switch off (`{reason}`) or back on |
| `POST /api/inventory/import`, `DELETE /api/inventory/{id}` | Admins | Import agents; remove an imported one |
| `PUT /api/inventory/settings`, `POST /api/inventory/check-leavers` | Admins | Owner checks |

Every change is in the audit log as `inventory.*`.

## Not yet

- Syncing Foundry and Copilot Studio agents live from their APIs instead of from an export.
- Email or Teams reminders to owners before an attestation is due.
- A kill switch for imported agents that reaches their platform.
