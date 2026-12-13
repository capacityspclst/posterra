# Posterra Code: the VS Code extension

**Posterra Code** is Posterra's own coding agent for VS Code. A developer signs in with their Posterra coding-tools key. The agent then works through the organisation's Posterra: the models behind the gateway, the developer's budget, the organisation's rules for coding agents and the policies on what agents may do. It never holds a model provider's key and never sees a vendor's model name. It sees role aliases such as `agent-default` and what each one can do ([ADR-0022](adr/0022-vendor-agnostic-coding-agents.md)).

Without a Posterra, a developer can sign in with their own Anthropic, OpenAI, Google Gemini or other OpenAI-compatible key instead: see [Personal mode](#personal-mode). An organisation can turn that off.

> **Proposed next ([posterra-code-next.md](posterra-code-next.md), [ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md)):** skills as the main thing a user picks, no model picker by default, and guidance levels for novices. Not built yet. Personal mode (phase 2) is built, apart from local MCP servers.

The source is in [`clients/vscode`](../clients/vscode). It uses the [coding agents API](ide-api.md) and the gateway's OpenAI-compatible chat API with tools, and nothing else.

## For developers

### Getting started

1. Request a **coding-tools key** on **My AI** in Posterra. An admin approves it.
2. Install the extension (see [Install](#install)) and open **Posterra Code** from the activity bar.
3. Choose **Sign in**, then **Posterra**. Enter your organisation's gateway address, then the key. VS Code keeps the key in its secret storage. The address is the gateway itself (My AI shows it on the **Posterra Code** tab), not the `…/v1` OpenAI base URL other tools use; Posterra Code removes a trailing `/v1` if you paste one.

Using your own key instead: choose **Sign in**, then **Anthropic**, **OpenAI**, **Google Gemini** or **Another OpenAI-compatible service**, and paste the key. See [Personal mode](#personal-mode).

### Working with the agent

- **Describe the task.** The agent reads and searches your code, edits files, runs commands and finishes with a summary of what it changed and how it checked it. Reply to ask for more.
- **Plan and Act.** In **Plan** the agent explores and proposes a numbered plan without changing anything. **Switch to Act and carry it out** runs it. Each mode has its own model; the picker shows which aliases passed Posterra's agent check and which are local.
- **Approvals.** Edits and commands ask first. A proposed edit opens in VS Code's diff view; nothing is saved until you choose **Save changes**. Type in the message box instead of pressing a button to decline and say what to do instead. **Runs without asking**, below the conversation, lets chosen kinds of action run on their own. Anything outside the workspace folder always asks.
- **Attach context.** Type `@` to pick a file or folder, or `@path:10-20` for some lines. Select code and press **Ctrl+Alt+P** (**Cmd+Alt+P** on a Mac) to add it. The agent also reads `AGENTS.md`, `.posterra/rules.md`, `.clinerules` or `CLAUDE.md` in the workspace, the first one it finds.
- **Connector Hub.** Connections you may use appear as tools, so the agent can look up a ticket or a record. Tools that make changes always ask.
- **Undo and history.** The arrow in the task bar puts back every file the task changed, and deletes files it created. **Task history** (the clock icon) reopens past tasks.

### The spend badge

The badge at the top of the panel shows what your key has spent against its budget, for example **$31.20 / $40**, with a bar underneath. Its color shows how close you are:

| Color | When |
|---|---|
| Green | Under 50% of the budget |
| Yellow | 50% to 75% |
| Orange | 75% to 90% |
| Red | 90% to 100%. The dot pulses. |
| Solid red | Budget used up. The gateway refuses model calls until the budget resets. |
| Grey | No budget limit on your key, or the gateway didn't report spend |

Change the points with `posterra.budget.colorThresholds` (default `[50, 75, 90]`). Click the badge for what's left and when it resets. The status bar shows the same figure, with a warning or error background from orange up.

Spend comes from the gateway through `GET /api/ide/config` and is read again every `refresh_seconds`. Between reads, the badge adds what this window has spent, worked out from each call's tokens and the alias's price, so it moves as you work. The task bar shows the current task's spend and how full the model's context window is.

In personal mode the badge shows this month's spend, worked out on your computer, against the monthly budget you set in `posterra.personal.monthlyBudget`. See [Personal mode](#personal-mode).

### When Posterra says no

- **A policy blocks an action.** The action shows **Blocked by policy** with the policy's reasons, and doesn't run. The agent is told not to work around it.
- **The budget is used up.** The badge turns solid red, a banner explains, and model calls fail until the budget resets or an admin raises it.
- **The key is switched off** (the inventory kill switch or a leaver freeze). The agent stops, a banner says so, and the message box is disabled until an admin switches the key back on.
- **Posterra can't be reached.** A banner offers **Try again**. If an action check can't be answered, the organisation's fail mode decides: go ahead, or stop.

### Settings

| Setting | Default | What it does |
|---|---|---|
| `posterra.gatewayUrl` | | Gateway address. Admins can preset it as a machine setting. |
| `posterra.autoApprove.readFiles` | on | Read and search workspace files without asking |
| `posterra.autoApprove.editFiles` | off | Change workspace files without asking |
| `posterra.autoApprove.commands` | off | Run commands without asking |
| `posterra.autoApprove.connectorReads` | on | Use Connector Hub tools that only read, without asking |
| `posterra.budget.colorThresholds` | `[50, 75, 90]` | Where the badge turns yellow, orange and red |
| `posterra.maxRequestsPerTask` | 50 | Model calls per message before the agent pauses |
| `posterra.commandTimeoutSeconds` | 600 | Time limit for a command |
| `posterra.connectors.enabled` | on | Offer Connector Hub tools |
| `posterra.mode` | `any` | `organisation` allows only sign-in through Posterra and hides personal mode. Machine scope: set in user or managed settings, never by a workspace. |
| `posterra.personal.monthlyBudget` | 0 | Personal mode: your monthly budget in US dollars. Model calls pause when it's reached. 0 means none. |
| `posterra.personal.prices` | `{}` | Personal mode: prices per million tokens by model ID, for example `{ "llama3.3": { "input": 0, "output": 0 } }`. Overrides the catalog. |

## Personal mode

Personal mode runs Posterra Code with a key of your own and no Posterra ([ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md)). Choose **Sign in** and pick a service:

| Service | Address | Models offered |
|---|---|---|
| Anthropic | `https://api.anthropic.com` (Messages API, through Anthropic's official SDK) | Claude models your key can use |
| OpenAI | `https://api.openai.com/v1` | GPT models your key can use |
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` (Google's OpenAI-compatible endpoint) | Gemini models your key can use |
| Another OpenAI-compatible service | The address you enter, usually ending in `/v1`: OpenRouter, Ollama, LM Studio, vLLM, LiteLLM and others | Whatever it lists. A key is optional, for local servers. |

**Your key.** It's kept in VS Code's secret storage and sent only to that service. It never appears in the panel, the logs or task history. **Sign out** removes it. The Anthropic client always uses Anthropic's address, whatever `ANTHROPIC_BASE_URL` says, and keeps conversations out of OpenTelemetry and its log.

**Models.** The extension ships a catalog of each provider's models with their context window and prices (checked 2026-12-12; see `src/catalog.ts`). At sign-in it lists the models your key reaches and picks one for each role: a stronger model for Plan, an everyday model for Act. You can pick another in the panel. Models the key reaches that the catalog doesn't know are still offered, marked **price unknown**; give them a price in `posterra.personal.prices`. The extension makes no calls home to update the catalog: new releases update it.

**Anthropic.** Requests use adaptive thinking, with a summary of the model's reasoning shown in the panel, and prompt caching. Where Anthropic offers it (Claude Opus 5.5, Claude Sonnet 5.5 and Claude Fable 5.2), a request the model declines is re-run on a fallback model by Anthropic's server (`fallbacks: "default"`). The model's thinking blocks are sent back unchanged on the next request; when the agent has trimmed old tool output or changed mode, Anthropic drops the blocks that no longer match instead of refusing the request (`drop_block`).

**Spend.** Worked out on your computer from each call's token counts and the catalog's prices, including the cheaper rate for cached input. It's kept by calendar month in the extension's storage, so it lasts across windows and restarts. When it reaches `posterra.personal.monthlyBudget`, Posterra Code pauses model calls until next month or until you raise the budget. Your provider's bill is the final word.

**Guidance, not policy.** There is no organisation behind personal mode, so nothing is enforced or audited. Posterra Code's local guidance asks you before commands that are easy to regret (deleting folders, `sudo`, piping a download into a shell, force-pushing, publishing a package, changing live infrastructure) and before reading or writing files that may hold secrets or that change a build pipeline, even when you let the agent run on its own. It never blocks: you decide. The panel says so.

**Not in personal mode:** Posterra's budgets, policies, audit, agent inventory and kill switch, and Connector Hub tools. Your own MCP servers come next (phase 2b). Your `AGENTS.md` (or another rules file) still applies.

### For organisations

Set `posterra.mode` to `organisation` on managed machines, for example through VS Code's managed settings or a settings file your device management installs. Personal mode then disappears: sign-in goes straight to Posterra, and a stored personal key is not used. It's a machine-scope setting, so a workspace's `.vscode/settings.json` can't change it. For a hard guarantee, also block direct access to providers' APIs at the network.

## For platform admins

Everything the extension follows is set in Posterra, on the **Coding agents** page (under Build):

- **Default model for each role.** Plan uses the planning alias and Act uses the editing alias. Developers can pick another alias on their key.
- **Rules.** Added to every task's instructions, ahead of the workspace's own rules file.
- **Fail mode.** Whether agents go ahead or stop when Posterra can't answer an action check.
- **What each alias can do.** The extension warns when the chosen alias didn't pass the agent check.

**Policies** at the **Coding agent actions** point check each action before it runs: reads, writes, commands and Connector Hub calls. Each developer's extension appears in the **agent inventory** as a coding agent, where **Switch off** stops it at its next call.

What the extension sends where:

| To | What |
|---|---|
| `GET /api/ide/config` on the gateway | Every `refresh_seconds`, on sign-in and when VS Code regains focus |
| `POST /api/ide/actions/check` | Before each action, while a live policy applies at the coding agent point |
| `/v1/chat/completions` on the gateway | Each model call, with the alias name and the developer's key |
| The Connector Hub's `/mcp` | Listing and calling the developer's connector tools |

Every request to Posterra carries `X-Posterra-Client: posterra-vscode/<version>`. In personal mode the extension talks only to the service you signed in to, and doesn't send that header. It sends nothing to anyone else: no telemetry, no update checks of its own.

## Install

The extension isn't on a marketplace yet. Build the VSIX from the repository with Node.js 22:

```bash
cd clients/vscode
npm ci
npm run package        # writes dist/posterra-code.vsix
code --install-extension dist/posterra-code.vsix
```

It needs VS Code 1.90 or later, and works in VS Code forks that install VSIX files. It runs only in trusted workspaces, because it edits files and runs commands.

## Development

```bash
cd clients/vscode
npm ci
npm run typecheck
npm test               # unit tests: budget, streaming, edits, API client, MCP, the agent loop, personal mode, Anthropic
npm run watch          # rebuild on change; press F5 in VS Code to start an Extension Development Host
```

`e2e/agent.ts` runs the extension's agent without VS Code against a Posterra gateway and a real model, on a copy of a small project in `e2e/fixture`. It checks three things:

- a bug fix guided by a Connector Hub ticket, after which the project's tests pass;
- a command that policy blocks;
- that Plan mode changes nothing.

`e2e/fake-posterra.mjs` stands in for Posterra locally: it serves the coding agents API and a small MCP server, and forwards model calls to an OpenAI-compatible server named by `UPSTREAM` and `UPSTREAM_KEY`.

```bash
UPSTREAM=http://127.0.0.1:4000 UPSTREAM_KEY=... node e2e/fake-posterra.mjs &
node scripts/build.mjs --tests
POSTERRA_URL=http://127.0.0.1:8787 POSTERRA_KEY=sk-test-posterra-e2e node out-test/e2e-agent.cjs
```

With `PERSONAL_URL` set instead, it runs personal mode against that OpenAI-compatible service (and `PERSONAL_KEY`, if it needs one), with no Posterra: the bug fix from a description, local guidance asking before a risky command even with commands set to run on their own, Plan mode, and the spend ledger.

```bash
PERSONAL_URL=http://127.0.0.1:8000/v1 node out-test/e2e-agent.cjs
```

### How it's built

| Part | Files |
|---|---|
| Agent loop: the conversation, tool calls, context trimming, cost | `src/agent/task.ts` |
| Tools: read, list, search, write, edit, run, ask, finish, plan, Connector Hub; policy check, then approval | `src/agent/tools.ts`, `src/agent/files.ts`, `src/agent/run.ts` |
| Instructions: mode, environment, organisation and workspace rules | `src/agent/prompt.ts` |
| Where it runs: five interfaces (setup, model calls, action checks, spend, tools), with an organisation version that uses Posterra and a personal version that uses your own key ([ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md)) | `src/backend/types.ts`, `src/backend/organisation.ts`, `src/backend/personal.ts` |
| Posterra API, OpenAI-compatible model calls, MCP | `src/posterra.ts`, `src/llm.ts`, `src/mcp.ts` |
| Personal mode: the providers and model catalog, Anthropic's Messages API, local guidance | `src/catalog.ts`, `src/anthropic.ts`, `src/guidance.ts` |
| The badge's levels and text | `src/budget.ts` |
| VS Code: panel, diff view, status bar, history, sign-in | `src/controller.ts`, `src/host.ts`, `src/history.ts` |
| The panel (React) | `webview/` |

The agent loop and the tools use only the five interfaces in `src/backend/types.ts`, never Posterra or a provider directly. The controller holds both backends and uses the one the developer signed in with, or the organisation's when `posterra.mode` locks it. The conversation is kept in the OpenAI-compatible format; `src/anthropic.ts` converts it for each Anthropic request and keeps Anthropic's own record of each answer beside it.

Anthropic's official SDK (`@anthropic-ai/sdk`, pinned) is bundled into the extension, with the small packages it brings: the OpenTelemetry API (switched off in the client) and webhook helpers it doesn't use here. With it, the extension's bundle is about 600 KB minified. React, for the panel, is the only other third-party code.

`clients/vscode` imports nothing from the rest of the repository, so it can move to its own repository when it is published. Its releases are tagged on their own, as `posterra-code-v<version>` (for example `posterra-code-v0.1.1`), apart from Posterra's `v<version>` tags.

The panel renders model output with its own small Markdown renderer, which builds React elements and never inserts HTML. The panel's content security policy allows only the extension's own script and styles.

## Not yet

- A Claude Code `PreToolUse` hook that calls `/api/ide/actions/check`, for teams that keep Claude Code.
- Sign-in from the IDE without a key (Keycloak device code) and short-lived session keys.
- An `ask` decision from policies (confirm with the developer).
- Images in messages, a browser tool and checkpoints beyond undoing a whole task.
- Publishing to the VS Code Marketplace and Open VSX, and a download from the console.
- Personal mode: your own MCP servers (phase 2b), extended controls for effort, and a native Gemini connector (only if users need Gemini-only features).
