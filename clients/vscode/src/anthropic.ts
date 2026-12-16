// Personal mode with an Anthropic key: model calls through Anthropic's Messages
// API, with the official SDK. The agent keeps its conversation in the
// OpenAI-compatible format (src/llm.ts); this file converts it, streams the
// answer back as a Turn, and keeps Anthropic's own record of each assistant
// turn so its thinking blocks go back unchanged on the next request.
//
// Requests use adaptive thinking with summaries shown in the panel, prompt
// caching, and, where the model offers it, the server's refusal fallback. The
// agent rebuilds its system prompt and trims old tool output, which changes the
// conversation's history; `drop_block` tells the API to drop the thinking
// blocks that no longer match instead of refusing the request.

import Anthropic from "@anthropic-ai/sdk";
import type { ModelRequest } from "./backend/types";
import type { CatalogModel } from "./catalog";
import { classify, ModelError, type ChatMessage, type ToolCall, type ToolSpec, type Turn } from "./llm";
import type { Fetch } from "./posterra";

type MessageParam = Anthropic.Beta.Messages.BetaMessageParam;
type BlockParam = Anthropic.Beta.Messages.BetaContentBlockParam;
type StreamParams = Anthropic.Beta.Messages.MessageCreateParamsStreaming;

/** Anthropic's API address, always set so an environment variable can't send the key elsewhere. */
export const ANTHROPIC_URL = "https://api.anthropic.com";
const NAME = "Anthropic";
const THINKING_BETA = "thinking-binding-controls-2026-08-01";
const FALLBACK_BETA = "server-side-fallback-2026-07-01";
/** Output room for models the catalog doesn't know. */
const UNKNOWN_MAX_TOKENS = 16_000;

/** The developer's Anthropic key and, for tests, a fetch and address. */
export interface AnthropicOptions {
  key: string;
  fetcher?: Fetch;
  /** For tests. */
  baseUrl?: string;
  maxRetries?: number;
}

/**
 * An Anthropic client for personal mode, with OpenTelemetry and logging off so conversations stay out
 * of other extensions' traces and the log.
 */
export function anthropicClient(o: AnthropicOptions): Anthropic {
  return new Anthropic({
    apiKey: o.key,
    // Always set: otherwise ANTHROPIC_BASE_URL in the environment would decide
    // where the key goes.
    baseURL: o.baseUrl ?? ANTHROPIC_URL,
    fetch: o.fetcher,
    maxRetries: o.maxRetries ?? 2,
    timeout: 10 * 60 * 1000,
    // Other extensions in the same host may register an OpenTelemetry tracer;
    // conversations stay out of their spans, and out of the log.
    openTelemetry: false,
    logLevel: "off",
  });
}

/** Tool call IDs from other providers may hold characters Anthropic refuses. */
export function safeId(id: string): string {
  return id.replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 64) || "call";
}

