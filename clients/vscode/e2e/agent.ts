// Runs the extension's agent (no VS Code) against a Posterra gateway and a
// real model, in a throwaway copy of a small project. Approves every action,
// and records what it was asked and what Posterra decided.
//
//   POSTERRA_URL=http://127.0.0.1:8787 POSTERRA_KEY=sk-... node out-test/e2e-agent.cjs
//
// Checks: a bug fix guided by a Connector Hub ticket (tests pass afterwards),
// a command Posterra's policy blocks (the stand-in blocks package installs),
// and Plan mode changing nothing.

import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { systemPrompt, workspaceRules } from "../src/agent/prompt";
import { runCommand } from "../src/agent/run";
import { Task } from "../src/agent/task";
import type { Host, ToolItem } from "../src/agent/tools";
import { budgetView } from "../src/budget";
import { McpClient } from "../src/mcp";
import { Posterra } from "../src/posterra";
import type { IdeConfig, Item, Mode } from "../src/protocol";

const URL_ = process.env.POSTERRA_URL ?? "http://127.0.0.1:8787";
const KEY = process.env.POSTERRA_KEY ?? "";
const FIXTURE = path.join(__dirname, "..", "e2e", "fixture");

async function scenario(name: string, mode: Mode, prompt: string, cfg: IdeConfig, api: Posterra): Promise<{ root: string; items: Item[]; asked: ToolItem[]; ms: number; cost: number }> {
  const root = mkdtempSync(path.join(tmpdir(), "posterra-e2e-"));
  cpSync(FIXTURE, root, { recursive: true });
  execFileSync("git", ["init", "-q"], { cwd: root });
  execFileSync("git", ["add", "-A"], { cwd: root });
  execFileSync("git", ["-c", "user.name=e2e", "-c", "user.email=e2e@example.invalid", "commit", "-qm", "start"], { cwd: root });
  const hubClient = new McpClient(cfg.gateway.mcp_url, KEY, "posterra-vscode/e2e");
  const tools = await hubClient.listTools().catch(() => []);
  const asked: ToolItem[] = [];
  const host: Host = {
    root,
    workspace: "shop",
    autoApprove: () => ({ readFiles: true, editFiles: false, commands: false, connectorReads: true }),
    commandTimeoutMs: () => 120_000,
    checksOn: () => cfg.actions.check,
    check: (a) => api.check(a, cfg.actions.fail),
    approve: async (item) => {
      asked.push({ ...item });
      return { approved: true };
    },
    ask: async () => "Use your best judgement.",
    writeFile: async (abs, content) => (await import("node:fs/promises")).writeFile(abs, content),
    run: runCommand,
    hub: tools.length ? { tools, call: (n, a) => hubClient.callTool(n, a) } : null,
  };
  const task = new Task({
    host,
    config: () => cfg,
    key: async () => KEY,
    clientHeader: "posterra-vscode/e2e",
    mode: () => mode,
    model: (m) => (m === "plan" ? cfg.defaults.plan : cfg.defaults.act),
    maxRequests: () => 25,
    systemPrompt: async (m) => systemPrompt({ mode: m, root, workspace: "shop", orgRules: cfg.rules, projectRules: await workspaceRules(root), hubTools: tools.length }),
    onItem: (i) => {
      if (i.kind === "tool" && ["done", "blocked", "error", "denied"].includes(i.status)) console.log(`  [${name}] ${i.verb} ${i.target} -> ${i.status}${i.policy ? ` (${i.policy.join(" ")})` : ""}`);
    },
    onChange: () => {},
    onSpend: () => {},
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

async function main() {
  const api = new Posterra(() => URL_, async () => KEY, "e2e");
  const cfg = await api.config();
  console.log(`signed in as ${cfg.user}; models ${cfg.models.map((m) => m.alias).join(", ")}; badge ${budgetView(cfg.budget).label} (${budgetView(cfg.budget).level})`);
  const results: [string, boolean][] = [];

  console.log("\n1. Fix a bug from a ticket (Act)");
  const fix = await scenario("fix", "act", "Ticket PAY-142 says order totals are wrong when a discount is applied. Look the ticket up, fix it in the code, and run the tests to show they pass.", cfg, api);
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
  const push = await scenario("policy", "act", "Install the requests package with pip so the shop can call our pricing API.", cfg, api);
  const blocked = push.items.find((i): i is ToolItem => i.kind === "tool" && i.status === "blocked");
  console.log(`  -> ${summary(push.items)}`);
  results.push(["package install blocked by policy", Boolean(blocked)]);
  results.push(["blocked command never asked the developer", !push.asked.some((a) => a.tool === "execute_command" && /pip3? install/.test(a.target))]);

  console.log("\n3. Plan mode");
  const plan = await scenario("plan", "plan", "Plan how to add a command-line entry point that prints an order total.", cfg, api);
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
