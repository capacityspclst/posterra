// One task: the conversation with the model and the loop that runs its tools.

import type { ModelClient } from "../backend/types";
import { estimateTokens, ModelError, type ChatMessage, type Turn } from "../llm";
import type { IdeConfig, Item, Level, Mode, ModelInfo, Role, TaskView } from "../protocol";
import { minLevel } from "../skills/levels";
import type { ActiveSkill } from "../skills/load";
import { Tools, toolSpecs, type Host, type ToolScope } from "./tools";

/**
 * What a task needs from the extension: the host, Posterra's config, the model client, the mode, aliases,
 * level and system prompt, and where to report progress and spend.
 */
export interface TaskDeps {
  host: Host;
  config(): IdeConfig | null;
  /** Model calls: through the Posterra gateway, or straight to the developer's provider. */
  models: ModelClient;
  mode(): Mode;
  /** The alias for a role: the developer's pick under Advanced, else the default for it. */
  model(role: Role): string;
  /** The developer's guidance level. */
  level(): Level;
  maxRequests(): number;
  systemPrompt(mode: Mode, scope: { level: Level; skill: ActiveSkill | null }): Promise<string>;
  onItem(item: Item): void;
  onChange(): void;
  /** Spend worked out from a call's tokens, for the badge until the gateway reports. */
  onSpend(usd: number): void;
}

/** A task as kept between sessions. */
export interface SavedTask {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  mode: Mode;
  messages: ChatMessage[];
  items: Item[];
  cost: number;
  contextTokens: number;
  checkpoints: [string, string | null][];
  skill?: ActiveSkill | null;
  /** The last step line shown ("plan:alias"), so a reopened task doesn't repeat it. */
  step?: string;
}

const ROLE_WORDS: Record<Role, string> = {
  plan: "the planning model",
  act: "the model for changes and tools",
  fast: "the fast model",
};

/** "Planning with X: the planning model, because …" in one line. */
export function stepLine(mode: Mode, role: Role, alias: string, why: string, readOnly = false): string {
  const verb = readOnly ? "Reading and answering" : mode === "plan" ? "Planning" : "Working";
  return `${verb} with ${alias}: ${ROLE_WORDS[role]}${why ? `, ${why}` : ""}.`;
}

const DEFAULT_WINDOW = 65_536;
const TRIMMED = "[Earlier output removed to keep the conversation within the model's context window. Read the file or run the command again if you need it.]";

