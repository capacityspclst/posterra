// Personal mode: Posterra Code with the developer's own key for Anthropic,
// OpenAI, Google Gemini or another OpenAI-compatible service, and no Posterra
// (ADR-0023). The key stays in VS Code's secret storage and goes only to that
// service. Models come from the catalog shipped with the extension and the
// service's model list; spend is worked out on this computer against a monthly
// budget the developer sets; action checks are local guidance; tools come
// from the developer's own MCP servers.

import type Anthropic from "@anthropic-ai/sdk";
import { anthropicChat, anthropicClient, anthropicModels } from "../anthropic";
import { budgetView } from "../budget";
import { findModel, offeredModels, rolePicks, type PriceOverrides, type Provider } from "../catalog";
import { guidance } from "../guidance";
import { chat, classify, ModelError } from "../llm";
import { type Fetch, PosterraError } from "../posterra";
import type { Backend, ModelClient, Setup, SpendMeter, ToolSource } from "./types";

/** The part of VS Code's Memento the ledger needs. */
export interface Store {
  get<T>(key: string, fallback: T): T;
  update(key: string, value: unknown): Thenable<void> | Promise<void>;
}

/** The service personal mode uses and its address. */
export interface PersonalConnection {
  provider: Provider;
  /** The service's OpenAI-compatible base URL, or Anthropic's API address. */
  baseUrl: string;
}

/**
 * What personal mode needs: the service, the key, the monthly budget and price overrides, storage for
 * spend, and the developer's own MCP servers.
 */
export interface PersonalOptions {
  connection(): PersonalConnection | null;
  key(): Promise<string | undefined>;
  /** The monthly budget in US dollars; 0 for none (posterra.personal.monthlyBudget). */
  budget(): number;
  /** posterra.personal.prices */
  prices(): PriceOverrides;
  store: Store;
  fetcher?: Fetch;
  /** Tests pass a client that talks to a fake server. */
  anthropic?: (key: string) => Anthropic;
  /** The developer's own MCP servers (../mcp-local.ts). None when left out. */
  tools?: ToolSource;
  now?: () => Date;
}

const LEDGER_KEY = "posterra.personal.spend";
const LIST_TTL_MS = 10 * 60_000;

