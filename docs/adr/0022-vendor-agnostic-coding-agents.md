# ADR-0022: Coding agents use one Posterra key, whatever the model provider

**Status:** Accepted · **Date:** 2026-12-11 · Updates [ADR-0020](0020-posterra-code-extension-from-cline.md)

## Context

The plan in [vscode-extension.md](../vscode-extension.md) puts a companion extension beside existing coding agents, and ADR-0020 adds a Cline fork if customers ask for one. The founder also wants a Posterra agent harness: Posterra's own agent loop, with policy enforced inside the loop rather than through each agent's hooks. Organisations run Posterra in front of different model providers, often several at once, and change them over time. A client that knows about a provider breaks when the provider changes, and it lets a developer route around the gateway.

## Decision

- The extension, the harness and any other Posterra client use **one credential: a Posterra-issued key**. Today that is the developer's coding-tools key. They never hold a provider key, whatever is behind the gateway.
- Clients see **model aliases** that name a role (`agent-default`, `agent-reasoning`, `agent-fast`), never a vendor's model name. Admins can change the models behind an alias without touching a client.
- Posterra publishes **what each alias can do**: context window, output limit, tool calling, vision, reasoning, price and an agent check. Clients adapt to the alias instead of to a vendor ([ide-api.md](../ide-api.md)).
- The harness talks to the gateway only in the **OpenAI-compatible chat completions format with tools**, and gets tools through **MCP**. It uses no vendor agent SDK.
- Third-party agents (Cline, Continue, Cursor, Claude Code) are set up through the same key and endpoints.
- Clients check actions with `POST /api/ide/actions/check`, against policies at a new **ide** point on the existing policy engine (ADR-0014).

## Consequences

- A provider change is an alias change in the console. No client is updated or reconfigured.
- Clients can only use features that the OpenAI-compatible format and the alias capabilities describe. Vendor-only features (for example a provider's own prompt caching controls) are out of reach unless the gateway exposes them.
- Capability data can be incomplete, especially for local models. The agent check measures the one capability coding agents need most (a tool-call round trip), and admins can set the rest.
- The Cline fork in ADR-0020 stays a later option. The harness, if built, takes its place as Posterra's own agent.
