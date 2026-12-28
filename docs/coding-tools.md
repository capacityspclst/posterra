# Coding tools through Posterra

Developers can point the coding agent they already use (Cline, Continue, Cursor, Claude Code or any OpenAI-compatible tool) at Posterra with a key of their own. Developers never create that key themselves: they **request** it, the request goes through your ITSM (ServiceNow), and **only a Posterra platform admin approves it and issues the key**. Their coding then:

- uses only the models the organisation approved, by alias;
- counts against their own budget, and shows up in **My usage & privacy**, **AI usage** and the **AI ledger**;
- follows the gateway policies, such as blocking secrets or redacting personal data before cloud models;
- lands in the prompt record, like every other call through Posterra.

The same key also signs them in to the **Connector Hub's MCP server**, so the coding agent can use the organisation's connections (ServiceNow, Workday, Entra ID and others) with the actions their workspaces allow.

## For developers

1. Open the console and go to **My workspace › Access & requests**. In Studio, the **My agents** link at the top right opens My workspace.
2. On the **Coding tools** card, click **Connect a coding tool**. Say what you'll use it for, pick your tool and the models you need, and optionally the monthly budget you expect. Send it.
3. Follow the request on Access & requests. When ServiceNow is set up, it is also a catalog request (or an incident) there, with a link to it.
4. Once an admin approves it, collect the key within 7 days, in one of two ways. Either way Posterra hands the key over **once** and then forgets it.
   - **Open in VS Code** signs [Posterra Code](posterra-code.md) in, with nothing to paste. VS Code opens, Posterra Code names the gateway and asks to sign in, and the key goes straight into VS Code's secret storage. The link holds a one-time code, never the key: Posterra Code swaps the code for the key at the gateway (`POST /api/ide/sign-in`, [ide-api.md](ide-api.md#post-apiidesign-in)).
   - **Show my key** shows it for any other tool. Copy it, pick your tool and copy its setup: the snippets already include your key and the gateway address.

| Tool | Models | Organisation tools (MCP) |
|---|---|---|
| Cline | OpenAI Compatible provider: base URL, key, model id | `cline_mcp_settings.json`, `streamableHttp` |
| Continue | `config.yaml`, provider `openai` with `apiBase` | `mcpServers`, `streamable-http` |
| Cursor | Settings, then Models: OpenAI key and base URL override | `~/.cursor/mcp.json` |
| Claude Code | `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_MODEL` | `claude mcp add --transport http` |
| Others | `OPENAI_BASE_URL` and `OPENAI_API_KEY` | Any streamable-HTTP MCP client |

Need other models or a bigger budget? Ask a platform admin: they change it **on your existing key**, so you keep using it. **Revoke my key** switches your key off at once (for example if it leaked); then request a new one. A request for a new key, once approved, replaces the old key. Keys last 90 days by default.

Good to know:

- **Cursor** sends custom-model calls from its own servers, so it works only when the gateway is reachable from the internet. Tab completion always uses Cursor's own service. On a private network, use Cline or Continue.
- **Claude Code** talks to the gateway's Anthropic-style `/v1/messages` endpoint, which translates to any alias. Coding agents need a model that is good at tool calling: pick your organisation's reasoning or frontier alias.

## For admins

### Approving requests

Requests wait on **Governance → Approvals**, under **Coding-tools keys** (the Approvals item in the sidebar counts the ones ready to decide; each ServiceNow ticket links to `/approvals#key-requests`). You never need the LiteLLM admin UI for this. For each one you see who asked, for which tool and why, the models and budget they asked for, their ServiceNow ticket, and any key they already have.

- **Approve and issue key:** choose the models, budget, budget period and how long the key lasts (they start at what the developer asked for, or the defaults below). Posterra issues the key, keeps it encrypted until the developer collects it once on Access & requests, and closes the ticket with a work note. The key itself never goes into the ticket. A key nobody collects within `collectDays` is revoked.
- **Don't approve:** say why. The developer sees the note on Access & requests and the ticket is closed with it.
- **Approve without waiting…** shows while a catalog request is still waiting for its ServiceNow approval. Give a reason of at least 10 characters (for example, the service desk approved by phone). Posterra issues the key as above, adds *Approved in Posterra before RITM… was approved in ServiceNow. Reason: …* to the ticket's work note, closes the ticket, and records `keys.request_override_itsm` with the reason in the audit log. Use it when ServiceNow is down or slow, not as the normal path.
- Only platform admins can approve or issue keys. Builders can only request.

Without ServiceNow (ITSM set to *None*), requests wait only for an admin here.

### Automatic approval

**Automatic approval** on the Coding-tools keys card lets chosen groups get a key at once. A request for a **new** key from someone in one of the groups, asking for no more than the **budget per person**, is approved as soon as it's sent: the key gets that budget, the models asked for and the usual lifetime, and the developer can collect it (or click **Open in VS Code**) straight away. Everything else still waits for an admin: a change to an existing key, a request for more than the budget, anyone outside the groups, and any request while the gateway can't create the key.

