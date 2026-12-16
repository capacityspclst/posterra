// Personal mode's model catalog: the services Posterra Code can sign in to,
// and the models it knows, with their limits and prices. It ships with each
// release; the extension makes no calls home (ADR-0023, decision 4). Models a
// key reaches that aren't listed here are still offered, marked "price unknown".
// No Node or VS Code imports, so tests and the panel can use it.

import type { ModelInfo } from "./protocol";

/** When the prices and model names below were last checked against each provider's pages. */
export const CATALOG_CHECKED = "2026-12-12";

/** The services personal mode can use: Anthropic, OpenAI, Google Gemini, or any OpenAI-compatible service. */
export type ProviderId = "anthropic" | "openai" | "gemini" | "compatible";
/** What a step asks of the model: plan, act or a fast side job. */
export type Role = "plan" | "act" | "fast";

/** A service personal mode can sign in to, and how it is called. */
export interface Provider {
  id: ProviderId;
  /** The name people know it by, used in messages: "OpenAI didn't accept your key." */
  name: string;
  /** Which connector talks to it. */
  api: "anthropic" | "openai";
  /** Fixed for the named providers; the developer enters it for other services. */
  baseUrl: string;
  /** Where to create a key. */
  keyPage: string;
  keyPlaceholder: string;
  /** Some local servers (Ollama, LM Studio, vLLM) need no key. */
  keyOptional?: boolean;
}

/** The services personal mode knows. */
export const PROVIDERS: Record<ProviderId, Provider> = {
  anthropic: {
    id: "anthropic",
    name: "Anthropic",
    api: "anthropic",
    baseUrl: "https://api.anthropic.com",
    keyPage: "https://platform.claude.com/settings/keys",
    keyPlaceholder: "sk-ant-…",
  },
  openai: {
    id: "openai",
    name: "OpenAI",
    api: "openai",
    baseUrl: "https://api.openai.com/v1",
    keyPage: "https://platform.openai.com/api-keys",
    keyPlaceholder: "sk-…",
  },
  gemini: {
    id: "gemini",
    name: "Google Gemini",
    api: "openai",
    // Google's OpenAI-compatible endpoint (ADR-0023, decision 3).
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai",
    keyPage: "https://aistudio.google.com/apikey",
    keyPlaceholder: "AIza…",
  },
  compatible: {
    id: "compatible",
    name: "Your service",
    api: "openai",
    baseUrl: "",
    keyPage: "",
    keyPlaceholder: "Leave empty if the service needs no key",
    keyOptional: true,
  },
};

/**
 * A model in the catalog, with its limits, prices per million tokens and the roles it is the first pick
 * for.
 */
export interface CatalogModel {
  id: string;
  provider: ProviderId;
  name: string;
  /** One short line on what it's good for. */
  note: string;
  context: number;
  maxOutput: number;
  /** US dollars per million tokens. */
  input: number;
  output: number;
  cacheRead: number | null;
  cacheWrite: number | null;
  reasoning: boolean;
  /** The roles this model is the first pick for. */
  roles: Role[];
  /** Anthropic: adaptive thinking with conversation-bound thinking blocks. */
  adaptiveThinking?: boolean;
  /** Anthropic: the server re-runs a declined request on a fallback model. */
  fallbacks?: boolean;
}

const M = 1_000_000;

