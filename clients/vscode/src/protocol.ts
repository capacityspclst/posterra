// Shapes shared by the extension and the agent panel (webview).
// Keep this file free of Node and VS Code imports: the panel bundles it too.

import type { BudgetView } from "./budget";

/** Plan looks and proposes; act makes changes and runs commands. */
export type Mode = "plan" | "act";

/** What a step asks of the model. Each role maps to a model alias (ADR-0023). */
export type Role = "plan" | "act" | "fast";

/**
 * How much the agent may do without asking (docs/posterra-code-next.md).
 * Guided: every change and every command asks, read-only connector tools,
 * plan first. Standard: changes ask, safe read-only commands run. Expert:
 * the developer's own auto-approve settings.
 */
export type Level = "guided" | "standard" | "expert";

/** Where a skill was found. */
export type SkillSource = "organisation" | "repository" | "user" | "built-in";

/** Where a skill question's choices come from, when they aren't listed. */
export type ChoiceSource = "failing-tests" | "open-files" | "changed-files";

/** A question a skill asks before it runs. */
export interface AskSpec {
  id: string;
  question: string;
  /** Fixed choices; empty when they come from `from` or the answer is free text. */
  choices: string[];
  from?: ChoiceSource;
  optional: boolean;
  placeholder?: string;
}

/** The icons a skill card may use. */
export type SkillIcon = "book" | "search" | "beaker" | "wrench" | "plus" | "sparkle" | "eye" | "commit";

/** A skill as the panel shows it: no instructions, which load only when it runs. */
export interface SkillCard {
  name: string;
  title: string;
  description: string;
  source: SkillSource;
  icon: SkillIcon;
  /** The most it may do alone. */
  level: Level;
  readOnly: boolean;
  ask: AskSpec[];
  costHint: [number, number] | null;
  /** The open project has files its `match` globs name: shown first. */
  matched: boolean;
}

/** One model alias as GET /api/ide/config describes it. */
export interface ModelInfo {
  alias: string;
  type: string;
  description: string;
  location: string;
  context_window: number | null;
  max_output_tokens: number | null;
  tool_calling: boolean | null;
  vision: boolean | null;
  reasoning: boolean | null;
  input_cost_per_mtok: number | null;
  output_cost_per_mtok: number | null;
  /** Prompt-cache prices, when known (personal mode's catalog). Otherwise cached tokens cost the input price. */
  cache_read_cost_per_mtok?: number | null;
  cache_write_cost_per_mtok?: number | null;
  agent_check: { ok: boolean | null; at: string | null } | null;
}

/** The key's budget as Posterra reports it. */
export interface Budget {
  limit_usd: number | null;
  period: string;
  spent_usd: number | null;
  resets_at: string | null;
}

/**
 * What GET /api/ide/config returns: the gateway, models, defaults, rules, action checks, budget, key and,
 * when the organisation sets them, the guidance level and skills.
 */
export interface IdeConfig {
  version: number;
  user: string;
  gateway: { url: string; openai_base_url: string; mcp_url: string };
  models: ModelInfo[];
  defaults: { plan: string; act: string; fast: string };
  rules: string;
  actions: { check: boolean; url: string; fail: "open" | "closed" };
  budget: Budget;
  key: { hint: string; expires_at: string | null };
  refresh_seconds: number;
  /** The most the agent may do alone, set by the organisation for the developer's groups; null leaves it to them. Posterra enforces it. */
  level?: Level | null;
  /** The organisation's skills for the developer's groups (live versions). */
  skills?: OrgSkillRef[];
  /** Where else skills may come from (organisation mode). Missing means all. */
  skill_sources?: { built_in: boolean; repository: boolean; user: boolean };
}

/** One organisation skill as /api/ide/config lists it; its files come from /api/ide/skills/{name}. */
export interface OrgSkillRef {
  name: string;
  version: number;
  sha256: string;
  title: string;
  description: string;
  url: string;
}

/** Where a tool call is: waiting for approval, being checked, running, or how it ended. */
export type ToolStatus = "approval" | "checking" | "running" | "done" | "denied" | "blocked" | "error";

/** One entry in a task's conversation: a message, a tool call, a question, a plan or a notice. */
export type Item =
  | { id: string; kind: "user"; text: string; files?: string[] }
  | { id: string; kind: "assistant"; text: string; reasoning: string; streaming: boolean }
  | {
      id: string;
      kind: "tool";
      tool: string;
      /** Short verb phrase, for example "Read" or "Run". */
      verb: string;
      /** What it acts on: a path, a command or a connector tool. */
      target: string;
      status: ToolStatus;
      /** Why it asks for approval, or why it was blocked or denied. */
      note?: string;
      output?: string;
      diff?: { added: number; removed: number; created: boolean };
      outside?: boolean;
      changes?: boolean;
      policy?: string[];
      /** The agent's one-sentence reason, for commands. */
      why?: string;
    }
  | { id: string; kind: "question"; text: string; options: string[]; answer?: string }
  | { id: string; kind: "completion"; text: string }
  | { id: string; kind: "plan"; text: string; switched?: boolean }
  | { id: string; kind: "error"; text: string; retry?: boolean }
  | { id: string; kind: "notice"; text: string }
  /** Which model a step uses, and why, in one line. */
  | { id: string; kind: "step"; text: string };

