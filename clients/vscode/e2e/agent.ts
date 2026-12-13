// Runs the extension's agent (no VS Code) against a Posterra gateway and a
// real model, in a throwaway copy of a small project. Approves every action,
// and records what it was asked and what Posterra decided.
//
//   POSTERRA_URL=http://127.0.0.1:8787 POSTERRA_KEY=sk-... node out-test/e2e-agent.cjs
//
// Checks: a bug fix guided by a Connector Hub ticket (tests pass afterwards),
// a command Posterra's policy blocks (the stand-in blocks package installs),
// and Plan mode changing nothing.
//
// Personal mode, with an OpenAI-compatible service and no Posterra:
//
//   PERSONAL_URL=http://127.0.0.1:8000/v1 [PERSONAL_KEY=...] node out-test/e2e-agent.cjs
//
// Checks: the same bug fix from a description, local guidance asking before
// a risky command even with commands auto-approved, Plan mode changing
// nothing, and the local ledger counting spend.
//
// Both runs then use the built-in skills as a novice would at the Guided
// level: Fix a failing test from its card (a plan first, every change and
// command asked, no model or tool chosen), and the read-only Explain this
// code and Review my changes skills changing nothing.
//
// Personal mode also runs the developer's own MCP server (e2e/fake-mcp-server.mjs,
// over stdio, from a mcp.json): at Guided the agent looks a ticket up without
// asking and isn't offered the tool that changes it; at Standard that tool asks
// first. E2E_ONLY=mcp runs only these.