/** Every model personal mode knows, by provider. */
export const CATALOG: CatalogModel[] = [
  // Anthropic: prices from Anthropic's model table (cache writes are the 5-minute rate).
  {
    id: "claude-opus-5-5",
    provider: "anthropic",
    name: "Claude Opus 5.5",
    note: "Strongest for planning and hard changes",
    context: M,
    maxOutput: 128_000,
    input: 4,
    output: 20,
    cacheRead: 0.2,
    cacheWrite: 5,
    reasoning: true,
    roles: ["plan"],
    adaptiveThinking: true,
    fallbacks: true,
  },
  {
    id: "claude-sonnet-5-5",
    provider: "anthropic",
    name: "Claude Sonnet 5.5",
    note: "Everyday coding at a moderate price",
    context: M,
    maxOutput: 128_000,
    input: 2,
    output: 10,
    cacheRead: 0.1,
    cacheWrite: 2.5,
    reasoning: true,
    roles: ["act"],
    adaptiveThinking: true,
    fallbacks: true,
  },
  {
    id: "claude-haiku-5-5",
    provider: "anthropic",
    name: "Claude Haiku 5.5",
    note: "Fast and cheap for small jobs (prompts over 100K tokens cost 5×)",
    context: M,
    maxOutput: 128_000,
    input: 0.1,
    output: 0.5,
    cacheRead: 0.01,
    cacheWrite: 0.125,
    reasoning: true,
    roles: ["fast"],
    adaptiveThinking: true,
  },
  {
    id: "claude-fable-5-2",
    provider: "anthropic",
    name: "Claude Fable 5.2",
    note: "Anthropic's most capable model, at twice Opus's price",
    context: M,
    maxOutput: 128_000,
    input: 8,
    output: 40,
    cacheRead: 0.2,
    cacheWrite: 10,
    reasoning: true,
    roles: [],
    adaptiveThinking: true,
    fallbacks: true,
  },
  // OpenAI: standard-tier prices for inputs up to 272K tokens.
  {
    id: "gpt-6.3-astra",
    provider: "openai",
    name: "GPT-6.3 Astra",
    note: "OpenAI's flagship for complex reasoning and coding",
    context: 1_050_000,
    maxOutput: 128_000,
    input: 8,
    output: 40,
    cacheRead: 0.4,
    cacheWrite: null,
    reasoning: true,
    roles: ["plan"],
  },
  {
    id: "gpt-6.2-sol",
    provider: "openai",
    name: "GPT-6.2 Sol",
    note: "Everyday coding and agents",
    context: 1_050_000,
    maxOutput: 128_000,
    input: 2,
    output: 10,
    cacheRead: 0.1,
    cacheWrite: null,
    reasoning: true,
    roles: ["act"],
  },
  {
    id: "gpt-6.1-terra",
    provider: "openai",
    name: "GPT-6.1 Terra",
    note: "Fast and efficient",
    context: 1_050_000,
    maxOutput: 128_000,
    input: 1,
    output: 5,
    cacheRead: 0.05,
    cacheWrite: null,
    reasoning: true,
    roles: [],
  },
  {
    id: "gpt-6-luna",
    provider: "openai",
    name: "GPT-6 Luna",
    note: "Cheapest, for focused small jobs",
    context: 1_050_000,
    maxOutput: 128_000,
    input: 0.1,
    output: 0.5,
    cacheRead: 0.01,
    cacheWrite: null,
    reasoning: true,
    roles: ["fast"],
  },
  // Google Gemini: paid-tier prices for prompts up to 200K tokens.
  {
    id: "gemini-4-carbon",
    provider: "gemini",
    name: "Gemini 4 Carbon",
    note: "Google's strongest for complex software engineering",
    context: M,
    maxOutput: 64_000,
    input: 4,
    output: 20,
    cacheRead: 0.2,
    cacheWrite: null,
    reasoning: true,
    roles: ["plan"],
  },
  {
    id: "gemini-4-neon",
    provider: "gemini",
    name: "Gemini 4 Neon",
    note: "Strong and quick",
    context: M,
    maxOutput: 64_000,
    input: 3,
    output: 15,
    cacheRead: 0.15,
    cacheWrite: null,
    reasoning: true,
    roles: [],
  },
  {
    id: "gemini-4-hydrogen",
    provider: "gemini",
    name: "Gemini 4 Hydrogen",
    note: "Everyday coding and agents",
    context: M,
    maxOutput: 64_000,
    input: 1.5,
    output: 7.5,
    cacheRead: 0.075,
    cacheWrite: null,
    reasoning: true,
    roles: ["act"],
  },
  {
    id: "gemini-3.5-flash-lite",
    provider: "gemini",
    name: "Gemini 3.5 Flash-Lite",
    note: "Cheapest, for focused small jobs",
    context: M,
    maxOutput: 64_000,
    input: 0.3,
    output: 2.5,
    cacheRead: 0.03,
    cacheWrite: null,
    reasoning: true,
    roles: ["fast"],
  },
];

