# Changelog

Every Posterra release (called Loom up to 0.4.0), newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/). While Posterra is below 1.0, a minor version (0.x.0) can change settings or APIs; the notes say when an upgrade needs a step from you.

The Posterra Admin Console shows this history on its **Releases** page, and the version you're running in the account menu (top right). How to cut a release: [docs/runbooks/releasing.md](docs/runbooks/releasing.md).

`(#n)` is the pull request that made the change.

## Unreleased

### Added

- **Recommended setup in one click** (S1). The first step of the setup checklist turns on what we recommend for a company of 50 to 500 people: Block secrets in monitor mode, approval before publishing, and a budget per person for coding-tools keys ($50 every 30 days unless you change it). Review each setting and untick any before turning them on. It only turns settings on, never touches a policy draft of yours, and audits every change. A break-glass key and a backup schedule are listed as coming with the emergency stop and proven backups ([getting started](docs/install/first-steps.md)).
- **Essentials by default, with add-ons** (R6, [docs/install/add-ons.md](docs/install/add-ons.md)). A new install runs sign-in, the console and its API, the gateway, the Connector Hub, PostgreSQL and Valkey: 8 workloads instead of 19. Studio, traces and dashboards are add-ons from the same chart, chosen in the installer (`POSTERRA_ADDONS` for unattended installs) or with `langflow.enabled`, `langfuse.enabled` and `observability.enabled`. A page that needs an add-on that's off says what it adds and how to turn it on. The install test measures Essentials and the full set: Essentials uses 3.4 GiB on the whole machine at rest and fits an 8 GB VM, against 7.6 GiB with every add-on ([sizing](docs/install/sizing.md)).

### Changed

- **Posterra everywhere: no trace of the old name `loom`** ([ADR-0025](docs/adr/0025-easy-start-and-posterra-everywhere.md)). The namespace and Helm release, the chart (`oci://ghcr.io/capacityspclst/posterra/charts/posterra`), the image's Python package, settings (`POSTERRA_*`), the sign-in realm, its clients, roles and groups (`posterra-builders`, `posterra-platform-admins`...), the admin account (`posterra-admin`), metrics, alerts and every page and document now say Posterra. New ingest tokens start with `posterra_ingest_`; tokens already issued keep working, and the secret detector still recognises both.

### Upgrade notes

