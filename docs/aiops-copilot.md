# Ask Posterra and My usage & privacy

Roadmap item 8 (release 0.6) adds two pages to the Posterra Admin Console:

- **Ask Posterra**, an AIOps copilot for admins. Ask "why did spend spike on Tuesday?" and it answers from Posterra's own records. It can also draft a ServiceNow incident with the trace ids attached.
- **My usage & privacy** (called My AI before 0.7.1), for everyone who signs in. It shows people their own AI use through Posterra, the limits and policies that apply to them, and what Posterra keeps about it.

## Ask Posterra

The copilot is a chat model on Posterra's own gateway with a set of read-only tools. Each tool reads one part of Posterra's records and returns a small JSON result:

| Tool | What it reads |
| --- | --- |
| `spend_by_day` | Calls, spend, tokens and failures per day, optionally for one workspace, alias, user or provider. |
| `explain_spend_change` | One day against the average of the days before. It returns the biggest changes by workspace, alias, provider, user, key and agent, and the admin changes made around then. |
| `top_spenders` | The biggest spenders over a period, by any of those dimensions. |
| `failures` | Failed model calls by alias and provider, the commonest errors, failed or refused Connector Hub actions, and trace ids of recent failed actions. |
| `recent_alerts` | Alerts Posterra raised. |
| `recent_changes` | Admin changes from the audit log, optionally for one area (gateway, keys, policy, models...). Legal discovery actions are left out. |
| `policy_activity` | What each policy blocked, redacted or flagged. |
| `agent_risks` | The riskiest agents in the inventory, with owner and state. |
| `budgets` | Keys with a spending limit and how much of it they used. |

The model calls tools until it can answer, at most six rounds, and is told to quote the numbers the tools return rather than guess. The answer comes back with every tool it called and a one-line summary of each result, under **Show what I looked at**.

**Nothing reads prompt or response text.** The tools see metadata only: who, which model, cost, errors and admin changes. The copilot can't change anything.

### Which model answers

The copilot asks `copilot_alias` (`POSTERRA_COPILOT_ALIAS`, `agent-default` by default). The page's **Model** menu changes it for everyone, and the change is audited. The tool results it sends to that model include usernames, spend and admin changes. Pick a local alias to keep them on site.

Copilot calls go through the gateway with the `posterra-copilot` tag and the admin as the user. They show up in usage and the prompt record like any other call.

### Incidents

When you ask for an incident, or the copilot finds an ongoing problem, it calls `propose_incident`. That only drafts one: the page shows the short description, urgency and description for you to edit. **Open incident** then runs the ServiceNow connection's `create_incident` action as you, through the Connector Hub, with its usual checks. The connection must allow writes and have **Open an incident** approved.

Posterra appends to the description:

- who raised it, from the copilot;
- the trace id of the copilot's answer, and any trace ids in the draft (for example a failed connector action found by `failures`);
- the traces link (Langfuse) when it is configured.

Every question (`copilot.ask`, with the tools it used), settings change and incident (`copilot.incident`) is in the audit log.

### API

| Method and path | What it does |
| --- | --- |
| `GET /api/copilot` | Settings, chat aliases, ServiceNow connections and suggested questions. |
| `PUT /api/copilot/settings` | `{"alias": "agent-local", "connection_id": "servicenow"}` |
| `POST /api/copilot/ask` | `{"question": "...", "history": [{"role": "user", "content": "..."}], "alias": ""}` returns the answer, the steps, a proposed incident and the trace id. |
| `POST /api/copilot/incident` | `{"connection_id", "short_description", "description", "urgency", "trace_ids": []}` opens the incident. |

All of these need the platform admin role.

## My usage & privacy

<a id="my-ai"></a>Everyone who signs in sees **My usage & privacy** in **My workspace**. Admins, compliance officers and reviewers reach My workspace with the switch at the top of the console; everyone else opens the console in My workspace. It shows, for the last 30 days:

- **your use:** model calls, spend and tokens, per day, by model and by agent or key;
- **your keys and limits:** each key you own, its models, its budget and how much of it you have used, and when it expires;
- **policies that apply to you:** every live policy, whether it is enforced or only logged, and what it checks;
- **what they did on your calls:** blocks, redactions and flags on your own calls, with the reason;
- **AI apps Posterra found you using** outside Posterra (from the AI estate), and whether each one is approved, blocked or moved behind Posterra;
- **what Posterra keeps:** how long your prompts and responses are kept, who can search them, and that every search is audited.

Calls are matched on your username and your email. The page never shows prompt text, not even your own. `GET /api/my-ai` returns the same data.

Monitoring creates less pushback when people can see what is recorded about them. The page shows each person the same figures admins see about them.