function parseArgs(raw: string): Record<string, unknown> {
  try {
    const v = JSON.parse(raw || "{}") as unknown;
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

function isThinking(block: unknown): boolean {
  const t = (block as { type?: string } | null)?.type;
  return t === "thinking" || t === "redacted_thinking";
}

/**
 * The conversation in Messages API form. Assistant turns Anthropic produced go
 * back as they came (thinking blocks only when `thinking` is true); turns from
 * another provider are rebuilt from their text and tool calls. Tool results
 * join one user message, and consecutive messages of one role merge.
 */
export function toAnthropic(messages: ChatMessage[], thinking: boolean): { system: string; messages: MessageParam[] } {
  const system: string[] = [];
  const out: MessageParam[] = [];
  const push = (role: "user" | "assistant", blocks: BlockParam[]) => {
    if (!blocks.length) return;
    const last = out[out.length - 1];
    if (last && last.role === role) (last.content as BlockParam[]).push(...blocks);
    else out.push({ role, content: blocks });
  };
  for (const m of messages) {
    if (m.role === "system") {
      if (m.content.trim()) system.push(m.content);
    } else if (m.role === "user") {
      if (m.content.trim()) push("user", [{ type: "text", text: m.content }]);
    } else if (m.role === "tool") {
      push("user", [{ type: "tool_result", tool_use_id: safeId(m.tool_call_id), content: m.content || "(no output)" }]);
    } else if (m.native?.provider === "anthropic") {
      const blocks = (m.native.content as BlockParam[]).filter((b) => thinking || !isThinking(b));
      // A turn of thinking alone can't be sent back as a message on its own.
      if (blocks.some((b) => !isThinking(b))) push("assistant", blocks);
    } else {
      const blocks: BlockParam[] = [];
      if (m.content?.trim()) blocks.push({ type: "text", text: m.content });
      for (const c of m.tool_calls ?? []) {
        blocks.push({ type: "tool_use", id: safeId(c.id), name: c.function.name, input: parseArgs(c.function.arguments) });
      }
      push("assistant", blocks);
    }
  }
  if (out[0]?.role === "assistant") out.unshift({ role: "user", content: [{ type: "text", text: "Continue." }] });
  return { system: system.join("\n\n"), messages: out };
}

/** Tool specs in Anthropic's format. */
export function toAnthropicTools(tools: ToolSpec[]): Anthropic.Beta.Messages.BetaTool[] {
  return tools.map((t) => ({
    name: t.function.name,
    description: t.function.description,
    input_schema: { ...t.function.parameters, type: "object" },
  }));
}

/** The request body for one turn. */
export function anthropicParams(req: ModelRequest, model: CatalogModel | undefined): StreamParams {
  const adaptive = model?.adaptiveThinking === true;
  const { system, messages } = toAnthropic(req.messages, adaptive);
  const betas: string[] = [];
  const params: StreamParams = {
    model: req.model,
    max_tokens: req.maxTokens ?? (model ? Math.min(model.maxOutput, 64_000) : UNKNOWN_MAX_TOKENS),
    messages,
    stream: true,
    // Caches the longest stable prefix: tools, the system prompt and history.
    cache_control: { type: "ephemeral" },
  };
  if (system) params.system = system;
  if (req.tools.length) params.tools = toAnthropicTools(req.tools);
  if (adaptive) {
    params.thinking = { type: "adaptive", display: "summarized", block_binding: { prefix_mismatch_behavior: "drop_block" } };
    betas.push(THINKING_BETA);
  }
  if (model?.fallbacks) {
    params.fallbacks = "default";
    betas.push(FALLBACK_BETA);
  }
  if (betas.length) params.betas = betas;
  return params;
}

function apiMessage(err: InstanceType<typeof Anthropic.APIError>): string {
  const body = err.error as { error?: { message?: string } } | undefined;
  return body?.error?.message || err.message;
}

/** Turns an SDK error into one the developer can act on. */
export function anthropicError(err: unknown, signal?: AbortSignal): ModelError {
  if (err instanceof ModelError) return err;
  if (signal?.aborted || err instanceof Anthropic.APIUserAbortError) return new ModelError("cancelled", "Stopped.");
  if (err instanceof Anthropic.APIConnectionError) {
    return new ModelError("network", `${NAME} couldn't be reached: ${err.message}`);
  }
  if (err instanceof Anthropic.APIError) return classify(err.status ?? 0, apiMessage(err), NAME);
  return new ModelError("network", `The answer from ${NAME} was cut off: ${err instanceof Error ? err.message : String(err)}`);
}

/** One streamed turn with tools. */
export async function anthropicChat(client: Anthropic, req: ModelRequest, model: CatalogModel | undefined): Promise<Turn> {
  const params = anthropicParams(req, model);
  let content = "";
  let reasoning = "";
  try {
    const stream = client.beta.messages.stream(params, { signal: req.signal });
    for await (const ev of stream) {
      if (ev.type === "content_block_start") {
        // Separate a new block from the text already shown.
        if (ev.content_block.type === "text" && content) {
          content += "\n\n";
          req.onText?.("\n\n");
        } else if (ev.content_block.type === "thinking" && reasoning) {
          reasoning += "\n\n";
          req.onReasoning?.("\n\n");
        }
      } else if (ev.type === "content_block_delta") {
        if (ev.delta.type === "text_delta") {
          content += ev.delta.text;
          req.onText?.(ev.delta.text);
        } else if (ev.delta.type === "thinking_delta" && ev.delta.thinking) {
          reasoning += ev.delta.thinking;
          req.onReasoning?.(ev.delta.thinking);
        }
      }
    }
    const msg = await stream.finalMessage();
    const toolCalls: ToolCall[] = [];
    for (const b of msg.content) {
      if (b.type === "tool_use") {
        toolCalls.push({ id: b.id, type: "function", function: { name: b.name, arguments: JSON.stringify(b.input ?? {}) } });
      }
    }
    if (msg.stop_reason === "refusal") {
      const category = msg.stop_details?.category ? ` (${msg.stop_details.category})` : "";
      throw new ModelError("refused", `The model declined this request${category}. Rephrase it, or start a new task.`);
    }
    if (msg.stop_reason === "max_tokens" && toolCalls.length) {
      // A tool call cut off at the output limit may be missing arguments: don't run it.
      throw new ModelError("model", "The answer reached the model's output limit in the middle of a tool call. Try again, or ask for a smaller step.");
    }
    const u = msg.usage;
    const read = u.cache_read_input_tokens ?? 0;
    const write = u.cache_creation_input_tokens ?? 0;
    return {
      content,
      reasoning,
      toolCalls,
      usage: { prompt_tokens: u.input_tokens + read + write, completion_tokens: u.output_tokens, cache_read_tokens: read, cache_write_tokens: write },
      finish: msg.stop_reason ?? "",
      native: { provider: "anthropic", model: req.model, content: msg.content as unknown[] },
    };
  } catch (err) {
    throw anthropicError(err, req.signal);
  }
}

/** The model IDs the key can use. */
export async function anthropicModels(client: Anthropic): Promise<string[]> {
  const ids: string[] = [];
  try {
    for await (const m of client.models.list({ limit: 100 })) ids.push(m.id);
  } catch (err) {
    throw anthropicError(err);
  }
  return ids;
}
