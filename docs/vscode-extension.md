# Posterra Code: a VS Code extension for Posterra, based on Cline

**Status:** Steps 1 and 2 done; Posterra Code built as Posterra's own agent · **Date:** 2026-12-01, updated 2026-12-12 · **Decision records:** [ADR-0020](adr/0020-posterra-code-extension-from-cline.md), [ADR-0022](adr/0022-vendor-agnostic-coding-agents.md)

> **Proposed, 2026-12-12: guided skills and a personal mode.** Make Posterra Code simple for novices (pick a skill, not a model; guidance levels) and let it work directly with Anthropic or OpenAI without a Posterra gateway. See [posterra-code-next.md](posterra-code-next.md) and [ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md), both waiting for the founder's review.
>
> **Update, 2026-12-12: Posterra Code is built, as Posterra's own agent.** It isn't a Cline fork. It's an agent harness written for Posterra, with Cline-like features: an agent panel in VS Code with Plan and Act modes, diffs to approve before saving, commands, `@` file mentions, Connector Hub tools, task history and undo. A spend badge at the top of the panel changes color as the developer nears their budget. It uses only the coding agents API and the gateway's OpenAI-compatible chat API, so it works with whatever models are behind Posterra. See [posterra-code.md](posterra-code.md) and [`clients/vscode`](../clients/vscode). The fork below stays an option if customers want Cline itself.
>
> **Update, 2026-12-11: vendor-agnostic, with a Posterra harness.** Every Posterra coding client signs in with one Posterra-issued key, whatever model provider is behind the gateway. Clients see role aliases and what each alias can do, never vendor model names ([ADR-0022](adr/0022-vendor-agnostic-coding-agents.md)). The server side of step 2 is built: `GET /api/ide/config`, `POST /api/ide/actions/check`, IDE action policies with replay, alias capabilities with an agent check, and coding agents in the inventory with the kill switch ([ide-api.md](ide-api.md)). It works with the coding-tools key, so `POST /api/ide/session` waits for sign-in from the IDE. Next: the companion extension and a Claude Code hook on this API. After that, Posterra's own agent harness on the same API takes the place of the Cline fork in step 3, which stays an option.

> **Update, 2026-12-02: governance layer first, fork last.** Most of the value below (approved models, budgets, the prompt record, Connector Hub tools) doesn't need a fork, and developers keep the agent they already use. So Posterra builds it in three steps, and forks Cline only when customers ask for it:
>
> 1. **Stock tools through Posterra (done).** Developers request a key in **My workspace › Access & requests**, an admin approves it (through ServiceNow when set up), and they copy the setup for Cline, Continue, Cursor or Claude Code. The key also signs them in to the Connector Hub's MCP server. See [Coding tools](coding-tools.md).
> 2. **A small Posterra companion extension, not a fork.** It sits beside whichever agent a developer uses and:
>    - signs in with Posterra;
>    - sets the agent up to use the gateway;
>    - shows today's spend and the budget left in the status bar;
>    - pushes organisation rules and approved MCP tools;
>    - registers the developer as an **IDE agent** in the inventory, so the kill switch works.
>
>    For policies on actions, it first uses the agents' own hooks, for example Claude Code's pre-tool hooks calling `POST /api/ide/actions/check`, before anything needs a fork.
> 3. **Posterra Code, the Cline fork below,** once two or three customers want organisation-locked settings and action policies in one install. By then the server side (session keys, `/api/ide/config`, IDE action policies) already exists, so the fork stays thin.
>
> Posterra is positioned as the governance layer over every coding agent (Cline, Continue, Copilot, Cursor, Claude Code), not as one more agent.

