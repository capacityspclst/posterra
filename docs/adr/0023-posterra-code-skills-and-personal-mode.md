# ADR-0023: Posterra Code runs skills, and works with or without a Posterra gateway

**Status:** Proposed · **Date:** 2026-12-12 · Updates [ADR-0022](0022-vendor-agnostic-coding-agents.md)

## Context

Posterra Code (`clients/vscode`, PR #64) is Posterra's own coding agent. Today it signs in only with a Posterra coding-tools key and talks only to the Posterra gateway (ADR-0022). It already has Plan and Act modes, role aliases, the organisation's rules, policy checks on every action, Connector Hub tools and a spend badge.

The founder set two goals on 2026-12-12:

1. A **very simple** extension that lets **novice** users work with skills, MCP tools and the right model for their task, in a controlled and guided way.
2. It should be **provider agnostic** in a wider sense: someone without a Posterra gateway should be able to use it directly with Anthropic or OpenAI.

Most coding agents expect the user to choose a model, connect MCP servers and write good prompts. Novices struggle with all three. Posterra already knows which models can do what, which tools the organisation allows and which actions are risky, so it can make those choices for the user.

ADR-0022 rules out the second goal: clients hold only a Posterra key. That rule is right for an organisation, because a provider key lets a developer go around budgets, policies and the audit log. It is too strict for one person working alone.

## Decision

**1. Skills are the main thing a user picks.** A skill is a task the agent knows how to do, such as "Fix a failing test" or "Explain this code". It uses the open [Agent Skills](https://agentskills.io/specification) format: a folder with a `SKILL.md` file (a `name` and `description` in its front matter, then instructions) and optional files. `SKILL.md` stays exactly to that standard, because some tools reject front-matter fields outside it. Posterra-specific settings go in a separate `posterra.yaml` in the same folder, which other agents ignore. They cover the model role for each step, the MCP tools the skill needs, the most it may do alone (its guidance level) and a typical cost. Skills come from three places: the repository, the user's own folder, and the organisation's library in Posterra.

**2. Users choose a task, not a model.** Each step uses a **role**: `plan`, `act` or `fast`. Posterra Code maps each role to a model from what each model can do and what it costs, and tells the user which model it used and why, in plain words. Picking a model yourself stays available under Advanced.

**3. Two connection modes, one experience.**

- **Organisation mode** keeps ADR-0022 unchanged. The extension's only credential is a Posterra key, it uses role aliases, it checks actions with Posterra, and the organisation's skills and Connector Hub tools come from `/api/ide/config`.
- **Personal mode** has no Posterra gateway. The user signs in with their own Anthropic, OpenAI or OpenAI-compatible key, kept in VS Code's secret storage and sent only to that provider. Models, skills, MCP servers, rules and the budget come from files on the user's machine. A model catalog that ships with the extension maps roles to the provider's models.

**4. Organisations can lock the mode.** A machine-scope setting (`posterra.mode: organisation`) hides personal mode. Admins deploy it with their device management. With the lock, the extension accepts only a Posterra key.

**5. Behind a small set of interfaces.** In the extension, these five parts each have a local and a Posterra version: the model client, where the setup comes from, action checks, spend, and tools. The model client has three versions:

- OpenAI-compatible chat completions, which already exists and also covers Azure OpenAI, OpenRouter, Ollama, vLLM and LM Studio;
- Anthropic's own Messages API, so personal users keep prompt caching and extended thinking;
- the Posterra gateway.

**6. Guidance levels.** *Guided*, *Standard* and *Expert* set how much the agent may do without asking. In organisation mode, an admin sets each group's level and Posterra's policy point `ide` enforces it. In personal mode, the user chooses their level.

**7. Honest labels.** In personal mode, checks run on the user's own machine. The extension calls them *guidance*, never protection, and never shows them as organisation policy.

## Consequences

- A developer can try Posterra Code free with their own key. Connecting it to Posterra then adds shared and approved skills, real budgets, enforced policies and the audit log. That gives a clear step from personal use to an organisation.
- A skill written for personal mode works unchanged in organisation mode, and in other agents that read the same format.
- In personal mode, vendor-only features such as Anthropic's prompt caching are within reach. ADR-0022's limit still applies in organisation mode, unless the gateway exposes those features.
- New work to maintain: a second model adapter, the model catalog and its prices (shipped with each release, and editable), and tests for both modes.
- Personal mode has no enforcement and no central audit. The lock is the organisation's control. A developer could still install another tool, so the gateway and network egress rules stay the organisation's real enforcement point.
- Where the core ends (founder, 2026-12-12): the extension, personal mode, the skill format, the built-in skills and a basic organisation library (publish, approve, limit to groups) are Apache-2.0. Rollout rings, per-team policy packs, skill analytics across teams and the mode lock at scale are Posterra Enterprise ([enterprise.md](../enterprise.md)).
- Personal mode supports Anthropic (its own connector), OpenAI, and Gemini and other services through their OpenAI-compatible endpoints. The model catalog ships with each release, and the extension makes no calls home.
- The extension is published to the VS Code Marketplace and Open VSX only after personal mode works and the trademark search for "Posterra" is clear, with the founder's approval at that time. The other decisions are in [posterra-code-next.md](../posterra-code-next.md#decisions-founder-2026-12-12).
