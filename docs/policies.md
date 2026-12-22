# Policies: Rego rules at the gateway and the Connector Hub, replayed on past calls first

The **Policies** page in the Posterra Admin Console holds the rules Posterra checks before every chat call through the gateway and before every Connector Hub action, whether a Studio agent, an MCP client (Claude Desktop, Cursor and the like) or the console runs it. A policy can **block** a call with a reason, **redact** personal data or secrets from a model call, or run in **monitor** mode and only log what it would have done. Before a policy goes live, Posterra **replays** it against past calls and shows exactly which ones it would have blocked or redacted. This is roadmap item 4 (release 0.5).

Each policy says where it applies: **model calls** (the gateway), **connector actions** (the Connector Hub), **coding agent actions** (what a coding agent asks about before it runs a command or writes a file), or any mix. The same Rego and the same built-in checks run at all three.

## How a call is checked

1. The gateway's pre-call hook (`posterra_policy.py`, loaded by LiteLLM) sends the caller, key, workspace, agent, model alias and messages to the Platform API.
2. Posterra's built-in checks scan the text for **personal data** (email addresses, phone numbers, payment cards checked with Luhn, IBANs checked with their checksum, US Social Security numbers, IP addresses), **secrets** (cloud and API keys, GitHub, Slack and Google tokens, private keys, JWTs, password assignments) and **jailbreak** phrasing. Policies see counts per type, never the matched text. The entity names are Microsoft Presidio's.
3. The live policies run on **Open Policy Agent**, a sidecar of the Platform API that only listens on the pod's localhost. Posterra pushes the policies to it and reloads them if OPA restarts.
4. Posterra combines the answers: any **deny** from an enforcing policy blocks the call (HTTP 400 with the reasons). Otherwise any **redact** replaces those types in the messages with `<EMAIL_ADDRESS>`, `<AWS_ACCESS_KEY>` and so on. Monitoring policies change nothing.
5. Every block, redaction, would-block and would-redact is logged with the policy, its version, the caller and the model, but not the text. The page shows the last 7 days per policy and the latest decisions.

If the Platform API doesn't answer within `platform.policy.timeoutSeconds` (3 s), the call goes through when `platform.policy.failOpen` is true (the default), or is refused when it's false.

## How a connector action is checked

Every action goes through the Connector Hub, which is the one place agents, MCP clients and the console reach business systems. After the connection's own rules (switched on, action approved, read-only, workspace, draft agents) and the argument check, the Hub asks the policies:

1. It sends the connection, its connector type, the action, whether it reads or writes, who called it (`via`: `flow` for a Studio agent, `mcp` for an MCP client, `console`), the agent and whether it is published or a draft, the workspace, and the arguments as JSON text. The Hub in its own pod posts this to the Platform API's `/internal/policy/check` (`POSTERRA_POLICY_CHECK_URL`, set by the chart), since OPA runs next to the Platform API. Without a separate Hub (development), it decides in-process.
2. The built-in checks scan the arguments, so "Block secrets" stops an agent pasting an API key into a ServiceNow ticket as well as into a prompt.
3. An enforcing **deny** refuses the action with the reasons (HTTP 403, or a tool error for MCP clients) and the Hub's call log records it as denied. Redaction doesn't apply to actions: a policy that only redacts lets the action run.
4. Decisions are logged like the gateway's, with the action (`connection.action`) and no arguments.

If the Platform API can't answer, `platform.policy.failOpen` decides here too: run the action, or refuse it with HTTP 503.

Policies decide whether an action runs, not whether it is offered. MCP clients and agents still see an action a policy will refuse, and get the policy's reason when they call it.

## How a coding agent action is checked

Coding agents ask before they act: the Posterra VS Code extension, a Claude Code hook or Posterra's own harness posts the action to `POST /api/ide/actions/check` with the developer's coding-tools key ([Coding agents API](ide-api.md)).

1. The action is a command line, a file read or write (and whether it is outside the workspace), an MCP tool call with its arguments, or a web fetch.
2. The built-in checks scan it, so "Block secrets" also stops `export AWS_SECRET_ACCESS_KEY=…` in a terminal.
3. An enforcing **deny** answers `deny` with the reasons, and the agent doesn't run the action. Redaction doesn't apply.
4. Posterra keeps every checked action for replay, with secrets replaced (`POSTERRA_IDE_ACTION_DAYS`, 90 days). Decisions are logged like the others, with the action (`command: git push --force …`).

If Posterra can't answer, the client does what the admin chose: go ahead (`open`, the default) or stop (`closed`).

## Writing a policy

A policy is a Rego v1 module. Posterra writes the `package` line (`posterra.policies.<name>`) and `import rego.v1`; you write the rules:

