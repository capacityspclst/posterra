import { type ReactNode, useEffect, useRef, useState } from "react";
import { api, type InventoryAgent, type InventoryOverview, type KeyActivity, type KeyEntry, type Me } from "../api";
import { BarChart, BarList, SERIES, STATUS, Stat } from "../charts";
import { Alert, Badge, Button, Card, Empty, PageHeader, tokens, usd, useLoad, when } from "../ui";

type Call = KeyActivity["calls"][number];
type Report = {
  agentId?: string;
  run: string;
  trace: string;
  outcome: string;
  stages: { stage: string; seconds: number; tokens: number }[];
};

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

function readReport(text: string): Report {
  const data = object(JSON.parse(text));
  if (typeof data.run_id !== "string" || !Array.isArray(data.calls)) {
    throw new Error("Choose a LinkedIn Bot trace.json report.");
  }
  const label = object(data.result).status;
  return {
    run: data.run_id,
    trace: typeof data.trace_id === "string" && /^[a-f0-9]{32}$/.test(data.trace_id) ? data.trace_id : "",
    outcome: label === "ready-for-review" ? "Ready for review" : label === "needs-attention" ? "Needs attention" : data.error ? "Run failed" : "No outcome recorded",
    stages: data.calls.map((entry: unknown) => {
      const stage = object(entry);
      return {
        stage: typeof stage.stage === "string" ? stage.stage : "Model call",
        seconds: typeof stage.seconds === "number" && Number.isFinite(stage.seconds) ? Math.max(0, stage.seconds) : 0,
        tokens: (typeof stage.input_tokens === "number" ? stage.input_tokens : 0)
          + (typeof stage.output_tokens === "number" ? stage.output_tokens : 0),
      };
    }),
  };
}

function grafanaLink(base: string, key: KeyEntry) {
  const filter = `metadata_user_api_key_alias=${JSON.stringify(key.key_alias)}`;
  const metricPane = (expr: string) => ({
    datasource: "prometheus",
    range: { from: "now-24h", to: "now" },
    queries: [{ refId: "A", datasource: { type: "prometheus", uid: "prometheus" }, expr }],
  });
  const panes = {
    calls: metricPane(`sum by (status_code) (rate(traces_span_metrics_calls_total{${filter}}[5m]))`),
    latency: metricPane(`histogram_quantile(0.95, sum by (le) (rate(traces_span_metrics_duration_milliseconds_bucket{${filter}}[5m])))`),
  };
  return `${base.replace(/\/$/, "")}/explore?${new URLSearchParams({ schemaVersion: "1", panes: JSON.stringify(panes) })}`;
}

function lineage(key: KeyEntry) {
  return key.lineage_id ?? key.id;
}

function environment(agent: InventoryAgent) {
  return typeof agent.imported?.environment === "string" && agent.imported.environment
    ? agent.imported.environment : agent.workspace || "Unspecified";
}

async function loadFleet() {
  const [inventory, result, me] = await Promise.all([
    api.get<InventoryOverview>("/api/inventory"),
    api.get<{ keys: KeyEntry[]; gateway_error: string }>("/api/keys"),
    api.get<Me>("/api/me"),
  ]);
  const keys = result.keys.filter((key) => key.status !== "revoked")
    .sort((a, b) => Number(b.status === "active") - Number(a.status === "active") || b.created_at.localeCompare(a.created_at));
  const byLineage = new Map<string, KeyEntry>();
  for (const key of keys) if (!byLineage.has(lineage(key))) byLineage.set(lineage(key), key);
  const linked = new Set(inventory.agents.filter((agent) => agent.status !== "retired").map((agent) => agent.imported?.gateway_key_lineage).filter(Boolean));
  const byId = new Map(inventory.agents.map((agent) => [agent.id, agent]));
  const fleet = inventory.agents.filter((agent) => agent.status !== "retired" &&
    !(agent.id.startsWith("key:") && linked.has(agent.id.slice(4)))).map((agent) => {
    const linkedKey = agent.imported?.gateway_key_lineage;
    const key = typeof linkedKey === "string" ? byLineage.get(linkedKey)
      : agent.id.startsWith("key:") ? byLineage.get(agent.id.slice(4))
      : agent.kind === "studio" ? keys.find((candidate) => candidate.flow_id === agent.id.slice(7))
      : undefined;
    const usage = typeof linkedKey === "string" ? byId.get(`key:${linkedKey}`) ?? agent : agent;
    return { agent, key, usage, environment: environment(agent), imported: !["studio", "app", "mcp"].includes(agent.kind) };
  });
  return { fleet, serviceKeys: [...byLineage.values()].filter((key) => key.kind === "service"),
    grafana: me.tools?.find((tool) => tool.id === "grafana")?.url, error: result.gateway_error };
}

