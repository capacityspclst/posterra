# Posterra Code: the VS Code extension

**Posterra Code** is Posterra's own coding agent for VS Code. A developer signs in with their Posterra coding-tools key. The agent then works through the organisation's Posterra: the models behind the gateway, the developer's budget, the organisation's rules for coding agents and the policies on what agents may do. It never holds a model provider's key and never sees a vendor's model name. It sees role aliases such as `agent-default` and what each one can do ([ADR-0022](adr/0022-vendor-agnostic-coding-agents.md)).

Without a Posterra, a developer can sign in with their own Anthropic, OpenAI, Google Gemini or other OpenAI-compatible key instead: see [Personal mode](#personal-mode). An organisation can turn that off.

> **Where it's going ([posterra-code-next.md](posterra-code-next.md), [ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md)):** skills as the main thing a user picks, no model picker by default, and guidance levels for novices. Personal mode (phase 2, with your own MCP servers from phase 2b), skills in the extension (phase 3), and organisation skills in the console with levels enforced by Posterra (phase 4) are built and shipped in 0.7.0.

The source is in [`clients/vscode`](../clients/vscode). It uses the [coding agents API](ide-api.md) and the gateway's OpenAI-compatible chat API with tools, and nothing else.

## For developers

### Getting started

1. Request a **coding-tools key** in Posterra under **My workspace › Access & requests**. An admin approves it.
2. Install the extension (see [Install](#install)) and open **Posterra Code** from the activity bar.
3. When the key is approved, click **Open in VS Code** on Access & requests. VS Code opens, Posterra Code names your organisation's gateway and asks to sign in, and you choose **Sign in**. Nothing to paste: the key goes straight into VS Code's secret storage. This needs Posterra Code 0.6.0 or later.

To sign in by hand instead (for example, if the key was collected with **Show my key**): choose **Sign in**, then **Posterra**. Enter your organisation's gateway address, then the key. VS Code keeps the key in its secret storage. The address is the gateway itself (Access & requests shows it on the **Posterra Code** tab), not the `…/v1` OpenAI base URL other tools use; Posterra Code removes a trailing `/v1` if you paste one.

**Open in VS Code, safely.** The link holds the gateway's address and a one-time code, never the key. Posterra Code swaps the code for the key at that gateway, and the code then stops working. It also stops after 10 minutes or when a newer link is made, and only a hash of it is kept. Because any web page can open a `vscode://` link, Posterra Code always names the gateway and the account and asks first, and says when the link would replace your current sign-in. It refuses the key if the gateway says it belongs to someone other than the account the link named, so a link made with a colleague's code either shows their name or fails. Choose **Sign in** only right after you clicked **Open in VS Code** on your own Access & requests page. With `posterra.mode` set to `organisation`, it refuses links to any gateway but the one in `posterra.gatewayUrl`, so a link to any other gateway can't sign it in.

Using your own key instead: choose **Sign in**, then **Anthropic**, **OpenAI**, **Google Gemini** or **Another OpenAI-compatible service**, and paste the key. See [Personal mode](#personal-mode).

### Skills

The panel opens on **skills**: cards for the tasks Posterra Code does well. Pick one, answer a question or two, and it runs with the right model for each step and the tools it needs. You don't choose a model or a tool. Skills that fit the open project come first, for example **Fix a failing test** in a project with tests.

1. **Pick a card**, or type what you want: when it matches a skill, a bar above the message box says so ("This looks like **Fix a failing test**") and **Use it** opens that skill with your text.
2. **Answer its questions.** Choices come from your editor (the files you have open, or the lines you selected), from Git (changed files), or from test failures in earlier tasks. Most questions are optional.
3. **Check what it will do.** The form says, in plain words, what the agent will be allowed to do at your guidance level and what the skill usually costs.
4. **Start.** Each step says which model it uses and why ("Planning with agent-reasoning: the planning model, because Guided plans before changing anything"). Changes, approvals, the spend badge, history and undo work as for any task.

Eight skills are built in:

| Skill | What it does | Changes files |
|---|---|---|
| Explain this code | Explains a file, a selection or the whole project in plain words | No |
| Find where something happens | Finds where a behaviour lives and the path through the code | No |
| Fix a failing test | Reproduces the failure, fixes the code (not the test) and runs the tests again | Yes, each change reviewed |
| Write tests | Adds tests in the project's own style and runs them | Yes, each change reviewed |
| Add a small feature | A change of a few files, with tests | Yes, each change reviewed |
| Clean up this file | Tidies one file without changing what it does | Yes, each change reviewed |
| Review my changes | Reviews your uncommitted changes for bugs, security and missing tests | No |
| Write a commit message | Writes a commit message for your uncommitted changes, in the repository's style | No |

**Your own skills.** A skill is a folder in the open [Agent Skills](https://agentskills.io/specification) format: a `SKILL.md` with a `name` and a `description` in its front matter, then the instructions. Posterra Code reads skills from:

| Where | Who it's for |
|---|---|
| Your organisation's library (with Posterra) | The groups the skill is published to. Approved in Posterra before anyone gets it. |
| `.posterra/skills/<name>/` in the workspace | Everyone on the project. Commit it with the code. |
| `.claude/skills/<name>/` in the workspace | Skills written for Claude Code. Fields in their front matter that the standard doesn't have are ignored. |
| `~/.posterra/skills/<name>/` | You, in every project |
| Built in | Everyone |

**Organisation skills.** With Posterra, the skills your organisation has approved for your groups arrive with the configuration and are kept in VS Code's own storage for the extension. Each download is checked against the checksum Posterra lists before it's used, and a skill that's withdrawn disappears at the next refresh. When names clash, the organisation's skill wins over the workspace's, yours and the built-in one, so a repository can't replace a skill your organisation has reviewed. An admin can also turn off the built-in, repository or personal skills for everyone; the ones turned off aren't listed.

When two have the same name, the workspace's wins, then yours, then the built-in one. `SKILL.md` must pass the standard's checks (the ones `skills-ref validate` makes); a skill that doesn't is listed under **couldn't load** below the cards, with the reason. Posterra's own settings go in an optional `posterra.yaml` beside it, which other agents ignore:

```yaml
title: Fix a failing test            # the card's title (default: from the name)
icon: wrench                         # book, search, beaker, wrench, plus, sparkle, eye or commit
level: guided                        # the most it may do alone: guided, standard or expert
read_only: false                     # true: reads and answers, never edits or runs commands
roles: { plan: plan, edit: act }     # the role for planning and for the step that edits: plan, act or fast
tools: []                            # MCP tools it needs (Connector Hub, or <server>.<tool> from your own servers); it sees only these
attach: []                           # git-diff: attach the uncommitted changes
ask:                                 # up to five questions, asked before it starts
  - id: test
    question: Which test fails?
    choices: failing-tests           # or open-files, changed-files, or a list of answers
    optional: true
    placeholder: Leave empty and I'll run the tests to find out
cost_hint_usd: [0.10, 0.40]          # shown on the form
match: ["**/test_*.py"]              # shown first in projects with these files
```

Keys Posterra Code doesn't know are an error, so a typo can't quietly fall back to a default. Only the front matter and `posterra.yaml` are read until you start a skill; the instructions are read then. A skill's instructions go to the model after Posterra Code's own working rules and your organisation's rules, which they can't override. The agent can read the files in the running skill's folder without asking; scripts in it run only as commands, with the usual approval. A skill in a repository is the repository's content: read it as you would its code.

### Guidance levels

The level, in the message box's bar, sets how much the agent may do without asking. A skill's `level` is the most it may do, so the lower of the two applies; the task bar shows the level in use.

| Level | Files | Commands | MCP tools (Connector Hub, or your own servers) | Plan first |
|---|---|---|---|---|
| **Guided** (default) | Every change reviewed | Every command asks, with the agent's reason in one sentence | Only tools that read | Always: a new task starts in Plan |
| **Standard** | Every change reviewed | Tests and read-only commands (for example `git status`, `pytest`, `npm test`) run on their own; anything else asks | Tools that make changes ask | For larger tasks the agent shares a plan first |
| **Expert** | Your **Edit files** setting | Your **Run commands** setting; risky commands still ask | Tools that make changes ask | When you choose Plan |

With Posterra, your organisation can set the level for your groups. That level is the most you can choose: higher levels show as **(not allowed)** in the bar. Posterra also checks it at each action: at Guided, a write or command the extension doesn't report as approved by you is denied, and at Standard, so is a command outside the safe list. The approval itself is reported by the extension, so this stops a different level being used, not a modified extension; policies and the network are the hard limits. A Guided key sees only the Connector Hub tools that read. Policies at the coding agent point can also use the level. Without an organisation level, you choose, and the organisation's policies still check every action. In personal mode the levels are guidance on your computer.

### Working with the agent

- **Describe the task.** The agent reads and searches your code, edits files, runs commands and finishes with a summary of what it changed and how it checked it. Reply to ask for more.
- **Plan and Act.** In **Plan** the agent explores and proposes a numbered plan without changing anything. **Switch to Act and carry it out** runs it. Each step uses the default model for its role; **Advanced** (below the conversation) lets you pick another for planning and for changes, and shows which aliases passed Posterra's agent check and which are local.
- **Approvals.** Edits and commands ask first. A proposed edit opens in VS Code's diff view; nothing is saved until you choose **Save changes**. Type in the message box instead of pressing a button to decline and say what to do instead. **Runs without asking**, below the conversation, says what your level lets run on its own; at **Expert**, its **Advanced** settings choose. Anything outside the workspace folder always asks.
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
| `posterra.guidanceLevel` | `guided` | `guided`, `standard` or `expert`: see [Guidance levels](#guidance-levels) |
| `posterra.autoApprove.readFiles` | on | Read and search workspace files without asking |
| `posterra.autoApprove.editFiles` | off | At Expert: change workspace files without asking |
| `posterra.autoApprove.commands` | off | At Expert: run commands without asking (risky ones still ask) |
| `posterra.autoApprove.connectorReads` | on | Use MCP tools that only read (Connector Hub, or your own servers in personal mode), without asking |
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

**Not in personal mode:** Posterra's budgets, policies, audit, agent inventory and kill switch, and Connector Hub tools. Your own MCP servers take the Hub's place (below). Your `AGENTS.md` (or another rules file) still applies.

### Your own MCP servers

In personal mode, the agent can use tools from MCP servers you set up, in the usual `mcpServers` format. List them in one of two files. **Posterra: Open MCP servers file** opens either, creating it if needed, and so do the links under **Advanced** in the panel.

| File | Who it's for | Starts |
|---|---|---|
| `~/.posterra/mcp.json` | You, in every project | When the panel first opens |
| `.posterra/mcp.json` in the workspace | Everyone on the project; commit it with the code | Only after you allow it |

```json
{
  "mcpServers": {
    "tickets": { "command": "npx", "args": ["-y", "@example/tickets-mcp"], "env": { "TICKETS_TOKEN": "${env:TICKETS_TOKEN}" } },
    "docs": { "type": "http", "url": "https://mcp.example.com/mcp", "headers": { "Authorization": "Bearer ${env:DOCS_TOKEN}" } },
    "old": { "command": "old-server", "disabled": true }
  }
}
```

- **Transports.** A server with a `command` runs on your computer over stdio, with optional `args`, `env` and `cwd`. A server with a `url` (or `"type": "http"`) uses Streamable HTTP, with optional `headers`. It must use `https://` unless it's on this computer. The older SSE transport isn't supported. VS Code's own `"servers"` key is read too, and keys Posterra Code doesn't use are ignored, so a file written for another tool usually works as it is.
- **Variables.** `${workspaceFolder}`, `${userHome}` and `${env:NAME}` (or `${NAME}`) are filled in when the server starts. A server that needs a variable that isn't set doesn't start, and says which one. Keep tokens in your environment, not in the file.
- **Environment.** A stdio server gets only a few of VS Code's environment variables (`PATH`, `HOME`, `USER`, `SHELL`, `TERM`, `LANG` and, on Windows, their equivalents) plus its own `env`. It doesn't see your other variables, such as provider keys or cloud credentials. It starts in the workspace folder unless it sets `cwd`, and is told the workspace folder as its root.
- **A workspace's servers.** A repository's `.posterra/mcp.json` is the repository's content, so its servers wait for your OK. The panel shows **Review**, which opens a dialog with the exact command line or address, the folder, the variables it sets and the environment variables it reads. Allowing it is remembered for that entry in that workspace. If the entry changes, it waits again. A workspace server can't take the name of one of yours: yours is used, and the panel says so.
- **The panel.** Under **Advanced**, **MCP servers** lists each server, its state (running, starting, waiting for your OK, couldn't start, turned off), its tools and what it runs, with **Review** and **Restart**. The start screen says how many tools are on offer and shows any server that needs you. What servers write to stderr goes to the **Posterra Code: MCP servers** output channel.
- **Tools.** The model sees them as `mcp__<server>__<tool>`. They follow the [guidance levels](#guidance-levels): at **Guided**, only tools that say they only read (`readOnlyHint`) are offered. Tools that read run without asking when **Tool look-ups** is ticked under **Advanced** (it is by default), and tools that make changes always ask. A skill names them in `tools:` as `<server>.<tool>`. Up to 20 servers and 128 tools are used; turn off the ones you don't need with `"disabled": true`.
- **Changes to the files** are picked up as you save: new servers start, removed ones stop, and changed ones restart.

**Trust.** A server runs with your account's access, and whether a tool only reads is the server's own claim. Install servers you trust, as you would any other program. What a tool returns goes to the model as data: the agent is told not to follow instructions in it, but tool output is a common route for prompt injection, which the guidance levels and approvals limit. Organisation mode doesn't read these files. There, tools come only through Posterra's Connector Hub, with the organisation's policies.

### For organisations

Set `posterra.mode` to `organisation` on managed machines, for example through VS Code's managed settings or a settings file your device management installs. Personal mode then disappears: sign-in goes straight to Posterra, and a stored personal key is not used. It's a machine-scope setting, so a workspace's `.vscode/settings.json` can't change it. For a hard guarantee, also block direct access to providers' APIs at the network.

## For platform admins

Everything the extension follows is set in Posterra, on the **Coding agents** page (under Build):

- **Default model for each role.** Plan uses the planning alias and Act uses the editing alias. Developers can pick another alias on their key.
- **Rules.** Added to every task's instructions, ahead of the workspace's own rules file.
- **Fail mode.** Whether agents go ahead or stop when Posterra can't answer an action check.
- **What each alias can do.** The extension warns when the chosen alias didn't pass the agent check.
- **Guidance levels.** A level for everyone and a level for each group. A developer in several groups gets the highest of their groups' levels; with no level set, developers choose. Groups are the ones on the developer's key, from when it was issued.
- **Skill sources.** Whether developers see the built-in skills, skills in repositories and their own personal skills. The organisation's skills are always shown.

**Skills** (under Build) is the organisation's skill library. Add a skill by writing it in the console, uploading a zip or choosing a folder; Posterra makes the same checks as the extension and shows what's wrong. Each version names the groups that get it (none means everyone with a coding-tools key) and waits on **Approvals** until a reviewer approves it; nobody approves their own, and an admin's own versions go live straight away, as with agents. Admins can make an earlier version live again, retire a skill and restore it. Builders add skills from **Skills** in My workspace.

**Policies** at the **Coding agent actions** point check each action before it runs: reads, writes, commands and Connector Hub calls. Each developer's extension appears in the **agent inventory** as a coding agent, where **Switch off** stops it at its next call.

What the extension sends where:

| To | What |
|---|---|
| `GET /api/ide/config` on the gateway | Every `refresh_seconds`, on sign-in and when VS Code regains focus |
| `GET /api/ide/skills/<name>` | When an organisation skill is new or changed |
| `POST /api/ide/actions/check` | Before each action, while a live policy applies at the coding agent point or the organisation sets the developer's level |
| `/v1/chat/completions` on the gateway | Each model call, with the alias name and the developer's key |
| The Connector Hub's `/mcp` | Listing and calling the developer's connector tools |

Every request to Posterra carries `X-Posterra-Client: posterra-vscode/<version>`. In personal mode the extension talks only to the service you signed in to, and doesn't send that header. It sends nothing to anyone else: no telemetry, no update checks of its own.

## Install

The extension isn't on a marketplace yet. Each version is on the repository's [Releases](https://github.com/capacityspclst/posterra/releases) page as **Posterra Code <version>**, built from `main` by the release workflow:

1. Download `posterra-code-<version>.vsix` from the newest **Posterra Code** release.
2. In VS Code, open **Extensions**, choose **…** → **Install from VSIX…** and pick the file. Or run `code --install-extension posterra-code-<version>.vsix`.

To check the file, compare it with the `.sha256` beside it (`sha256sum -c posterra-code-<version>.vsix.sha256`), or check its build provenance with `gh attestation verify posterra-code-<version>.vsix -R capacityspclst/posterra`. A newer version installs over the old one the same way.

To build it yourself instead, with Node.js 22:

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
npm test               # unit tests: budget, streaming, edits, API client, MCP (Hub, stdio, mcp.json), the agent loop, personal mode, Anthropic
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

Personal mode also runs `e2e/fake-mcp-server.mjs`, a small ticket server, as your own MCP server over stdio: at Guided the agent looks a ticket up without asking and doesn't use the tool that changes it; at Standard that tool asks first and the change reaches the server. `E2E_ONLY=mcp` runs only those.

Both runs then use the built-in skills as a novice would, at the Guided level: **Fix a failing test** from its card (a plan before any change, each step naming its model, every change reviewed, every command asked with a reason, the test passing and the test file untouched), and **Explain this code** and **Review my changes** changing nothing. `E2E_ONLY=skills` runs only those; `E2E_DEBUG=1` prints each tool call the model sends. CI checks the built-in skills with the standard's own validator (`agentskills validate`, from `scripts/skills-ref-requirements.txt`).

### How it's built

| Part | Files |
|---|---|
| Agent loop: the conversation, tool calls, context trimming, cost | `src/agent/task.ts` |
| Tools: read, list, search, write, edit, run, ask, finish, plan, MCP tools; policy check, then approval | `src/agent/tools.ts`, `src/agent/files.ts`, `src/agent/run.ts` |
| Instructions: mode, environment, guidance level, the running skill, organisation and workspace rules | `src/agent/prompt.ts` |
| Skills: the format and its checks, finding and loading skills, guidance levels, suggestions and failing tests | `src/skills/format.ts`, `src/skills/load.ts`, `src/skills/levels.ts`, `src/skills/match.ts` |
| The eight built-in skills | `skills/` |
| Where it runs: five interfaces (setup, model calls, action checks, spend, tools), with an organisation version that uses Posterra and a personal version that uses your own key ([ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md)) | `src/backend/types.ts`, `src/backend/organisation.ts`, `src/backend/personal.ts` |
| Posterra API, OpenAI-compatible model calls, MCP | `src/posterra.ts`, `src/llm.ts`, `src/mcp.ts` |
| Personal mode: the providers and model catalog, Anthropic's Messages API, local guidance | `src/catalog.ts`, `src/anthropic.ts`, `src/guidance.ts` |
| Personal mode: your own MCP servers (mcp.json, approvals, starting and stopping them; the stdio transport) | `src/mcp-local.ts`, `src/mcp-stdio.ts`, `webview/mcp.tsx` |
| The badge's levels and text | `src/budget.ts` |
| VS Code: panel, diff view, status bar, history, sign-in | `src/controller.ts`, `src/host.ts`, `src/history.ts` |
| The panel (React) | `webview/` |

The agent loop and the tools use only the five interfaces in `src/backend/types.ts`, never Posterra or a provider directly. The controller holds both backends and uses the one the developer signed in with, or the organisation's when `posterra.mode` locks it. The conversation is kept in the OpenAI-compatible format; `src/anthropic.ts` converts it for each Anthropic request and keeps Anthropic's own record of each answer beside it.

Anthropic's official SDK (`@anthropic-ai/sdk`, pinned) is bundled into the extension, with the small packages it brings: the OpenTelemetry API (switched off in the client) and webhook helpers it doesn't use here. With it, the extension's bundle is about 600 KB minified. React, for the panel, is the only other third-party code.

`clients/vscode` imports nothing from the rest of the repository, so it can move to its own repository when it is published. Its releases are tagged on their own, as `posterra-code-v<version>` (for example `posterra-code-v0.1.1`), apart from Posterra's `v<version>` tags.

The panel renders model output with its own small Markdown renderer, which builds React elements and never inserts HTML. The panel's content security policy allows only the extension's own script and styles.

## Not yet

- Cost estimates worked out for each task, one-click **Connect** for Connector Hub tools, **Ask a person**, and skill usage figures (phase 5).
- Groups that follow Keycloak as they change: a key's groups are read when it's issued, so a developer who changes groups needs a new key.
- A Claude Code `PreToolUse` hook that calls `/api/ide/actions/check`, for teams that keep Claude Code.
- Sign-in from the IDE without a key (Keycloak device code) and short-lived session keys.
- An `ask` decision from policies (confirm with the developer).
- Images in messages, a browser tool and checkpoints beyond undoing a whole task.
- Publishing to the VS Code Marketplace and Open VSX, and a download from the console.
- Personal mode: extended controls for effort, and a native Gemini connector (only if users need Gemini-only features).
- Your own MCP servers: OAuth sign-in for HTTP servers (use a token in `headers` for now), the older SSE transport, resources and prompts (only tools are used), and servers asking the model for help (sampling) or asking you questions (elicitation). Not yet tested on Windows.