/** Price overrides from the posterra.personal.prices setting, per million tokens. */
export type PriceOverrides = Record<string, { input?: number; output?: number; cacheRead?: number; cacheWrite?: number }>;

/** The catalog's models for one provider. */
export function catalogFor(provider: ProviderId): CatalogModel[] {
  return CATALOG.filter((m) => m.provider === provider);
}

/** A catalog model by provider and id. */
export function findModel(provider: ProviderId, id: string): CatalogModel | undefined {
  return CATALOG.find((m) => m.provider === provider && m.id === id);
}

// Models a key lists that can't run a coding agent: embeddings, speech,
// images, moderation and the like.
const NOT_CHAT = /embed|tts|whisper|transcri|dall-e|image|imagen|audio|realtime|moderation|speech|sora|veo|search|computer-use|aqa|babbage|davinci|lyria|-live/i;

/** Whether a listed model ID looks like a chat model. */
export function looksLikeChat(id: string): boolean {
  return !NOT_CHAT.test(id);
}

function price(n: unknown): number | null {
  return typeof n === "number" && Number.isFinite(n) && n >= 0 ? n : null;
}

/** A catalog model, or a listed one the catalog doesn't know, in the shape the panel and the agent use. */
export function toModelInfo(provider: Provider, id: string, overrides: PriceOverrides = {}): ModelInfo {
  const m = findModel(provider.id, id);
  const o = overrides[id] ?? {};
  const input = price(o.input) ?? m?.input ?? null;
  const output = price(o.output) ?? m?.output ?? null;
  const known = input !== null && output !== null;
  return {
    alias: id,
    type: "chat",
    description: m ? `${m.name}: ${m.note}` : known ? id : `${id} (price unknown)`,
    location: provider.name,
    context_window: m?.context ?? null,
    max_output_tokens: m?.maxOutput ?? null,
    tool_calling: m ? true : null,
    vision: null,
    reasoning: m?.reasoning ?? null,
    input_cost_per_mtok: input,
    output_cost_per_mtok: output,
    cache_read_cost_per_mtok: price(o.cacheRead) ?? m?.cacheRead ?? null,
    cache_write_cost_per_mtok: price(o.cacheWrite) ?? m?.cacheWrite ?? null,
    agent_check: null,
  };
}

/**
 * The models to offer: catalog models the key reaches first (in catalog order),
 * then other chat models it lists. With no listing (the service doesn't list
 * models), the provider's whole catalog.
 */
export function offeredModels(provider: Provider, listed: string[] | null, overrides: PriceOverrides = {}, limit = 60): ModelInfo[] {
  const catalog = catalogFor(provider.id).map((m) => m.id);
  if (!listed) return catalog.map((id) => toModelInfo(provider, id, overrides));
  const reach = new Set(listed);
  const known = catalog.filter((id) => reach.has(id));
  const others = [...reach].filter((id) => !catalog.includes(id) && looksLikeChat(id)).sort();
  return [...known, ...others].slice(0, limit).map((id) => toModelInfo(provider, id, overrides));
}

/** The first pick for each role among the offered models. */
export function rolePicks(provider: ProviderId, offered: string[]): Record<Role, string> {
  const pick = (role: Role): string => catalogFor(provider).find((m) => m.roles.includes(role) && offered.includes(m.id))?.id ?? "";
  const first = catalogFor(provider).find((m) => offered.includes(m.id))?.id ?? offered[0] ?? "";
  const act = pick("act") || first;
  return { plan: pick("plan") || act, act, fast: pick("fast") || act };
}
