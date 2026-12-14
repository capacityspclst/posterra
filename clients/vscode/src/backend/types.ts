// What the agent needs from wherever it runs, as five small interfaces
// (docs/posterra-code-next.md, ADR-0023). Organisation mode gets all five
// from Posterra (./organisation.ts). Personal mode will get them from the
// developer's own provider key and files on their machine.
//
// No Node or VS Code imports, so tests can build a backend with fakes.

import type { Hub } from "../agent/tools";
import type { BudgetView } from "../budget";
import type { ChatRequest, Turn } from "../llm";
import type { ActionCheck, CheckResult } from "../posterra";
import type { IdeConfig } from "../protocol";
import type { OrgSkillFiles } from "../skills/org";

export type BackendKind = "organisation" | "personal";

/**
 * Everything the agent and the panel read about models, roles, rules, checks
 * and the budget. Organisation mode reads it from GET /api/ide/config.
 * Personal mode will build the same shape from local files.
 */
export type Setup = IdeConfig;

/** Where the setup comes from. Throws a PosterraError the developer can act on. */
export interface SetupSource {
  load(): Promise<Setup>;
}

/** One model call: the model, the conversation, the tools and stream callbacks. */
export type ModelRequest = Omit<ChatRequest, "baseUrl" | "key" | "client" | "fetcher">;

/** Streams one model turn. Throws a ModelError the developer can act on. */
export interface ModelClient {
  chat(req: ModelRequest): Promise<Turn>;
}

/** Asks whether an action may go ahead. `fail` decides when no answer comes. */
export interface ActionChecker {
  check(action: ActionCheck, fail: "open" | "closed"): Promise<CheckResult>;
}

/** The spend badge's numbers: the reported budget plus what this window has spent since. */
export interface SpendMeter {
  /** A new setup arrived with the spend as reported. */
  update(setup: Setup): void;
  /** Spend this window worked out from a call's tokens, before it is reported. */
  add(usd: number): void;
  view(setup: Setup | null, thresholds: readonly [number, number, number]): BudgetView;
}

/** Tools beyond the editor's own (MCP). Null when there are none. */
export interface ToolSource {
  load(setup: Setup): Promise<Hub | null>;
}

export interface Backend {
  readonly kind: BackendKind;
  readonly setup: SetupSource;
  readonly models: ModelClient;
  readonly checks: ActionChecker;
  readonly spend: SpendMeter;
  readonly tools: ToolSource;
  /** Organisation mode: an organisation skill's files. */
  readonly orgSkill?: (name: string) => Promise<OrgSkillFiles>;
}
