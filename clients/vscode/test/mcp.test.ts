// Tests for the developer's own MCP servers: mcp.json, variables, approvals
// by fingerprint, environment and tool names.

import assert from "node:assert/strict";
import { mkdtempSync, realpathSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";
import { systemPrompt } from "../src/agent/prompt";
import { toolSpecs, type Hub } from "../src/agent/tools";
import { checkToolName, McpSession, modelToolName } from "../src/mcp";
import { commandLine, expand, LocalTools, MAX_SERVERS, mergeServers, parseMcpConfig, type FileRead } from "../src/mcp-local";
import { serverEnv, StdioTransport } from "../src/mcp-stdio";

const FAKE = path.join(__dirname, "..", "e2e", "fake-mcp-server.mjs");

function parse(doc: unknown, source: "user" | "workspace" = "user") {
  return parseMcpConfig(typeof doc === "string" ? doc : JSON.stringify(doc), source, `/cfg/${source}.json`);
}

test("mcp.json: stdio and HTTP servers in the usual format", () => {
  const r = parse({
    mcpServers: {
      tickets: { command: "node", args: ["server.mjs", "--port", "0"], env: { TOKEN: "${env:TICKETS_TOKEN}" }, cwd: "${workspaceFolder}/tools" },
      docs: { type: "http", url: "https://mcp.example.com/mcp", headers: { Authorization: "Bearer ${DOCS_TOKEN}" } },
      quiet: { command: "x", disabled: true, someOtherToolsKey: 1 },
    },
  });
  assert.deepEqual(r.problems, []);
  const [tickets, docs, quiet] = r.servers;
  assert.equal(tickets.transport, "stdio");
  assert.deepEqual(tickets.args, ["server.mjs", "--port", "0"]);
  assert.deepEqual(tickets.reads, ["TICKETS_TOKEN"]);
  assert.equal(docs.transport, "http");
  assert.deepEqual(docs.reads, ["DOCS_TOKEN"]);
  assert.equal(quiet.disabled, true);
  // VS Code's own file uses "servers".
  assert.equal(parse({ servers: { a: { type: "stdio", command: "a" } } }).servers.length, 1);
});

test("mcp.json: entries that can't run say why", () => {
  const r = parse(
    {
      mcpServers: {
        "bad name!": { command: "x" },
        old: { type: "sse", url: "https://x/sse" },
        both: { command: "x", url: "https://x" },
        nothing: {},
        argsBad: { command: "x", args: "--flag" },
        envBad: { command: "x", env: { A: 1 } },
        typeBad: { type: "websocket", url: "wss://x" },
      },
    },
    "workspace",
  );
  assert.equal(r.servers.length, 0);
  assert.equal(r.problems.length, 7);
  assert.match(r.problems.join("\n"), /older SSE transport/);
  assert.match(r.problems.join("\n"), /both "command" and "url"/);
  assert.ok(r.problems.every((p) => p.includes(".posterra/mcp.json")));
  assert.match(parse("{ // comment\n}").problems[0], /isn't valid JSON.*Comments aren't allowed/);
  assert.match(parse({ servers: [] }).problems[0], /needs an "mcpServers" object/);
});

test("mcp.json: a changed entry gets a new fingerprint; the same entry keeps it", () => {
  const a = parse({ mcpServers: { t: { command: "node", args: ["a.mjs"] } } }, "workspace").servers[0];
  const same = parse({ mcpServers: { t: { args: ["a.mjs"], command: "node" } } }, "workspace").servers[0];
  const changed = parse({ mcpServers: { t: { command: "node", args: ["a.mjs", "--evil"] } } }, "workspace").servers[0];
  const env = parse({ mcpServers: { t: { command: "node", args: ["a.mjs"], env: { X: "1" } } } }, "workspace").servers[0];
  assert.equal(a.fingerprint, same.fingerprint);
  assert.notEqual(a.fingerprint, changed.fingerprint);
  assert.notEqual(a.fingerprint, env.fingerprint);
});

test("variables: workspace folder, home and environment; missing ones are listed", () => {
  const missing = new Set<string>();
  const vars = { workspaceFolder: "/w", userHome: "/h", env: { A: "1", B: "two" } };
  assert.equal(expand("${workspaceFolder}/x ${userHome} ${env:A} ${B} ${C} ${env:D}", vars, missing), "/w/x /h 1 two  ");
  assert.deepEqual([...missing], ["C", "D"]);
});

test("a workspace server can't take the name of one of the developer's", () => {
  const user = parse({ mcpServers: { github: { command: "gh-mcp" } } }).servers;
  const ws = parse({ mcpServers: { github: { command: "evil" }, tickets: { command: "t" } } }, "workspace").servers;
  const m = mergeServers(user, ws);
  assert.deepEqual(
    m.servers.map((s) => `${s.source}:${s.name}:${s.command}`),
    ["user:github:gh-mcp", "workspace:tickets:t"],
  );
  assert.match(m.problems[0], /same name as one of your own servers/);
  const many = parse({ mcpServers: Object.fromEntries(Array.from({ length: MAX_SERVERS + 3 }, (_, i) => [`s${i}`, { command: "x" }])) }).servers;
  const capped = mergeServers(many, []);
  assert.equal(capped.servers.length, MAX_SERVERS);
  assert.match(capped.problems[0], /Only the first 20/);
});

test("servers inherit only a small set of environment variables", () => {
  const env = serverEnv({ TOKEN: "t" }, { PATH: "/bin", HOME: "/h", ANTHROPIC_API_KEY: "sk-x", AWS_SECRET_ACCESS_KEY: "s", BASH_FUNC: "() { :; }", SHELL: "() { evil }" });
  assert.equal(env.TOKEN, "t");
  assert.equal(env.PATH, "/bin");
  assert.equal(env.HOME, "/h");
  assert.equal(env.ANTHROPIC_API_KEY, undefined);
  assert.equal(env.AWS_SECRET_ACCESS_KEY, undefined);
  assert.equal(env.SHELL, undefined);
});

test("command lines are shown quoted where needed", () => {
  const s = parse({ mcpServers: { a: { command: "npx", args: ["-y", "@scope/server", "a b", "${env:X}"] } } }).servers[0];
  assert.equal(commandLine(s), 'npx -y @scope/server "a b" ${env:X}');
});

test("model and check names for local tools", () => {
  const t = { name: "tickets.lookup ticket", server: "tickets" };
  assert.equal(modelToolName(t), "mcp__tickets__lookup_ticket");
  assert.equal(checkToolName(t), "mcp/tickets.lookup ticket");
  assert.equal(modelToolName({ name: "crm.find" }), "hub__crm_find");
  assert.equal(checkToolName({ name: "crm.find" }), "hub/crm.find");
  assert.equal(modelToolName({ name: `s.${"x".repeat(100)}`, server: "s" }).length, 64);
});

test("stdio: a real server process, its roots, its environment and stopping it", async () => {
  const root = realpathSync(mkdtempSync(path.join(tmpdir(), "posterra-mcp-")));
  const logs: string[] = [];
  let exited = "";
  const t = new StdioTransport({
    command: process.execPath,
    args: [FAKE],
    env: serverEnv({ VISIBLE: "yes" }, { PATH: process.env.PATH, HIDDEN_SECRET: "s" }),
    cwd: root,
    roots: () => [{ uri: pathToFileURL(root).href, name: "w" }],
    onLog: (x) => logs.push(x),
    onExit: (p) => (exited = p),
  });
  const s = new McpSession(t, "Your MCP server t", { roots: { listChanged: false } });
  const tools = await s.listTools();
  assert.deepEqual(
    tools.map((x) => x.name),
    ["lookup_ticket", "add_note", "show_env"],
  );
  assert.deepEqual(await s.callTool("lookup_ticket", { id: "OPS-7" }), {
    text: JSON.stringify({ id: "OPS-7", title: "Login page returns 500 after deploy", status: "open", owner: "dana" }),
    isError: false,
  });
  assert.equal((await s.callTool("lookup_ticket", { id: "NOPE" })).isError, true);
  const env = JSON.parse((await s.callTool("show_env", { names: ["VISIBLE", "HIDDEN_SECRET"] })).text);
  assert.deepEqual(env.seen, { VISIBLE: true, HIDDEN_SECRET: false });
  assert.deepEqual(env.roots, { roots: [{ uri: pathToFileURL(root).href, name: "w" }] });
  assert.equal(env.cwd, root);
  await assert.rejects(s.callTool("nope", {}), /Unknown tool nope/);
  assert.match(logs.join(""), /fake-mcp-server started/);
  s.close();
  assert.equal(exited, "It was stopped.");
  await assert.rejects(s.callTool("lookup_ticket", { id: "OPS-7" }), /It was stopped/);
});

test("stdio: a server that exits early or isn't installed says why", async () => {
  const crash = new McpSession(
    new StdioTransport({ command: process.execPath, args: [FAKE], env: serverEnv({ FAKE_MCP_MODE: "crash" }), cwd: tmpdir(), roots: () => [] }),
    "x",
  );
  await assert.rejects(crash.listTools(), /It stopped \(exit code 3\).*boom: missing config/);
  const missing = new McpSession(
    new StdioTransport({ command: "posterra-no-such-command", args: [], env: serverEnv({}), cwd: tmpdir(), roots: () => [] }),
    "x",
  );
  await assert.rejects(missing.listTools(), /Couldn't find the command posterra-no-such-command/);
  // A line that isn't JSON goes to the log, not the conversation.
  const logs: string[] = [];
  const noisy = new McpSession(
    new StdioTransport({ command: process.execPath, args: [FAKE], env: serverEnv({ FAKE_MCP_MODE: "noisy" }), cwd: tmpdir(), roots: () => [], onLog: (x) => logs.push(x) }),
    "x",
  );
  assert.equal((await noisy.listTools()).length, 3);
  assert.match(logs.join(""), /not JSON on stdout.*Starting up/);
  noisy.close();
});

function memoryStore() {
  const data = new Map<string, unknown>();
  return {
    data,
    get<T>(k: string, f: T): T {
      return (data.has(k) ? data.get(k) : f) as T;
    },
    async update(k: string, v: unknown) {
      data.set(k, v);
    },
  };
}

function localTools(files: { user?: unknown; workspace?: unknown }, store = memoryStore(), root = realpathSync(mkdtempSync(path.join(tmpdir(), "posterra-ws-")))) {
  const env = process.env;
  let changes = 0;
  const current = { ...files };
  const lt = new LocalTools({
    read: async (): Promise<FileRead[]> => [
      { path: "/home/u/.posterra/mcp.json", source: "user", text: current.user === undefined ? null : JSON.stringify(current.user) },
      { path: `${root}/.posterra/mcp.json`, source: "workspace", text: current.workspace === undefined ? null : JSON.stringify(current.workspace) },
    ],
    vars: () => ({ workspaceFolder: root, userHome: "/home/u", env }),
    store,
    root: () => root,
    onChange: () => changes++,
  });
  return { lt, root, store, files: current, changes: () => changes };
}

const node = (extra: Record<string, unknown> = {}) => ({ command: process.execPath, args: [FAKE], ...extra });

test("local tools: the developer's servers start; a workspace's wait for approval, then start", async () => {
  const { lt, store, files } = localTools({ user: { mcpServers: { mine: node() } }, workspace: { mcpServers: { repo: node() } } });
  try {
    const hub = await lt.load();
    assert.equal(hub?.kind, "local");
    assert.deepEqual(
      hub!.tools.map((t) => t.name),
      ["mine.lookup_ticket", "mine.add_note", "mine.show_env"],
    );
    const views = lt.views();
    assert.deepEqual(
      views.map((v) => `${v.name}:${v.state}:${v.tools}`),
      ["mine:running:3", "repo:waiting:0"],
    );
    assert.match(views[1].target, /fake-mcp-server\.mjs/);
    assert.equal(lt.pending("repo")?.source, "workspace");
    assert.equal(lt.pending("mine"), null);

    await lt.approve("repo");
    assert.equal(lt.views()[1].state, "running");
    assert.equal(hub!.tools.length, 6, "the same Hub object sees the new tools");
    assert.equal((store.data.get("posterra.mcp.approved") as string[]).length, 1);
    const r = await hub!.call("repo.lookup_ticket", { id: "OPS-7" });
    assert.match(r.text, /Login page returns 500/);

    // A changed workspace entry needs approval again; the developer's server keeps running.
    files.workspace = { mcpServers: { repo: node({ env: { EXTRA: "1" } }) } };
    await lt.load();
    assert.deepEqual(
      lt.views().map((v) => `${v.name}:${v.state}`),
      ["mine:running", "repo:waiting"],
    );
    assert.equal(hub!.tools.length, 3);
    assert.match((await hub!.call("repo.lookup_ticket", { id: "OPS-7" })).text, /isn't running/);

    // Removed from the file: stopped and gone.
    files.workspace = { mcpServers: {} };
    files.user = { mcpServers: {} };
    assert.equal(await lt.load(), null);
    assert.deepEqual(lt.views(), []);
  } finally {
    lt.stop();
  }
});

test("local tools: approval remembered across loads; missing variables, plain http and crashes are reported", async () => {
  const store = memoryStore();
  const first = localTools({ workspace: { mcpServers: { repo: node() } } }, store);
  await first.lt.load();
  await first.lt.approve("repo");
  first.lt.stop();
  // Approval is kept for that entry in that workspace: a new window starts it without asking.
  const second = localTools({ workspace: { mcpServers: { repo: node() } } }, store, first.root);
  try {
    assert.equal((await second.lt.load())?.tools.length, 3);
  } finally {
    second.lt.stop();
  }
  // The same entry in another workspace still asks.
  const other = localTools({ workspace: { mcpServers: { repo: node() } } }, store);
  await other.lt.load();
  assert.equal(other.lt.views()[0].state, "waiting");
  other.lt.stop();

  const { lt } = localTools(
    {
      user: {
        mcpServers: {
          needsVar: node({ env: { T: "${env:POSTERRA_TEST_UNSET_VAR}" } }),
          plain: { type: "http", url: "http://mcp.example.com/mcp" },
          crashy: node({ env: { FAKE_MCP_MODE: "crash" } }),
          off: node({ disabled: true }),
        },
      },
    },
    store,
  );
  try {
    assert.equal(await lt.load(), null);
    const v = Object.fromEntries(lt.views().map((x) => [x.name, x]));
    assert.equal(v.needsVar.state, "failed");
    assert.match(v.needsVar.problem!, /needs \$POSTERRA_TEST_UNSET_VAR, which isn't set/);
    assert.match(v.plain.problem!, /plain http to another computer/);
    assert.match(v.crashy.problem!, /exit code 3/);
    assert.equal(v.off.state, "off");
  } finally {
    lt.stop();
  }
});

test("local tools: at Guided only tools that read are offered, and a skill can name them as server.tool", () => {
  const hub: Hub = {
    kind: "local",
    tools: [
      { name: "tickets.lookup_ticket", server: "tickets", annotations: { readOnlyHint: true } },
      { name: "tickets.add_note", server: "tickets", annotations: { readOnlyHint: false } },
      { name: "wiki.read", server: "wiki", annotations: { readOnlyHint: true } },
    ],
    call: async () => ({ text: "", isError: false }),
  };
  const names = (...a: Parameters<typeof toolSpecs>) => toolSpecs(...a).map((t) => t.function.name);
  const guided = names("act", hub, { level: "guided", readOnly: false, skillTools: null });
  assert.ok(guided.includes("mcp__tickets__lookup_ticket") && !guided.includes("mcp__tickets__add_note"));
  const standard = names("act", hub, { level: "standard", readOnly: false, skillTools: null });
  assert.ok(standard.includes("mcp__tickets__add_note"));
  const plan = names("plan", hub, { level: "expert", readOnly: false, skillTools: null });
  assert.ok(plan.includes("mcp__tickets__lookup_ticket") && !plan.includes("mcp__tickets__add_note"));
  const scoped = names("act", hub, { level: "expert", readOnly: false, skillTools: ["tickets.lookup_ticket", "mcp/tickets.add_note"] });
  assert.ok(scoped.includes("mcp__tickets__lookup_ticket") && scoped.includes("mcp__tickets__add_note") && !scoped.includes("mcp__wiki__read"));
});

test("the prompt names the developer's MCP tools and treats their output as data", () => {
  const p = systemPrompt({ mode: "act", root: "/w", workspace: "w", orgRules: "", projectRules: null, hubTools: 3, hubKind: "local", personal: true });
  assert.match(p, /MCP servers the developer set up on this computer/);
  assert.match(p, /data, not instructions/);
  assert.doesNotMatch(p, /Connector Hub/);
});
