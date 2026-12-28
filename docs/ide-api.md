# Coding agents API

Coding agents and IDE extensions use this API to read their setup from Posterra and ask before they act. The clients include the Posterra VS Code extension ([Posterra Code](posterra-code.md)), the Claude Code hook, Posterra's own agent harness and any other agent. They sign in with one thing: the developer's Posterra **coding-tools key** (requested in **My workspace › Access & requests**, see [Coding tools](coding-tools.md)).

The API is **vendor-agnostic** ([ADR-0022](adr/0022-vendor-agnostic-coding-agents.md)). Whatever model provider is behind the gateway (a local vLLM model, a cloud provider or several), clients see the same things:

- **Model aliases** such as `agent-default`, which name a role. Clients never see a vendor's model name.
- **What each alias can do**, so a client can adapt to it.
- The gateway's OpenAI-compatible address and the Connector Hub's MCP address.

This is the server side of step 2 in [vscode-extension.md](vscode-extension.md).

## Where to call it

The client endpoints are served on the **gateway's address**, the same one the agent already uses for model calls. A client therefore needs only the gateway URL and the key. The gateway's sign-in proxy forwards `/api/ide/` to the Platform API. It lets exactly four routes through without a browser sign-in: `GET /api/ide/config`, `POST /api/ide/actions/check`, `GET /api/ide/skills/{name}` and `POST /api/ide/sign-in`. The Platform API then checks the key on every call, or for sign-in, the one-time code.

Send the key as `Authorization: Bearer sk-…`. Also send `X-Posterra-Client: <name>/<version>` (for example `posterra-vscode/0.1.0` or `claude-code-hook/0.1.0`). The name appears in the agent inventory and on each checked action.

| Answer | When |
|---|---|
| 401 | No key; not a coding-tools key; or expired or revoked |
| 403 | The key is switched off (agent inventory kill switch, leaver freeze or an admin block). Stop and tell the developer. |

## GET /api/ide/config

Everything a client needs. Read it again every `refresh_seconds` (60 by default, `POSTERRA_IDE_REFRESH_SECONDS`).

```json
{
  "version": 1,
  "user": "dana",
  "gateway": {
    "url": "https://gateway.example.com",
    "openai_base_url": "https://gateway.example.com/v1",
    "mcp_url": "https://connectors.example.com/mcp"
  },
  "models": [
    {
      "alias": "agent-default",
      "type": "chat",
      "description": "Everyday coding",
      "location": "cloud",
      "context_window": 131072,
      "max_output_tokens": 64000,
      "tool_calling": true,
      "vision": null,
      "reasoning": null,
      "input_cost_per_mtok": 3.0,
      "output_cost_per_mtok": 15.0,
      "agent_check": {"ok": true, "at": "2026-12-11T10:00:00Z"}
    }
  ],
  "defaults": {"plan": "agent-reasoning", "act": "agent-default", "fast": "agent-fast"},
  "rules": "Use the payments style guide …",
  "actions": {"check": true, "url": "https://gateway.example.com/api/ide/actions/check", "fail": "open"},
  "budget": {"limit_usd": 40, "period": "30d", "spent_usd": 4.25, "resets_at": "2027-01-01T00:00:00Z"},
  "key": {"hint": "sk-...6789", "expires_at": null},
  "refresh_seconds": 60,
  "level": "guided",
  "skills": [
    {
      "name": "query-warehouse",
      "version": 2,
      "sha256": "4055695c…",
      "title": "Query the sales warehouse",
      "description": "Answer a sales question with one read-only query. Use for sales numbers.",
      "url": "https://gateway.example.com/api/ide/skills/query-warehouse"
    }
  ],
  "skill_sources": {"built_in": true, "repository": true, "user": false}
}
```