function month(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function nextMonth(d: Date): string {
  return new Date(d.getFullYear(), d.getMonth() + 1, 1).toISOString();
}

/**
 * This computer's spend in personal mode, by calendar month, kept in the
 * extension's storage so it lasts across windows and restarts.
 */
export class LocalLedger implements SpendMeter {
  constructor(
    private readonly store: Store,
    private readonly budget: () => number,
    private readonly now: () => Date = () => new Date(),
  ) {}

  /** Spent this month, in US dollars. */
  total(): number {
    const saved = this.store.get<{ month?: string; usd?: number }>(LEDGER_KEY, {});
    return saved.month === month(this.now()) && Number.isFinite(saved.usd) ? Math.max(0, saved.usd ?? 0) : 0;
  }

  limit(): number | null {
    const b = Number(this.budget());
    return Number.isFinite(b) && b > 0 ? b : null;
  }

  update(): void {
    // Nothing reports spend from outside: the ledger is the record.
  }

  add(usd: number): void {
    if (!(usd > 0)) return;
    void this.store.update(LEDGER_KEY, { month: month(this.now()), usd: this.total() + usd });
  }

  budgetNow(): Setup["budget"] {
    return { limit_usd: this.limit(), period: "1mo", spent_usd: this.total(), resets_at: nextMonth(this.now()) };
  }

  view(_setup: Setup | null, thresholds: readonly [number, number, number]) {
    return budgetView(this.budgetNow(), 0, thresholds, this.now().getTime(), true);
  }
}

/**
 * An OpenAI-compatible service's base address, as entered: "localhost:11434/v1"
 * becomes "http://localhost:11434/v1"; a pasted ".../chat/completions" is cut
 * back to its base. Addresses with a user name or password are refused.
 */
export function serviceUrl(raw: string): string {
  let url = (raw || "").trim();
  if (!url) return "";
  if (!/^https?:\/\//i.test(url)) url = `${/^(localhost|127\.|\[::1\])/i.test(url) ? "http" : "https"}://${url}`;
  try {
    const u = new URL(url);
    if (u.username || u.password || u.search || u.hash) return "";
    const path = u.pathname.replace(/\/+$/, "").replace(/\/(chat\/completions|models)$/i, "");
    return `${u.protocol}//${u.host}${path}`;
  } catch {
    return "";
  }
}

function hint(key: string): string {
  return key ? `…${key.slice(-4)}` : "no key";
}

/** IDs from an OpenAI-compatible GET /models. Gemini's start with "models/". */
export async function compatibleModels(baseUrl: string, key: string, provider: string, fetcher: Fetch = fetch): Promise<string[] | null> {
  let res: Response;
  try {
    res = await fetcher(`${baseUrl.replace(/\/+$/, "")}/models`, {
      headers: { Accept: "application/json", ...(key ? { Authorization: `Bearer ${key}` } : {}) },
      signal: AbortSignal.timeout(20_000),
    });
  } catch (err) {
    throw new ModelError("network", `${provider} couldn't be reached at ${baseUrl}: ${err instanceof Error ? err.message : String(err)}`);
  }
  if (res.status === 404 || res.status === 405) return null; // the service doesn't list models
  if (!res.ok) throw classify(res.status, await res.text().catch(() => ""), provider);
  try {
    const body = (await res.json()) as { data?: { id?: unknown }[]; models?: { id?: unknown; name?: unknown }[] };
    const rows = body.data ?? body.models ?? [];
    return rows.map((r) => String(r.id ?? (r as { name?: unknown }).name ?? "").replace(/^models\//, "")).filter(Boolean);
  } catch {
    return null;
  }
}

/** A failed setup, in the terms the controller shows. */
function setupError(err: unknown): PosterraError {
  if (err instanceof PosterraError) return err;
  if (err instanceof ModelError) {
    if (err.kind === "auth") return new PosterraError("unauthorized", err.message, err.status);
    if (err.kind === "network" || err.kind === "rate") return new PosterraError("offline", err.message, err.status);
    return new PosterraError("bad-response", err.message, err.status);
  }
  return new PosterraError("offline", err instanceof Error ? err.message : String(err));
}

/**
 * The backend for personal mode: models from the service and the catalog, spend kept on this computer,
 * local guidance for checks, and the developer's own MCP servers.
 */
export function personalBackend(o: PersonalOptions): Backend & { spend: LocalLedger } {
  const now = o.now ?? (() => new Date());
  const ledger = new LocalLedger(o.store, o.budget, now);
  let listed: { at: number; id: string; ids: string[] | null } | null = null;
  let clients: { key: string; client: Anthropic } | null = null;

  const anthropic = (key: string): Anthropic => {
    if (clients?.key !== key) clients = { key, client: o.anthropic ? o.anthropic(key) : anthropicClient({ key, fetcher: o.fetcher }) };
    return clients.client;
  };

  const signedIn = async (): Promise<{ c: PersonalConnection; key: string }> => {
    const c = o.connection();
    if (!c) throw new PosterraError("signed-out", "Choose a service and sign in to start.");
    const key = (await o.key()) ?? "";
    if (!key && !c.provider.keyOptional) throw new PosterraError("signed-out", `Sign in with your ${c.provider.name} key to start.`);
    return { c, key };
  };

  const list = async (c: PersonalConnection, key: string, fresh: boolean): Promise<string[] | null> => {
    const id = `${c.provider.id} ${c.baseUrl} ${key}`;
    if (!fresh && listed && listed.id === id && Date.now() - listed.at < LIST_TTL_MS) return listed.ids;
    const ids = c.provider.api === "anthropic" ? await anthropicModels(anthropic(key)) : await compatibleModels(c.baseUrl, key, c.provider.name, o.fetcher);
    listed = { at: Date.now(), id, ids };
    return ids;
  };

  const models: ModelClient = {
    async chat(req) {
      const { c, key } = await signedIn().catch(() => {
        throw new ModelError("auth", "Sign in to continue.");
      });
      const limit = ledger.limit();
      if (limit !== null && ledger.total() >= limit) {
        throw new ModelError(
          "budget",
          "Your monthly budget in Posterra Code is used up, so it paused model calls. Raise posterra.personal.monthlyBudget in settings to keep going.",
        );
      }
      if (c.provider.api === "anthropic") return anthropicChat(anthropic(key), req, findModel("anthropic", req.model));
      return chat({ ...req, baseUrl: c.baseUrl, key, client: "", provider: c.provider.name, fetcher: o.fetcher });
    },
  };

  let firstLoad = true;
  return {
    kind: "personal",
    setup: {
      async load(): Promise<Setup> {
        try {
          const { c, key } = await signedIn();
          const ids = await list(c, key, firstLoad);
          firstLoad = false;
          if (!ids && c.provider.id === "compatible") {
            throw new PosterraError("bad-response", `${c.baseUrl} didn't list its models, so Posterra Code can't tell which to use. Check the address: it usually ends in /v1.`);
          }
          const offered = offeredModels(c.provider, ids, o.prices());
          if (!offered.length) throw new PosterraError("bad-response", `Your ${c.provider.name} key reaches no chat models Posterra Code can use.`);
          const picks = rolePicks(c.provider.id, offered.map((m) => m.alias));
          return {
            version: 1,
            user: c.provider.id === "compatible" ? new URL(c.baseUrl).host : `your ${c.provider.name} key`,
            gateway: { url: c.baseUrl, openai_base_url: c.baseUrl, mcp_url: "" },
            models: offered,
            defaults: picks,
            rules: "",
            actions: { check: true, url: "", fail: "open" },
            budget: ledger.budgetNow(),
            key: { hint: hint(key), expires_at: null },
            refresh_seconds: 300,
          };
        } catch (err) {
          throw setupError(err);
        }
      },
    },
    models,
    checks: { check: async (action) => guidance(action) },
    spend: ledger,
    tools: o.tools ?? { load: async () => null },
  };
}
