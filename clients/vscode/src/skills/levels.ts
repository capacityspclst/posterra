// Guidance levels (docs/posterra-code-next.md): how much the agent may do
// without asking. The lower of the developer's level and the running skill's
// level applies. An organisation can cap the level for a developer's groups,
// and Posterra enforces that cap when it checks actions (docs/ide-api.md). In
// personal mode the levels are local guidance.
//
// No Node or VS Code imports: the panel uses the descriptions too.

import type { Level } from "../protocol";

/** The guidance levels, from most careful to most trusting. */
export const LEVELS: readonly Level[] = ["guided", "standard", "expert"];

/** The lower of two levels, in the order guided < standard < expert. */
export function minLevel(a: Level, b: Level): Level {
  return LEVELS[Math.min(LEVELS.indexOf(a), LEVELS.indexOf(b))];
}

/** Each level's name. */
export const LEVEL_NAMES: Record<Level, string> = { guided: "Guided", standard: "Standard", expert: "Expert" };

/** What each level means, in one line. */
export const LEVEL_SUMMARY: Record<Level, string> = {
  guided: "Plans first, reviews every change, asks before every command",
  standard: "Reviews every change; runs tests and other safe commands",
  expert: "Follows your own auto-approve settings",
};

/**
 * Commands that only read, or run the project's tests, with no chaining,
 * redirection or substitution. Standard lets these run without asking.
 */
const SAFE: RegExp[] = [
  /^git\s+(status|diff|log|show|branch|rev-parse|ls-files|blame)(\s|$)/,
  /^(python3?\s+-m\s+)?pytest(\s|$)/,
  /^python3?\s+-m\s+unittest(\s|$)/,
  /^(npm|pnpm|yarn|bun)\s+(test|run\s+test(:[\w-]+)?|run\s+lint|run\s+typecheck)(\s|$)/,
  /^npx\s+(--no-install\s+)?(jest|vitest|mocha|tsc\s+--noEmit|eslint)(\s|$)/,
  /^go\s+(test|vet)(\s|$)/,
  /^cargo\s+(test|check|clippy)(\s|$)/,
  /^(mvn|\.\/mvnw)\s+(-q\s+)?test(\s|$)/,
  /^(gradle|\.\/gradlew)\s+test(\s|$)/,
  /^dotnet\s+test(\s|$)/,
  /^make\s+(test|check|lint)(\s|$)/,
  /^(ruff\s+check|mypy|flake8|rspec|phpunit|bundle\s+exec\s+rspec)(\s|$)/,
  // Not cat, grep and the like: they could read a secrets file without the
  // check the agent's own read tools make. The agent reads with those.
  /^(ls|pwd|tree|which)(\s|$)/,
];

/** True for a single safe command (Standard runs these without asking). */
export function isSafeCommand(command: string): boolean {
  const c = command.trim();
  if (!c || /[;&|<>`\n\r]|\$\(|\$\{/.test(c)) return false;
  return SAFE.some((r) => r.test(c));
}

/** What a guidance level allows. */
export interface Allowed {
  /** Edits in the workspace may go ahead without review. */
  autoEdits: boolean;
  /** Commands may run without asking: "all", "safe" ones only, or "none". */
  autoCommands: "all" | "safe" | "none";
  /** Connector tools that make changes are offered. */
  writeTools: boolean;
  /** A new task starts in Plan mode. */
  planFirst: boolean;
}

/** What a level allows, given the developer's own auto-approve settings. */
export function allowed(level: Level, auto: { editFiles: boolean; commands: boolean }): Allowed {
  switch (level) {
    case "guided":
      return { autoEdits: false, autoCommands: "none", writeTools: false, planFirst: true };
    case "standard":
      return { autoEdits: false, autoCommands: "safe", writeTools: true, planFirst: false };
    case "expert":
      return { autoEdits: auto.editFiles, autoCommands: auto.commands ? "all" : "none", writeTools: true, planFirst: false };
  }
}

/** "What it will be allowed to do", in plain words, for the panel and the plan. */
export function mayDo(level: Level, readOnly: boolean, auto: { editFiles: boolean; commands: boolean }): string[] {
  if (readOnly) return ["I'll read your code and answer. I won't change files or run commands."];
  const a = allowed(level, auto);
  const lines: string[] = [];
  if (a.planFirst) lines.push("I'll show you a plan before I change anything.");
  lines.push(a.autoEdits ? "I'll change files in this folder without asking; you can undo the whole task." : "I'll change files only after you review each change.");
  lines.push(
    a.autoCommands === "none"
      ? "I won't run commands without asking, and I'll say why each one is needed."
      : a.autoCommands === "safe"
        ? "I'll run tests and other read-only commands without asking. Anything else asks first."
        : "I'll run commands without asking, except risky ones.",
  );
  return lines;
}
