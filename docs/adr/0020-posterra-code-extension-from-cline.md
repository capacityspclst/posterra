# ADR-0020: Posterra Code, a VS Code extension forked from Cline

**Status:** Proposed, staged (2026-12-02: stock tools first, then a companion extension, then the fork on customer demand; see [vscode-extension.md](../vscode-extension.md)) · **Date:** 2026-12-01

## Context

Developers' AI coding tools sit outside Posterra. Posterra can put their model calls behind the gateway with a key, but not what the agent does: terminal commands, file writes and MCP tools. Posterra also can't manage those tools' settings or show them in the agent inventory. Cline is a leading open source coding agent (Apache-2.0). Its extension already has the client side of organisation control: remote settings with lock icons, rules, approved providers, MCP controls and OpenTelemetry. The server side is Cline's hosted, proprietary console.

## Decision

- Build **Posterra Code** as a fork of Cline in its own repository, Apache-2.0, with Cline's account, providers, telemetry, marketplace and branding replaced by Posterra.
- Point Cline's remote-config client at a new **Platform API** (`/api/ide/config`, `/api/ide/session`, `/api/ide/actions/check`), so Posterra is the control plane.
- Add a policy target for **IDE actions** on the existing OPA engine, and an **IDE agent** kind in the agent inventory.
- Keep the fork's diff thin and rebase it on Cline releases monthly. Before the fork grows, spike on building on Cline's SDK packages instead.
- Keep the extension fully open source. Paid features are enforced on the server.

The full plan is in [vscode-extension.md](../vscode-extension.md).

## Consequences

- Developers get one sign-in, approved models and Posterra's records with no keys to manage. Admins get policy over agent actions, not just prompts.
- Posterra takes on the cost of following a fast-moving upstream. The thin diff, the CI rebase and the SDK spike are there to contain it.
- No Cline trademark can be used. The extension needs its own name, icon and publisher.
- Without the fork, stock Cline still works through Posterra (Phase 0). The fork adds governance, not basic access.