- **Groups** match the person's Keycloak groups, by name or path without the leading slash (`engineering`, `workspaces/payments`), as guidance levels and skills do. The dialog lists the groups seen on requests and keys, and takes others.
- **Budget per person** is the budget every new coding-tools key starts with, whoever approves it; the recommended setup sets the same value. Automatic approval needs one above $0, because the chart's default (`codingTools.budgetUsd: 0`) means no limit, and a key with no limit always needs an admin.
- **With ServiceNow,** the ticket is still opened, then closed as done with the work note *Approved in Posterra automatically for members of …*. It doesn't wait for the catalog item's own approval: choosing a group says that its requests don't need one.
- The developer sees, before sending, that their request will be approved at once and with what budget. On the card, the decision shows as **Automatic (group)**.

Audited as `keys.auto_approve` (the groups) and `keys.person_budget` (when the budget changes), and each automatic key as `keys.issue` and `keys.request_approve` by `posterra` with `automatic` set to the group.

### Admin console and My workspace

Admins, compliance officers and reviewers switch between two views at the top of the console: **Admin console** (or *Compliance* or *Reviews*, for their role) and **My workspace**. My workspace is exactly what every other user sees: **My agents**, **Access & requests** (coding-tools key and requests), **My usage & privacy**, **Skills** (builders), **Releases** and **Docs**. The admin console's pages don't include them. The browser remembers the last view. Everyone else only has My workspace, with no switch.

### Changing a key's models and budget

Use **Edit** on the key in the **Keys** table (a user key named *coding tools*). Change its aliases, budget, period, rate limits or expiry and save: the change applies to the same key at the gateway straight away, so the developer doesn't need a new key and doesn't have to set anything up again. Access & requests shows them the new models and budget. **Block** stops a key at once, at the gateway and on the MCP server; a developer with a blocked key can't request another.

### ITSM (ServiceNow)

Click **ITSM settings** on the Coding-tools keys card on Approvals (or set the chart values below) and choose a ServiceNow connection:

- **With a catalog item** (recommended): each request orders that item for the developer through the Service Catalog API, so your normal ServiceNow approvals run (manager, cost centre, security). Posterra checks the requested item's approval every couple of minutes and when you open the page. While it waits, Posterra's **Approve** is replaced by **Approve without waiting…**, which needs a reason (above); if it is rejected or closed in ServiceNow, the request closes in Posterra too. Turn off *Wait for the item's approval* to let admins decide without it.
- **Without a catalog item:** each request opens an incident instead, which Posterra resolves or cancels when an admin decides.
- **None:** requests stay in Posterra.

Set up a catalog item such as *Posterra AI key* with a fulfilment group of your Posterra admins and no mandatory variables. Posterra fills these optional variables if the item has them: `posterra_request`, `tool`, `purpose`, `models`, `budget_usd`; the details also go into the requested item's description. The ServiceNow integration user needs `catalog` and `itil` (or equivalent) roles. Posterra uses the connection **as itself** for this, so you don't have to turn on its write actions for agents or MCP clients; the calls still show on the connection's activity, with caller *key requests*.

If ServiceNow can't take a request, the developer sees an error and nothing is created, so no key request skips your ITSM.

### Chart values

Under `platform.codingTools`:

| Value | Default | Meaning |
|---|---|---|
| `models` | `[agent-default, agent-fast, agent-reasoning, agent-frontier, embed-default]` | Aliases developers can ask for (only those that exist; if none do, every chat alias). Admins can grant any alias |
| `budgetUsd` | `0` (none) | Budget in US dollars per `budgetDuration` (`30d`) that approving starts from |
| `days` | `90` | How long a key lasts |
| `collectDays` | `7` | Days to collect an approved key before it is revoked |
| `itsm.connection` | `""` | ServiceNow connection, by id or name. Empty: requests stay in Posterra |
| `itsm.catalogItem` | `""` | sys_id of the catalog item to order. Empty: open an incident |
| `itsm.waitForApproval` | `true` | Wait for the catalog item's approval before admins can approve |

The ITSM values are the starting point; what an admin saves under **ITSM settings** on Approvals wins. The `dgx-spark` and `personal` profiles point at the mock ServiceNow's *Posterra AI key* item, which approves itself after 30 seconds.

Builders (`posterra-builders`) can open the console's My workspace and nothing else: their own **My agents**, **Access & requests** and **My usage & privacy** pages, **Skills**, where they add skills for Posterra Code to be reviewed ([approvals](approvals.md#skills)), Releases and Docs (`platform.selfServiceGroups`).

### Audit

Every step is in the audit log: `keys.request`, `keys.request_cancel`, `keys.request_approve`, `keys.issue`, `keys.request_reject`, `keys.auto_approve`, `keys.person_budget`, `keys.vscode_link` (an Open in VS Code link made), `keys.collect` (with `"via": "vscode"` when Posterra Code collected it), `keys.request_expire`, `keys.update` (models or budget changed), `keys.block` and `keys.revoke`. An approval ahead of ServiceNow adds `keys.request_override_itsm` with the reason. Changes to the ITSM setting are `keys.request_itsm`.

Coding prompts contain source code. They're kept like every other call, under the same retention and legal holds.

## What's next

This is step 1 of the plan in [vscode-extension.md](vscode-extension.md): stock tools, governed at the gateway and the Connector Hub. The same key also reads the agent's setup and checks what the agent *does* (terminal commands, file writes, MCP tools) against policies through the [coding agents API](ide-api.md). [Posterra Code](posterra-code.md), Posterra's own VS Code agent, uses it; a Claude Code hook comes next.
