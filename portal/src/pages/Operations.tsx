// AI operations: how agents and models are running. Agent runs come from the
// OpenTelemetry traces agents send (one trace is one run); model calls come
// from the gateway's record. Health targets hold an error rate, p95 latency or
// cost per run, and Posterra alerts when one is breached and when it recovers.
import { useState } from "react";
import { api, type HealthMetric, type HealthScope, type HealthTargetRow, type OpsOverview, type OpsStats } from "../api";
import type { PageId } from "../App";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, useLoad, usd, when } from "../ui";
import { BarChart, STATUS, compact } from "../charts";

const PERIODS = [
  { hours: 1, label: "Last hour" },
  { hours: 24, label: "Last 24 hours" },
  { hours: 168, label: "Last 7 days" },
];

const STATE: Record<HealthTargetRow["state"], { tone: "ok" | "bad" | "muted"; label: string }> = {
  ok: { tone: "ok", label: "Within target" },
  breached: { tone: "bad", label: "Breached" },
  no_data: { tone: "muted", label: "Not enough traffic" },
};

/** Milliseconds, or seconds from 1,000 ms. */
export function ms(v: number | null | undefined) {
  if (v == null) return "–";
  return v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`;
}

function rate(v: number | null | undefined) {
  return v == null ? "–" : `${(v * 100).toFixed(v < 0.1 && v > 0 ? 1 : 0)}%`;
}

function cost(v: number | null | undefined) {
  if (v == null) return "–";
  return v < 0.01 && v > 0 ? `$${v.toFixed(4)}` : usd(v);
}

/** A health target's value in its metric's units. */
export function showMetric(metric: HealthMetric, v: number | null | undefined) {
  return metric === "error_rate" ? rate(v) : metric === "p95_ms" ? ms(v) : cost(v);
}

function errorTone(v: number | null | undefined) {
  if (v == null) return "";
  return v >= 0.05 ? "text-bad" : v >= 0.01 ? "text-warn" : "";
}

function hourLabel(h: string, hours: number) {
  const d = new Date(`${h}:00Z`);
  return hours > 24 ? d.toLocaleDateString(undefined, { weekday: "short" }) : d.toLocaleTimeString(undefined, { hour: "numeric" });
}

/** The AI operations page. */
export default function Operations({ go }: { go: (id: PageId) => void }) {
  const [hours, setHours] = useState(24);
  const data = useLoad(() => api.get<OpsOverview>(`/api/aiops?hours=${hours}`), [hours], 60000);
  const [dialog, setDialog] = useState<{ t?: HealthTargetRow; scope?: HealthScope; target?: string } | null>(null);
  const [note, setNote] = useState<{ text: string; failed: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const d = data.data?.hours === hours ? data.data : null;
  const runs = d?.totals.runs;
  const calls = d?.totals.calls;
  const checkNow = async () => {
    setBusy(true);
    setNote(null);
    try {
      const r = await api.post<{ alerts: unknown[] }>("/api/aiops/check");
      setNote({ text: r.alerts.length ? `Sent ${r.alerts.length} alert${r.alerts.length === 1 ? "" : "s"}.` : "No new target alerts.", failed: false });
      await data.reload();
    } catch (e) {
      setNote({ text: (e as Error).message, failed: true });
    } finally {
      setBusy(false);
    }
  };
  const step = Math.max(1, Math.ceil((d?.by_hour.length ?? 24) / 12));

  return (
    <div className="stack">
      <PageHeader
        title="AI operations"
        lead="How agents and models are running: each agent run from the traces agents send, and every model call through Posterra, with errors, latency and cost. Set health targets and Posterra alerts your Observability destinations when one is breached and when it recovers."
        actions={
          <>
            <select value={hours} onChange={(e) => { setNote(null); setHours(Number(e.target.value)); }} disabled={data.loading || busy} style={{ width: "auto" }} aria-label="Period">
              {PERIODS.map((p) => (
                <option key={p.hours} value={p.hours}>
                  {p.label}
                </option>
              ))}
            </select>
            <Button onClick={checkNow} disabled={busy || !d}>
              {busy ? "Checking…" : "Check targets now"}
            </Button>
            <Button variant="primary" onClick={() => setDialog({})} disabled={!d}>
              Add health target
            </Button>
          </>
        }
      />
      <Alert>{data.error}</Alert>
      {note?.failed && <Alert>{note.text}</Alert>}
      {note && !note.failed && <p role="status">{note.text}</p>}
      {data.loading && !d && <p className="muted" role="status">Loading operations data…</p>}

      {d && (
        <div className="grid grid-4">
          <Card className="kpi">
            <div className="kpi-label">Agent runs</div>
            <div className="kpi-value num">{runs ? compact(runs.count) : "0"}</div>
            <div className="muted small">
              {runs
                ? `${rate(1 - (runs.error_rate ?? 0))} succeeded, from ${d.totals.traced_agents} traced agent${d.totals.traced_agents === 1 ? "" : "s"}`
                : "No agent has sent traces yet"}
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Model calls through Posterra</div>
            <div className="kpi-value num">{calls ? compact(calls.count) : "0"}</div>
            <div className="muted small">{calls ? `${rate(calls.error_rate)} failed · p95 ${ms(calls.p95_ms)}` : "None in this period"}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Health targets breached</div>
            <div className="kpi-value num">{d.totals.targets_breached}</div>
            <div className="muted small">
              of {d.targets.length} target{d.targets.length === 1 ? "" : "s"}
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Aliases with no fallback</div>
            <div className="kpi-value num">{d.totals.aliases_without_fallback}</div>
            <div className="muted small">Carrying traffic, with nothing to fail over to</div>
          </Card>
        </div>
      )}

      {d && (
        <Card title="Calls, runs and failures">
          <BarChart
            label="Model calls and agent runs per hour, and how many failed"
            data={d.by_hour.map((h) => ({ hour: h.hour, ok: h.calls - h.failed + h.runs - h.failed_runs, failed: h.failed + h.failed_runs }))}
            x="hour"
            series={[
              { key: "ok", label: "Succeeded", color: "var(--chart-1)" },
              { key: "failed", label: "Failed", color: STATUS.bad },
            ]}
            xLabel={(h) => (d.by_hour.findIndex((x) => x.hour === h) % step === 0 ? hourLabel(h, hours) : "")}
            height={180}
          />
        </Card>
      )}

      {d && (
        <Card className="flush" title="Health targets">
          {d.targets.length === 0 ? (
            <Empty>
              No health targets yet. Add one, for example: the help desk agent fails under 2% of runs, or agent-default answers within 8 seconds at p95.
            </Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Target</th>
                    <th>Keep</th>
                    <th className="num">Now</th>
                    <th>State</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {d.targets.map((t) => (
                    <tr key={t.id}>
                      <td>
                        <strong>{t.name}</strong>
                        <div className="muted small">
                          {[t.scope === "all" ? "Everything through Posterra" : `${d.scopes[t.scope]}: ${t.target}`, t.owner].filter(Boolean).join(" · ")}
                        </div>
                      </td>
                      <td className="small">
                        {d.metrics[t.metric]} under {showMetric(t.metric, t.threshold)}
                        <div className="muted">
                          over {t.window_minutes >= 120 ? `${Math.round(t.window_minutes / 60)} hours` : `${t.window_minutes} minutes`}
                        </div>
                      </td>
                      <td className="num">{showMetric(t.metric, t.last_value)}</td>
                      <td>
                        {t.enabled ? <Badge tone={STATE[t.state].tone}>{STATE[t.state].label}</Badge> : <Badge>Off</Badge>}
                        {t.state_since && t.state !== "no_data" && <div className="muted small">since {when(t.state_since)}</div>}
                      </td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => setDialog({ t })}>
                          Edit
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {d && (
        <Card className="flush" title="Agents">
          {d.agents.length === 0 ? (
            <Empty>
              No agent activity in this period. Agents built in Studio show up from their model calls. Agents built elsewhere show each run when they send
              OpenTelemetry traces to an OpenTelemetry source on the AI usage page.
            </Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Agent</th>
                    <th className="num">Runs or calls</th>
                    <th className="num">Failed</th>
                    <th className="num">p50</th>
                    <th className="num">p95</th>
                    <th className="num">Cost per run</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {d.agents.map((a) => {
                    const s = (a.runs ?? a.calls) as OpsStats;
                    return (
                      <tr key={a.agent}>
                        <td>
                          <strong>{a.agent}</strong>
                          <div className="muted small">
                            {[a.traced ? "Traced runs" : "Model calls through Posterra", a.owner && `owner ${a.owner}`].filter(Boolean).join(" · ")}
                          </div>
                        </td>
                        <td className="num">
                          {compact(s.count)} <span className="muted small">{a.traced ? "runs" : "calls"}</span>
                        </td>
                        <td className={`num ${errorTone(s.error_rate)}`}>{rate(s.error_rate)}</td>
                        <td className="num">{ms(s.p50_ms)}</td>
                        <td className="num">{ms(s.p95_ms)}</td>
                        <td className="num">{cost(s.cost_per_run_usd)}</td>
                        <td className="actions-cell">
                          <Button variant="ghost" onClick={() => setDialog({ scope: "agent", target: a.agent })}>
                            Set target
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {d && (
        <div className="dash dash-1-1">
          <Card
            className="flush"
            title="Model aliases and fallbacks"
            actions={
              <Button variant="ghost" onClick={() => go("gateway")}>
                Open gateway
              </Button>
            }
          >
            {d.aliases.length === 0 ? (
              <Empty>No chat aliases yet.</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Alias</th>
                      <th className="num">Calls</th>
                      <th className="num">Failed</th>
                      <th className="num">p95</th>
                      <th>Falls back to</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.aliases.map((a) => (
                      <tr key={a.alias}>
                        <td className="mono small">{a.alias}</td>
                        <td className="num">{a.calls ? compact(a.calls.count) : "0"}</td>
                        <td className={`num ${errorTone(a.calls?.error_rate)}`}>{rate(a.calls?.error_rate)}</td>
                        <td className="num">{ms(a.calls?.p95_ms)}</td>
                        <td className="small">
                          {a.fallbacks.length ? (
                            <span className="mono">{a.fallbacks.join(", ")}</span>
                          ) : a.calls?.count ? (
                            <Badge tone="warn">None</Badge>
                          ) : (
                            <span className="muted">None</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <Card className="flush" title="Recent failed runs">
            {d.failed_runs.length === 0 ? (
              <Empty>No failed agent runs in this period.</Empty>
            ) : (
              <ul className="ways">
                {d.failed_runs.map((r) => (
                  <li key={r.trace_id} style={{ gridTemplateColumns: "minmax(0, 1fr) auto" }}>
                    <div className="ways-text">
                      <strong>{r.agent}</strong>
                      <div className="small">{r.error}</div>
                      <div className="muted small mono" title={r.trace_id}>
                        trace {r.trace_id.slice(0, 16)}…
                      </div>
                    </div>
                    <div className="ways-amount small">
                      <div>{when(r.at)}</div>
                      <div className="muted">
                        {ms(r.duration_ms)} · {r.model_calls} model, {r.tool_calls} tool call{r.tool_calls === 1 ? "" : "s"}
                        {r.failed_calls ? `, ${r.failed_calls} failed` : ""}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}

      {dialog && d && (
        <TargetDialog
          overview={d}
          target={dialog.t}
          scope={dialog.scope}
          value={dialog.target}
          onClose={() => setDialog(null)}
          onDone={() => {
            setDialog(null);
            data.reload();
          }}
        />
      )}
    </div>
  );
}

function TargetDialog({
  overview,
  target: t,
  scope: presetScope,
  value: presetValue,
  onClose,
  onDone,
}: {
  overview: OpsOverview;
  target?: HealthTargetRow;
  scope?: HealthScope;
  value?: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const [name, setName] = useState(t?.name ?? "");
  const [scope, setScope] = useState<HealthScope>(t?.scope ?? presetScope ?? "agent");
  const [target, setTarget] = useState(t?.target ?? presetValue ?? "");
  const [metric, setMetric] = useState<HealthMetric>(t?.metric ?? "error_rate");
  const [threshold, setThreshold] = useState(() => {
    if (!t) return "5";
    return String(t.metric === "error_rate" ? +(t.threshold * 100).toFixed(2) : t.metric === "p95_ms" ? t.threshold / 1000 : t.threshold);
  });
  const [windowMinutes, setWindowMinutes] = useState(t?.window_minutes ?? 60);
  const [minVolume, setMinVolume] = useState(t?.min_volume ?? 20);
  const [owner, setOwner] = useState(t?.owner ?? "");
  const [enabled, setEnabled] = useState(t?.enabled ?? true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const unit = metric === "error_rate" ? "%" : metric === "p95_ms" ? "seconds" : "USD";
  const choices = scope === "agent" ? overview.agents.map((a) => a.agent) : scope === "alias" ? overview.aliases.map((a) => a.alias) : [];
  const save = async () => {
    setBusy(true);
    setError("");
    const n = Number(threshold);
    const body = {
      name,
      scope,
      target: scope === "all" ? "" : target,
      metric,
      threshold: metric === "error_rate" ? n / 100 : metric === "p95_ms" ? n * 1000 : n,
      window_minutes: windowMinutes,
      min_volume: minVolume,
      owner,
      enabled,
    };
    try {
      if (t) await api.put(`/api/aiops/targets/${t.id}`, body);
      else await api.post("/api/aiops/targets", body);
      onDone();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!t) return;
    setBusy(true);
    try {
      await api.del(`/api/aiops/targets/${t.id}`);
      onDone();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title={t ? "Edit health target" : "Add a health target"}
      onClose={onClose}
      footer={
        <>
          {t && (
            <Button variant="danger" onClick={remove} disabled={busy}>
              Delete
            </Button>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={busy || !threshold || (scope !== "all" && !target.trim())}>
            {busy ? "Saving…" : "Save"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="For">
          <select value={scope} onChange={(e) => setScope(e.target.value as HealthScope)}>
            {Object.entries(overview.scopes).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </Field>
        {scope !== "all" && (
          <Field label={overview.scopes[scope]} hint="An exact name or a pattern such as sales-*">
            <input value={target} onChange={(e) => setTarget(e.target.value)} list="health-target-choices" />
            <datalist id="health-target-choices">
              {choices.map((c) => (
                <option key={c} value={c} />
              ))}
            </datalist>
          </Field>
        )}
      </div>
      <div className="form-grid">
        <Field label="Measure">
          <select value={metric} onChange={(e) => setMetric(e.target.value as HealthMetric)}>
            {Object.entries(overview.metrics).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </Field>
        <Field label={`Keep it under (${unit})`}>
          <input type="number" min={0} step="any" value={threshold} onChange={(e) => setThreshold(e.target.value)} />
        </Field>
      </div>
      <div className="form-grid">
        <Field label="Over the last (minutes)">
          <input type="number" min={5} max={10080} value={windowMinutes} onChange={(e) => setWindowMinutes(Number(e.target.value))} />
        </Field>
        <Field label="Judge only after (calls or runs)" hint="Below this, there is too little traffic to judge">
          <input type="number" min={1} value={minVolume} onChange={(e) => setMinVolume(Number(e.target.value))} />
        </Field>
      </div>
      <div className="form-grid">
        <Field label="Name" hint="Optional">
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Owner" hint="Optional">
          <input value={owner} onChange={(e) => setOwner(e.target.value)} />
        </Field>
      </div>
      <label className="row small" style={{ gap: 8 }}>
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} style={{ width: "auto" }} />
        Check this target and alert
      </label>
      <p className="muted small">
        Agents that send traces are judged on their runs. Others are judged on their model calls through Posterra. Alerts go to the destinations on the
        Observability page.
      </p>
    </Modal>
  );
}