```rego
# Block calls that carry a secret.
deny contains sprintf("contains a secret (%s)", [kind]) if {
	some kind, n in input.detections.secrets
	n > 0
}

# Keep personal data away from cloud models.
redact contains kind if {
	input.model_location == "cloud"
	some kind, n in input.detections.pii
	n > 0
}
```

The input:

| Field | What it is |
|---|---|
| `point` | `gateway` (a model call), `connector` (a Connector Hub action) or `ide` (a coding agent action) |
| `user`, `key`, `workspace`, `agent` | Who's calling: as the gateway key says, or for an action the person (MCP client, console) or the Studio agent and the workspaces it may use, comma-separated |
| `model` | The model alias asked for |
| `model_location` | `cloud` if the alias or any of its fallbacks can reach a cloud provider, `local` if it only reaches local models |
| `providers` | The cloud providers it can reach (`anthropic`, `openai`, `azure`, ...) |
| `call_type`, `text` | The kind of call and the text of its messages |
| `detections` | `pii` and `secrets`: counts per type. `jailbreak`: `score` (0 to 1) and `signals` |
| `connection`, `connector` | Connector actions: the connection's id and its type (`salesforce`, `servicenow`, `workday`, `microsoft-graph`, `rest`, `mcp`) |
| `action`, `access` | The action's name, and `read` or `write` (it changes data) |
| `via`, `agent_stage` | `flow` (a Studio agent), `mcp` (an MCP client) or `console`; for agents, `published` or `draft` |
| `kind` | Coding agent actions: `command`, `read`, `write`, `mcp`, `fetch` or `browser` |
| `command`, `path`, `outside_workspace` | The full command line; the file, and `true` if it is outside the folder the developer opened |
| `tool`, `url`, `client` | The MCP tool as `server/tool`, the address, and the client that asked (`posterra-vscode`, `claude-code-hook`, ...) |
| `level`, `auto` | The guidance level Posterra set for the developer's groups (`guided`, `standard`, `expert`, or empty when the developer chooses), and `true` if the agent would act without asking the developer, `false` if the developer approved it, `null` if the client didn't say. The client reports `auto` ([Coding agents API](ide-api.md)) |

For a connector action, `text` is the arguments as JSON and the model fields are empty. For a coding agent action, `text` is the command, path, tool and arguments, or address. Fields that don't apply at a point are empty.

```rego
# MCP clients can look things up but not change anything.
deny contains sprintf("MCP clients can't run %s on %s", [input.action, input.connection]) if {
	input.via == "mcp"
	input.access == "write"
}
```

Templates to start from: block secrets (all points), no personal data to cloud models, block jailbreak attempts, never send card numbers, models allowed per workspace (model calls), MCP clients can only read, draft agents can't make changes, connector writes allowed per workspace (connector actions), no risky commands, stay in the workspace, approved MCP servers only (coding agent actions), and a blank policy.

**Try it** runs the draft on a model call, a connector action or a coding agent action you describe, and shows what was detected and the redacted text.

## Replay, then publish

Edits, including where a policy applies, are saved as a draft; the published version keeps running until you publish again.

- **Replay** runs the draft on the last 1, 7 or 30 days of calls at its points: model calls from the legal record, connector actions from the Connector Hub's call log and coding agent actions (the newest 20,000 of each at most, `POSTERRA_POLICY_REPLAY_MAX_RECORDS`). The call log keeps no arguments, so rules on `text` or `detections` can't fire on past actions; rules on who called what can. Coding agent actions are kept with secrets replaced, so rules on secrets can't fire on them either. It shows how many calls it would block or redact, why, which people and workspaces it would affect, and up to 200 example calls by id. Calls whose content retention already purged are counted but can't be checked. The page never shows prompt text. Compliance officers can hold or export the example calls by id in Legal discovery.
- **Publish** needs a replay of that exact draft at those points, or a deliberate "publish without a replay", which the audit log records. Publish to **monitor** first to watch real traffic, then switch to **enforce**. **Turn off** stops a policy without deleting it.

Every create, edit, replay, publish, mode change and delete is in the audit log (`policy.*`), with a hash of the policy text.

## In development

Without `POSTERRA_OPA_URL` (local development, tests), the Platform API runs the same Rego in-process on [rego-cpp](https://github.com/microsoft/rego-cpp), in a separate worker process. It supports almost all of Rego. One known gap: regular expressions with flags such as `(?i)`; use `lower()` instead. CI runs the policy tests on both rego-cpp and a real OPA server.

## Not yet

- A Presidio analyzer as an extra detector, and partner guardrails.
- Checking model responses (output guardrails).
- Policy bundles from Git.