**Posterra Code** is a coding agent for VS Code that signs in with Posterra and runs every model call, tool and MCP server through Posterra's gateway, policies, ledger and records. It's a fork of [Cline](https://github.com/cline/cline) (Apache-2.0), the open source coding agent, with Cline's own account, hosted services and branding replaced by Posterra.

## Why

Developers are already among the heaviest AI users, and today their coding tools sit outside Posterra. The AI estate page can find Cline, Cursor and Claude Code and move them behind Posterra with a gateway key, but that only covers model calls. A Posterra-native coding agent brings the rest of the platform into the IDE: single sign-in, approved models, policies on what the agent may *do* (terminal commands, file writes, MCP tools), the Connector Hub as tools, per-person budgets and chargeback, the agent inventory and kill switch, and one prompt record.

Cline sells the same kind of governance as **Cline Enterprise**, run from its hosted console at app.cline.bot. Its open source extension already has the client side: lock icons on settings an organisation controls, organisation rules, workflows and skills, approved providers, MCP controls, OpenTelemetry export, and a LiteLLM provider. Posterra Code points that client side at **Posterra** instead of Cline's hosted service. Customers get Cline-Enterprise-style control from software they run themselves, next to their other AI use.

## What Posterra Code does

| Capability | How |
|---|---|
| **Sign in with Posterra** | A VS Code authentication provider runs Keycloak OIDC (authorisation code with PKCE through a loopback redirect, or device code on remote hosts). No API keys to paste. |
| **Models from Posterra** | A single **Posterra** provider (OpenAI-compatible) talks to the gateway with a short-lived, per-person key that Posterra issues and rotates. Pickers show only the aliases the person may use, with defaults for Plan and Act modes, for example a local model for Plan and a stronger one for Act. |
| **Organisation settings from Posterra** | Rules, workflows, skills, allowed aliases, MCP servers, auto-approve limits and telemetry come from a new **Posterra Code** page in the admin console. They use Cline's existing remote-config path, so locked settings show a lock. |
| **Connector Hub as tools** | Each connection the person may use appears as an MCP server (`/mcp/<connection id>`), with the Hub's rules, audit and policies. Personal MCP servers are allowed or blocked by the organisation. |
| **Policies on actions** | Before running a terminal command, writing a file outside the workspace, using the browser or calling an MCP tool, the extension asks Posterra's policy engine (OPA). Policies get a new target, **IDE actions**, next to model calls and connector actions, with the same try, replay and monitor or enforce steps. |
| **Records and cost** | Every call goes through the gateway, so the prompt record, policies, ledger (charged to the person's cost centre) and **My AI** cover coding with no extra work. A status-bar item shows today's spend and the budget left. |
| **Agent inventory** | Each person's Posterra Code shows up as an **IDE agent** with an owner and a risk score. **Switch off** and the leaver freeze revoke the key, and the extension stops at the next call. |
| **Traces** | The extension exports OpenTelemetry spans for tasks and tool calls to Posterra's collector, and passes `traceparent` to the gateway, so one task is one trace in Grafana and Langfuse. |
| **Studio agents as tools** | Published Posterra agents can be called from the IDE as MCP tools, for example "ask the change-advisory agent". |

## What's removed or replaced from Cline

| Cline part | In Posterra Code |
|---|---|
| Name, logo, publisher id, marketplace listing | Posterra Code, Posterra mark, Posterra's own publisher. Apache-2.0 grants no trademark rights, so nothing ships under the Cline name. |
| Cline account sign-in and the "Cline" and ClinePass providers | Removed. Posterra sign-in only. |
| Remote config from app.cline.bot | Read from the Posterra Platform API instead |
| Telemetry, error reports and feature flags sent to Cline (PostHog) | Removed. OpenTelemetry goes to the customer's Posterra collector only, and feature flags come from Posterra's config. |
| Cline MCP marketplace | Replaced by the Posterra catalog of approved MCP servers and Hub connections |
| Other providers (Bedrock, Vertex, OpenAI and the rest) | Hidden by default. An admin can allow direct providers, but the default is "only through Posterra". |

Everything else, including the agent loop, tools, checkpoints, Plan and Act modes, rules and the browser tool, stays as upstream.

## Platform API and console changes

| Change | Detail |
|---|---|
| `GET /api/ide/config` | The remote configuration for the signed-in person: aliases, mode defaults, rules, workflows, skills, MCP servers, auto-approve limits, telemetry endpoint. Shaped so Cline's remote-config client can read it with a small adapter. |
| `POST /api/ide/session` | Issues or rotates the person's short-lived gateway key, scoped to their aliases, with a budget, tagged `client=posterra-code` |
| `POST /api/ide/actions/check` | Checks an IDE action against policies (target `ide`) and logs the decision for replay |
| Agent inventory | New agent kind **IDE agent**, one per person. The kill switch revokes the session key. |
| Admin console | A **Posterra Code** page for settings, rollout and download, and IDE actions on the Policies page |
| Downloads | The console serves the approved VSIX version for air-gapped installs (`/downloads/posterra-code-<version>.vsix`) |

## Repository and upstream sync

- **Separate repository**, `capacityspclst/posterra-code`, forked from `cline/cline`. Cline is a large, fast-moving monorepo (VS Code app, CLI and SDK packages), so it shouldn't live inside this repository.
- **Keep the diff thin.** Posterra code goes in its own folder (`apps/vscode/src/posterra/`), with small, marked hook points in upstream files. Every changed upstream file gets a "Modified by Posterra" header, as Apache-2.0 §4(b) requires. LICENSE stays, and a NOTICE says the work derives from Cline.
- **Monthly upstream sync.** A CI job rebases the Posterra patches on each Cline release tag, runs the tests and opens a PR. Security fixes are picked up within days.
- **Spike first:** check whether Cline's SDK packages (`sdk/packages/*`: core, agents, llms) are stable enough to build Posterra Code on as a library rather than a fork. If they are, upstream changes cost much less to take in.

## Phases

| Phase | Scope | Exit check | Rough size |
|---|---|---|---|
| **0. No fork (done)** | Admin-approved coding-tools keys requested on My AI (with a ServiceNow ticket), with setup for Cline, Continue, Cursor and Claude Code. The key also signs in to the Connector Hub's MCP server ([coding tools](coding-tools.md)). | A developer uses stock Cline through Posterra, and calls show in My AI, the ledger and the prompt record | Done |
| **1. Fork and rebrand** | Fork, rename, strip Cline account, providers, telemetry and marketplace. Spike on the SDK. CI builds a VSIX. | A Posterra Code VSIX installs and runs against a Posterra gateway URL and key, with no calls to Cline's services (checked with a network capture) | 1–2 weeks |
| **2. Posterra sign-in and models** | Keycloak sign-in, `/api/ide/session`, the Posterra provider, alias pickers, budget in the status bar | Sign in from VS Code on the DGX Spark install, and the key rotates with no prompts | 2 weeks |
| **3. Remote config** | `/api/ide/config`, the console's Posterra Code page, locked settings, Hub connections as MCP servers | An admin changes rules and allowed aliases, and a signed-in developer sees them within a minute | 2 weeks |
| **4. Governance** | IDE action policies (check, replay, monitor and enforce), IDE agents in the inventory, kill switch, OpenTelemetry traces | A policy blocks `rm -rf` and `git push --force` in monitor mode, then in enforce mode. Switching off a person stops their extension. | 2–3 weeks |
| **5. Posterra-native** | Studio agents as tools, a spend view per task, shadow tests on the coding alias. JetBrains: Cline's open repository has a standalone core, but the JetBrains plugin shell isn't in it, so Posterra would write a thin plugin of its own. | Chosen per customer feedback | Ongoing |

## Distribution

- A **VSIX** on Posterra's GitHub releases and from the console (air-gapped installs)
- **Open VSX** (VSCodium, Cursor, Windsurf and other VS Code forks) and the **VS Code Marketplace** under Posterra's publisher
- Enterprises can pin it with VS Code's `extensions.allowed` policy and preset the Posterra URL with a machine setting (`posterra.url`)

## Licensing

The extension stays **Apache-2.0**, all of it, including the Posterra additions. Paid capabilities are enforced by the Posterra server (`ee/`), not by closed code in the extension, which keeps the fork simple and the licence clean. See [licensing.md](licensing.md) and [enterprise.md](enterprise.md).

## Open questions

1. **Name:** "Posterra Code" follows the product name. Check it in the same trademark search as Posterra ([licensing.md](licensing.md#name)).
2. **Prompt record for code:** should coding prompts (which contain source code) go into the legal record by default, with a shorter retention, or be opt-in per workspace?
3. **Direct providers:** should admins be able to allow developers to bypass Posterra with their own keys at all?
4. **Fork or SDK:** decide after the Phase 1 spike.
