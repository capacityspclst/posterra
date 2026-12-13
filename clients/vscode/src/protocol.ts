// Shapes shared by the extension and the agent panel (webview).
// Keep this file free of Node and VS Code imports: the panel bundles it too.

import type { BudgetView } from "./budget";

export type Mode = "plan" | "act";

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

export interface Budget {
  limit_usd: number | null;
  period: string;
  spent_usd: number | null;
  resets_at: string | null;
}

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
}

export type ToolStatus = "approval" | "checking" | "running" | "done" | "denied" | "blocked" | "error";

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
    }
  | { id: string; kind: "question"; text: string; options: string[]; answer?: string }
  | { id: string; kind: "completion"; text: string }
  | { id: string; kind: "plan"; text: string; switched?: boolean }
  | { id: string; kind: "error"; text: string; retry?: boolean }
  | { id: string; kind: "notice"; text: string };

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
}

export interface HistoryEntry {
  id: string;
  title: string;
  at: number;
  cost: number;
  mode: Mode;
}

export interface AutoApprove {
  readFiles: boolean;
  editFiles: boolean;
  commands: boolean;
  connectorReads: boolean;
}

export type Connection =
  | { state: "signed-out"; gatewayUrl: string; problem?: string }
  | { state: "connecting"; gatewayUrl: string }
  | { state: "ready"; gatewayUrl: string; user: string; keyHint: string }
  | { state: "switched-off"; gatewayUrl: string; problem: string }
  | { state: "offline"; gatewayUrl: string; problem: string };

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
  checksOn: boolean;
  /** Personal mode: the developer's own provider key. Checks are then local guidance. */
  personal: { provider: string } | null;
  /** An administrator locked Posterra Code to the organisation (posterra.mode). */
  locked: boolean;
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
  | { type: "refresh" };

/** From the extension to the panel. */
export type ToPanel =
  | { type: "state"; state: PanelState }
  | { type: "item"; taskId: string; item: Item }
  | { type: "mentions"; seq: number; paths: string[] }
  | { type: "insert"; text: string }
  | { type: "focus" };