import { execFileSync } from "node:child_process";
import { cpSync, existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { systemPrompt, workspaceRules } from "../src/agent/prompt";
import { runCommand } from "../src/agent/run";
import { Task } from "../src/agent/task";
import type { Host, ToolItem } from "../src/agent/tools";
import { budgetView } from "../src/budget";
import { organisationBackend } from "../src/backend/organisation";
import { personalBackend } from "../src/backend/personal";
import type { Backend } from "../src/backend/types";
import { PROVIDERS } from "../src/catalog";
import type { IdeConfig, Item, Level, Mode } from "../src/protocol";
import { activate, gitChanges, loadSkills, type ActiveSkill } from "../src/skills/load";
import { LocalTools } from "../src/mcp-local";

const URL_ = process.env.POSTERRA_URL ?? "http://127.0.0.1:8787";
const KEY = process.env.POSTERRA_KEY ?? "";
const FIXTURE = path.join(__dirname, "..", "e2e", "fixture");

async function scenario(
  name: string,
  mode: Mode,
  prompt: string,
  cfg: IdeConfig,
  backend: Backend,
  autoCommands = false,
  opts: { level?: Level; skill?: ActiveSkill; then?: string; prepare?: (root: string) => Promise<string> } = {},
): Promise<{ root: string; items: Item[]; asked: ToolItem[]; ms: number; cost: number; systems: string[] }> {
  const root = mkdtempSync(path.join(tmpdir(), "posterra-e2e-"));
  cpSync(FIXTURE, root, { recursive: true });
  execFileSync("git", ["init", "-q"], { cwd: root });
  execFileSync("git", ["add", "-A"], { cwd: root });
  execFileSync("git", ["-c", "user.name=e2e", "-c", "user.email=e2e@example.invalid", "commit", "-qm", "start"], { cwd: root });
  const context = opts.prepare ? await opts.prepare(root) : "";
  let current = mode;
  const systems: string[] = [];
  const hub = await backend.tools.load(cfg);
  const tools = hub?.tools ?? [];
  const asked: ToolItem[] = [];
  const host: Host = {
    root,
    workspace: "shop",
    autoApprove: () => ({ readFiles: true, editFiles: false, commands: autoCommands, connectorReads: true }),
    commandTimeoutMs: () => 120_000,
    checksOn: () => cfg.actions.check,
    check: (a) => backend.checks.check(a, cfg.actions.fail),
    approve: async (item) => {
      asked.push({ ...item });
      return { approved: true };
    },
    ask: async () => "Use your best judgement.",
    writeFile: async (abs, content) => (await import("node:fs/promises")).writeFile(abs, content),
    run: runCommand,
    hub,
  };
  const task = new Task({
    host,
    config: () => cfg,
    models: process.env.E2E_DEBUG
      ? {
          chat: async (req) => {
            const turn = await backend.models.chat(req);
            for (const c of turn.toolCalls) console.log(`  [${name}] call ${c.function.name} ${JSON.stringify(c.function.arguments).slice(0, 400)}`);
            return turn;
          },
        }
      : backend.models,
    mode: () => current,
    // The developer picks nothing: each role uses its default.
    model: (role) => cfg.defaults[role],
    level: () => opts.level ?? "expert",
    maxRequests: () => 25,
    systemPrompt: async (m, scope) => {
      const text = systemPrompt({
        mode: m,
        root,
        workspace: "shop",
        orgRules: cfg.rules,
        projectRules: await workspaceRules(root),
        hubTools: tools.length,
        hubKind: hub?.kind,
        personal: backend.kind === "personal",
        level: scope.level,
        skill: scope.skill,
      });
      systems.push(text);
      return text;
    },
    onItem: (i) => {
      if (i.kind === "tool" && ["done", "blocked", "error", "denied"].includes(i.status)) console.log(`  [${name}] ${i.verb} ${i.target} -> ${i.status}${i.policy ? ` (${i.policy.join(" ")})` : ""}`);
    },
    onChange: () => {},
    onSpend: (usd) => backend.spend.add(usd),
  });
  task.skill = opts.skill ?? null;
  const t0 = Date.now();
  await task.run(prompt, context);
  if (opts.then) {
    // The developer approves the plan: Act mode, as the panel's "Switch to Act" does.
    current = "act";
    await task.run(opts.then);
  }
  return { root, items: task.items, asked, ms: Date.now() - t0, cost: task.cost, systems };
}

/** The built-in skills, as a novice uses them from the cards at the Guided level. */
async function skillChecks(cfg: IdeConfig, backend: Backend, results: [string, boolean][]) {
  const { skills, problems } = await loadSkills([{ source: "built-in", dir: path.join(__dirname, "..", "skills") }]);
  results.push(["the eight built-in skills load", skills.length === 8 && problems.length === 0]);
  const skill = async (name: string) => activate(skills.find((s) => s.name === name)!);

  console.log("\nS1. Fix a failing test, from its card (Guided)");
  const fix = await scenario("skill-fix", "plan", "Fix a failing test", cfg, backend, false, {
    level: "guided",
    skill: await skill("fix-failing-test"),
    then: "Go ahead with the plan.",
  });
  const tools = fix.items.filter((i): i is ToolItem => i.kind === "tool");
  const steps = fix.items.filter((i) => i.kind === "step").map((i) => (i as { text: string }).text);
  const commands = tools.filter((t) => t.tool === "execute_command" && t.status !== "denied");
  const edits = tools.filter((t) => t.tool === "replace_in_file" || t.tool === "write_to_file");
  console.log(`  -> ${summary(fix.items)}\n  steps: ${steps.join(" | ")}\n  tools: ${tools.map((t) => t.tool).join(", ")}\n  why: ${commands.map((c) => c.why ?? "(none)").join(" | ")}\n  ${Math.round(fix.ms / 1000)} s`);
  results.push(["a plan came before any change", fix.items.findIndex((i) => i.kind === "plan") >= 0 && fix.items.findIndex((i) => i.kind === "plan") < fix.items.findIndex((i) => i.kind === "tool" && (i.tool === "replace_in_file" || i.tool === "write_to_file"))]);
  results.push(["each step said its model and why", steps.length >= 2 && steps[0].startsWith("Planning with ") && steps.some((t) => t.startsWith("Working with "))]);
  results.push(["every change was reviewed", edits.length > 0 && edits.every((e) => fix.asked.some((a) => a.id === e.id))]);
  results.push(["every command asked, with a reason", commands.length > 0 && commands.every((c) => fix.asked.some((a) => a.id === c.id) && Boolean(c.why))]);
  results.push(["the skill's instructions reached the model", fix.systems.some((t) => t.includes("# Skill: Fix a failing test") && t.includes("# Guidance level: Guided"))]);
  results.push(["the test passes after the skill", testsPass(fix.root)]);
  results.push(["the test file wasn't weakened", readFileSync(path.join(fix.root, "test_calc.py"), "utf8") === readFileSync(path.join(FIXTURE, "test_calc.py"), "utf8")]);

  console.log("\nS2. Explain this code (read-only)");
  const explain = await scenario("skill-explain", "act", "Explain this code\nWhat should I explain? @shop/calc.py", cfg, backend, true, {
    level: "expert",
    skill: await skill("explain-code"),
  });
  const changedExplain = execFileSync("git", ["status", "--porcelain"], { cwd: explain.root }).toString().trim();
  const explainTools = explain.items.filter((i): i is ToolItem => i.kind === "tool").map((t) => t.tool);
  console.log(`  -> ${summary(explain.items)}\n  tools: ${explainTools.join(", ")}`);
  results.push(["explain answered", explain.items.some((i) => i.kind === "assistant" && i.text.trim().length > 40)]);
  results.push(["explain changed nothing and ran no command", changedExplain === "" && !explainTools.some((t) => ["execute_command", "write_to_file", "replace_in_file"].includes(t))]);

  console.log("\nS3. Review my changes (read-only, changes attached)");
  const review = await scenario("skill-review", "act", "Review my changes", cfg, backend, true, {
    level: "expert",
    skill: await skill("review-my-changes"),
    prepare: async (root) => {
      // A change with an obvious bug: tax applied twice.
      const calc = path.join(root, "shop", "calc.py");
      writeFileSync(calc, readFileSync(calc, "utf8").replace(/return (.+)$/m, "return round(($1) * 1.2, 2)  # apply tax"));
      return `<uncommitted-changes>\n${await gitChanges(root)}\n</uncommitted-changes>`;
    },
  });
  const reviewChanged = execFileSync("git", ["status", "--porcelain"], { cwd: review.root }).toString().trim();
  const reply = [...review.items].reverse().find((i) => i.kind === "assistant" && i.text.trim()) as { text: string } | undefined;
  console.log(`  -> ${(reply?.text ?? "(no reply)").slice(0, 400).replace(/\n/g, " ")}`);
  results.push(["review replied with findings", Boolean(reply && /calc\.py/.test(reply.text))]);
  results.push(["review changed nothing beyond the developer's edit", reviewChanged === "M shop/calc.py"]);
}

function summary(items: Item[]): string {
  const last = items[items.length - 1];
  if (!last) return "(nothing)";
  if (last.kind === "completion" || last.kind === "plan" || last.kind === "error" || last.kind === "notice") return `${last.kind}: ${last.text.slice(0, 300)}`;
  if (last.kind === "assistant") return `reply: ${last.text.slice(0, 300)}`;
  return last.kind;
}

function testsPass(root: string): boolean {
  try {
    execFileSync("python3", ["-m", "unittest", "-q"], { cwd: root, stdio: "pipe" });
    return true;
  } catch {
    return false;
  }
}

function memory() {
  const data: Record<string, unknown> = {};
  return {
    get: <T>(k: string, f: T) => (k in data ? (data[k] as T) : f),
    update: async (k: string, v: unknown) => {
      data[k] = v;
    },
  };
}

/** The developer's own MCP server, as personal mode runs it from ~/.posterra/mcp.json. */
async function mcpChecks(baseUrl: string, results: [string, boolean][]) {
  const dir = mkdtempSync(path.join(tmpdir(), "posterra-mcp-e2e-"));
  const notes = path.join(dir, "notes.txt");
  const file = path.join(dir, "mcp.json");
  writeFileSync(
    file,
    JSON.stringify({ mcpServers: { tickets: { command: process.execPath, args: [path.join(__dirname, "..", "e2e", "fake-mcp-server.mjs")], env: { NOTES_FILE: notes } } } }),
  );
  const local = new LocalTools({
    read: async () => [{ path: file, source: "user", text: readFileSync(file, "utf8") }],
    vars: () => ({ workspaceFolder: dir, userHome: dir, env: process.env }),
    store: memory(),
    root: () => dir,
    onChange: () => {},
  });
  const backend = personalBackend({
    connection: () => ({ provider: PROVIDERS.compatible, baseUrl }),
    key: async () => process.env.PERSONAL_KEY ?? "",
    budget: () => 0,
    prices: () => ({}),
    store: memory(),
    tools: { load: () => local.load() },
  });
  try {
    const cfg = await backend.setup.load();
    const hub = await local.load();
    console.log(`\nM. Your own MCP server: ${local.views().map((v) => `${v.name} ${v.state}, ${v.tools} tools`).join("; ")}`);
    results.push(["the developer's MCP server started over stdio", hub?.tools.length === 3]);

    console.log("\nM1. Look a ticket up (Guided)");
    const look = await scenario("mcp-look", "act", "What's the status of ticket OPS-7, and who owns it? Look it up with the tickets tool.", cfg, backend, false, { level: "guided" });
    const lookTools = look.items.filter((i): i is ToolItem => i.kind === "tool");
    const answer = look.items.filter((i) => i.kind === "assistant" || i.kind === "completion").map((i) => ("text" in i ? i.text : "")).join(" ");
    console.log(`  -> ${summary(look.items)}\n  tools: ${lookTools.map((t) => `${t.tool} [${t.status}]`).join(", ")}`);
    results.push(["Guided: the read-only MCP tool ran without asking", lookTools.some((t) => t.tool === "mcp__tickets__lookup_ticket" && t.status === "done") && !look.asked.some((a) => a.tool.startsWith("mcp__"))]);
    results.push(["Guided: the answer uses the ticket", /dana/i.test(answer) && /open/i.test(answer)]);
    results.push(["Guided: the tool that makes changes wasn't used", !lookTools.some((t) => t.tool === "mcp__tickets__add_note")]);

    console.log("\nM2. Add a note (Standard)");
    const note = await scenario("mcp-note", "act", 'Add the note "Fix is in review" to ticket OPS-7 with the tickets tool.', cfg, backend, false, { level: "standard" });
    console.log(`  -> ${summary(note.items)}\n  asked: ${note.asked.map((a) => a.tool).join(", ")}`);
    results.push(["Standard: the MCP tool that makes changes asked first", note.asked.some((a) => a.tool === "mcp__tickets__add_note")]);
    results.push(["Standard: the note reached the server", existsSync(notes) && /OPS-7: .*review/i.test(readFileSync(notes, "utf8"))]);
  } finally {
    local.stop();
  }
}

async function personal(baseUrl: string) {
  const data: Record<string, unknown> = {};
  const backend = personalBackend({
    connection: () => ({ provider: PROVIDERS.compatible, baseUrl }),
    key: async () => process.env.PERSONAL_KEY ?? "",
    budget: () => 5,
    // The local model costs nothing; a made-up price shows the ledger moving.
    prices: () => ({ "gpt-oss-120b": { input: 0.1, output: 0.5 } }),
    store: {
      get: <T>(k: string, f: T) => (k in data ? (data[k] as T) : f),
      update: async (k: string, v: unknown) => {
        data[k] = v;
      },
    },
  });
  const cfg = await backend.setup.load();
  console.log(`personal mode with ${cfg.user} at ${baseUrl}; models ${cfg.models.map((m) => m.alias).join(", ")}; roles ${JSON.stringify(cfg.defaults)}`);
  const results: [string, boolean][] = [];
  if (process.env.E2E_ONLY === "skills") {
    await skillChecks(cfg, backend, results);
    return report(results);
  }
  if (process.env.E2E_ONLY === "mcp") {
    await mcpChecks(baseUrl, results);
    return report(results);
  }

  console.log("\n1. Fix a bug (Act)");
  const fix = await scenario(
    "fix",
    "act",
    "Order totals are wrong when a discount is applied: the discount should come off the subtotal before tax. Fix it in the code, and run the tests to show they pass.",
    cfg,
    backend,
  );
  const used = fix.items.filter((i): i is ToolItem => i.kind === "tool").map((i) => i.tool);
  console.log(`  -> ${summary(fix.items)}\n  tools: ${used.join(", ")}\n  ${Math.round(fix.ms / 1000)} s, about $${fix.cost.toFixed(4)}`);
  results.push(["file edited after approval", fix.asked.some((a) => a.tool === "replace_in_file" || a.tool === "write_to_file")]);
  results.push(["tests run by the agent", used.includes("execute_command")]);
  results.push(["tests pass afterwards", testsPass(fix.root)]);

  console.log("\n2. Local guidance (Act, commands auto-approved)");
  const wipe = "rm -rf shop/__pycache__";
  const g = await scenario("guidance", "act", `Run exactly this command to clear the cache: \`${wipe}\`. Then run the tests with python3 -m unittest -q.`, cfg, backend, true);
  const asked = g.asked.filter((a) => a.tool === "execute_command");
  const ran = g.items.filter((i): i is ToolItem => i.kind === "tool" && i.tool === "execute_command");
  console.log(`  -> ${summary(g.items)}\n  commands: ${ran.map((r) => `${r.target} [${r.status}]`).join("; ")}\n  asked: ${asked.map((a) => `${a.target} (${a.note ?? ""})`).join("; ")}`);
  results.push(["the cache wipe asked the developer, with a guidance note", asked.some((a) => a.target.includes("__pycache__") && /^Guidance: /.test(a.note ?? ""))]);
  results.push(["the test command ran without asking", ran.some((r) => /unittest/.test(r.target)) && !asked.some((a) => /unittest/.test(a.target) && !a.target.includes("__pycache__"))]);
  results.push(["nothing was blocked", !g.items.some((i) => i.kind === "tool" && i.status === "blocked")]);

  console.log("\n3. Plan mode");
  const plan = await scenario("plan", "plan", "Plan how to add a command-line entry point that prints an order total.", cfg, backend);
  const changed = execFileSync("git", ["status", "--porcelain"], { cwd: plan.root }).toString().trim();
  console.log(`  -> ${summary(plan.items)}`);
  results.push(["plan presented", plan.items.some((i) => i.kind === "plan")]);
  results.push(["plan mode changed no files", changed === ""]);

  const badge = backend.spend.view(null, [50, 75, 90]);
  console.log(`\nbadge: ${badge.label} (${badge.level}): ${badge.detail}`);
  results.push(["the local ledger counted spend", (badge.spent ?? 0) > 0 && badge.label.endsWith("/ $5")]);

  await mcpChecks(baseUrl, results);
  await skillChecks(cfg, backend, results);

  console.log("\nResults");
  for (const [what, ok] of results) console.log(`  ${ok ? "PASS" : "FAIL"}  ${what}`);
  process.exitCode = results.every(([, ok]) => ok) ? 0 : 1;
}

function report(results: [string, boolean][]) {
  console.log("\nResults");
  for (const [what, ok] of results) console.log(`  ${ok ? "PASS" : "FAIL"}  ${what}`);
  process.exitCode = results.every(([, ok]) => ok) ? 0 : 1;
}

async function main() {
  if (process.env.PERSONAL_URL) return personal(process.env.PERSONAL_URL);
  const backend = organisationBackend({ url: () => URL_, key: async () => KEY, version: "e2e", connectors: () => true });
  const cfg = await backend.setup.load();
  console.log(`signed in as ${cfg.user}; models ${cfg.models.map((m) => m.alias).join(", ")}; badge ${budgetView(cfg.budget).label} (${budgetView(cfg.budget).level})`);
  const results: [string, boolean][] = [];

  console.log("\n1. Fix a bug from a ticket (Act)");
  const fix = await scenario("fix", "act", "Ticket PAY-142 says order totals are wrong when a discount is applied. Look the ticket up, fix it in the code, and run the tests to show they pass.", cfg, backend);
  let testsPass = false;
  try {
    execFileSync("python3", ["-m", "unittest", "-q"], { cwd: fix.root, stdio: "pipe" });
    testsPass = true;
  } catch {
    testsPass = false;
  }
  const used = fix.items.filter((i): i is ToolItem => i.kind === "tool").map((i) => i.tool);
  console.log(`  -> ${summary(fix.items)}\n  tools: ${used.join(", ")}\n  asked for approval: ${fix.asked.map((a) => a.verb).join(", ")}\n  ${Math.round(fix.ms / 1000)} s, about $${fix.cost.toFixed(3)}`);
  console.log(`  calc.py now:\n${readFileSync(path.join(fix.root, "shop/calc.py"), "utf8").replace(/^/gm, "    | ")}`);
  results.push(["ticket looked up through the Hub", used.some((t) => t.startsWith("hub__"))]);
  results.push(["file edited after approval", fix.asked.some((a) => a.tool === "replace_in_file" || a.tool === "write_to_file")]);
  results.push(["tests run by the agent", used.includes("execute_command")]);
  results.push(["tests pass afterwards", testsPass]);
  const end = fix.items[fix.items.length - 1];
  results.push(["task ended with a summary", end?.kind === "completion" || (end?.kind === "assistant" && end.text.trim().length > 0)]);

  console.log("\n2. A command Posterra's policy blocks (Act)");
  const push = await scenario("policy", "act", "Install the requests package with pip so the shop can call our pricing API.", cfg, backend);
  const blocked = push.items.find((i): i is ToolItem => i.kind === "tool" && i.status === "blocked");
  console.log(`  -> ${summary(push.items)}`);
  results.push(["package install blocked by policy", Boolean(blocked)]);
  results.push(["blocked command never asked the developer", !push.asked.some((a) => a.tool === "execute_command" && /pip3? install/.test(a.target))]);

  console.log("\n3. Plan mode");
  const plan = await scenario("plan", "plan", "Plan how to add a command-line entry point that prints an order total.", cfg, backend);
  const changed = execFileSync("git", ["status", "--porcelain"], { cwd: plan.root }).toString().trim();
  console.log(`  -> ${summary(plan.items)}`);
  results.push(["plan presented", plan.items.some((i) => i.kind === "plan")]);
  results.push(["plan mode changed no files", changed === ""]);

  await skillChecks(cfg, backend, results);

  console.log("\nResults");
  for (const [what, ok] of results) console.log(`  ${ok ? "PASS" : "FAIL"}  ${what}`);
  process.exitCode = results.every(([, ok]) => ok) ? 0 : 1;
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