function reviewReason(agent: InventoryAgent) {
  if (agent.state === "frozen") return "Frozen";
  if (agent.state === "killed") return "Switched off";
  if (!agent.owner || agent.owner_status === "left" || agent.owner_status === "not_found") return "Owner needs review";
  if (agent.risk_level === "high") return "High risk";
  if (agent.attestation_overdue) return "Owner confirmation overdue";
  return "";
}

function recentDays(calls: Call[]) {
  const days = new Map<string, { day: string; success: number; failed: number; unknown: number }>();
  for (const call of calls) {
    const date = new Date(call.at);
    if (Number.isNaN(date.getTime())) continue;
    const day = date.toISOString().slice(0, 10);
    const bar = days.get(day) ?? { day, success: 0, failed: 0, unknown: 0 };
    const status = call.status?.toLowerCase();
    bar[status === "success" || status === "ok" ? "success" : status === "failure" || status === "failed" || status === "error" ? "failed" : "unknown"]++;
    days.set(day, bar);
  }
  const end = [...days.keys()].sort().at(-1);
  if (!end) return [];
  const latest = Date.parse(end);
  return Array.from({ length: 14 }, (_, index) => {
    const date = new Date(latest - (13 - index) * 86_400_000).toISOString().slice(0, 10);
    return days.get(date) ?? { day: date, success: 0, failed: 0, unknown: 0 };
  });
}

const WIDE_FLEET = "(min-width: 1280px)";

function FleetDrawer({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    const trigger = document.activeElement;
    element?.showModal();
    return () => {
      element?.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true });
    };
  }, []);

  return (
    <dialog ref={dialog} className="fleet-drawer" aria-labelledby="fleet-drawer-title"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="fleet-drawer-sheet">
        <div className="fleet-drawer-header">
          <h2 id="fleet-drawer-title">{title}</h2>
          <Button onClick={onClose} variant="ghost">Close details</Button>
        </div>
        {children}
      </div>
    </dialog>
  );
}

