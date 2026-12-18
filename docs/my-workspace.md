# My workspace

My workspace is the part of the console for everyone who signs in to Posterra. Most people, builders included, see only My workspace. Admins, compliance officers and reviewers also have their own console (Admin console, Compliance or Reviews), and switch between it and My workspace with the switch at the top of the page.

It has three pages of its own, plus **Skills** for builders, reviewers and admins, and **Releases** and **Docs** for everyone.

| Page | What you do there |
|---|---|
| [My agents](#my-agents) | See the agents you own, where each one is in review, and confirm the ones you still need. Builders create agents from here. |
| [Access & requests](#access--requests) | Request a key for a coding tool, collect it once approved, and copy the setup for Posterra Code and other tools. |
| [My usage & privacy](#my-usage--privacy) | See your own AI use and spend, your keys and their limits, the policies that apply to you, and what Posterra keeps about you. |

## My agents

**Agents you own** lists every agent in the inventory with you as its owner, wherever it was built: Posterra Studio or a platform Posterra reads agents from, such as Copilot Studio. Each card shows whether the agent is live, switched off, frozen or retired.

Posterra asks owners to confirm their agents are still needed every quarter. When a confirmation is due, the card shows **Confirmation overdue** and a **Confirm still needed** button, and overdue agents are listed first. Under **Ownership settings** you can confirm early or **Switch off agent**. Switching off asks you to confirm first, because people and workflows that rely on the agent may stop working. Both are recorded in the audit log.

If you're a builder:
- **Create an agent** opens Studio with a guide to building your first agent from an approved template, and **Open Studio drafts** takes you to your drafts.
- **Publishing requests**, above the list, follows each agent you've submitted for review: waiting for review, changes requested (with the reviewer's feedback), or ready to publish, with a button that opens the draft. See [Approvals](approvals.md).

## Access & requests

**Coding tools** gets you a key that connects Posterra Code, Cline, Continue, Cursor, Claude Code or any OpenAI-compatible tool to Posterra. Your coding then:
- uses the models your organisation approved;
- counts against your budget;
- follows your organisation's policies;
- shows up on [My usage & privacy](#my-usage--privacy).

The same key gives your coding agent your organisation's connections as MCP tools.

1. **Request a key.** Choose **Connect a coding tool**, pick the tool, say what you'll use it for (at least a sentence, so the approver knows) and, if you like, the monthly budget you expect. The admin sets the actual limit.
2. **Wait for approval.** A platform admin approves the request on **Approvals** or says why not. If your organisation connected ServiceNow, the request also goes there as a catalog request or ticket, and is approved there first. You can withdraw a request while it waits.
3. **Collect the key.** Once it's approved, the page shows **Your key is approved**. Collect it and copy it straight away: Posterra shows it only once and doesn't keep it.
4. **Set up your tool.** Choose the tool's tab and follow the steps. While the page is open, the setup already includes your key and the gateway address. For Posterra Code, the steps link to its [GitHub release](posterra-code.md) and show where to paste the address and key.

Once you have a key, the page shows its models, expiry and budget, and how much of the budget you have used. From there you can:
- **Request model access, budget or renewal:** the change keeps the same key once approved.
- **Request a new key:** the new key replaces the current one when it's approved.
- **Revoke my key:** every tool that uses it stops working at once.

If you choose, the console reminds you when a key reaches 80% of its budget or expires within seven days. The reminders are a setting in this browser only.

Admins set up what developers can use on **Coding agents**: models, tools, rules and guidance levels. See [Coding tools](coding-tools.md).

## My usage & privacy

This page shows you the same figures about yourself that admins see for everyone, for the last 30 days. It shows metadata only, never the text of your prompts.

- **Totals:** your model calls and tokens, your spend, how many keys you have, and how many of your calls a policy blocked.
- **Your use:** spend per day, then calls and spend by model, and by the agent or key they came through.
- **Your keys and limits:** each key's models, its 30-day spend and its expiry. Select **Access and requests** on a key to:
  - check whether it can reach a given model, and if not, why: expired, blocked, key budget used up, workspace budget used up, or model not allowed;
  - see its budget for the current period and when that resets;
  - ask for different models, a different budget or a renewal.

  An approved change keeps the same secret. A workspace budget or a manual block can still stop calls.
- **Policies that apply to you:** each live policy, whether it is enforced or only logged, and what it checks. Below that, **What they did on your calls** lists each call a policy flagged, blocked or redacted, and why.
- **AI apps Posterra found you using:** AI apps outside Posterra, found by its [AI estate](ai-estate.md) scans, and whether your organisation approved, onboarded or blocked them.
- **What Posterra keeps:** whether your organisation keeps the text of model calls as a legal record ([prompt records](legal-discovery.md)), for how long, and who can search it.

### The same information through the API

A signed-in person can read their own figures with `GET /api/my-ai`. For one of their keys, `GET /api/my-ai/keys/{key_id}/access?model={alias}` answers whether that key can reach a model. Its `reasons` array can hold several of these codes:
- `expired`
- `blocked`
- `key_budget_exhausted`
- `workspace_budget_exhausted`
- `model_outside_scope`

When spend or workspace usage is missing, Posterra couldn't fully check the limits. The endpoint describes the current settings and usage. Model clients still get the gateway's own errors when a call is refused.
