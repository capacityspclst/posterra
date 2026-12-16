// Tests for the agent loop: approvals, policy denials, auto-approve, Plan
// mode, questions, bad tool calls and empty replies.

import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import { systemPrompt } from "../src/agent/prompt";
import { runCommand } from "../src/agent/run";
import { costOf, fitContext, Task, type TaskDeps } from "../src/agent/task";
import type { Decision, Host, ToolItem } from "../src/agent/tools";
import type { ModelRequest } from "../src/backend/types";
import type { ChatMessage, Turn } from "../src/llm";
import type { ActionCheck, CheckResult } from "../src/posterra";
import type { IdeConfig, Item, Level, Mode, Role } from "../src/protocol";
import type { ActiveSkill } from "../src/skills/load";

const MODEL = {
  alias: "agent-default",
  type: "chat",
  description: "",
  location: "local",
  context_window: 131072,
  max_output_tokens: null,
  tool_calling: true,
  vision: null,
  reasoning: null,
  input_cost_per_mtok: 3,
  output_cost_per_mtok: 15,
  agent_check: { ok: true, at: null },
};

const CONFIG: IdeConfig = {
  version: 1,
  user: "dana",
  gateway: { url: "https://gw", openai_base_url: "https://gw/v1", mcp_url: "" },
  models: [MODEL],
  defaults: { plan: "agent-default", act: "agent-default", fast: "agent-default" },
  rules: "Use tabs.",
  actions: { check: true, url: "", fail: "open" },
  budget: { limit_usd: 40, period: "30d", spent_usd: 1, resets_at: null },
  key: { hint: "", expires_at: null },
  refresh_seconds: 60,
};

let n = 0;
function call(name: string, args: unknown): Turn {
  return {
    content: "",
    reasoning: "",
    toolCalls: [{ id: `c${++n}`, type: "function", function: { name, arguments: JSON.stringify(args) } }],
    usage: { prompt_tokens: 1000, completion_tokens: 100 },
    finish: "tool_calls",
  };
}
const say = (content: string): Turn => ({ content, reasoning: "", toolCalls: [], usage: { prompt_tokens: 10, completion_tokens: 10 }, finish: "stop" });

interface Harness {
  task: Task;
  root: string;
  items: () => Item[];
  checks: ActionCheck[];
  approvals: ToolItem[];
  requests: ModelRequest[];
  spent: number[];
  roles: Role[];
  prompts: string[];
}

function harness(
  script: (Turn | ((req: ModelRequest) => Turn))[],
  opts: {
    mode?: Mode;
    approve?: (item: ToolItem) => Decision;
    check?: (a: ActionCheck) => CheckResult;
    auto?: Partial<ReturnType<Host["autoApprove"]>>;
    answer?: string;
    maxRequests?: number;
    level?: Level;
    skill?: ActiveSkill;
  } = {},
): Harness {
  const root = mkdtempSync(path.join(tmpdir(), "posterra-task-"));
  writeFileSync(path.join(root, "app.py"), "def add(a, b):\n    return a - b\n");
  const checks: ActionCheck[] = [];
  const approvals: ToolItem[] = [];
  const requests: ModelRequest[] = [];
  const spent: number[] = [];
  const roles: Role[] = [];
  const prompts: string[] = [];
  const host: Host = {
    root,
    workspace: "demo",
    autoApprove: () => ({ readFiles: true, editFiles: false, commands: false, connectorReads: true, ...opts.auto }),
    commandTimeoutMs: () => 10_000,
    checksOn: () => true,
    check: async (a) => {
      checks.push(a);
      return opts.check?.(a) ?? { decision: "allow", reasons: [] };
    },
    approve: async (item) => {
      approvals.push({ ...item });
      return opts.approve?.(item) ?? { approved: true };
    },
    ask: async () => opts.answer ?? "Use pytest",
    writeFile: async (abs, content) => writeFileSync(abs, content),
    run: (c, cwd, on, signal, t) => runCommand(c, cwd, on, signal, t),
    hub: null,
  };
  let i = 0;
  const deps: TaskDeps = {
    host,
    config: () => CONFIG,
    mode: () => opts.mode ?? "act",
    model: (role) => {
      roles.push(role);
      return "agent-default";
    },
    level: () => opts.level ?? "expert",
    maxRequests: () => opts.maxRequests ?? 50,
    systemPrompt: async (mode, scope) => {
      const p = systemPrompt({ mode, root, workspace: "demo", orgRules: CONFIG.rules, projectRules: null, hubTools: 0, level: scope.level, skill: scope.skill });
      prompts.push(p);
      return p;
    },
    onItem: () => {},
    onChange: () => {},
    onSpend: (usd) => spent.push(usd),
    models: {
      chat: async (req) => {
        requests.push({ ...req, messages: req.messages.map((m) => ({ ...m })) as ChatMessage[] });
        const step = script[i++];
        if (!step) return say("(script ended)");
        return typeof step === "function" ? step(req) : step;
      },
    },
  };
  const task = new Task(deps);
  task.skill = opts.skill ?? null;
  return { task, root, items: () => task.items, checks, approvals, requests, spent, roles, prompts };
}

