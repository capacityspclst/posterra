# ADR-0008: Posterra Connector Hub instead of Activepieces for enterprise connectors

**Status:** Accepted · **Date:** 2026-11-30 · Supersedes [ADR-0003](0003-integration-layer.md)

## Context

Posterra needs easy, governed connections to the systems agents most often need: Microsoft Entra ID (people and groups through Microsoft Graph), ServiceNow, Workday and Salesforce. Admins should set each one up **once, in the Posterra Admin Console** ([ADR-0005](0005-unified-admin-console.md)). Builders should use those connections as approved Studio components and agent tools. ADR-0003 proposed Activepieces (MIT community edition) for this. When we looked at it in detail:

- **SSO, API keys and multi-project admin** are in Activepieces' paid edition. Admins would have to manage connections in a second UI, which breaks the one-console goal.
- **Workday has no piece**, and ServiceNow coverage is thin. The first batch would need custom pieces anyway.
- **Memory.** It adds about 1 to 2 GB (app, workers, its own queue) to a DGX Spark that is already tight.
- **Governance.** Posterra's rules (workspaces, read vs. write, draft vs. published agents, the audit log) would sit in front of a second permission model.

## Decision

Build a small **Connector Hub** in the Platform API code base, running as its own Deployment from the same image.

- **Connector.** A type of system (`microsoft-graph`, `servicenow`, `workday`, `salesforce`, `rest`, `mcp`). Each one declares its settings, how it signs in, and typed **actions** (JSON Schema arguments), each marked **read** or **write**.
- **Connection.** One configured instance. Admins create it on the console's **Connections** page.
  - **Secrets** are encrypted at rest and write-only, or are a `${secret:name}` reference to a mounted Secret (enterprise: synced from Key Vault or OpenBao by External Secrets).
  - Admins choose the approved actions and whether changes are allowed.
  - Admins choose the workspaces that can use it, what draft agents may do (none, read, or full), and a rate limit.
- **The Hub enforces the rules.** Every call goes through `hub.invoke()`, which:
  - checks the rules,
  - validates the arguments,
  - signs the request (OAuth 2.0 client credentials or refresh token where the system supports it, otherwise basic or API key),
  - records the call (who, which agent, which action, the outcome, the timing and the W3C trace id; never the data).
- **MCP is the tool interface.** Each connection is an MCP server at `connectors.<domain>/mcp/<id>`, and `/mcp` serves all the connections the caller may use. Both use Streamable HTTP and a Posterra access token. Langflow's MCP client, LangGraph (Phase 5) and outside MCP clients all see the same governed tools.
- **Studio.** The **Posterra Connector** component gives an agent a connection's actions as tools (Tool Mode), or runs one action directly. Langflow's own Actions table lets builders switch individual tools off.
- **Vendor MCP servers.** The `mcp` connector brings ServiceNow's, Salesforce's or Microsoft's own MCP servers, or any other, under the same approvals and audit. Tools marked `readOnlyHint` count as reads, and every other tool counts as a write until an admin decides otherwise.
- **Entra ID, two ways.** Sign-in stays a Keycloak identity provider. The console's **Entra ID sign-in** tab now creates or updates it through the Keycloak admin API, and can reuse the app registration of the Entra ID connection. Data access (users, managers, groups) is the `microsoft-graph` connector.

## Consequences

- Admins work in one place, and the rules and audit are Posterra's own.
- The Hub is the single egress point to SaaS systems. That makes it the place to attach the Phase 2 egress NetworkPolicy and tracing.
- We maintain the connectors ourselves. Each one is a small Python module against a stable public API. A **REST** connector (limited to allowed paths) and an **MCP** connector cover the long tail until a dedicated connector exists.
- Calls run as a service identity (the app registration or integration user), so the system's own permissions for that identity still apply. Acting as the signed-in person (OAuth on-behalf-of or token exchange) is future work.
- Activepieces can still be added later for citizen-built workflows behind the MCP connector, with no change for agents.
- A mock of the four systems (`posterra-platform mock-saas`) ships for tests, CI and demos before real tenants exist.