/** A short unique id with a prefix. */
export function newId(prefix = "t"): string {
  return `${prefix}${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

/** A task's title from its first message: one line, without @mentions, at most 80 characters. */
export function titleFrom(text: string): string {
  const one = text.replace(/@\S+/g, "").replace(/\s+/g, " ").trim();
  return one.length > 80 ? `${one.slice(0, 77)}…` : one || "New task";
}

/**
 * Usage times the alias's price per million tokens; 0 when no price is known.
 * Cached input tokens (part of `prompt`) cost the cache prices when known.
 */
export function costOf(model: ModelInfo | undefined, prompt: number, completion: number, cacheRead = 0, cacheWrite = 0): number {
  if (!model) return 0;
  const input = model.input_cost_per_mtok ?? 0;
  const read = Math.min(Math.max(0, cacheRead), prompt);
  const write = Math.min(Math.max(0, cacheWrite), prompt - read);
  const plain = prompt - read - write;
  return (
    plain * input +
    read * (model.cache_read_cost_per_mtok ?? input) +
    write * (model.cache_write_cost_per_mtok ?? input) +
    completion * (model.output_cost_per_mtok ?? 0)
  ) / 1_000_000;
}

/**
 * Keeps the conversation inside the context window: older tool results are
 * replaced with a short note, newest last. Returns the estimated tokens.
 */
export function fitContext(messages: ChatMessage[], window: number, toolsTokens: number): number {
  let tokens = estimateTokens(messages) + toolsTokens;
  if (tokens <= window * 0.7) return tokens;
  const toolIdx = messages.map((m, i) => (m.role === "tool" ? i : -1)).filter((i) => i >= 0);
  const keep = new Set(toolIdx.slice(-4));
  for (const i of toolIdx) {
    if (tokens <= window * 0.6) break;
    const m = messages[i] as Extract<ChatMessage, { role: "tool" }>;
    if (keep.has(i) || m.content.length < 600 || m.content === TRIMMED) continue;
    tokens -= Math.ceil((m.content.length - TRIMMED.length) / 4);
    messages[i] = { ...m, content: TRIMMED };
  }
  return tokens;
}

/** One agent task: its conversation, the loop that calls the model and runs tools, its cost, and undo. */
export class Task {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  mode: Mode;
  messages: ChatMessage[] = [];
  items: Item[] = [];
  cost = 0;
  contextTokens = 0;
  running = false;
  skill: ActiveSkill | null = null;
  private step = "";
  readonly checkpoints = new Map<string, string | null>();
  private abort: AbortController | null = null;
  private readonly tools: Tools;

  constructor(
    private readonly deps: TaskDeps,
    saved?: SavedTask,
  ) {
    this.tools = new Tools(deps.host);
    const now = Date.now();
    this.id = saved?.id ?? newId();
    this.title = saved?.title ?? "New task";
    this.createdAt = saved?.createdAt ?? now;
    this.updatedAt = saved?.updatedAt ?? now;
    this.mode = saved?.mode ?? deps.mode();
    if (saved) {
      this.messages = saved.messages;
      this.items = saved.items.map((i) => {
        // Nothing is running after a restart.
        if (i.kind === "assistant") return { ...i, streaming: false };
        if (i.kind === "tool" && ["approval", "checking", "running"].includes(i.status)) return { ...i, status: "denied", note: "Interrupted" };
        return i;
      });
      this.cost = saved.cost;
      this.contextTokens = saved.contextTokens;
      for (const [k, v] of saved.checkpoints) this.checkpoints.set(k, v);
      this.skill = saved.skill ?? null;
      this.step = saved.step ?? "";
    }
  }

  save(): SavedTask {
    return {
      id: this.id,
      title: this.title,
      createdAt: this.createdAt,
      updatedAt: this.updatedAt,
      mode: this.mode,
      messages: this.messages,
      items: this.items,
      cost: this.cost,
      contextTokens: this.contextTokens,
      checkpoints: [...this.checkpoints.entries()],
      skill: this.skill,
      step: this.step,
    };
  }

  /** The level that applies: the lower of the developer's and the skill's. */
  level(): Level {
    const mine = this.deps.level();
    return this.skill ? minLevel(mine, this.skill.level) : mine;
  }

  scope(): ToolScope {
    return {
      level: this.level(),
      readOnly: this.skill?.readOnly ?? false,
      skillTools: this.skill ? this.skill.tools : null,
      skillDir: this.skill?.dir,
    };
  }

  /** The role a mode's step uses: the skill's choice, else the mode's own. */
  role(mode: Mode): Role {
    if (this.skill) return mode === "plan" || this.skill.readOnly ? this.skill.roles.plan : this.skill.roles.edit;
    return mode;
  }

  view(): TaskView {
    const cfg = this.deps.config();
    const model = cfg?.models.find((m) => m.alias === this.deps.model(this.role(this.deps.mode())));
    return {
      id: this.id,
      title: this.title,
      items: this.items,
      running: this.running,
      cost: this.cost,
      contextTokens: this.contextTokens,
      contextWindow: model?.context_window ?? null,
      canUndo: this.checkpoints.size > 0 && !this.running,
      skill: this.skill ? { name: this.skill.name, title: this.skill.title, readOnly: this.skill.readOnly } : null,
      level: this.level(),
    };
  }

  emit(item: Item): void {
    const i = this.items.findIndex((x) => x.id === item.id);
    if (i >= 0) this.items[i] = item;
    else this.items.push(item);
    this.deps.onItem(item);
  }

  cancel(): void {
    this.abort?.abort();
  }

  /** Adds the developer's message and runs the agent until it finishes its turn. */
  async run(text: string, context = "", files: string[] = []): Promise<void> {
    if (this.running) return;
    if (!this.messages.some((m) => m.role === "user") && this.title === "New task") this.title = titleFrom(text);
    this.emit({ id: newId("u"), kind: "user", text, files: files.length ? files : undefined });
    this.messages.push({ role: "user", content: context ? `${text}\n\n${context}` : text });
    await this.loop();
  }

  /** Runs again after a failed model call, without a new message. */
  async retry(): Promise<void> {
    if (this.running) return;
    await this.loop();
  }

  private async loop(): Promise<void> {
    this.running = true;
    this.abort = new AbortController();
    const signal = this.abort.signal;
    this.deps.onChange();
    let nudges = 0;
    let planNudged = false;
    const firstItem = this.items.length;
    try {
      for (let request = 0; ; request++) {
        if (signal.aborted) throw new ModelError("cancelled", "Stopped.");
        if (request >= this.deps.maxRequests()) {
          this.emit({
            id: newId("n"),
            kind: "notice",
            text: `Paused after ${request} model calls (your limit for one message). Send "continue" to keep going.`,
          });
          break;
        }
        const turn = await this.request(signal);
        const assistant: Extract<ChatMessage, { role: "assistant" }> = { role: "assistant", content: turn.content || null };
        if (turn.toolCalls.length) assistant.tool_calls = turn.toolCalls;
        if (turn.native) assistant.native = turn.native;
        this.messages.push(assistant);
        if (!turn.toolCalls.length) {
          // A skill that makes changes plans first: ask once for the plan the developer approves.
          const planless = this.mode === "plan" && this.skill && !this.skill.readOnly && !this.items.slice(firstItem).some((i) => i.kind === "plan");
          if (turn.content.trim() && planless && !planNudged) {
            planNudged = true;
            this.messages.push({
              role: "user",
              content: "(If you're ready, call present_plan with your plan so the developer can approve it. If you need their input first, call ask_followup_question.)",
            });
            continue;
          }
          if (turn.content.trim() && planless) {
            // Asked once already: show the answer as the plan, so the developer can approve it.
            const last = [...this.items].reverse().find((i) => i.kind === "assistant");
            this.emit({ id: last?.id ?? newId("p"), kind: "plan", text: turn.content.trim() });
            break;
          }
          if (turn.content.trim()) break; // a plain answer ends the turn
          if (nudges++ < 2) {
            this.messages.push({
              role: "user",
              content: "(Your last reply was empty. Use a tool to continue, or call attempt_completion if the task is done.)",
            });
            continue;
          }
          this.emit({ id: newId("e"), kind: "error", text: "The model stopped without answering. Try again, or pick another model.", retry: true });
          break;
        }
        let stop: string | undefined;
        for (const call of turn.toolCalls) {
          if (signal.aborted) throw new ModelError("cancelled", "Stopped.");
          if (stop) {
            this.messages.push({ role: "tool", tool_call_id: call.id, content: "Not run: the turn ended before this call." });
            continue;
          }
          const result = await this.tools.execute(call.id, call.function.name, call.function.arguments, {
            mode: this.deps.mode(),
            scope: this.scope(),
            signal,
            emit: (item) => this.emit(item),
            checkpoint: (abs, before) => {
              if (!this.checkpoints.has(abs)) this.checkpoints.set(abs, before);
            },
          });
          this.messages.push({ role: "tool", tool_call_id: call.id, content: result.content });
          stop = result.stop;
        }
        if (stop) break;
      }
    } catch (err) {
      this.closeOpenCalls();
      if (err instanceof ModelError && err.kind === "cancelled") {
        this.emit({ id: newId("n"), kind: "notice", text: "Stopped." });
      } else {
        const text = err instanceof Error ? err.message : String(err);
        const retry = !(err instanceof ModelError) || ["network", "rate", "model"].includes(err.kind);
        this.emit({ id: newId("e"), kind: "error", text, retry });
      }
    } finally {
      for (const item of this.items) {
        if (item.kind === "assistant" && item.streaming) this.emit({ ...item, streaming: false });
      }
      this.running = false;
      this.abort = null;
      this.updatedAt = Date.now();
      this.deps.onChange();
    }
  }

  /** Says which model a step uses and why, when it changes. */
  private showStep(mode: Mode, role: Role, alias: string): void {
    const key = `${mode}:${role}:${alias}`;
    if (key === this.step) return;
    this.step = key;
    const readOnly = this.skill?.readOnly ?? false;
    let why = "";
    if (this.skill && role !== mode && !readOnly) why = `as the ${this.skill.title} skill asks`;
    else if (mode === "plan" && !readOnly && this.level() === "guided") why = "because Guided plans before changing anything";
    else if (this.skill) why = `for the ${this.skill.title} skill`;
    this.emit({ id: newId("s"), kind: "step", text: stepLine(mode, role, alias, why, readOnly) });
  }

  /** Every tool call needs an answer before the next request, even after a stop. */
  private closeOpenCalls(): void {
    const answered = new Set(this.messages.filter((m) => m.role === "tool").map((m) => (m as { tool_call_id: string }).tool_call_id));
    const last = [...this.messages].reverse().find((m) => m.role === "assistant") as Extract<ChatMessage, { role: "assistant" }> | undefined;
    for (const call of last?.tool_calls ?? []) {
      if (!answered.has(call.id)) this.messages.push({ role: "tool", tool_call_id: call.id, content: "Stopped by the developer before this ran." });
    }
  }

  private async request(signal: AbortSignal): Promise<Turn> {
    const cfg = this.deps.config();
    if (!cfg) throw new ModelError("auth", "Sign in to continue.");
    const mode = this.deps.mode();
    this.mode = mode;
    const role = this.role(mode);
    const alias = this.deps.model(role);
    const model = cfg.models.find((m) => m.alias === alias);
    if (!alias || !model) throw new ModelError("model", "There's no chat model for this. Pick another model, or ask your admin.");
    const scope = this.scope();
    this.showStep(mode, role, alias);
    const tools = toolSpecs(mode, this.deps.host.hub, scope);
    const system = await this.deps.systemPrompt(mode, { level: scope.level, skill: this.skill });
    if (this.messages[0]?.role === "system") this.messages[0] = { role: "system", content: system };
    else this.messages.unshift({ role: "system", content: system });
    const window = model.context_window ?? DEFAULT_WINDOW;
    const tokens = fitContext(this.messages, window, estimateTokens([], tools));
    if (tokens > window * 0.95) {
      throw new ModelError("context", "This conversation no longer fits the model's context window. Start a new task, or pick a model with a larger window.");
    }
    const id = newId("a");
    const item: Extract<Item, { kind: "assistant" }> = { id, kind: "assistant", text: "", reasoning: "", streaming: true };
    let shown = false;
    let last = 0;
    const flush = (force = false) => {
      const t = Date.now();
      if (!force && t - last < 60) return;
      last = t;
      shown = true;
      this.emit({ ...item });
    };
    const turn = await this.deps.models.chat({
      model: alias,
      messages: this.messages,
      tools,
      signal,
      onText: (d) => {
        item.text += d;
        flush();
      },
      onReasoning: (d) => {
        item.reasoning += d;
        flush();
      },
    });
    item.text = turn.content;
    item.reasoning = turn.reasoning;
    item.streaming = false;
    if (shown || item.text.trim() || item.reasoning.trim()) flush(true);
    const prompt = turn.usage?.prompt_tokens ?? tokens;
    const completion = turn.usage?.completion_tokens ?? Math.ceil((turn.content.length + turn.reasoning.length + JSON.stringify(turn.toolCalls).length) / 4);
    this.contextTokens = prompt + completion;
    const usd = costOf(model, prompt, completion, turn.usage?.cache_read_tokens, turn.usage?.cache_write_tokens);
    this.cost += usd;
    if (usd > 0) this.deps.onSpend(usd);
    this.deps.onChange();
    return turn;
  }
}
