# Posterra Code

A coding agent for VS Code that works through your organisation's **Posterra**. You sign in with one Posterra key. Whatever models your organisation runs behind Posterra, local or in the cloud, the agent uses them through the gateway, within your budget, rules and policies.

## What it does

- **Agent in the side bar.** Describe a task. The agent reads and searches your code, edits files, runs commands and reports back. You approve edits and commands as it goes, or let chosen kinds of action run on their own.
- **Plan and Act.** In **Plan** mode the agent explores and proposes a plan without changing anything. Switch to **Act** to carry it out. Each mode has its own model; your Posterra admin picks the defaults.
- **Diffs before saving.** Each proposed change opens in VS Code's diff view. Nothing is saved until you allow it, unless you choose to let edits run on their own.
- **Spend badge.** The top of the panel shows what you've spent against your budget. It is green, then yellow from 50%, orange from 75% and red from 90%, and solid red when the budget is used up. The same figure is in the status bar. Click the badge for the details.
- **Your organisation's rules and policies.** The rules your admin sets in Posterra go into every task. Before any action runs, Posterra's policies can check it and block it. A blocked action shows the reason.
- **Connector Hub tools.** Connections you may use in Posterra's Connector Hub appear as tools, so the agent can look things up in your other systems. Tools that make changes always ask first.
- **Context.** Type `@` to attach a file or folder, or select code and press **Ctrl+Alt+P** (**Cmd+Alt+P** on a Mac). The agent also reads `AGENTS.md` (or `.posterra/rules.md`) in your workspace.
- **History and undo.** Past tasks are kept and can be reopened. **Undo** puts back every file a task changed.

## Getting started

1. Request a **coding-tools key** on **My AI** in Posterra. An admin approves it.
2. Open **Posterra Code** from the activity bar and choose **Sign in with a Posterra key**.
3. Enter your organisation's gateway address (for example `https://gateway.example.com`), then the key. The key is kept in VS Code's secret storage.

Admins can preset the address for everyone with the `posterra.gatewayUrl` setting.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `posterra.gatewayUrl` | | Your Posterra gateway address |
| `posterra.autoApprove.readFiles` | on | Read and search workspace files without asking |
| `posterra.autoApprove.editFiles` | off | Change workspace files without asking |
| `posterra.autoApprove.commands` | off | Run commands without asking |
| `posterra.autoApprove.connectorReads` | on | Use Connector Hub tools that only read, without asking |
| `posterra.budget.colorThresholds` | `[50, 75, 90]` | Where the badge turns yellow, orange and red (percent of budget) |
| `posterra.maxRequestsPerTask` | 50 | Model calls per message before the agent pauses |
| `posterra.commandTimeoutSeconds` | 600 | Time limit for a command |
| `posterra.connectors.enabled` | on | Offer Connector Hub tools |

Anything outside your workspace folder always asks, and policies check every action whatever you allow.

## Privacy

The extension talks only to your organisation's Posterra: the gateway for models, `/api/ide/*` for settings and checks, and the Connector Hub. It sends no telemetry anywhere else. What Posterra records about your calls is up to your organisation.

## Licence

Apache-2.0.