- **Upgrades keep the add-ons an install runs.** The add-on settings default to `auto`: off on a new install, on when the install already runs the add-on, so an install from before 0.8 keeps Studio, traces and dashboards. When rendering the chart without a cluster (`helm template`, GitOps), `auto` finds nothing: set `true` or `false` there. The migration from the old names writes out the add-ons the old install ran.
- **The installer asks which add-ons to install.** Unattended installs must set `POSTERRA_ADDONS` (`none` for Essentials).
- **An install from 0.7.2 or earlier moves once with `scripts/migrate-to-posterra/migrate.py`,** not with `helm upgrade`. It runs on the same cluster in minutes and keeps every user, password, key, agent, flow and record; `undo` restores the old install until you run `finish`. See [Upgrading from 0.7 or earlier](docs/install/upgrade-and-remove.md#upgrading-from-07-or-earlier-the-old-loom-names).
- **`loom-admin` is now `posterra-admin`,** with the same password. Everyone signs in once more after the move.
- **Releases up to 0.7.2 stay where they were published,** including the chart at `…/charts/loom`.

## 0.7.2 - 2026-12-17 · Tested on a real install, and the fixes it found

Every browser test ran against a real install again, and the five problems they and a same-day check turned up are fixed: an alert count that included cleared alerts, pages that could stick on "Loading", a model test that failed on slow models, a report that printed its decisions last, and adding a platform admin from the console. There's also a guide to My workspace, and comments throughout the code.

### Added

- **A guide to My workspace.** [docs/my-workspace.md](docs/my-workspace.md) explains My agents, Access & requests (getting a key for a coding tool) and My usage & privacy, for everyone who signs in. It replaces the old My AI fragment, which now points to it.

### Fixed

- **Testing a slow model on Gateway.** When a model took longer than three minutes to answer (a local model still loading, for example), **Test** failed with "Internal Server Error". It now says the model didn't answer in time, and a gateway Posterra can't reach is reported the same way.
- **The executive report puts decisions first.** **Decisions waiting** now follows the headline figures, so on paper it is always on the first page; a month with every section filled in continues on the next pages instead of pushing the decisions to the last. The printed report is also more compact.
- **Pages could show data for the wrong period, or stay on "Loading".** When you changed a period or filter while the page was still loading, the older answer could arrive last and replace the newer one. Overview's daily spend, for example, stayed on "Loading spend…" until its next refresh two minutes later. Pages now keep only the answer to the latest request.
- **"Alerts firing" counted alerts that had already cleared.** The console header counted every "firing" event among the last 100 alert events, so an alert that fired and resolved still added to it: one install showed "50 alerts firing" with none firing. It now counts alerts whose latest event is "firing" and arrived in the last 12 hours, from a new `GET /api/observability/alerts/firing` (Alertmanager re-sends a firing alert every 4 hours).
- **Long owner names on Overview.** In **Agents needing attention**, an owner's email address no longer runs under the agent's badge; it ends in "…", with the full address on hover.
- **Install guide.** The Linux VM steps no longer tell you to ask your infrastructure team about sizing; they link to [sizing](docs/install/sizing.md).
- **Adding a platform admin from the console failed with "Keycloak refused … 403".** Since 0.4.0 the Platform admins group also gave Keycloak's `realm-admin` role, so its members could open Keycloak's admin console. Keycloak 26 won't let Posterra's own service account add anyone to a group carrying a role it doesn't hold, so **Users** could add viewers, builders and the rest but never a platform admin. Platform admins now get Keycloak's user and group roles instead (`view-realm`, `view-users`, `query-users`, `query-groups`, `manage-users`), so they still manage users and groups in Keycloak's admin console from the **Tools** menu. The upgrade takes `realm-admin` off the group, and off any Posterra group that carries a role Posterra can't hand out. The chart refuses such roles in `keycloak.adminConsole.roles`. Adding a user is now all or nothing: if a role or workspace can't be set, the user is removed again rather than left without roles and without the temporary password. **Upgrade note:** to change clients or realm settings in Keycloak, sign in as `kcadmin`, the break-glass account.

### Changed

- **Messages point to My workspace.** Sign-in errors from the coding agents API and the Connector Hub, ServiceNow ticket comments, the console's Coding agents page and Posterra Code now send people to **My workspace › Access & requests**. My AI was renamed in 0.7.1.
- **Comments throughout the code.** Every function, class and export in the Platform API, the Studio and gateway add-ons, the console and Posterra Code now says what it does, and every source file, Helm template and workflow has a header. The Platform API's endpoint descriptions in its OpenAPI document come from these. The README covers 0.5.0 to 0.7.1, with current screenshots. Upgrading restarts Studio and the gateway once, because their add-on files changed.

## 0.7.1 - 2026-12-16 · Safer Studio, installs tested before release

Studio flows can reach only Posterra's own services, every release is now installed on a fresh VM and signed in to before it is announced, and the guided installer works on newer Ubuntu kernels and with Helm 4. ClickHouse stops filling its disk with its own logs, Posterra trusts your organisation's certificate authority, and builders get a workspace that leads with their agents. Server sizing is published in [docs/install/sizing.md](docs/install/sizing.md).

### Added

- **Your organisation's own certificate authority.** If your TLS certificate comes from an internal authority, give its certificate to Posterra as a Secret (`POSTERRA_TLS_CA_SECRET` for the installer, `global.tls.caSecret` in the chart). The sign-in proxies and Langfuse trust it when they call the sign-in address, as well as the public authorities. Before, the sign-in proxies couldn't start with such a certificate ([docs/install/guided.md](docs/install/guided.md)). (#82)
- **Every release is installed before it's announced.** After a release is published, CI installs it on a fresh Linux VM with the guided installer, from the release's own files and published image, runs the service checks, signs in as `loom-admin` and records the size of the install. (#82)
- **Server sizing.** What a fresh install uses, measured on the install test's VM, and the machine sizes we recommend for a pilot, a department and a larger organisation ([docs/install/sizing.md](docs/install/sizing.md)) (#82).
- **View as in the public demo.** The demo banner can show Posterra as the admin, a builder or an employee. Builders and employees see only My workspace, with their own sample agents and publishing requests (including approved and sent-back drafts), coding-tool access (none yet, or a request waiting in ServiceNow), and usage. Link with `?as=builder` or `?as=employee` ([docs/public-demo.md](docs/public-demo.md)). (#80)

### Changed

- **My workspace leads with your agents.** Builders start from **My agents** and **Create an agent**, are guided from an approved template and the Playground through submitting and publishing, and see review status and feedback next to each draft. Coding access and your own usage have their own pages, **Access & requests** and **My usage & privacy** (#78).
- **Grouped admin navigation and an action-first Overview.** The sidebar groups admin pages (existing links still work). Overview opens with the most important thing to do, then **More metrics and reports**, open by default: keys, spend, model usage and production agent metrics (#78, #79).
- **Posterra Code download.** The Posterra Code setup steps on **Access & requests** link the extension's published release instead of asking an admin for the file. (#82)
- **Studio's default catalog fetches no web addresses.** The **URL** component and the **Summarize a web page** template are no longer approved in new installations. Admins can approve them on the Studio page after allowing Studio to reach the internet (see Upgrade notes). (#82)

### Fixed

- Dates still to come, such as a key's expiry or its budget reset, showed as "just now". They now show the date. (#80)
- The My workspace header lines up with the full-width page below it. (#80)
- **Installing on one Linux VM works on newer Ubuntu kernels.** There, the AppArmor profile in current k3s releases blocks every signal between processes in a container, so PostgreSQL never started and the install timed out. The installer now loads a corrected profile on such hosts, the same fix containerd ships in 2.4.3 ([troubleshooting](docs/install/troubleshooting.md)). (#82)
- **The guided installer works with Helm 4.** It stopped with `unknown flag: --all` when the machine had Helm 4 installed. (#82)
- **ClickHouse no longer fills its disk with its own logs.** Left to its defaults, the ClickHouse that stores Langfuse traces kept its own profiling and server logs as tables with no expiry: on one idle install, 85 GiB in a day and several cores busy merging them. Posterra now turns those logs off, keeps the query and part logs for 30 days, and logs only warnings. Upgrading drops the old log tables. (#82)

### Security

- **Studio reaches only Posterra's own services.** A new NetworkPolicy lets Studio (Langflow) pods connect only to the gateway, the Platform API, the Connector Hub, sign-in, the database, tracing and DNS. A flow can no longer reach other services in the cluster, the cloud metadata address or outside sites, whatever the text it reads asks for. `networkPolicy.studio.internet` opens public web sites; `networkPolicy.studio.extraEgress` opens other addresses ([deploy/README.md](deploy/README.md)). (#82)

### Upgrade notes

- **If Studio flows fetch web pages or call outside addresses,** set `networkPolicy.studio.internet=true` (public sites) or add rules to `networkPolicy.studio.extraEgress` before you upgrade. SaaS systems belong in the Connector Hub, which Studio can still reach.
- **With an external PostgreSQL,** Studio may reach any address on the database port. Set `networkPolicy.studio.databaseCidr` to the server's address range to allow only that.
- **If you saved your Studio catalog,** your saved list is kept, including the URL component if it was approved. Remove it on the Studio page unless you allowed Studio to reach the internet.
- The policy needs a network plugin that enforces NetworkPolicy (k3s, Calico, Cilium, Azure CNI with network policy); elsewhere Kubernetes ignores it.

## 0.7.0 - 2026-12-14 · Posterra: coding agents, Posterra Code and skills

Posterra now governs coding agents. Coding agents read their setup from Posterra, every command, file write and tool call can be checked by policy, and Posterra Code, Posterra's own VS Code extension, works through the gateway or on its own. Organisations publish reviewed skills to their developers and set how much an agent may do without asking. This release also closes several security gaps, including builders running their own Python in Studio.

### Added

- **Posterra Code downloads.** Each version of the VS Code extension is published as its own GitHub release, **Posterra Code <version>**, with the VSIX, its SHA-256 and build provenance. Install it with **Install from VSIX…** in VS Code ([docs/posterra-code.md](docs/posterra-code.md#install)) (#75).
- **Coding agents API.** Coding agents and IDE extensions read their setup from Posterra with the developer's coding-tools key, on the gateway's address: `GET /api/ide/config`. The setup covers the key's aliases and what each can do (context window, tool calling, vision, reasoning, price), the alias to use for planning, acting and quick calls, the organisation's rules for coding agents, and the budget left. Clients never see a vendor's model name ([docs/ide-api.md](docs/ide-api.md), ADR-0022).
- **Policies on coding agent actions.** A new **Coding agent actions** point checks commands, file writes, MCP tools and web fetches that agents send to `POST /api/ide/actions/check`. Checked actions are kept, with secrets replaced, for replay. New templates: no risky commands, stay in the workspace, approved MCP servers only. Block secrets now applies here too.
- **Agent checks for aliases.** Admins can test whether an alias can drive a coding agent: it must call a tool and then use the tool's result. Admins can also set an alias's capabilities when Posterra can't work them out.
- **Coding agents in the inventory.** Each developer whose coding agents use the API appears as a **Coding agent**, with spend from their key. **Switch off** blocks the key, and their agents stop at the next call.
- **Posterra Code, a VS Code extension.** Posterra's own coding agent, in `clients/vscode`. Developers sign in with their coding-tools key, and the agent uses whatever models are behind the gateway through role aliases. It has Plan and Act modes, diffs to approve before saving, commands, `@` file mentions, Connector Hub tools, task history and undo. A spend badge at the top of the panel shows spend against the budget and turns from green through yellow and orange to red as the budget fills. Every action is checked against Posterra's policies first. The organisation's rules go into every task. The kill switch stops the agent ([docs/posterra-code.md](docs/posterra-code.md)).
- **Skills and guidance levels in Posterra Code.** The panel opens on skills, ready-made tasks in the open Agent Skills format: eight built in (explain this code, find where something happens, fix a failing test, write tests, add a small feature, clean up this file, review my changes, write a commit message), plus the project's (`.posterra/skills/`, and `.claude/skills/`) and the developer's own (`~/.posterra/skills/`). A skill asks a question or two, says what the agent will be allowed to do, and runs each step with the model for its role, saying which. Typing a request suggests the closest skill. A guidance level sets how much the agent does alone: **Guided** (default) plans first, reviews every change and asks before every command with a reason; **Standard** also lets tests and safe commands run; **Expert** follows the developer's own settings. Model pickers moved under **Advanced** ([docs/posterra-code.md](docs/posterra-code.md#skills)).
- **Your own MCP servers in Posterra Code's personal mode.** List servers in `~/.posterra/mcp.json`, or in the workspace's `.posterra/mcp.json` to share them with the repository, in the usual `mcpServers` format, over stdio or Streamable HTTP. A workspace's servers start only after the developer has seen exactly what they run and allowed them, and again after their entry changes. Stdio servers get only a few environment variables. Their tools follow the guidance levels: Guided offers only tools that read, and tools that make changes always ask. The panel lists each server's state, with **Review** and **Restart** ([docs/posterra-code.md](docs/posterra-code.md#your-own-mcp-servers)).
- **Skills in Posterra.** A new **Skills** page (under Build, and in builders' My workspace) holds the organisation's skill library for Posterra Code. Write a skill in the console, upload a zip or choose a folder; Posterra checks it as the extension does. Each version names the groups that get it and is reviewed on **Approvals** before it reaches anyone: nobody approves their own, and admins' own versions go live straight away. Admins can roll back, retire and restore. The extension downloads the skills for the developer's groups, checks each against its checksum, and lists them ahead of the repository's. On **Coding agents**, admins set a guidance level for everyone and for each group, and whether developers see built-in, repository and personal skills. The level caps what developers can choose, and Posterra enforces it on every action check: at Guided, writes and commands the developer didn't approve are denied, and Guided keys see only Connector Hub tools that read. Policies can use `input.level` and `input.auto` ([docs/approvals.md](docs/approvals.md#skills), [docs/ide-api.md](docs/ide-api.md#skills)).
- **Coding agents page.** A new console page under Build sets up coding agents: the default model for planning, editing and quick calls, the rules every agent follows, and whether agents go ahead or stop when Posterra can't answer an action check. It shows what each chat alias can do (context window, tool calling, images, reasoning, price), runs the agent check, lets admins correct a capability, lists the live policies that check agent actions, and lists the developers whose agents have connected, with a link to each one's kill switch.

### Changed

- **Posterra Code setup on My AI.** My AI has a **Posterra Code** tab (now the first) with the gateway address and key to sign in with. Posterra Code 0.1.1 accepts the `…/v1` address other tools use, and its "no coding agents API" message names the address it tried.
- **Admin console and My workspace.** Admins, compliance officers and reviewers switch between their console and **My workspace** in the header. My workspace is exactly what other users see (My AI, Releases, Docs), now with a proper header, page tabs and a sign-out. My AI is no longer a console page. The browser remembers the last view.
- **Key requests on Approvals.** Developers' coding-tools key requests moved from Gateway → Keys and budgets to **Governance → Approvals**, and the Approvals count includes them. ServiceNow tickets link there. While a catalog request still waits for its ServiceNow approval, an admin can **approve without waiting** by giving a reason, which goes on the ticket and in the audit log (`keys.request_override_itsm`) ([docs/coding-tools.md](docs/coding-tools.md)).
- The key request form on My AI says what is missing before **Send request** works (a purpose of at least 10 characters and at least one model) and that the approver can add other models.
- Admins can filter keys needing attention and preview scope, budget and expiry edits. Personal key owners can inspect access and request an in-place change for approval.
- The admin console charts service response times and exporter delivery, distinguishes missing measurements from zero, and opens the selected destination's setup form directly.
- The API readiness probe checks database connectivity. The Keys page labels missing spend as unavailable, and the estate dashboard computes usage totals in the database.
- New personal installations listen on loopback by default. Bootstrap prints private credential retrieval commands.
- The Health page shows the collection time. Concurrent admin requests share service probes.
- The public demo build writes `version.json` with the commit it was built from, so anyone can see which version a hosted demo runs and a monitor can tell when it falls behind `main` ([docs/public-demo.md](docs/public-demo.md)).

### Fixed

- **Executive report:** two savings decisions in **Decisions waiting** no longer share a list key, which could make one of them vanish or repeat when the report refreshed.

### Security

- **Studio builders can no longer run their own Python.** Langflow now runs with `LANGFLOW_CUSTOM_COMPONENT_ADMIN_ONLY=true`: only Studio's superuser can write or edit component code, and everyone else gets the server's own copy of each approved component. Before, any builder could edit a component's code and read the Studio pod's credentials, including the Platform API's internal token. Flows that were built with edited component code need an admin to rebuild them.
- **Changes from other sites are refused.** The Platform API refuses a browser's POST, PUT, PATCH or DELETE that comes from another site, including sibling hosts such as Studio, Langfuse or Grafana (`Sec-Fetch-Site`). Coding tools, other gateways and Studio components are unaffected.
- **Only asymmetric sign-in tokens.** Sign-in tokens must be signed with an RSA or EC key.
- **REST API connector paths** can't contain `%`, `?` or `#`, so an encoded `..` can't step outside the allowed paths.
- **Ledger CSV exports** put an apostrophe before text that a spreadsheet would run as a formula.
- **Dependencies:** FastAPI 0.165.1 (Starlette 1.10.0), PyJWT 2.15.1, cryptography 51.0.0, python-multipart 0.0.34 and pydantic-settings 2.16.4, which fix published vulnerabilities.

## 0.6.0 - 2026-12-03 · Posterra: what AI costs, what it buys, and how it runs

Posterra now covers the whole cost and value of AI: budgets with month-end forecasts and spend alerts, concrete ways to save, AI paid on corporate cards and expenses, and a Value page that shows what each use case bought. Agents built in Copilot Studio, Agentforce, Bedrock, Vertex AI, Foundry and other platforms join the inventory, a new AI operations page shows how agents and models are running, and Key governance keeps gateway keys healthy, freezing expired keys until an admin restarts them. There is also a public, read-only demo with a guided tour. **Note:** the chargeback CSV has a new `cards_and_expenses_usd` column.

### Added

- **A public demo.** `npm run build:demo` in `portal/` builds a static copy of the console that anyone can click around: always in demo mode with the sample organisation, signed in as a sample admin, nothing can be changed, no server or sign-in behind it. Steps to host it on Cloudflare Pages are in [docs/public-demo.md](docs/public-demo.md).
- **Agents from Amazon Bedrock, Google Vertex AI and Azure AI Foundry, and Oracle and Workday imports.** **Connect a platform** now also reads Bedrock Agents and AgentCore runtimes in each AWS region, Vertex AI Agent Engine agents, and the agents in each Foundry project, with owners from an `owner` tag, label or metadata key. Oracle AI Agent Studio and Workday agents can be imported under their own name. See [docs/agent-inventory.md](docs/agent-inventory.md#reading-agents-from-the-platforms-where-theyre-built).
- **Agents from Copilot Studio, Salesforce Agentforce, Databricks and ServiceNow.** On the Agents page, **Connect a platform** reads each platform's agent definitions every 6 hours: who built it, its models, tools and knowledge, and who can talk to it. New agents appear on their own and deleted ones are retired, so the inventory covers agents that never call Posterra. Each agent shows how much Posterra knows about it (full, platform logs, definition only or imported), and definition-only agents are scored on what they can do, including an agent anyone can talk to without signing in. See [docs/agent-inventory.md](docs/agent-inventory.md#reading-agents-from-the-platforms-where-theyre-built).
- **AI on corporate cards and expense reports.** AI usage can now read SAP Concur, Ramp and Brex, or import a card statement or expense export from any other system, and find the charges to AI vendors: ChatGPT, Claude, Cursor, OpenAI and Anthropic API credits, Copilot Pro, Perplexity, Midjourney and about 30 more. Only those lines are kept. The page shows who pays for AI themselves, which vendors, and whether those people use Posterra yet, and counts that spend as outside Posterra. People who pay an AI vendor also appear as users of that app in AI estate. See [docs/ai-usage.md](docs/ai-usage.md#ai-on-corporate-cards-and-expense-reports).
- **Budgets, forecasts and spend alerts.** A new **Budgets** page sets monthly budgets for all AI spend, a cost centre, a use case, or a workspace, person, key, agent or card vendor. Each budget shows its spend so far and a forecast to the month end, and whether it is on track, near its limit, on course to run over, or over. Every hour Posterra sends alerts to the Observability destinations (Teams, ServiceNow, PagerDuty, webhook) and the console's alerts bell: when a budget crosses 80% or 100%, when its forecast goes over, and for days of unusual spend, meaning at least double the usual day for a workspace, key, outside source or card vendor. The executive report lists budgets at risk. See [docs/budgets.md](docs/budgets.md).
- **Key governance.** A new **Key governance** page checks every gateway key (people, workspaces, services and Studio agents) against a key policy: keys expiring soon, expired, unused, shared by several agents, or a person's key used by an agent. Keys are long-lived and changed in place: an admin edits a key's models, budget, limits and expiry and the owner keeps the same key, and the policy only replaces keys on a schedule if you set a maximum age (off by default). An expired key is now **frozen** rather than left to fail: the gateway refuses it until an admin restarts it with a new expiry (the same key works again), changes it, or revokes it. Only a leaked key gets a new secret. Posterra scans prompts and answers for gateway keys every hour, and takes reports from secret scanners (`POST /api/key-governance/leaks/report`); a leaked key is blocked at once and an **AIKeyLeaked** alert goes to the Observability destinations. Keys about to expire, or frozen on expiry, send an **AIKeyExpiring** alert. The policy can require an expiry date on new keys. The Compliance page has a new access and credentials control in the EU AI Act (Article 15(5)), ISO/IEC 42001 (A.6.2.6) and NIST AI RMF (MEASURE 2.7). See [docs/key-governance.md](docs/key-governance.md).
- **AI operations: agent runs, health targets and fallbacks.** A new **AI operations** page shows how agents and models are running. Agents that send OpenTelemetry traces to Posterra appear run by run: how long each run took, whether it failed and why, its model and tool calls, and its cost. Agents on the gateway appear from their model calls. Each agent and alias shows its error rate, p50 and p95 latency and cost per run, and aliases with no fallback are flagged. **Health targets** keep an error rate, p95 latency or cost per run under a limit for an agent, alias, key, workspace or everything; Posterra checks every 5 minutes and alerts the Observability destinations when one is breached and when it recovers. Ask Posterra can answer questions about agent health. See [docs/ai-operations.md](docs/ai-operations.md).
- **Ways to save.** The Savings page now lists concrete ways to cut AI spend from the last 30 days, each with its monthly saving and a button to act: switch to a model that passed its shadow test, try a cheaper model on a busy alias, drop idle seats, stop paying twice for an app the company already has seats on, buy a team plan where several people pay for the same app on cards, use or stop an idle GPU server, cache repeated calls, and fix calls that fail but are still billed. Suggestions can be dismissed. The executive report and Ask Posterra show them too. See [docs/savings.md](docs/savings.md#ways-to-save).
- **Value: what AI bought.** A new **Value** page groups AI cost into use cases by agent, workspace, key, seat plan or card vendor, and counts each one's outcomes, such as tickets resolved or proposals drafted. Outcomes can be recorded on the page, posted by another system (a ServiceNow flow, a CRM report) to `POST /api/value/outcomes`, or counted from model calls. Posterra then shows cost per outcome, hours saved, value and return on investment per use case and overall, and lists the spend that has no purpose yet. The executive report has a new **What AI bought** section, and flags use cases that cost more than they return or that have no outcomes counted. See [docs/value.md](docs/value.md).
- **AI paid on cards and expenses is on the bill.** The AI ledger has a new line, **Cards and expenses**, with what each person paid each AI vendor on a card or expense report. It can be charged to cost centres by person, card source or vendor (a new rule, **AI vendor on cards and expenses**), and it is in the FOCUS export and the chargeback CSV. Home's AI spend and daily chart, and the executive report's six-month cost, now include it. The report also suggests moving people who pay for AI themselves onto Posterra. **Note:** the chargeback CSV has a new `cards_and_expenses_usd` column before `total_usd`. See [docs/ai-ledger.md](docs/ai-ledger.md).
- **A guided tour of the demo.** Nine short steps walk through finding the AI an organisation already uses (AI estate, AI usage), bringing it onto Posterra (My AI, key requests), governing it (Policies) and proving what it bought (AI ledger, Value, executive report). The public demo starts it on a first visit or from a link ending in `?tour`; the demo banner's **Take the tour** starts it again.

## 0.5.0 - 2026-12-02 · Posterra: approvals, coding tools and an executive view

Loom is now Posterra, under the Apache-2.0 licence, with a redesigned console. Agents can need a reviewer before they go live, developers get admin-approved keys for their coding tools through ServiceNow, and leaders get a one-page executive report. Releases are now published and signed, so an enterprise install pulls everything from the registry.

### Changed

- **One reporting period.** Home now has a period selector (last 7, 30 or 90 days), and it is shared with AI usage and Compliance: change it on one and the others follow, and your choice is remembered. (#33)
- **Loom is now Posterra.** The product has a new name, offered by The Bayes Group, because Atlassian owns the Loom trademark for software. The console, Studio, sign-in pages, Grafana and Langfuse, the docs and the GitHub repository (`capacityspclst/posterra`) use the new name. Internal names stay `loom` (Helm chart and release, namespace, Python package, `LOOM_*` settings, Keycloak realm, local hostnames), so upgrades need no step from you. An upgrade also renames the sign-in pages of an existing install, which Keycloak otherwise keeps from the first install. (ADR-0021)
- **A redesigned Admin Console.** The sidebar is grouped into Overview, Visibility, Governance, Build and Operations, with a count on Agents for those needing attention. A top bar has breadcrumbs, **Ctrl K** to jump to any page or tool, a Tools menu, an alerts bell and an account menu (My AI, Studio, what's new, sign out). The sidebar collapses to icons, and on a phone it opens as a drawer. Page intros show one line, with the rest a click away. (#28)
- **Charts on every busy page**, drawn by a small built-in chart kit in the Posterra colours, checked for colour-blind readers, with its own dark-mode steps and a tooltip on every mark: Health (service tiles, status and memory), Compliance (coverage rings, a heatmap of every control, gaps to close first, filters by status), Activity (changes per day, by area and person), Releases (a timeline with notes folded away), AI ledger, AI usage, Agents, Policies, Savings, AI estate and My AI. (#28)
- Posterra is licensed under **Apache-2.0** ([LICENSE](LICENSE), [NOTICE](NOTICE), [licensing](docs/licensing.md), ADR-0019).

### Added

- **Coding tools through Posterra, with keys approved by admins.** Developers request a key on **My AI** (tool, purpose, models, expected budget). Each request can also be a ServiceNow catalog request, whose own approvals run first, or an incident. Only a platform admin approves it, on **Gateway → Keys and budgets**, choosing the models, budget and lifetime; the developer then collects the key once on My AI, and Posterra closes the ticket without ever putting the key in it. Admins change a key's models and budget later on the same key, with nothing for the developer to redo. The setup for Cline, Continue, Cursor, Claude Code and other tools is ready to copy, and the key also signs developers in to the Connector Hub's MCP server. The ServiceNow connector gains *Order a catalog item*, *Get a requested item* and *Update a requested item*. ([docs](docs/coding-tools.md), #37)
- **Only the gateway can reach the models.** A NetworkPolicy, on by default, lets only the gateway (plus the Platform API and the metrics pipeline) call in-cluster Ollama and vLLM, including vLLM models deployed from the console, so no app or agent can go around Posterra's policies, budgets and prompt record. It needs a CNI that enforces NetworkPolicy; add other callers with `networkPolicy.extraModelClients`, or set `networkPolicy.enabled: false`. (#35)
- **Fonts ship with Posterra.** The console and Studio no longer load fonts from Google, so locked-down and air-gapped networks get the same look and nothing leaves the network when a page opens. (#35)

- **Approval before publishing.** Turn it on from the new **Governance → Approvals** page (or `platform.approvals.required` in the chart) and a builder's first **Publish** in Studio sends the agent to a reviewer instead of making it live. Reviewers see what it's for, the components it's built from, and the models and budget it would get, then approve it or say what to change; the builder sees the decision on Studio's Publish button and publishes an approved agent with one click. Platform admins publish without review, nobody can approve their own agent, and every request and decision is in the audit log. Members of `loom-reviewers` can now open the console, where they see Approvals and nothing else. Pending approvals also show on the Executive report. (#34)
- **Executive report.** A new **Executive report** page under Overview puts a month on one page for leaders: total AI cost and the change on the month before, the share governed by Posterra, risky requests stopped, savings found, six months of cost by category, cost by cost centre, agents by risk, compliance coverage, and the decisions that are waiting. **Print or save as PDF** gives a clean A4 page without the console around it. (#33)
- **Published, signed releases.** Each release now publishes the Helm chart to `oci://ghcr.io/capacityspclst/posterra/charts/loom` and the Posterra image to `ghcr.io/capacityspclst/posterra/platform-api` for amd64 and arm64, with an SBOM and build provenance, both signed with Sigstore. An enterprise install is now `helm install` from the registry, with nothing to build. (#33)
- **Demo mode.** **Show demo data** in the account menu, or on the setup checklist, fills every page with a sample organisation, Acme: 90 days of usage and spend, agents, policies and their decisions, savings tests, compliance coverage, AI apps, connections and alerts, dated relative to today. It runs in your browser only, so this install's data, the prompt record included, is never touched, and other admins keep seeing the real data. A banner stays on every page, changes and exports are turned off, and **Leave demo** returns to the real data. (#32)
- **A setup checklist on Home.** A new install shows the seven steps that make Posterra ready for an organisation: connect a frontier model, Entra ID sign-in, add your team, turn on a policy, cost centres, publish a first agent, and alert destinations. Each step ticks itself off from live data and opens the right page. Steps that don't apply can be skipped, and the list can be hidden and brought back from the account menu. (#31)
- **A step-by-step installation guide** in `docs/install/`: one page each for a laptop, a DGX Spark (free GPU, or sharing an existing vLLM server) and AKS or any cluster, then first steps from sign-in to a published agent, upgrades, backups, removal and troubleshooting. Linked from the README. (#29)
- **Home**, the console's new landing page: AI spend with its trend, the share of AI use going through Posterra, policy actions, daily spend inside and outside Posterra, compliance coverage, agents needing attention, spend by cost centre, platform health, the AI apps people use and savings, each linked to its page. (#28)
- Plans for **Posterra Code**, a VS Code extension based on Cline ([docs](docs/vscode-extension.md), ADR-0020), and a licence-checked list of candidate **Posterra Enterprise** features ([docs](docs/enterprise.md)).

### Fixed

- **A blank console.** The console no longer goes blank when the count of approvals or key requests comes back empty. (#37)
- **Upgrading an existing install.** The Platform API and Connector Hub no longer fail to start after an upgrade that adds text columns with an empty default (the approval columns from #34): PostgreSQL rejected the `DEFAULT` with no value. A new test upgrades an old table on SQLite, and on PostgreSQL when `LOOM_TEST_POSTGRES_URL` is set. (#36)
- **Stacked chart outlines.** A series at zero no longer draws its line over the series below it: Home's daily spend showed an amber "Outside Posterra" outline on days with no outside spend. (#35)
- **Daily spend charts with little history.** Home and AI usage now show every day of the period, so a single day of spend draws as a peak instead of an empty chart, and the spend tile says it is too early to compare weeks instead of leaving the comparison blank. (#30)

### Upgrade notes

- The chart's default image is now `ghcr.io/capacityspclst/posterra/platform-api`. Laptop and Spark installs are unaffected, since `bootstrap.sh` still builds the image from your checkout. If you set `platform.image.repository` yourself, nothing changes.

## 0.4.0 - 2026-12-01 · Control plane for all AI use

Posterra now finds, prices, governs and explains AI use beyond its own gateway: the AI estate and AI usage from other providers, one AI ledger with chargeback, policies at the gateway and connector actions with replay, an agent inventory with owners and a kill switch, shadow-tested savings, compliance evidence packs, the Ask Posterra copilot and a My AI page for everyone.

### Added

- **AI estate** page: find every AI app people use, sanctioned or not, and decide what to do about each one. Posterra scans an Entra ID connection (enterprise apps, consent grants and, with Entra ID P1 or P2, sign-ins) and imports proxy, firewall or DNS log exports. It recognises about 40 AI apps and flags unknown apps whose names look like AI. Each app gets a risk score with reasons, the people using it, and a decision: **move behind Posterra** (issues a gateway key and shows the setup steps for the OpenAI and Anthropic SDKs, Claude Code and Cursor), **sanction**, **block** (optionally turning off its sign-in in Entra ID) or **ignore**. ([docs](docs/ai-estate.md), ADR-0011) (#13)
- **Turn off an enterprise app's sign-in**, a new write action on the Microsoft Entra ID connector. (#13)
- **AI usage** page: all AI usage and spend across providers and gateways, next to Posterra's own, with the share that goes through Posterra by cost or tokens, daily, by provider and by the biggest keys, users and apps outside Posterra. Sources: **OpenAI** and **Anthropic** organisation usage and cost reports (synced hourly with an admin key), **OpenTelemetry** GenAI spans pushed by another gateway or app to a per-source ingest URL and token, and **CSV** usage exports. When a provider organisation also holds Posterra's key, Posterra takes its own traffic back out so nothing is counted twice. ([docs](docs/ai-usage.md), ADR-0012) (#14)
- **AI ledger** page: one monthly bill of every AI cost, charged to cost centres. It covers gateway spend, local GPU cost per token (each model server's monthly cost over the tokens it answered), usage outside Posterra (provider cost shared over API keys by tokens) and per-seat subscriptions such as ChatGPT Enterprise and Microsoft 365 Copilot, with unused seats and idle GPU capacity shown. Ordered rules charge use to cost centres by workspace, person, key, agent, outside key or app, usage source or seat plan. Invoices are reconciled against what Posterra measured. Exports: **FOCUS** 1.0 and a **chargeback CSV** per cost centre. ([docs](docs/ai-ledger.md), ADR-0013) (#15)
- **Policies** page: Rego policies the gateway checks before every chat call. They run on an Open Policy Agent sidecar. A policy can **block** a call, **redact** personal data or secrets, or run in **monitor** mode and only log. Built-in open-source checks feed the policies: personal data, secrets and jailbreak phrasing. Write a policy from a template, **try it** on a prompt, and **replay** it on the last 1 to 30 days of the legal record to see which calls it would have blocked or redacted. Then publish it to monitor or enforce. Blocks and redactions are logged per policy, and every change is audited. ([docs](docs/policies.md), ADR-0014) (#16)
- **Policies at connector actions**: the same policies now run before every Connector Hub action, from Studio agents, MCP clients and the console, on the action, who called it, whether it writes and its arguments. Each policy chooses where it applies (model calls, connector actions or both) and replays on the Hub's call log. New templates: MCP clients can only read, draft agents can't make changes, connector writes per workspace. "Block secrets" now covers both. ([docs](docs/policies.md#how-a-connector-action-is-checked)) (#17)
- **Agents** page: every agent in one list, with a risk score, an owner and a kill switch. It covers Studio agents, apps calling the gateway with a Posterra key, people's MCP clients, and agents imported from Azure AI Foundry or Copilot Studio exports. The risk score (0 to 100) adds up writes through connectors, sensitive data reached, cloud models, spend, failures, policy hits and the owner's state, and shows its reasons. **Switch off** blocks the agent's gateway keys and makes the Connector Hub refuse its actions. Owners **confirm** their agents every quarter, and those who aren't admins see their agents when they open the console. **Leaver checks** look owners up in Workday or Entra ID every day and freeze the agents of anyone who has left until they are reassigned. ([docs](docs/agent-inventory.md), ADR-0015) (#18)
- **Savings** page: shadow tests try a cheaper or local model on a sample of real calls before you switch to it. Posterra replays sampled calls from the prompt record in the background, so callers are never affected. A judge model scores each candidate answer against the original, and the scores also go to Langfuse on the original trace. The page shows quality, cost per call, latency and the projected monthly saving, and recommends switching once quality clears your bar. **Switch** re-points the alias at the candidate's models, keeps the old ones as a fallback alias, and can be undone. Shadow calls never reach a provider the source alias doesn't already use, and they don't count as usage. ([docs](docs/savings.md), ADR-0016) (#19)
- **Compliance** page: controls from the **EU AI Act**, **ISO/IEC 42001** Annex A and the **NIST AI RMF**, rated met, partial or gap from Posterra's own runtime records: the agent inventory, policies and what they blocked, the audit log, alerts, connections and the hash-chained prompt record. Each control shows the findings behind its rating. Controls about people processes Posterra can't see, such as AI literacy, take a note that points to the evidence. **Evidence packs** freeze one framework's controls and evidence for a period, verify the prompt record's hash chain, and are hashed and signed. Download a printable report or JSON, and verify a copy later. Packs never contain prompt content. Platform admins and compliance officers can use it. ([docs](docs/compliance.md), ADR-0017) (#20)
- **Ask Posterra**: an AIOps copilot for admins. Ask about spend, failures, alerts, policies, agents and changes, for example "why did spend spike on Tuesday?". A chat model on Posterra's gateway answers with read-only tools over Posterra's records, never prompt text, and shows what it looked at. It can draft a **ServiceNow incident**. An admin edits the draft and opens it, with the trace ids attached. The model is any chat alias, so a local one keeps the data on site. ([docs](docs/aiops-copilot.md), ADR-0018) (#21)
- **My AI**: everyone who signs in sees their own AI use through Posterra: calls, spend and tokens, their keys and budgets, the policies that apply to them and what those did on their calls, the AI apps Posterra found them using, and how long their prompts are kept. ([docs](docs/aiops-copilot.md#my-ai)) (#21)
- The mock SaaS tenant has a leaver (Drew Kim: Entra ID account disabled, Workday termination date) to try leaver checks. (#18)
- The mock SaaS tenant has AI apps, consent grants and a week of sign-ins to try the AI estate page. (#13)

### Changed

- **One Posterra sign-in for the admin tools.** The gateway admin UI (LiteLLM) and Keycloak's admin console now open from the console's **Tools** menu with your Posterra sign-in, like Studio, Grafana and Langfuse already did. No master key or `kcadmin` password to type. Platform admins get `realm-admin` in the Posterra realm (set by `keycloak.adminConsole`), and each gateway UI sign-in is in the audit log as `gateway.ui_sign_in`. The master key and `kcadmin` stay as break-glass sign-ins. (#12)

### Upgrade notes

- The Platform API pod has a new `opa` sidecar (`openpolicyagent/opa:1.4.2-static`; mirror it for air-gapped installs). The gateway gets a pre-call hook that asks the Platform API before each chat call, and lets calls through if it can't (`platform.policy.failOpen: true`). Set `platform.policy.enabled: false` to leave both out. Nothing is blocked until you publish a policy. (#16)
- With Langfuse on, the Platform API gets the Langfuse keys to attach shadow-test scores to traces. The gateway's prompt-record callback now skips calls tagged `loom-shadow`. (#19)
- The Connector Hub asks the Platform API before each action when `platform.policy.enabled` is true, and follows `platform.policy.failOpen` if it can't answer. Policies published before this release keep applying to model calls only. (#17)
- The console's oauth2-proxy now lets `POST /ingest/usage/<source>/v1/traces` through without a Keycloak sign-in; the Platform API checks that source's ingest token instead. (#14)
- To scan Entra ID, give the Entra ID connection's app registration `Application.Read.All` and `DelegatedPermissionGrant.Read.All`, and `AuditLog.Read.All` for sign-ins. To block from Posterra, add `Application.ReadWrite.All` and approve the new action ([connector guide](docs/connectors/microsoft-graph.md)).
- One Posterra sign-in needs no step: the next `helm upgrade` (or `make up`) gives the `loom-platform-admins` group its Keycloak admin roles on existing installs.

## 0.3.0 - 2026-11-30 · Observability and operations

End-to-end tracing on OpenTelemetry with Grafana and AIOps destinations, a Health page to see and restart every service, and the fixes found running 0.2.0 on the DGX Spark.

### Added

- **OpenTelemetry tracing** across the gateway, Studio, the Platform API and the Connector Hub, through one OpenTelemetry Collector. Audit records carry a `trace_id`, and Platform API responses return `X-Loom-Trace-Id`. (#4)
- **Grafana stack** in three tiers: `minimal` (Prometheus, Alertmanager, Grafana, the default), `standard` (adds Loki and Tempo) and `off`. Grafana signs in through Posterra, and ships with overview, agents and connectors, and models and cost dashboards. (#4)
- **SLOs and alerts**: recording rules, multi-window burn-rate alerts, and agent, model, connector, vLLM, budget and spend-spike alerts, with promtool tests. (#4)
- **AIOps destinations** on the new **Observability** page: OTLP, Grafana Cloud, Azure Monitor, Splunk, Datadog and Dynatrace, plus alerts to ServiceNow Event Management, PagerDuty, Microsoft Teams or a webhook. Each is tested before it's saved. (#4)
- **Redaction** in the operations pipeline: no prompt or response content, emails, card numbers, tokens and keys masked, and people shown only as a pseudonymous id. (#4)
- **Health page**: one row per service with status, ready pods, health endpoint latency, version, memory and restarts, the pods and recent Kubernetes events behind each one, and an audited rolling **Restart** that asks for a reason. (#9)
- **Tools** links in the console sidebar to Studio, the LiteLLM admin UI, Grafana, Langfuse and Keycloak, for the tools that are installed. (#9)
- **Admin console** link in Studio's header for admins and compliance officers. (#9)
- **Releases** page in the console and this changelog.

### Fixed

- Studio dropped the Posterra Model to Agent link in starter templates. Templates now set the selected output, and CI fails on the problem. (#8)
- The Keys page showed a gateway error and $0 spend, because LiteLLM v1.111 refuses large `/key/list` pages. (#8)
- Prompt records stored tool calls as Python text instead of JSON. (#8)
- A matter's audit trail in Legal discovery missed record views, holds and integrity checks. (#8)
- `bootstrap.sh` didn't roll the Posterra pods after rebuilding their image. (#8)

### Upgrade notes

- The Platform API image tag is now `0.3.0`. `make up` builds it for you; on other clusters, build and push it before upgrading the chart.
- The observability stack is on by default at the `minimal` tier. Set `observability.tier: off` to keep only the collector.

## 0.2.0 - 2026-11-30 · Cloud models, legal discovery and Connector Hub

Frontier models from 12 cloud providers behind the same aliases, central key management in dollars, a tamper-evident record of every prompt for compliance officers, and governed connections to business systems.

### Added

- **Cloud LLM providers** (Models → Cloud providers): Anthropic, OpenAI, Azure OpenAI, AWS Bedrock, Google Vertex AI, Gemini API, Databricks, Groq, Mistral, xAI, OpenRouter and any OpenAI-compatible endpoint. Credentials are encrypted and write-only, connections are tested before use, and discovered models go behind new or existing aliases. (#5)
- **Keys and budgets** (Gateway → Keys and budgets): issue keys scoped to aliases with dollar budgets per day, week or month, rate limits and expiry; block, rotate with a grace period, revoke, and see each key's activity. Workspace budgets too. (#5)
- **Legal discovery** for compliance officers: a hash-chained record of every prompt and response, search by person, key, agent, model, date, words or topic, legal holds, retention, and a signed export with chain of custody. Every action is audited against a matter. (#6)
- **`loom-compliance` role**. Platform admins don't get it automatically, and compliance-only users see only Legal discovery. (#6)
- **Connector Hub** and the **Connections** page: Microsoft Entra ID, ServiceNow, Workday, Salesforce, any REST API and any external MCP server, with approved actions, an allow-changes switch, workspace scoping and rate limits. Every call is logged. (#7)
- **Connections as MCP servers** for any MCP client, and the **Posterra Connector** component that gives agents a connection's actions as tools. (#7)
- **IT help desk** starter template that uses ServiceNow and Entra ID. (#7)

## 0.1.0 - 2026-11-30 · Foundations and MVP

The first runnable Posterra: one Helm chart from a laptop to the DGX Spark, single sign-in into a themed, locked-down Studio, and the Posterra Admin Console.

### Added

- **Architecture and phased plan**, the Posterra name, and ADRs 0001 to 0005. (#1)
- **One Helm chart** with `personal` (k3d), `dgx-spark` (k3s with NVIDIA GPUs, detected automatically) and `enterprise` (AKS or any cluster) profiles, and `make up` for a one-command install. (#2)
- **Keycloak** sign-in with local accounts, five roles and groups, and Entra ID as an opt-in broker. (#2)
- **LiteLLM gateway** with model aliases, and local models on Ollama and vLLM. (#2)
- **Posterra Studio** on Langflow with single sign-in, the Indigo Thread theme, Posterra Model, Posterra Knowledge and Posterra Agent Call components, an approved component catalog, five starter templates and **Publish**. (#3)
- **Platform API** with admin adapters for LiteLLM, Keycloak, Langflow, Ollama and Kubernetes, desired state, an audit log, and per-agent gateway keys. (#3)
- **Posterra Admin Console** with Health, Models, Gateway, Studio catalog, Users and workspaces, and Activity pages. (#3)
- **CI**: chart lint and schema validation, Platform API tests, the console build, a template catalog check and a k3d smoke test. (#2, #3)