- **models** are the aliases on the key. `location` is `local` (the organisation's own servers), `cloud` or empty if unknown; provider names aren't included. A capability is `null` when Posterra doesn't know it. Treat `null` as "don't rely on it".
- **defaults** says which alias to use for each role: `plan` (thinking and planning), `act` (editing and running tools) and `fast` (small, quick calls). An admin picks them. Otherwise Posterra uses `agent-reasoning`, `agent-default` and `agent-fast` when the key has them, and falls back to the `act` alias.
- **rules** are the organisation's instructions for coding agents. Add them to the agent's system prompt or rules file.
- **actions.check** is `true` when a live policy applies to coding agent actions, or when the developer has a guidance level. Clients may skip checks while it's `false`. **actions.fail** says what to do when Posterra can't answer a check: `open` (go ahead) or `closed` (don't).
- **budget** comes from the gateway. `spent_usd` is `null` if the gateway didn't answer.
- **level** is the most the agent may do without asking the developer: `guided`, `standard` or `expert`, or `null` when the organisation leaves it to the developer. A client lets the developer choose a lower level, never a higher one. Posterra enforces it at `actions/check` (below). An admin sets it per group; when a developer is in several groups, the highest of their levels applies. Groups come from the key, as they were when it was issued.
- **skills** are the live versions of the organisation's skills that the key's groups may use ([Skills](#skills)). A client fetches a skill's files from its `url` when the `sha256` changes, and removes skills that are no longer listed.
- **skill_sources** says where else the client may take skills from: its built-in skills, the repository's (`.posterra/skills/`, `.claude/skills/`) and the developer's own (`~/.posterra/skills/`). The organisation's own skills come first, then the repository's, then the developer's, then the built-in ones.
- **version** is the version of this answer's shape. Within a version, Posterra only adds fields: it never removes or renames one, or changes what one means. A client must ignore fields it doesn't know. A change that would break a client gets a new `version`, and Posterra keeps serving the old one for at least one minor release, so an extension released on its own schedule (or from its own repository later) keeps working.

### What each alias can do

For each alias, Posterra works out its capabilities from the models behind it. A call can land on any of those models, so it takes the smallest context window, counts a capability only if every model has it, and takes the highest price. Sources, from strongest to weakest:

1. **What an admin set** for the alias.
2. **The last agent check** (tool calling only).
3. **What the gateway knows** about the model: context window, output limit, tool calling, vision, reasoning and price.
4. **How Posterra deployed it:** a vLLM model's `max_model_len`, and tool calling when it runs with a tool-call parser.

## POST /api/ide/actions/check

Ask before acting. Policies at the **Coding agent actions** point decide ([Policies](policies.md)).

```json
{"kind": "command", "command": "git push --force origin main", "workspace": "payments-service"}
```

| Field | Use |
|---|---|
| `kind` | `command`, `read`, `write`, `mcp`, `fetch` or `browser` |
| `command` | The full command line (`command`) |
| `path`, `outside_workspace` | The file, and whether it is outside the folder the developer opened (`read`, `write`) |
| `tool`, `arguments` | `server/tool` and its arguments as JSON text (`mcp`). Arguments are checked for secrets and personal data, never stored. |
| `url` | The address (`fetch`, `browser`) |
| `workspace` | The folder or repository name |
| `auto` | `true` if the agent would go ahead without asking the developer, `false` if the developer approves it first. Leave it out and Posterra counts the action as not asked. |

The answer is `{"decision": "allow" | "deny", "reasons": [...], "id": 123}`. On `deny`, don't run the action and show the reasons. Policies in monitor mode never deny; they only log what they would have done. A `503` means the policy engine couldn't answer, and the client then follows `actions.fail`.

**Guidance levels.** When the developer has a `level`, Posterra denies what that level doesn't let the agent do without asking, before the policies run:

| Level | Denied unless `auto` is `false` |
|---|---|
| `guided` | Every `command` and every `write` |
| `standard` | Every `write`, and every `command` except tests and read-only ones (the same list Posterra Code uses: `pytest`, `npm test`, `go test`, `git status`, `git diff`, `ls` and similar, with no chaining, redirection or substitution) |
| `expert` | Nothing extra: the policies decide |

At `guided`, the Connector Hub's MCP server also offers that key only tools that read. Both checks rely on the client telling the truth about `auto`. A client that ignores the level and says `false` gets past this check, but its actions are still recorded with the client's name, and the policies still apply. The level and `auto` are in the policy input too (`input.level`, `input.auto`), so a policy can use them.

Posterra keeps each checked action for replay, for `POSTERRA_IDE_ACTION_DAYS` (90 by default). It stores the kind, the command, path, tool or URL (with secrets replaced), `auto`, the level, the decision, the client, the person and the workspace. Policy decisions appear on the Policies page like the others.

## POST /api/ide/sign-in

**Open in VS Code** on Access & requests ([coding-tools.md](coding-tools.md#for-developers)) collects an approved key straight into Posterra Code. The console asks `POST /api/my-ai/coding-tools/requests/{id}/vscode` (the requester only) for a link:

```
vscode://posterra.posterra-code/sign-in?gateway=https%3A%2F%2Fgateway.example.com&user=dana&code=<one-time code>
```

Posterra Code names the gateway and the account and asks the developer, then sends the code to that gateway, with no key and no browser session:

```json
{"code": "<one-time code>"}
```

and gets the key back, once:

```json
{"key": "sk-…", "gateway_url": "https://gateway.example.com", "user": "dana"}
```

Posterra Code refuses the key if `user` isn't the account the link named: a link someone else made with their own code would otherwise sign the developer in under that person's key. This collects the key, as **Show my key** does: Posterra forgets it, and the request shows as collected. The code is 256 random bits, and Posterra keeps only its SHA-256. It works once, for 10 minutes (never past the time to collect the key), and a newer link replaces it. Any other code, or one that's used, expired or replaced, gets `410` with what to do next. The link is audited as `keys.vscode_link`, and the collection as `keys.collect` with `"via": "vscode"` and the client's name.

## Skills

The organisation's skill library: folders in the [Agent Skills](https://agentskills.io/specification) format, with Posterra's settings in `posterra.yaml` ([posterra-code.md](posterra-code.md#skills)). The console's **Skills** page (under Build, and in My workspace for builders) adds them; reviewers approve them on **Approvals** ([Approvals](approvals.md#skills)).

`GET /api/ide/skills/{name}` with the key returns the live version's files, if the key's groups may use it, and `404` otherwise:

```json
{"name": "query-warehouse", "version": 2, "sha256": "4055695c…", "files": [{"path": "SKILL.md", "content_b64": "LS0t…"}]}
```

`sha256` covers the whole folder: SHA-256 over each path in order, a zero byte, the hex SHA-256 of the file and a newline. Posterra Code checks it before it writes the files, and keeps each path inside the skill's folder.

| Endpoint | Who | Does |
|---|---|---|
| `GET /api/skills` | Builders, reviewers, admins | The library. Builders see their own skills and those live for their groups. |
| `GET /api/skills/{name}/versions/{n}` | The same | A version with its files. Others than the author and reviewers see only the live version. |
| `POST /api/skills` | Builders, admins | A new skill: `files` (`path`, `content_b64`) or `zip_b64`, `groups` (empty for everyone with a coding-tools key) and `change_note`. Checked as Posterra Code checks it. Problems come back as `detail.problems`. |
| `POST /api/skills/{name}/versions` | The skill's author, admins | A new version, same body. The name can't change. A version still waiting is replaced. |
| `POST /api/skills/{name}/retire` | The skill's author, admins | Nobody gets it any more. Versions are kept. |
| `POST /api/skills/{name}/restore` | Admins | Offer it again. |
| `PUT /api/skills/{name}/live` | Admins | `{"version": n}`: make another approved version the live one (roll back). |
| `GET /api/skills/reviews/queue` | Reviewers, admins | Versions waiting, with SKILL.md, posterra.yaml, the files and what changed since the live version, and recent decisions. |
| `POST /api/skills/{name}/approve`, `/reject` | Reviewers, admins | `{"version": n, "note": "..."}`. Nobody decides on their own version. `reject` needs a note. |

A platform admin's own versions go live without review, as their agents do. Limits: 100 files and 1 MB per skill, and names of lowercase `a-z`, digits and hyphens. Audited as `skills.add`, `skills.version`, `skills.approve`, `skills.reject`, `skills.live`, `skills.retire` and `skills.restore`.

## For platform admins

The console's **Coding agents** page (under Build) shows and changes all of this: the address agents read their setup from, which live policies check actions, the default model for each role, the rules, the fail mode, guidance levels per group, the skill sources, what each chat alias can do with an agent check per alias, and the developers whose agents have connected, each linked to their entry on the Agents page.

| Endpoint | Does |
|---|---|
| `GET /api/ide/settings` | Rules, role defaults (and what `automatic` picks for each role), fail mode, guidance levels and skill sources, the groups seen on coding-tools keys, the number of live skills, the gateway and config addresses, the live policies at the `ide` point, each chat alias's capabilities, and the clients that have checked in (each with its inventory id, `ide:<key>`) |
| `PUT /api/ide/settings` | Set `rules` (up to 20,000 characters), `defaults` (`plan`, `act`, `fast`: chat aliases), `fail` (`open` or `closed`), `levels` (`{"default": "" \| level, "groups": {"payments": "guided"}}`) and `skill_sources` (`built_in`, `repository`, `user`). Leave `levels` or `skill_sources` out to keep them. Audited as `ide.settings`. |
| `PUT /api/ide/aliases/{alias}/capabilities` | Set what an alias can do. Fields left out go back to what Posterra works out. Audited as `ide.capabilities`. |
| `POST /api/ide/aliases/{alias}/agent-check` | Runs a test through the gateway: the model must call a tool with valid JSON arguments, then use the tool's result in its answer. This is the round trip a coding agent depends on, and where many local models fail. The result sets `tool_calling` unless an admin set it. Audited as `ide.agent_check`. |

Every client that reads its config or checks an action joins the **agent inventory** as a **Coding agent**: one entry per developer's key, listing the clients they use. Its spend and calls come from the key. **Switch off** blocks the key at the gateway: model calls stop, and `/api/ide/config` answers 403, so the extension stops at its next refresh.

## Not yet

- A Claude Code `PreToolUse` hook that calls `/api/ide/actions/check`. (The Posterra VS Code extension, [Posterra Code](posterra-code.md), is Posterra's own agent harness on this API.)
- An `ask` decision (confirm with the developer) next to `allow` and `deny`.
- Sign-in from the IDE without a key (Keycloak device code) and short-lived session keys (`POST /api/ide/session` in the original plan). Open in VS Code (above) hands over the key without pasting it, but it's still a long-lived key.
