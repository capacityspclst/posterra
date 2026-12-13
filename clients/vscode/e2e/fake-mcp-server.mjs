// A small stdio MCP server for tests: newline-delimited JSON-RPC on stdin and
// stdout. Tools:
//   lookup_ticket (read-only)  returns a fixed ticket by id
//   add_note      (changes)    appends a note to $NOTES_FILE
//   show_env                   which of the variables it was asked about it can see
// It asks the client for roots once initialized, and says on stderr that it started.
// FAKE_MCP_MODE=crash exits before answering; =noisy prints a non-JSON line first.

import { appendFileSync } from "node:fs";
import { createInterface } from "node:readline";

const mode = process.env.FAKE_MCP_MODE ?? "";
let rootsAnswer = null;
process.stderr.write("fake-mcp-server started\n");
if (mode === "crash") {
  process.stderr.write("boom: missing config\n");
  process.exit(3);
}
if (mode === "noisy") process.stdout.write("Starting up, please wait...\n");

const TICKETS = {
  "OPS-7": { id: "OPS-7", title: "Login page returns 500 after deploy", status: "open", owner: "dana" },
};

const TOOLS = [
  {
    name: "lookup_ticket",
    title: "Look up a ticket",
    description: "Returns a ticket's title, status and owner by its id, for example OPS-7.",
    inputSchema: { type: "object", properties: { id: { type: "string", description: "Ticket id" } }, required: ["id"] },
    annotations: { readOnlyHint: true },
  },
  {
    name: "add_note",
    title: "Add a note to a ticket",
    description: "Adds a note to a ticket.",
    inputSchema: {
      type: "object",
      properties: { id: { type: "string" }, note: { type: "string" } },
      required: ["id", "note"],
    },
    annotations: { readOnlyHint: false },
  },
  {
    name: "show_env",
    description: "Says which of the named environment variables this server can see.",
    inputSchema: { type: "object", properties: { names: { type: "array", items: { type: "string" } } }, required: ["names"] },
    annotations: { readOnlyHint: true },
  },
];

const send = (m) => process.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", ...m })}\n`);
const text = (t, isError = false) => ({ content: [{ type: "text", text: t }], isError });

createInterface({ input: process.stdin }).on("line", (line) => {
  if (!line.trim()) return;
  const msg = JSON.parse(line);
  if (msg.id !== undefined && msg.method === undefined) {
    if (msg.id === "roots-1") rootsAnswer = msg.result ?? msg.error;
    return;
  }
  switch (msg.method) {
    case "initialize":
      return send({
        id: msg.id,
        result: { protocolVersion: "2025-06-18", capabilities: { tools: { listChanged: true } }, serverInfo: { name: "fake-tickets", version: "1.0.0" } },
      });
    case "notifications/initialized":
      if (msg.method && (process.env.FAKE_MCP_ASK_ROOTS ?? "1") === "1") send({ id: "roots-1", method: "roots/list", params: {} });
      return;
    case "tools/list":
      return send({ id: msg.id, result: { tools: TOOLS } });
    case "tools/call": {
      const { name, arguments: a = {} } = msg.params ?? {};
      if (name === "lookup_ticket") {
        const t = TICKETS[a.id];
        return send({ id: msg.id, result: t ? text(JSON.stringify(t)) : text(`No ticket ${a.id}.`, true) });
      }
      if (name === "add_note") {
        if (process.env.NOTES_FILE) appendFileSync(process.env.NOTES_FILE, `${a.id}: ${a.note}\n`);
        return send({ id: msg.id, result: text(`Added a note to ${a.id}.`) });
      }
      if (name === "show_env") {
        const seen = Object.fromEntries((a.names ?? []).map((n) => [n, n in process.env]));
        return send({ id: msg.id, result: text(JSON.stringify({ seen, roots: rootsAnswer, cwd: process.cwd() })) });
      }
      return send({ id: msg.id, error: { code: -32602, message: `Unknown tool ${name}` } });
    }
    case "ping":
      return send({ id: msg.id, result: {} });
    default:
      if (msg.id !== undefined) send({ id: msg.id, error: { code: -32601, message: `Unknown method ${msg.method}` } });
  }
});