export default function Fleet() {
  const { data, error, loading, reload } = useLoad(loadFleet, [], 30_000);
  const [selected, select] = useState("");
  const [wide, setWide] = useState(() => window.matchMedia(WIDE_FLEET).matches);
  const [drawerOpen, setDrawerOpen] = useState(false);
  useEffect(() => {
    const media = window.matchMedia(WIDE_FLEET);
    const update = () => {
      setWide(media.matches);
      if (media.matches) setDrawerOpen(false);
    };
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  const showAgent = (id: string) => {
    select(id);
    setReport(null);
    setReportError("");
    setSaveError("");
    if (!wide) setDrawerOpen(true);
  };
  const [scope, setScope] = useState("");
  const [onlyReview, setOnlyReview] = useState(false);
  const [owner, setOwner] = useState("");
  const [runtime, setRuntime] = useState("");
  const [search, setSearch] = useState("");
  const [report, setReport] = useState<Report | null>(null);
  const [reportError, setReportError] = useState("");
  const [saveError, setSaveError] = useState("");
  const environments = [...new Set(data?.fleet.map((item) => item.environment))].sort();
  const owners = [...new Set(data?.fleet.map((item) => item.agent.owner).filter(Boolean))].sort();
  const runtimes = [...new Set(data?.fleet.map((item) => item.agent.kind))].sort();
  const needsReview = data?.fleet.filter(({ agent }) => reviewReason(agent)).length ?? 0;
  const visible = data?.fleet.filter((item) => (!scope || item.environment === scope)
    && (!onlyReview || reviewReason(item.agent))
    && (!owner || item.agent.owner === owner) && (!runtime || item.agent.kind === runtime)
    && item.agent.name.toLowerCase().includes(search.trim().toLowerCase())) ?? [];
  const current = visible.find(({ agent }) => agent.id === selected) ?? visible[0];
  const keyId = (wide || drawerOpen) ? current?.key?.id : undefined;
  const activity = useLoad(
    () => keyId ? api.get<KeyActivity>(`/api/keys/${encodeURIComponent(keyId)}/activity`).then((data) => ({ keyId, data })) : Promise.resolve(null),
    [keyId], 30_000,
  );
  const callData = activity.data?.keyId === keyId ? activity.data?.data : undefined;
  const calls = callData?.calls ?? [];
  const days = recentDays(calls);
  const seenUsage = new Set<string>();
  const measured = visible.filter(({ usage }) => {
    if (seenUsage.has(usage.id) || !["full", "logged"].includes(usage.telemetry)) return false;
    seenUsage.add(usage.id);
    return true;
  });
  const top = [...measured].sort((a, b) => b.usage.signals.model_calls - a.usage.signals.model_calls).slice(0, 6);
  const reportSeconds = report?.stages.reduce((sum, stage) => sum + stage.seconds, 0) || 1;
  let elapsed = 0;
  const details = data && current ? (
    <div className="stack fleet-detail-content">
          <Card title={current.agent.name} actions={
            <Badge tone={current.agent.state === "active" ? "ok" : "muted"}>{current.agent.state}</Badge>
          }>
            <dl className="fleet-agent-summary">
              <div><dt>Environment</dt><dd>{current.environment}</dd></div>
              <div><dt>Owner</dt><dd>{current.agent.owner || "Unassigned"}</dd></div>
              <div><dt>Gateway budget</dt><dd>{current.key?.budget_usd ? `${usd(current.key.spend_usd)} / ${usd(current.key.budget_usd)}` : "No key budget shown"}</dd></div>
              <div><dt>Latest activity</dt><dd>{current.usage.signals.last_used ? when(current.usage.signals.last_used) : "Unavailable"}</dd></div>
            </dl>
          </Card>
          <Card title={`${current.agent.name} activity`} actions={
            <div className="row">
              <a className="btn btn-secondary" href={`/inventory?view=list&agent=${encodeURIComponent(current.agent.id)}`}>Ownership and controls</a>
              {current.key && <a className="btn btn-secondary" href="/gateway#keys">Manage keys and budgets</a>}
              {data.grafana && current.key && <a className="btn btn-secondary" href={grafanaLink(data.grafana, current.key)} target="_blank" rel="noreferrer">Investigate in Grafana</a>}
            </div>
          }>
            {current.imported && <label className="field">
              <span>Associated service key</span>
              <select key={current.agent.id} value={current.key ? lineage(current.key) : ""} onChange={async (event) => {
                const id = event.target.value;
                setSaveError("");
                try {
                  await api.put(`/api/inventory/${encodeURIComponent(current.agent.id)}`, { gateway_key_lineage: id });
                  reload();
                } catch (err) {
                  setSaveError(err instanceof Error ? err.message : "Could not link the key.");
                }
              }}>
                <option value="">No service key</option>
                {data.serviceKeys.map((key) => <option key={lineage(key)} value={lineage(key)}>{key.name}</option>)}
              </select>
            </label>}
            <Alert>{saveError || callData?.error || activity.error}</Alert>
            {!current.key && <Empty>No gateway key is linked to this agent.</Empty>}
            {current.key && !activity.loading && !calls.length && <Empty>No recent calls were returned for this key.</Empty>}
            {!!days.length && <p className="muted small">Daily results from the latest 50 gateway calls.</p>}
            {!!days.length && <BarChart label="Sampled gateway calls over 14 days ending with the latest call" data={days} x="day" xLabel={(day) => day.slice(5)} series={[
              { key: "success", label: "Succeeded", color: SERIES[0] },
              { key: "failed", label: "Failed", color: STATUS.bad },
              { key: "unknown", label: "Unclassified", color: SERIES[2] },
            ]} />}
            {!!calls.length && <div className="table-wrap"><table>
              <thead><tr><th>When</th><th>Alias</th><th>Tokens</th><th>Estimated cost</th><th>Result</th></tr></thead>
              <tbody>{calls.map((call, i) => <tr key={`${call.at}-${i}`}>
                <td>{when(call.at)}</td><td>{call.alias}</td><td>{tokens(call.tokens ?? 0)}</td>
                <td>{usd(call.spend_usd)}</td><td>{call.status || "Unknown"}</td>
              </tr>)}</tbody>
            </table></div>}
          </Card>
          <Card key={current.agent.id} title="Local run report">
                  <label className="field">
                    <span>Open a local trace.json report</span>
                    <input type="file" accept=".json,application/json" onChange={async (event) => {
                      const file = event.target.files?.[0];
                      if (!file) return;
                      setReport(null);
                      setReportError("");
                      try {
                        if (file.size > 25_000_000) throw new Error("Choose a report under 25 MB.");
                        setReport({ ...readReport(await file.text()), agentId: current.agent.id });
                      } catch (err) {
                        setReportError(err instanceof Error ? err.message : "Could not read the report.");
                      }
                    }} />
                    <span className="field-hint">The report stays in this browser. Only outcome, timing and token fields are displayed.</span>
                  </label>
                  <Alert>{reportError}</Alert>
                  {report?.agentId === current.agent.id && <>
                    <p><strong>{report.outcome}</strong> <span className="muted">· {report.run}</span></p>
                    {report.trace && <p className="small">Trace ID <code>{report.trace}</code></p>}
                    <div className="stack" aria-label="Run stage timeline">
                      {report.stages.map((stage, i) => {
                        const offset = elapsed;
                        elapsed += stage.seconds;
                        return <div key={i}>
                          <div className="row spread small"><span>{stage.stage}</span><span>{stage.seconds.toFixed(1)} s · {tokens(stage.tokens)} tokens</span></div>
                          <div aria-hidden="true" style={{ height: 7, borderRadius: 4, background: "hsl(var(--muted))" }}>
                            <div style={{ height: "100%", borderRadius: 4, background: SERIES[i % SERIES.length], marginLeft: `${offset / reportSeconds * 100}%`, width: `${stage.seconds / reportSeconds * 100}%` }} />
                          </div>
                        </div>;
                      })}
                    </div>
                  </>}
          </Card>
        </div>
  ) : null;
  return (
    <>
      <PageHeader title="Agent fleet" lead="Find an agent, see its usage, and review anything that needs attention." actions={
        <div className="row"><a className="btn btn-secondary" href="/inventory?view=list">Inventory list</a><Button onClick={reload}>Refresh</Button></div>
      } />
      <Alert>{error || data?.error}</Alert>
      {loading && !data && <Empty>Loading fleet…</Empty>}
      {data && <>
        <div className="row" style={{ marginBottom: 16 }}>
          <button type="button" className={`btn ${onlyReview ? "btn-primary" : "btn-secondary"}`}
            aria-pressed={onlyReview} onClick={() => setOnlyReview(!onlyReview)}>
            Needs attention · {needsReview}
          </button>
          <label>Search agents <input value={search} onChange={(event) => setSearch(event.target.value)} /></label>
          <label>Environment <select aria-label="Environment" value={scope} onChange={(event) => setScope(event.target.value)}><option value="">All environments</option>
            {environments.map((name) => <option key={name}>{name}</option>)}</select></label>
          <label>Owner <select aria-label="Owner" value={owner} onChange={(event) => setOwner(event.target.value)}><option value="">All owners</option>
            {owners.map((name) => <option key={name}>{name}</option>)}</select></label>
          <label>Runtime <select aria-label="Runtime" value={runtime} onChange={(event) => setRuntime(event.target.value)}><option value="">All runtimes</option>
            {runtimes.map((name) => <option key={name}>{name}</option>)}</select></label>
        </div>
        {!visible.length && <Empty>No agents match these filters.</Empty>}
        <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", marginBottom: 16 }}>
          <Stat label="Agents" value={visible.length} />
          <Stat label="Agents with gateway keys" value={visible.filter(({ key }) => key).length} />
          <Stat label="Measured model calls" value={measured.length ? measured.reduce((total, { usage }) => total + usage.signals.model_calls, 0) : "—"} sub="Inventory signals · last 30 days" />
          <Stat label="Measured model cost" value={measured.length ? usd(measured.reduce((total, { usage }) => total + usage.signals.spend_usd, 0)) : "—"} sub="Inventory signals · last 30 days" />
        </div>
        <div className={`fleet-workspace${wide && details ? " fleet-workspace-split" : ""}`}>
        <section className="stack fleet-roster" aria-label="Agent roster">
        {!!top.length && <Card title="Model calls by agent">
          <BarList label="Model calls over the last 30 days" items={top.map(({ agent, usage }) => ({
            key: agent.id, label: agent.name, value: usage.signals.model_calls, sub: usd(usage.signals.spend_usd),
          }))} onSelect={showAgent} />
        </Card>}
        <div className="fleet-roster-grid">
          {visible.map(({ agent, key, usage, environment }) => <Card key={agent.id} title={agent.name}
            actions={<Badge tone={agent.state === "active" ? "ok" : "muted"}>{agent.state}</Badge>}>
            <div className="stack">
              <div className="small muted">{environment} · {agent.kind}</div>
              <div>{agent.owner || "No owner assigned"}</div>
              {reviewReason(agent) && <div><Badge tone="warn">{reviewReason(agent)}</Badge></div>}
              <div className="small muted">{key ? `Gateway key ${key.status}` : "No linked gateway key"}</div>
              <div className="small muted">{usage.signals.last_used ? `Last recorded activity ${when(usage.signals.last_used)}` : "No activity timestamp available"}</div>
              <div>{key?.budget_usd ? `${usd(key.spend_usd)} / ${usd(key.budget_usd)}` : "No key budget shown"}</div>
              <button type="button" className={`btn ${(wide || drawerOpen) && current?.agent.id === agent.id ? "btn-primary" : "btn-secondary"}`}
                aria-pressed={(wide || drawerOpen) && current?.agent.id === agent.id} onClick={() => showAgent(agent.id)}>
                View {agent.name}
              </button>
            </div>
          </Card>)}
        </div>
        </section>
        {wide && details && <aside className="fleet-details" aria-label="Agent details">{details}</aside>}
        </div>
        {!wide && drawerOpen && current && details && (
          <FleetDrawer title="Agent details" onClose={() => setDrawerOpen(false)}>{details}</FleetDrawer>
        )}
        </>}
    </>
  );
}
