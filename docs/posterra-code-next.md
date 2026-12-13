# Posterra Code next: guided skills, with or without a gateway

**Status:** proposed design; the founder answered its open questions on 2026-12-12. Phase 1 (interfaces) is built; phase 2 (personal mode) is built, with local MCP servers added in phase 2b; phase 3 (skills in the extension) is built, as [posterra-code.md](posterra-code.md#skills) describes; phase 4 (skills in Posterra: the Skills page, approvals, groups and enforced levels) is built, as [posterra-code.md](posterra-code.md#for-platform-admins) and [ide-api.md](ide-api.md#skills) describe · **Decision record:** [ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md) · **Today's extension:** [posterra-code.md](posterra-code.md)

## Goal

The founder's goal, from 2026-12-12: *a very simple extension that lets novice users use skills, MCP tools and the "correct" models for their task, in a controlled and guided experience*. It should also work directly with Anthropic or OpenAI for someone who doesn't have the Posterra gateway.

Most coding agents give the user a model picker, an MCP settings file and an empty prompt box. Posterra Code turns that around. The organisation, or the user once, decides the models, tools and limits. After that, the novice only says what they want done.

## Principles

1. **Tasks, not settings.** The panel opens on what it can help with, not on configuration.
2. **No model picker by default.** Each step uses the right model, and the panel says which one and why.
3. **Tools come with the task.** A skill brings the MCP tools it needs. Nobody edits JSON to use one.
4. **Same experience in both modes.** Only where things come from changes.
5. **Honest about control.** Checks that the user's own machine runs are called guidance, never protection.

## What a novice sees

1. They open Posterra Code. The panel shows six to eight **skills** as cards, for example *Explain this code*, *Fix a failing test*, *Add a feature*, *Write tests*, *Query the sales warehouse* or *Draft a Jira ticket*. The ones for the open project come first: a Python repository puts *Fix a failing test (pytest)* near the top.
2. They pick one, or type what they want. If they type, Posterra Code suggests the closest skill and says why ("This looks like *Fix a failing test*"). They can also go ahead without one.
3. The skill asks only what it needs: "Which test fails?", with the failing tests from the last run as choices.
4. A plan appears in plain language, with a cost estimate ("about $0.10–$0.30") and what the agent will be allowed to do ("I'll change files after you review them. I won't run commands without asking.").
5. They approve. Each step shows its model in plain words ("Planning with the reasoning model, because this touches 6 files"). Each change arrives as a diff to accept or reject, as today.
6. At the end: what changed, what it cost and **Undo all**. If they got stuck, **Ask a person** sends the task and its history to someone the organisation names.

The spend badge, Plan and Act, diffs, history and undo all stay as they are today.

## Skills

### Format

A skill is a folder in the open [Agent Skills](https://agentskills.io/specification) format, which Anthropic published as a standard in December 2025 and Claude Code and other agents read. `SKILL.md` has a `name` (lowercase letters, numbers and hyphens) and a `description` in its front matter, then instructions. The folder can also hold `scripts/`, `references/` and `assets/`.

`SKILL.md` stays exactly to the standard, because some tools reject front-matter fields outside it. Posterra's settings go in a separate `posterra.yaml` in the same folder. Other agents ignore that file, and a skill without one still works, with default settings.

```
fix-failing-test/
├── SKILL.md
└── posterra.yaml
```

```markdown
---
name: fix-failing-test
description: Find why a test fails and fix the code (not the test), then run it again. Use when a test fails.
---

1. Run the test the user picked and read the failure.
2. ...
```

```yaml
# posterra.yaml
title: Fix a failing test
ask:
  - id: test
    question: Which test fails?
    choices: failing-tests          # filled from the last test run, when there is one
roles: { plan: plan, edit: act }   # the role for planning and for the step that edits
tools: []                           # MCP tools it needs, for example [jira.search]
level: guided                       # the most it may do alone: guided, standard or expert
cost_hint_usd: [0.10, 0.30]
match: ["**/test_*.py", "**/*.test.ts"]   # shown first in projects with these files
```

Only the name, the description and `posterra.yaml` load until a skill is picked. The rest is read when it runs, which keeps prompts small.

As built in phase 3, `posterra.yaml` also has `icon`, `read_only` (a skill that reads and answers, such as *Explain this code*, gets no edit or command tools) and `attach: [git-diff]` (the runner attaches the uncommitted changes, for *Review my changes* and *Write a commit message*). Choices can come from `failing-tests`, `open-files` or `changed-files`, or be listed. Unknown keys are an error. Skills in `.claude/skills/` may have front-matter fields Claude Code uses; those are ignored there rather than refused. The full reference is in [posterra-code.md](posterra-code.md#skills).

### Where skills come from

| Source | Path | Who controls it |
|---|---|---|
| Built in | shipped with the extension | Posterra |
| Repository | `.posterra/skills/`; also reads `.claude/skills/` | The project |
| The user's own | `~/.posterra/skills/` | The user (personal mode, or where the organisation allows it) |
| Organisation | `/api/ide/config` → `skills` | Admins, in the console |

If two sources have a skill with the same name, the organisation's wins, then the repository's, then the user's, then the built-in one. In organisation mode, an admin can allow organisation skills only.

### The organisation's library (console)

- A **Skills** page under Build. Upload a folder or a zip, or write one in the page. Preview it, and limit it to groups.
- New skills and new versions go through **Governance → Approvals**, like agents and key requests. Approved versions are kept, so an admin can roll back.
- Usage: how often each skill runs, how often it finishes, what it costs on average, and where people stop. This is the feedback loop for making skills better.

## Picking the model

Every step has a **role**: `plan` (break the work down), `act` (edit with tools) or `fast` (summaries and small questions). Posterra Code turns a role into a model like this:

1. **Organisation mode:** the admin's role aliases (today's `defaults.plan/act/fast` in `/api/ide/config`), and only aliases that pass the agent check for `act`.
2. **Personal mode:** the extension's **model catalog** lists each provider's models with their context window, tool calling, reasoning and price. On first run, Posterra Code lists the models the user's key can reach, then picks the best one for each role at a sensible price. The user can change the choice under Advanced.
3. A skill can ask for a stronger role on a step (for example, `plan` for a large refactor). It never names a vendor's model.

The panel always says which model a step used and why, in one short line.

## Tools (MCP)

| | Personal mode | Organisation mode |
|---|---|---|
| Where tools come from | The user's MCP servers in `.posterra/mcp.json` or `~/.posterra/mcp.json` (the usual `mcpServers` format) | Posterra's Connector Hub, with only the tools the user's groups may use |
| Connecting a service | The user adds the server once | **Connect Jira**: one click, sign in through Posterra; tokens stay on the server |
| What a skill sees | Only the tools listed in its `posterra.tools` | The same |

## Guidance levels

| Level | Files | Commands | MCP tools | Plan first |
|---|---|---|---|---|
| **Guided** | Every change reviewed | Never runs commands on its own; asks each time, with an explanation | Read-only tools only | Always |
| **Standard** | Every change reviewed | Asks; safe read-only commands (tests, `git status`) run without asking | Read tools freely; asks before write tools | For larger tasks |
| **Expert** | Can auto-approve edits in the workspace | Asks only for risky commands | As the policies allow | When the user asks |

A skill's `level` is the most it may do alone. The lower of the skill's level and the user's level applies. In organisation mode, an admin sets the level per group, and the `ide` policy point enforces it. In personal mode, the user picks their level (Guided by default).

## The two modes

| | Personal | Organisation |
|---|---|---|
| Sign in | Choose Anthropic, OpenAI or another OpenAI-compatible service, then paste a key | The Posterra gateway address and a Posterra key (today's sign-in) |
| Credential | The provider key, in VS Code's secret storage, sent only to that provider | A Posterra key only (ADR-0022) |
| Models | The catalog plus the models the key can reach | Role aliases from Posterra |
| Skills | Built-in, repository, user | Organisation, repository, built-in (user skills if allowed) |
| Rules | `AGENTS.md` in the repository | The organisation's rules plus `AGENTS.md` |
| Spend badge | Worked out on the machine from token counts × catalog prices, against a monthly budget the user sets | The key's real budget from Posterra |
| Action checks | Local rules: guidance | Posterra's policies: enforced and audited |
| Kill switch, audit, inventory | None | Yes |

**Locking:** a machine-scope setting `posterra.mode: organisation` hides personal mode. Admins push it with their device management (for example, VS Code's managed settings, or a settings file on managed machines).

**Moving up:** **Connect to Posterra** signs a personal user into an organisation. Their own skills can be offered to the organisation's library for approval.

## How the extension is built

Five interfaces, each with a personal and an organisation version. Today's code already splits close to this.

| Interface | Personal | Organisation | Today |
|---|---|---|---|
| `ModelClient`: stream a chat with tools | `OpenAICompatible` (OpenAI, Azure OpenAI, OpenRouter, Ollama, vLLM, LM Studio), `Anthropic` (Messages API, prompt caching, extended thinking) | `OpenAICompatible` against the gateway | `src/llm.ts` (OpenAI-compatible) |
| `SetupSource`: models, roles, skills, rules, limits | Local files and the catalog | `GET /api/ide/config` | `src/posterra.ts` |
| `ActionChecker` | Local rules (guidance) | `POST /api/ide/actions/check` | `src/posterra.ts` |
| `SpendMeter` | Local ledger in the extension's storage | The key's budget from Posterra | `src/budget.ts` |
| `ToolSource` | Local MCP servers | Connector Hub | `src/mcp.ts` |

The agent loop (`src/agent/task.ts`), tools, diffs, history and the panel use only these interfaces. A new skill runner reads the skill, asks its questions, sets the roles and the level, and gives the agent only the skill's tools.

Server work, all for organisation mode:

- `/api/ide/config` gains `skills` (name, description, `posterra.yaml` settings, version, and a URL to download the folder), `level`, and `tools` with what each needs connected.
- A **Skills** page and API, skill reviews on Approvals, and the `ide` policy point reading the user's level.
- Skill usage from the existing task telemetry.

## Security

- **Personal keys** never leave the machine except to their provider, never go into the panel, logs or task history, and are removed on sign-out.
- **Skills are code and instructions from somewhere else.** Repository and user skills are untrusted input, like any repository content. Scripts in a skill run only through the normal command tool, with the same checks and approvals. Organisation skills are approved before anyone can use them.
- **Prompt injection through skills or tools** is limited by the guidance level and by policy checks on actions, not by trusting the skill.
- **Personal mode has no central enforcement.** For an organisation, the lock and the gateway are the controls, and network rules that block direct provider access are the backstop.

## Phases

Each phase ships on its own and keeps today's behaviour working.

| Phase | Delivers | Done when |
|---|---|---|
| **1. Interfaces** | The five interfaces, with today's behaviour behind the organisation versions | No visible change; the 49 unit tests and the e2e run pass |
| **2. Personal mode** | Sign-in for Anthropic, OpenAI, Gemini (through its OpenAI-compatible endpoint) and other OpenAI-compatible services; the model catalog, shipped in the extension; the local spend ledger; local MCP; `AGENTS.md`; the mode lock | A task runs start to finish on Anthropic and on OpenAI with no Posterra; the badge tracks spend; the lock hides personal mode |
| **3. Skills in the extension** | The skill format and runner (checked with the standard's `skills-ref validate`); the eight built-in skills; built-in, repository and user skills; the task-first panel; guidance levels (local) | A novice finishes *Fix a failing test* from the cards without choosing a model or a tool |
| **4. Skills in Posterra** | The Skills page, Approvals for skills, group scoping, `skills` and `level` in `/api/ide/config`, levels enforced at the `ide` point | An admin publishes a skill, approves it, and a developer in the right group sees it; Guided users are blocked from running commands unasked |
| **5. Polish** | The VSIX as a download from the console (can come earlier), cost estimates, one-click Connect for Hub tools, Ask a person, skill usage, Connect to Posterra | As listed |

## Decisions (founder, 2026-12-12)

1. **Where the core ends.** Apache-2.0 core: the extension, personal mode, the skill format, the built-in skills, local guidance levels, and a basic organisation library (publish, approve on Approvals, limit to groups, set a group's guidance level). Posterra Enterprise (`ee/`): rollout rings, per-team policy packs, skill analytics across teams, and the mode lock at scale through device management. `docs/enterprise.md` says the same.
2. **Built-in skills.** Eight everyday tasks ship first. *Explain this code* and *Find where something happens* are read-only, so they suit Guided users. *Fix a failing test*, *Write tests*, *Add a small feature* and *Clean up this file* make edits, each reviewed. *Review my changes* and *Write a commit message* finish a piece of work. None needs MCP tools.
3. **Gemini.** It works through Google's OpenAI-compatible endpoint with the existing connector, and is offered by name at sign-in. A native connector comes only if users need Gemini-only features.
4. **Model catalog.** It ships with each release as a file in the extension, and the extension makes no calls home. Models the key reaches that aren't in the catalog are still offered, marked "price unknown". Users can override prices in settings.
5. **Publishing.** Publish to the VS Code Marketplace and Open VSX once personal mode works (phase 2) and the trademark clearance search for "Posterra" is clear. The founder approves the publish itself at that time. Until then, organisations get the VSIX as a download from the console.
