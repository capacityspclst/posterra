# Posterra Code

A coding agent for VS Code that works through your organisation's **Posterra**. You sign in with one Posterra key. Whatever models your organisation runs behind Posterra, local or in the cloud, the agent uses them through the gateway, within your budget, rules and policies.

No Posterra? Sign in with your own **Anthropic**, **OpenAI** or **Google Gemini** key, or any OpenAI-compatible service such as OpenRouter, Ollama or LM Studio. Posterra Code picks a sensible model for planning and for editing, and tracks what you spend against a monthly budget you set.

## What it does

- **Skills.** The panel opens on ready-made tasks: explain this code, find where something happens, fix a failing test, write tests, add a small feature, clean up a file, review my changes and write a commit message. Pick one, answer a question or two, and it runs with the right model for each step. Add your own in `.posterra/skills/` (the open [Agent Skills](https://agentskills.io/specification) format); skills in `.claude/skills/` work too. With Posterra, your organisation's approved skills for your groups arrive on their own.
- **Guidance levels.** **Guided** (the default) plans first, shows every change for review and asks before every command, with the reason. **Standard** lets tests and other safe commands run. **Expert** follows your own auto-approve settings. With Posterra, your organisation may set the most your groups can use.
- **Agent in the side bar.** Describe a task. The agent reads and searches your code, edits files, runs commands and reports back. You approve edits and commands as it goes, or let chosen kinds of action run on their own.
- **Plan and Act.** In **Plan** mode the agent explores and proposes a plan without changing anything. Switch to **Act** to carry it out. Each step uses a model picked for its role, and says which; change them under **Advanced**.
- **Diffs before saving.** Each proposed change opens in VS Code's diff view. Nothing is saved until you allow it, unless you choose to let edits run on their own.
- **Spend badge.** The top of the panel shows what you've spent against your budget. It is green, then yellow from 50%, orange from 75% and red from 90%, and solid red when the budget is used up. The same figure is in the status bar. Click the badge for the details.
- **Your organisation's rules and policies.** The rules your admin sets in Posterra go into every task. Before any action runs, Posterra's policies can check it and block it. A blocked action shows the reason.
- **Connector Hub tools.** Connections you may use in Posterra's Connector Hub appear as tools, so the agent can look things up in your other systems. Tools that make changes always ask first.
- **Your own MCP servers** (personal mode). List them in `~/.posterra/mcp.json`, or in the workspace's `.posterra/mcp.json`, in the usual `mcpServers` format. A workspace's servers start only after you allow them. **Posterra: Open MCP servers file** opens either file.
- **Context.** Type `@` to attach a file or folder, or select code and press **Ctrl+Alt+P** (**Cmd+Alt+P** on a Mac). The agent also reads `AGENTS.md` (or `.posterra/rules.md`) in your workspace.
- **History and undo.** Past tasks are kept and can be reopened. **Undo** puts back every file a task changed.

## Install

Download `posterra-code-<version>.vsix` from the newest **Posterra Code** release on [GitHub](https://github.com/capacityspclst/posterra/releases). In VS Code, open **Extensions**, choose **…** → **Install from VSIX…** and pick the file. It needs VS Code 1.90 or later.

## Getting started

With your organisation's Posterra:

1. Request a **coding-tools key** in Posterra under **My workspace › Access & requests**. An admin approves it.
2. Click **Open in VS Code** there. VS Code opens and Posterra Code asks to sign in to your organisation's gateway: choose **Sign in**. The key goes straight into VS Code's secret storage, and the link itself never holds it.

Or sign in by hand: open **Posterra Code** from the activity bar, choose **Sign in**, then **Posterra**, and enter your organisation's gateway address (for example `https://gateway.example.com`), then the key from **Show my key**.

Admins can preset the address for everyone with the `posterra.gatewayUrl` setting, and set `posterra.mode` to `organisation` to turn off sign-in with personal keys.

With your own key:

1. Open **Posterra Code**, choose **Sign in**, then **Anthropic**, **OpenAI**, **Google Gemini** or **Another OpenAI-compatible service**.
2. Paste your API key. It's kept in VS Code's secret storage and sent only to that service.
3. Optionally set a monthly budget in `posterra.personal.monthlyBudget`.

In personal mode, spend is worked out on your computer from token counts and the extension's price list, and Posterra Code pauses when it reaches your budget. Risky commands and files that may hold secrets always ask first. That's guidance on your computer, not an organisation's policy.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `posterra.gatewayUrl` | | Your Posterra gateway address |
| `posterra.guidanceLevel` | `guided` | How much the agent may do without asking: `guided`, `standard` or `expert` |
| `posterra.autoApprove.readFiles` | on | Read and search workspace files without asking |
| `posterra.autoApprove.editFiles` | off | At Expert: change workspace files without asking |
| `posterra.autoApprove.commands` | off | At Expert: run commands without asking |
| `posterra.autoApprove.connectorReads` | on | Use MCP tools that only read (Connector Hub, or your own servers), without asking |
| `posterra.budget.colorThresholds` | `[50, 75, 90]` | Where the badge turns yellow, orange and red (percent of budget) |
| `posterra.maxRequestsPerTask` | 50 | Model calls per message before the agent pauses |
| `posterra.commandTimeoutSeconds` | 600 | Time limit for a command |
| `posterra.connectors.enabled` | on | Offer Connector Hub tools |
| `posterra.mode` | `any` | `organisation`: sign in only through Posterra |
| `posterra.personal.monthlyBudget` | 0 | Personal mode: monthly budget in US dollars (0 for none) |
| `posterra.personal.prices` | `{}` | Personal mode: your own prices per million tokens, by model ID |

Anything outside your workspace folder always asks, and with Posterra, policies check every action whatever you allow.

## Privacy

With Posterra, the extension talks only to your organisation's Posterra: the gateway for models, `/api/ide/*` for settings and checks, and the Connector Hub. What Posterra records about your calls is up to your organisation. With your own key, it talks only to the service you signed in to, and to the MCP servers you list. It sends no telemetry anywhere.

## Licence

Apache-2.0.
