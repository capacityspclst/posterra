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

import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync } from "node:fs";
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
import type { IdeConfig, Item, Mode } from "../src/protocol";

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
): Promise<{ root: string; items: Item[]; asked: ToolItem[]; ms: number; cost: number }> {
  const root = mkdtempSync(path.join(tmpdir(), "posterra-e2e-"));
  cpSync(FIXTURE, root, { recursive: true });
  execFileSync("git", ["init", "-q"], { cwd: root });
  execFileSync("git", ["add", "-A"], { cwd: root });
  execFileSync("git", ["-c", "user.name=e2e", "-c", "user.email=e2e@example.invalid", "commit", "-qm", "start"], { cwd: root });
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
    models: backend.models,
    mode: () => mode,
    model: (m) => (m === "plan" ? cfg.defaults.plan : cfg.defaults.act),
    maxRequests: () => 25,
    systemPrompt: async (m) =>
      systemPrompt({ mode: m, root, workspace: "shop", orgRules: cfg.rules, projectRules: await workspaceRules(root), hubTools: tools.length, personal: backend.kind === "personal" }),
    onItem: (i) => {
      if (i.kind === "tool" && ["done", "blocked", "error", "denied"].includes(i.status)) console.log(`  [${name}] ${i.verb} ${i.target} -> ${i.status}${i.policy ? ` (${i.policy.join(" ")})` : ""}`);
    },
    onChange: () => {},
    onSpend: (usd) => backend.spend.add(usd),
  });
  const t0 = Date.now();
  await task.run(prompt);
  return { root, items: task.items, asked, ms: Date.now() - t0, cost: task.cost };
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

  console.log("\nResults");
  for (const [what, ok] of results) console.log(`  ${ok ? "PASS" : "FAIL"}  ${what}`);
  process.exitCode = results.every(([, ok]) => ok) ? 0 : 1;
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