/** A task as the panel shows it. */
export interface TaskView {
  id: string;
  title: string;
  items: Item[];
  running: boolean;
  /** Spend for this task, worked out from token counts and the alias's price. */
  cost: number;
  /** Tokens in the last request, against the alias's context window. */
  contextTokens: number;
  contextWindow: number | null;
  canUndo: boolean;
  /** The skill this task runs, if any. */
  skill: { name: string; title: string; readOnly: boolean } | null;
  /** The level that applies: the lower of the developer's and the skill's. */
  level: Level;
}

/** A past task in the history list. */
export interface HistoryEntry {
  id: string;
  title: string;
  at: number;
  cost: number;
  mode: Mode;
}

/** What the agent may do without asking, as the developer set it. */
export interface AutoApprove {
  readFiles: boolean;
  editFiles: boolean;
  commands: boolean;
  connectorReads: boolean;
}

/** Whether Posterra Code is connected to Posterra (or the developer's provider), and if not why. */
export type Connection =
  | { state: "signed-out"; gatewayUrl: string; problem?: string }
  | { state: "connecting"; gatewayUrl: string }
  | { state: "ready"; gatewayUrl: string; user: string; keyHint: string }
  | { state: "switched-off"; gatewayUrl: string; problem: string }
  | { state: "offline"; gatewayUrl: string; problem: string };

/** One of the developer's own MCP servers (personal mode). */
export interface McpServerView {
  name: string;
  /** From ~/.posterra/mcp.json ("user") or the workspace's .posterra/mcp.json. */
  source: "user" | "workspace";
  transport: "stdio" | "http";
  /** The command line or the address. */
  target: string;
  /** "waiting": a workspace server the developer hasn't allowed yet. "off": "disabled": true. */
  state: "starting" | "running" | "waiting" | "failed" | "off";
  tools: number;
  problem?: string;
}

/** Everything the panel shows apart from the current task. */
export interface PanelState {
  connection: Connection;
  budget: BudgetView;
  models: ModelInfo[];
  mode: Mode;
  /** The alias chosen for each mode. */
  model: { plan: string; act: string };
  defaults: { plan: string; act: string };
  autoApprove: AutoApprove;
  hubTools: number;
  /** Personal mode: the developer's own MCP servers, and problems in their mcp.json files. Null in organisation mode. */
  mcp: { servers: McpServerView[]; problems: string[] } | null;
  checksOn: boolean;
  /** Personal mode: the developer's own provider key. Checks are then local guidance. */
  personal: { provider: string } | null;
  /** An administrator locked Posterra Code to the organisation (posterra.mode). */
  locked: boolean;
  /** The guidance level that applies: the developer's (posterra.guidanceLevel), at most the organisation's. */
  level: Level;
  /** The most the organisation allows, or null when it leaves the level to the developer. */
  levelCap: Level | null;
  skills: SkillCard[];
  /** Skills found but not loaded, and why. */
  skillProblems: string[];
  task: TaskView | null;
  view: "chat" | "history";
  history: HistoryEntry[];
  workspace: string;
}

/** From the panel to the extension. */
export type FromPanel =
  | { type: "ready" }
  | { type: "send"; text: string }
  | { type: "cancel" }
  | { type: "approve"; id: string; approved: boolean; feedback?: string }
  | { type: "answer"; id: string; text: string }
  | { type: "newTask" }
  | { type: "setMode"; mode: Mode }
  | { type: "setModel"; mode: Mode; alias: string }
  | { type: "setAutoApprove"; key: keyof AutoApprove; value: boolean }
  | { type: "signIn" }
  | { type: "retry" }
  | { type: "openDiff"; id: string }
  | { type: "openFile"; path: string }
  | { type: "openLink"; url: string }
  | { type: "showView"; view: "chat" | "history" }
  | { type: "openTask"; id: string }
  | { type: "deleteTask"; id: string }
  | { type: "undoTask" }
  | { type: "switchToAct" }
  | { type: "mention"; query: string; seq: number }
  | { type: "openSettings" }
  | { type: "refresh" }
  | { type: "setLevel"; level: Level }
  | { type: "skillChoices"; name: string; seq: number }
  | { type: "runSkill"; name: string; answers: Record<string, string>; text: string }
  | { type: "mcpReview"; name: string }
  | { type: "mcpRestart"; name: string }
  | { type: "mcpOpenConfig"; where: "user" | "workspace" };

/** From the extension to the panel. */
export type ToPanel =
  | { type: "state"; state: PanelState }
  | { type: "item"; taskId: string; item: Item }
  | { type: "mentions"; seq: number; paths: string[] }
  /** Choices per question id: `label` is shown, `value` is sent. */
  | { type: "skillChoices"; seq: number; choices: Record<string, { label: string; value: string }[]> }
  | { type: "insert"; text: string }
  | { type: "focus" };
