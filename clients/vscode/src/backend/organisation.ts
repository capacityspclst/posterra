// Organisation mode: everything comes from the organisation's Posterra, with
// one Posterra key (ADR-0022). Setup from GET /api/ide/config, model calls
// through the gateway, action checks from Posterra's policies, the budget
// Posterra reports, and Connector Hub tools.

import { budgetView } from "../budget";
import { chat, ModelError } from "../llm";
import { McpClient } from "../mcp";
import { CLIENT_NAME, type Fetch, Posterra } from "../posterra";
import type { Backend, ModelClient, Setup, SpendMeter, ToolSource } from "./types";

/** What organisation mode needs: the gateway address, the Posterra key and the extension version. */
export interface OrganisationOptions {
  /** The gateway address, as the developer entered it. */
  url(): string;
  key(): Promise<string | undefined>;
  version: string;
  /** Whether Connector Hub tools are wanted (the posterra.connectors.enabled setting). */
  connectors(): boolean;
  fetcher?: Fetch;
  /** The MCP client to use; tests pass a fake. */
  mcp?: (url: string, key: string, client: string) => Pick<McpClient, "listTools" | "callTool">;
}

/**
 * The badge's spend: what Posterra last reported, plus what this window
 * worked out from token counts since. When Posterra reports a new figure,
 * it has caught up, so the window's own estimate starts again from zero.
 */
export class ReportedSpend implements SpendMeter {
  private pending = 0;
  private lastReported: number | null = null;

  update(setup: Setup): void {
    const spent = setup.budget.spent_usd;
    if (spent !== null && spent !== this.lastReported) {
      this.pending = 0;
      this.lastReported = spent;
    }
  }

  add(usd: number): void {
    this.pending += usd;
  }

  view(setup: Setup | null, thresholds: readonly [number, number, number]) {
    return budgetView(setup?.budget, this.pending, thresholds);
  }
}

/**
 * The backend for organisation mode: setup, model calls, checks, spend and tools all through the
 * organisation's Posterra.
 */
export function organisationBackend(o: OrganisationOptions): Backend {
  const api = new Posterra(o.url, o.key, o.version, o.fetcher);
  const client = `${CLIENT_NAME}/${o.version}`;
  // Model calls go to the gateway address the last setup gave.
  let current: Setup | null = null;

  const models: ModelClient = {
    async chat(req) {
      const key = await o.key();
      if (!current || !key) throw new ModelError("auth", "Sign in to Posterra to continue.");
      return chat({ ...req, baseUrl: current.gateway.openai_base_url, key, client, fetcher: o.fetcher });
    },
  };

  const tools: ToolSource = {
    async load(setup) {
      const key = await o.key();
      if (!o.connectors() || !setup.gateway.mcp_url || !key) return null;
      try {
        const hub = (o.mcp ?? ((u, k, c) => new McpClient(u, k, c, o.fetcher)))(setup.gateway.mcp_url, key, client);
        const list = await hub.listTools();
        return list.length ? { tools: list, call: (name, args) => hub.callTool(name, args) } : null;
      } catch {
        return null; // the Hub is optional: coding works without it
      }
    },
  };

  return {
    kind: "organisation",
    setup: {
      async load() {
        current = await api.config();
        return current;
      },
    },
    models,
    checks: { check: (action, fail) => api.check(action, fail) },
    spend: new ReportedSpend(),
    tools,
    orgSkill: (name) => api.skill(name),
  };
}