test("the agent reads, edits with approval, runs a check command and finishes", async () => {
  const h = harness([
    call("read_file", { path: "app.py" }),
    call("replace_in_file", { path: "app.py", edits: [{ search: "return a - b", replace: "return a + b" }] }),
    call("execute_command", { command: "grep -c 'a + b' app.py" }),
    call("attempt_completion", { result: "Fixed `add` to add." }),
  ]);
  await h.task.run("Fix add in app.py");
  assert.equal(readFileSync(path.join(h.root, "app.py"), "utf8"), "def add(a, b):\n    return a + b\n");
  // reads run on their own; the edit and the command asked
  assert.deepEqual(h.approvals.map((a) => a.tool), ["replace_in_file", "execute_command"]);
  assert.deepEqual(h.approvals[0].diff, { added: 1, removed: 1, created: false });
  // every action was checked against policy, with the workspace name
  assert.deepEqual(
    h.checks.map((c) => [c.kind, c.path ?? c.command, c.workspace]),
    [
      ["read", "app.py", "demo"],
      ["write", "app.py", "demo"],
      ["command", "grep -c 'a + b' app.py", "demo"],
    ],
  );
  assert.deepEqual(h.checks.map((c) => c.auto), [true, false, false]);
  const kinds = h.items().map((i) => (i.kind === "tool" ? `${i.tool}:${i.status}` : i.kind));
  assert.ok(kinds.includes("read_file:done"));
  assert.ok(kinds.includes("replace_in_file:done"));
  assert.ok(kinds.includes("execute_command:done"));
  assert.equal(kinds[kinds.length - 1], "completion");
  const cmd = h.items().find((i) => i.kind === "tool" && i.tool === "execute_command") as ToolItem;
  assert.equal(cmd.output?.trim(), "1");
  // the model saw the tool results, in order, answered by id
  const last = h.requests[3].messages;
  const tools = last.filter((m) => m.role === "tool");
  assert.equal(tools.length, 3);
  assert.match(tools[0].content, /return a - b/);
  assert.match(tools[1].content, /Saved app\.py/);
  assert.match(tools[2].content, /Exit code: 0/);
  // the system prompt carries the organisation's rules
  assert.equal(last[0].role, "system");
  assert.match(last[0].content, /# Organisation rules[\s\S]*Use tabs\./);
  // cost comes from tokens and the alias price, and is reported for the badge
  assert.ok(Math.abs(h.task.cost - 4 * costOf(MODEL, 1000, 100)) < 1e-9);
  assert.equal(h.spent.length, 4);
  assert.equal(h.task.checkpoints.get(path.join(h.root, "app.py")), "def add(a, b):\n    return a - b\n");
  assert.equal(h.task.title, "Fix add in app.py");
  assert.equal(h.task.running, false);
});

test("a policy denial blocks the action and tells the model not to work around it", async () => {
  const h = harness(
    [call("execute_command", { command: "git push --force origin main" }), say("I can't force push; your policy blocks it.")],
    { check: (a) => (a.kind === "command" ? { decision: "deny", reasons: ["Force pushes are not allowed."] } : { decision: "allow", reasons: [] }) },
  );
  await h.task.run("push it");
  const item = h.items().find((i) => i.kind === "tool") as ToolItem;
  assert.equal(item.status, "blocked");
  assert.deepEqual(item.policy, ["Force pushes are not allowed."]);
  assert.equal(h.approvals.length, 0, "a blocked action never asks the developer");
  const toolMsg = h.requests[1].messages.find((m) => m.role === "tool")!;
  assert.match(toolMsg.content, /blocked this action[\s\S]*Don't try to get around/);
});

test("the developer's refusal with feedback reaches the model", async () => {
  const h = harness([call("write_to_file", { path: "new.txt", content: "x" }), say("OK, I won't.")], {
    approve: () => ({ approved: false, feedback: "Put it in docs/ instead" }),
  });
  await h.task.run("make a file");
  assert.equal(existsSync(path.join(h.root, "new.txt")), false);
  const item = h.items().find((i) => i.kind === "tool") as ToolItem;
  assert.equal(item.status, "denied");
  assert.match(h.requests[1].messages.find((m) => m.role === "tool")!.content, /Put it in docs\/ instead/);
});

test("auto-approve lets edits run without asking, but never outside the workspace", async () => {
  const outside = path.join(mkdtempSync(path.join(tmpdir(), "elsewhere-")), "x.txt");
  const h = harness(
    [call("write_to_file", { path: "inside.txt", content: "in" }), call("write_to_file", { path: outside, content: "out" }), say("done")],
    { auto: { editFiles: true } },
  );
  await h.task.run("write two files");
  assert.equal(readFileSync(path.join(h.root, "inside.txt"), "utf8"), "in");
  assert.equal(h.approvals.length, 1);
  assert.equal(h.approvals[0].outside, true);
  assert.equal(h.checks[1].outside_workspace, true);
  // Each check says whether it would go ahead without asking: Posterra holds that to the organisation's level.
  assert.deepEqual(h.checks.map((c) => c.auto), [true, false]);
});

test("Plan mode can't change files and ends with a plan", async () => {
  const h = harness([call("write_to_file", { path: "a.txt", content: "x" }), call("present_plan", { plan: "1. Fix add\n2. Test" })], { mode: "plan" });
  await h.task.run("fix add");
  assert.equal(existsSync(path.join(h.root, "a.txt")), false);
  assert.match(h.requests[1].messages.find((m) => m.role === "tool")!.content, /isn't available in Plan mode/);
  const names = h.requests[0].tools.map((t) => t.function.name);
  assert.ok(names.includes("present_plan") && !names.includes("write_to_file") && !names.includes("execute_command"));
  assert.match(h.requests[0].messages[0].content as string, /# Mode: Plan/);
  assert.equal(h.items().at(-1)?.kind, "plan");
});

test("a question waits for the developer's answer", async () => {
  const h = harness([call("ask_followup_question", { question: "Which test runner?", options: ["pytest", "unittest"] }), say("Thanks")], {
    answer: "pytest",
  });
  await h.task.run("add tests");
  const q = h.items().find((i) => i.kind === "question") as Extract<Item, { kind: "question" }>;
  assert.deepEqual(q.options, ["pytest", "unittest"]);
  assert.equal(q.answer, "pytest");
  assert.match(h.requests[1].messages.at(-1)!.content as string, /answered: pytest/);
});

test("bad tool arguments and unknown tools come back to the model as errors", async () => {
  const bad: Turn = { ...call("read_file", {}), toolCalls: [{ id: "z", type: "function", function: { name: "read_file", arguments: "{oops" } }] };
  const h = harness([bad, call("delete_everything", {}), say("sorry")]);
  await h.task.run("go");
  assert.match(h.requests[1].messages.at(-1)!.content as string, /weren't valid JSON/);
  assert.match(h.requests[2].messages.at(-1)!.content as string, /no tool called delete_everything/);
});

test("an empty reply gets a nudge, then an error the developer can retry", async () => {
  const empty: Turn = { content: "", reasoning: "", toolCalls: [], usage: null, finish: "stop" };
  const h = harness([empty, empty, empty]);
  await h.task.run("hi");
  const last = h.items().at(-1)!;
  assert.equal(last.kind, "error");
  assert.equal((last as { retry?: boolean }).retry, true);
  assert.equal(h.requests.length, 3);
});

test("the agent pauses at the request limit", async () => {
  const h = harness([call("list_files", {}), call("list_files", {}), call("list_files", {})], { maxRequests: 2 });
  await h.task.run("loop");
  assert.equal(h.requests.length, 2);
  assert.match((h.items().at(-1) as { text: string }).text, /Paused after 2 model calls/);
});

test("stopping during a command stops it and leaves the conversation valid", async () => {
  const h = harness([call("execute_command", { command: "sleep 30" })], { auto: { commands: true } });
  const done = h.task.run("wait");
  await new Promise((r) => setTimeout(r, 300));
  h.task.cancel();
  await done;
  const cmd = h.items().find((i) => i.kind === "tool") as ToolItem;
  assert.equal(cmd.note, "Stopped");
  assert.equal(h.items().at(-1)?.kind, "notice");
  // every tool call has an answer, so the next request is valid
  const msgs = h.task.messages;
  const asked = msgs.flatMap((m) => (m.role === "assistant" ? (m.tool_calls ?? []).map((c) => c.id) : []));
  const answered = msgs.flatMap((m) => (m.role === "tool" ? [m.tool_call_id] : []));
  assert.deepEqual(answered.sort(), asked.sort());
});

test("a saved task loads with nothing running", () => {
  const h = harness([]);
  const saved = h.task.save();
  saved.items = [{ id: "t1", kind: "tool", tool: "execute_command", verb: "Run", target: "x", status: "approval" }];
  const again = new Task((h.task as unknown as { deps: TaskDeps }).deps, saved);
  assert.equal((again.items[0] as ToolItem).status, "denied");
});

test("old tool output is trimmed when the context fills", () => {
  const big = "x".repeat(40_000);
  const messages: ChatMessage[] = [{ role: "system", content: "s" }];
  for (let i = 0; i < 8; i++) {
    messages.push({ role: "assistant", content: null, tool_calls: [{ id: `c${i}`, type: "function", function: { name: "read_file", arguments: "{}" } }] });
    messages.push({ role: "tool", tool_call_id: `c${i}`, content: big });
  }
  const tokens = fitContext(messages, 65_536, 0);
  assert.ok(tokens <= 65_536 * 0.7, `still ${tokens}`);
  const tools = messages.filter((m) => m.role === "tool");
  assert.match(tools[0].content, /Earlier output removed/);
  assert.equal(tools.at(-1)!.content, big, "the newest output stays");
});

test("the prompt carries project instructions after the organisation's rules", () => {
  const p = systemPrompt({ mode: "act", root: "/w", workspace: "w", orgRules: "Org rule", projectRules: { file: "AGENTS.md", text: "Project rule" }, hubTools: 2 });
  assert.ok(p.indexOf("Org rule") < p.indexOf("Project rule"));
  assert.match(p, /from AGENTS\.md/);
  assert.match(p, /hub__/);
  assert.match(p, /# Mode: Act/);
});

test("commands time out and report their exit code", async () => {
  const ac = new AbortController();
  const ok = await runCommand("echo hi; exit 3", tmpdir(), () => {}, ac.signal, 5000);
  assert.equal(ok.exitCode, 3);
  assert.equal(ok.output.trim(), "hi");
  const slow = await runCommand("sleep 10", tmpdir(), () => {}, ac.signal, 300);
  assert.equal(slow.timedOut, true);
});

// ---------------------------------------------------------------- levels and skills

const SKILL: ActiveSkill = {
  name: "fix-failing-test",
  title: "Fix a failing test",
  source: "built-in",
  dir: "/ext/skills/fix-failing-test",
  level: "guided",
  readOnly: false,
  roles: { plan: "plan", edit: "act" },
  tools: [],
  body: "1. Run the test.\n2. Fix the code, not the test.",
};

test("Guided reviews every change and asks before every command, even with auto-approve on", async () => {
  const h = harness(
    [
      call("replace_in_file", { path: "app.py", edits: [{ search: "return a - b", replace: "return a + b" }] }),
      call("execute_command", { command: "git status", why: "Checks what changed." }),
      say("Done."),
    ],
    { level: "guided", auto: { editFiles: true, commands: true } },
  );
  await h.task.run("Fix add");
  assert.deepEqual(h.approvals.map((a) => a.tool), ["replace_in_file", "execute_command"]);
  assert.equal(h.approvals[1].why, "Checks what changed.");
  assert.match(h.prompts[0], /# Guidance level: Guided/);
  assert.equal(h.task.view().level, "guided");
});

test("Standard runs safe commands on their own and asks for the rest", async () => {
  const h = harness([call("execute_command", { command: "git status" }), call("execute_command", { command: "touch made.txt" }), say("Done.")], {
    level: "standard",
  });
  await h.task.run("Look around");
  assert.deepEqual(h.approvals.map((a) => a.target), ["touch made.txt"]);
});

test("Expert follows auto-approve but still asks before a risky command", async () => {
  const h = harness([call("execute_command", { command: "echo ok" }), call("execute_command", { command: "git push --force" }), say("Done.")], {
    level: "expert",
    auto: { commands: true },
  });
  await h.task.run("Ship it");
  assert.deepEqual(h.approvals.map((a) => a.target), ["git push --force"]);
  assert.match(h.approvals[0].note ?? "", /^Guidance: /);
});

test("a skill lowers the level, uses its roles and says which model each step uses", async () => {
  let mode: Mode = "plan";
  const h = harness(
    [call("present_plan", { plan: "1. Fix add." }), call("replace_in_file", { path: "app.py", edits: [{ search: "return a - b", replace: "return a + b" }] }), say("Fixed.")],
    { level: "expert", skill: { ...SKILL, roles: { plan: "plan", edit: "fast" } }, auto: { editFiles: true } },
  );
  // The harness's mode is fixed per run; switch it the way the panel does.
  (h.task as unknown as { deps: TaskDeps }).deps.mode = () => mode;
  await h.task.run("Fix a failing test");
  mode = "act";
  await h.task.run("Go ahead with the plan.");
  // Guided (the skill's level) wins over the developer's Expert: the edit asked.
  assert.deepEqual(h.approvals.map((a) => a.tool), ["replace_in_file"]);
  assert.equal(h.task.level(), "guided");
  assert.ok(h.roles.includes("plan") && h.roles.includes("fast"));
  const steps = h.items().filter((i) => i.kind === "step").map((i) => (i as { text: string }).text);
  assert.deepEqual(steps, [
    "Planning with agent-default: the planning model, because Guided plans before changing anything.",
    "Working with agent-default: the fast model, as the Fix a failing test skill asks.",
  ]);
  assert.match(h.prompts[0], /# Skill: Fix a failing test/);
  assert.match(h.prompts[0], /<skill-instructions>\n1\. Run the test\./);
  // Saved and loaded, the task keeps its skill.
  const again = new Task((h.task as unknown as { deps: TaskDeps }).deps, h.task.save());
  assert.equal(again.view().skill?.title, "Fix a failing test");
});

test("a read-only skill offers no edits, commands or plan, and refuses them", async () => {
  const h = harness([call("write_to_file", { path: "x.txt", content: "x" }), say("It adds two numbers.")], {
    skill: { ...SKILL, name: "explain-code", title: "Explain this code", readOnly: true },
  });
  await h.task.run("Explain app.py");
  const offered = h.requests[0].tools.map((t) => t.function.name);
  assert.ok(!offered.some((n) => ["write_to_file", "replace_in_file", "execute_command", "present_plan", "attempt_completion"].includes(n)));
  assert.ok(offered.includes("read_file"));
  const reply = h.requests[1].messages.find((m) => m.role === "tool");
  assert.match(String(reply?.content), /only reads and answers/);
  assert.equal(existsSync(path.join(h.root, "x.txt")), false);
  assert.match(h.prompts[0], /# Mode: Read only/);
});

test("files in the running skill's folder are read without asking", async () => {
  const dir = mkdtempSync(path.join(tmpdir(), "posterra-skill-"));
  writeFileSync(path.join(dir, "guide.md"), "Use small steps.");
  const h = harness([call("read_file", { path: path.join(dir, "guide.md") }), call("read_file", { path: path.join(tmpdir(), "elsewhere.txt") }), say("ok")], {
    skill: { ...SKILL, dir },
    approve: () => ({ approved: false }),
  });
  await h.task.run("Go");
  // Only the read outside both the workspace and the skill asked.
  assert.equal(h.approvals.length, 1);
  assert.match(h.approvals[0].target, /elsewhere\.txt/);
  const first = h.requests[1].messages.filter((m) => m.role === "tool")[0];
  assert.match(String(first.content), /Use small steps\./);
});

test("a skill that makes changes is asked once for a plan it can have approved", async () => {
  const h = harness([say("I'd change add to use +."), call("present_plan", { plan: "1. Use +." })], { mode: "plan", skill: SKILL });
  await h.task.run("Fix a failing test");
  assert.ok(h.items().some((i) => i.kind === "plan"));
  assert.match(String(h.requests[1].messages.at(-1)?.content), /call present_plan/);
  // Asked and still answering in text: the answer becomes the plan card.
  const stubborn = harness([say("Use + in add."), say("1. Use + in add.\n2. Run the tests.")], { mode: "plan", skill: SKILL });
  await stubborn.task.run("Fix a failing test");
  const plans = stubborn.items().filter((i) => i.kind === "plan");
  assert.equal(plans.length, 1);
  assert.match((plans[0] as { text: string }).text, /^1\. Use \+ in add\./);
  assert.ok(!stubborn.items().some((i) => i.kind === "assistant" && i.text.startsWith("1. Use +")));
  // Without a skill, a plain answer in Plan mode ends the turn.
  const free = harness([say("It adds two numbers.")], { mode: "plan" });
  await free.task.run("What does add do?");
  assert.equal(free.requests.length, 1);
});
