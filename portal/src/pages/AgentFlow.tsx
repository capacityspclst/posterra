// An agent's workflow for Agent fleet: a saved Studio flow as steps and
// links, or a recent run built from the agent's calls.

import { useId, useState } from "react";
import { api, type InventoryAgent, type KeyActivity } from "../api";
import { Alert, Badge, Card, Empty, tokens, useLoad, when } from "../ui";

type WorkflowNode = { id: string; label: string; kind: "step" | "model" | "model_binding"; alias: string };
type WorkflowEdge = { source: string; target: string; label: string };
type Workflow = { nodes: WorkflowNode[]; edges: WorkflowEdge[] };
type Stage = { label: string; model: string; seconds: number | null; tokens: number | null };
type Report = { run: string; trace: string; outcome: string; stages: Stage[] };

const NODE_WIDTH = 174;
const NODE_HEIGHT = 88;
const COLUMN_GAP = 60;
const ROW_GAP = 24;
const GRAPH_PADDING = 12;

const NODE_LABEL: Record<WorkflowNode["kind"], string> = {
  step: "Workflow step",
  model: "Model call",
  model_binding: "Model configuration",
};

function object(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" ? value as Record<string, unknown> : {};
}

function nonnegative(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function readReport(text: string): Report {
  const data = object(JSON.parse(text));
  if (typeof data.run_id !== "string" || !Array.isArray(data.calls)) {
    throw new Error("Choose a trace.json report with a run ID and a list of model calls.");
  }
  const status = object(data.result).status;
  return {
    run: data.run_id,
    trace: typeof data.trace_id === "string" && /^[a-f0-9]{32}$/i.test(data.trace_id) ? data.trace_id : "",
    outcome: status === "ready-for-review" ? "Ready for review" : status === "needs-attention" ? "Needs attention" : data.error ? "Run failed" : "No outcome recorded",
    stages: data.calls.map((entry: unknown) => {
      const call = object(entry);
      const input = nonnegative(call.input_tokens);
      const output = nonnegative(call.output_tokens);
      return {
        label: typeof call.stage === "string" && call.stage ? call.stage : "Model call",
        model: typeof call.model === "string" ? call.model : "",
        seconds: nonnegative(call.seconds),
        tokens: input === null || output === null ? null : input + output,
      };
    }),
  };
}

function graphLayout({ nodes, edges }: Workflow) {
  const remaining = new Map(nodes.map(({ id }) => [id, 0]));
  const outgoing = new Map<string, string[]>();
  for (const { source, target } of edges) {
    if (!remaining.has(source) || !remaining.has(target)) continue;
    remaining.set(target, remaining.get(target)! + 1);
    const targets = outgoing.get(source) ?? [];
    targets.push(target);
    outgoing.set(source, targets);
  }
  const columns = new Map<string, number>();
  const ready = nodes.filter(({ id }) => remaining.get(id) === 0).map(({ id }) => id);
  for (const id of ready) columns.set(id, 0);
  for (let i = 0; i < ready.length; i++) {
    const source = ready[i];
    for (const target of outgoing.get(source) ?? []) {
      columns.set(target, Math.max(columns.get(target) ?? 0, columns.get(source)! + 1));
      const count = remaining.get(target)! - 1;
      remaining.set(target, count);
      if (count === 0) ready.push(target);
    }
  }
  const cycle = ready.length < nodes.length;
  const lastColumn = cycle ? Math.max(0, ...columns.values()) + (ready.length ? 1 : 0) : 0;
  const rows = new Map<number, number>();
  const positions = new Map(nodes.map(({ id }) => {
    const column = remaining.get(id) === 0 ? columns.get(id)! : lastColumn;
    const row = rows.get(column) ?? 0;
    rows.set(column, row + 1);
    return [id, { x: GRAPH_PADDING + column * (NODE_WIDTH + COLUMN_GAP), y: GRAPH_PADDING + row * (NODE_HEIGHT + ROW_GAP) }];
  }));
  return {
    positions,
    width: Math.max(...rows.keys()) * (NODE_WIDTH + COLUMN_GAP) + NODE_WIDTH + 2 * GRAPH_PADDING + (cycle ? 24 : 0),
    height: (Math.max(...rows.values()) - 1) * (NODE_HEIGHT + ROW_GAP) + NODE_HEIGHT + 2 * GRAPH_PADDING,
    cycle,
  };
}

function WorkflowDiagram({ workflow }: { workflow: Workflow }) {
  const marker = useId();
  const [selected, setSelected] = useState<string | null>(null);
  const { positions, width, height, cycle } = graphLayout(workflow);
  const byId = new Map(workflow.nodes.map((node) => [node.id, node]));
  const node = selected ? byId.get(selected) : undefined;
  return (
    <>
      <div className="agent-flow-scroll" role="region" aria-label="Saved workflow diagram" tabIndex={0}>
        <div className="agent-flow-diagram" style={{ width, height }}>
          <svg width={width} height={height} aria-hidden="true">
            <defs><marker id={marker} markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M0 0L8 4L0 8Z" fill="currentColor" />
            </marker></defs>
            {workflow.edges.map(({ source, target, label }, index) => {
              const a = positions.get(source);
              const b = positions.get(target);
              if (!a || !b) return null;
              const start = a.x + NODE_WIDTH;
              const sy = a.y + NODE_HEIGHT / 2;
              const ty = b.y + NODE_HEIGHT / 2;
              const mid = (start + b.x) / 2;
              const path = source === target ? `M${start},${sy - 12} h18 v24 h-18` :
                b.x <= a.x ? `M${start},${sy} C${start + 30},${sy} ${start + 30},${ty} ${b.x + NODE_WIDTH},${ty}` :
                `M${start},${sy} C${mid},${sy} ${mid},${ty} ${b.x},${ty}`;
              return <path key={index} d={path} fill="none" stroke="currentColor" strokeWidth="1.5"
                strokeDasharray={label.endsWith("input") ? "5 4" : undefined} markerEnd={`url(#${marker})`} />;
            })}
          </svg>
          {workflow.nodes.map((item) => {
            const position = positions.get(item.id)!;
            return <button key={item.id} type="button" className={`agent-flow-node agent-flow-${item.kind}`}
              style={{ left: position.x, top: position.y, width: NODE_WIDTH, height: NODE_HEIGHT }}
              aria-pressed={selected === item.id} onClick={() => setSelected(item.id)}>
              <span className="small">{NODE_LABEL[item.kind]}</span>
              <strong>{item.label}</strong>
              {item.alias && <span className="small mono">{item.alias}</span>}
            </button>;
          })}
        </div>
      </div>
      {cycle && <p className="muted small">Some steps form a loop or depend on one. Follow their arrows to see the connections.</p>}
      {node && (
        <div className="agent-flow-selection" aria-live="polite">
          <strong>{node.label}</strong>
          {node.alias && <span> · Alias <code>{node.alias}</code></span>}
          <ul>
            {workflow.edges.filter((edge) => edge.source === node.id || edge.target === node.id).map((edge, i) => (
              <li key={i}>{byId.get(edge.source)?.label} → {byId.get(edge.target)?.label}{edge.label ? ` (${edge.label})` : ""}</li>
            ))}
            {!workflow.edges.some((edge) => edge.source === node.id || edge.target === node.id) && <li>No saved connections.</li>}
          </ul>
        </div>
      )}
    </>
  );
}

function SavedWorkflow({ id }: { id: string }) {
  const { data, loading, error, reload } = useLoad(() => api.get<Workflow>(`/api/inventory/${encodeURIComponent(id)}/workflow`));
  if (loading) return <p className="muted" role="status">Loading saved workflow…</p>;
  if (error) return <><Alert>{error}</Alert><button className="btn btn-secondary" onClick={reload}>Retry</button></>;
  if (!data?.nodes.length) return <Empty>This Studio workflow has no saved steps.</Empty>;
  return <WorkflowDiagram workflow={data} />;
}

function ObservedRun({ report }: { report: Report }) {
  const total = report.stages.reduce((sum, stage) => sum + (stage.seconds ?? 0), 0);
  let elapsed = 0;
  return (
    <>
      <p><strong>{report.outcome}</strong> <span className="muted">· {report.run}</span></p>
      {report.trace && <p className="small">Trace ID <code>{report.trace}</code></p>}
      {!report.stages.length && <Empty>No model calls were recorded in this report.</Empty>}
      {!!report.stages.length && <ol className="agent-run-stages" aria-label="Run stage timeline">
        {report.stages.map((stage, i) => {
          const offset = elapsed;
          elapsed += stage.seconds ?? 0;
          return <li key={i}>
            <div className="row spread small">
              <strong>{stage.label}</strong>
              <span>{[stage.model, stage.seconds !== null ? `${stage.seconds.toFixed(1)} s` : "", stage.tokens !== null ? `${tokens(stage.tokens)} tokens` : ""].filter(Boolean).join(" · ")}</span>
            </div>
            {total > 0 && stage.seconds !== null && (
              <div className="agent-run-track" aria-hidden="true">
                <div style={{ marginInlineStart: `${offset / total * 100}%`, width: `${stage.seconds / total * 100}%` }} />
              </div>
            )}
          </li>;
        })}
      </ol>}
    </>
  );
}

/** An agent's workflow or latest run, drawn as steps and links. */
export default function AgentFlow({ agent, calls }: { agent: InventoryAgent; calls: KeyActivity["calls"] }) {
  const [view, setView] = useState<"workflow" | "run">(agent.kind === "studio" ? "workflow" : "run");
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  return (
    <Card title="Agent flow" actions={
      <div className="row" role="group" aria-label="Agent flow view">
        <button className="btn btn-secondary" aria-pressed={view === "workflow"} onClick={() => setView("workflow")}>Workflow</button>
        <button className="btn btn-secondary" aria-pressed={view === "run"} onClick={() => setView("run")}>Run</button>
      </div>
    }>
      {view === "workflow" ? (
        agent.kind === "studio" ? (
          <>
            <p className="muted small">Published Studio steps and connections. Select a step to see its inputs and outputs.</p>
            <SavedWorkflow id={agent.id} />
          </>
        ) : <Empty>Posterra has no saved workflow for this agent. Open Run to inspect a local report or recent gateway calls.</Empty>
      ) : (
        <>
          <label className="field">
            <span>Open a local trace.json report</span>
            <input type="file" accept=".json,application/json" onChange={async (event) => {
              const file = event.target.files?.[0];
              if (!file) return;
              setReport(null);
              setError("");
              try {
                if (file.size > 25_000_000) throw new Error("Choose a report under 25 MB.");
                setReport(readReport(await file.text()));
              } catch (err) {
                setError(err instanceof Error ? err.message : "Could not read the report.");
              }
            }} />
            <span className="field-hint">The report stays in this browser. Bars show recorded call durations in report order.</span>
          </label>
          <Alert>{error}</Alert>
          {report ? <ObservedRun report={report} /> : calls.length > 0 ? (
            <>
              <p className="muted small">Recent gateway calls across runs</p>
              <ol className="agent-run-stages">
                {calls.slice(0, 8).map((call, i) => (
                  <li key={i} className="row spread small">
                    <span>{call.alias || "Model call"}{call.model && call.model !== call.alias ? ` · ${call.model}` : ""}</span>
                    <span>{when(call.at)} <Badge tone="muted">{call.status || "Unknown"}</Badge></span>
                  </li>
                ))}
              </ol>
            </>
          ) : <Empty>Open a local report to see the observed model calls for a run.</Empty>}
        </>
      )}
    </Card>
  );
}
