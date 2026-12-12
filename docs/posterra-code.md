# Posterra Code: the VS Code extension

**Posterra Code** is Posterra's own coding agent for VS Code. A developer signs in with their Posterra coding-tools key. The agent then works through the organisation's Posterra: the models behind the gateway, the developer's budget, the organisation's rules for coding agents and the policies on what agents may do. It never holds a model provider's key and never sees a vendor's model name. It sees role aliases such as `agent-default` and what each one can do ([ADR-0022](adr/0022-vendor-agnostic-coding-agents.md)).

> **Proposed next ([posterra-code-next.md](posterra-code-next.md), [ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md)):** skills as the main thing a user picks, no model picker by default, guidance levels for novices, and a personal mode that works directly with Anthropic or OpenAI when there is no Posterra gateway. Not built yet.

The source is in [`clients/vscode`](../clients/vscode). It uses the [coding agents API](ide-api.md) and the gateway's OpenAI-compatible chat API with tools, and nothing else.

## For developers

### Getting started

1. Request a **coding-tools key** on **My AI** in Posterra. An admin approves it.
2. Install the extension (see [Install](#install)) and open **Posterra Code** from the activity bar.
3. Choose **Sign in with a Posterra key**. Enter your organisation's gateway address, then the key. VS Code keeps the key in its secret storage. The address is the gateway itself (My AI shows it on the **Posterra Code** tab), not the `…/v1` OpenAI base URL other tools use; Posterra Code removes a trailing `/v1` if you paste one.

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

Every request carries `X-Posterra-Client: posterra-vscode/<version>`. The extension sends nothing to anyone else: no telemetry, no update checks of its own.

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
npm test               # unit tests: budget, streaming, edits, API client, MCP, the agent loop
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

### How it's built

| Part | Files |
|---|---|
| Agent loop: the conversation, tool calls, context trimming, cost | `src/agent/task.ts` |
| Tools: read, list, search, write, edit, run, ask, finish, plan, Connector Hub; policy check, then approval | `src/agent/tools.ts`, `src/agent/files.ts`, `src/agent/run.ts` |
| Instructions: mode, environment, organisation and workspace rules | `src/agent/prompt.ts` |
| Where it runs: five interfaces (setup, model calls, action checks, spend, tools), and the organisation version that uses Posterra ([ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md)) | `src/backend/types.ts`, `src/backend/organisation.ts` |
| Posterra API, model calls, MCP | `src/posterra.ts`, `src/llm.ts`, `src/mcp.ts` |
| The badge's levels and text | `src/budget.ts` |
| VS Code: panel, diff view, status bar, history, sign-in | `src/controller.ts`, `src/host.ts`, `src/history.ts` |
| The panel (React) | `webview/` |

The agent loop, the tools and the controller use only the five interfaces in `src/backend/types.ts`, never Posterra directly. Personal mode (phase 2 of [posterra-code-next.md](posterra-code-next.md)) adds a second implementation beside `organisation.ts`.

`clients/vscode` imports nothing from the rest of the repository, so it can move to its own repository when it is published. Its releases are tagged on their own, as `posterra-code-v<version>` (for example `posterra-code-v0.1.1`), apart from Posterra's `v<version>` tags.

The panel renders model output with its own small Markdown renderer, which builds React elements and never inserts HTML. The panel's content security policy allows only the extension's own script and styles.

## Not yet

- A Claude Code `PreToolUse` hook that calls `/api/ide/actions/check`, for teams that keep Claude Code.
- Sign-in from the IDE without a key (Keycloak device code) and short-lived session keys.
- An `ask` decision from policies (confirm with the developer).
- Images in messages, a browser tool and checkpoints beyond undoing a whole task.
- Publishing to the VS Code Marketplace and Open VSX, and a download from the console.
