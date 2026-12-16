// Observability: where traces, metrics, logs and alerts go, the collector's
// state, and recent alerts.

import { BarList } from "../charts";
import { useState } from "react";
import {
  api,
  type AlertEntry,
  type ApplyResult,
  type DestinationEntry,
  type DestinationField,
  type DestinationType,
  type ObservabilityStatus,
  type Signal,
} from "../api";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, useLoad, when } from "../ui";

type Tab = "destinations" | "alerts";

const SIGNAL_LABELS: Record<Signal, string> = {
  traces: "Traces",
  metrics: "Metrics",
  logs: "Logs",
  alerts: "Alerts",
};

const DELIVERY = {
  sent: "Sent since collector start",
  failed: "Failed sends since collector start",
  queue: "Current queue size",
} as const;

// ------------------------------------------------------------- settings form
function DestinationForm({
  type,
  values,
  onChange,
  secretsSet,
}: {
  type: DestinationType;
  values: Record<string, string>;
  onChange: (v: Record<string, string>) => void;
  secretsSet?: Record<string, boolean>;
}) {
  const field = (f: DestinationField) => {
    const value = values[f.name] ?? "";
    const set = (v: string) => onChange({ ...values, [f.name]: v });
    const saved = f.secret && secretsSet?.[f.name];
    const hint = (
      <>
        {f.help}
        {f.secret && (
          <>
            {f.help ? " " : ""}
            {saved && "Saved. Leave empty to keep it. "}
            You can also write ${"{"}env:NAME{"}"} to read it from a Secret mounted in the collector.
          </>
        )}
      </>
    );
    const wide = f.kind === "url" || f.kind === "textarea";
    return (
      <div key={f.name} className={wide ? "full" : ""}>
        <Field label={`${f.label}${f.required ? "" : " (optional)"}`} hint={hint}>
          {f.kind === "select" ? (
            <select value={value || f.default} onChange={(e) => set(e.target.value)}>
              {f.options.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
          ) : f.kind === "textarea" ? (
            <textarea rows={3} value={value} placeholder={f.placeholder} onChange={(e) => set(e.target.value)} />
          ) : (
            <input
              type={f.secret ? "password" : "text"}
              autoComplete="off"
              value={value}
              placeholder={saved ? "••••••••" : f.placeholder || f.default}
              onChange={(e) => set(e.target.value)}
            />
          )}
        </Field>
      </div>
    );
  };
  return <div className="form-grid">{type.fields.map(field)}</div>;
}

function SignalPicker({ type, value, onChange }: { type: DestinationType; value: Signal[]; onChange: (v: Signal[]) => void }) {
  if (type.signals.length < 2) return null;
  return (
    <Field label="Send" hint="Prompts and responses are never sent to AIOps tools. Personal details are masked first.">
      <div className="row" style={{ gap: 16, flexWrap: "wrap" }}>
        {type.signals.map((s) => (
          <label key={s} className="row" style={{ gap: 6 }}>
            <input
              type="checkbox"
              checked={value.includes(s)}
              onChange={(e) => onChange(e.target.checked ? [...value, s] : value.filter((x) => x !== s))}
            />
            {SIGNAL_LABELS[s]}
          </label>
        ))}
      </div>
    </Field>
  );
}

function TestResult({ result }: { result: { ok: boolean; message: string } | null }) {
  if (!result) return null;
  return <Alert tone={result.ok ? "ok" : "bad"}>{result.ok ? `It works. ${result.message}` : result.message}</Alert>;
}

function ApplyNote({ result }: { result: ApplyResult | null }) {
  if (!result) return null;
  return <Alert tone={result.applied ? "ok" : "info"}>{result.message}</Alert>;
}

// ------------------------------------------------------------ add a destination
function AddDestination({
  initialType,
  catalog,
  onClose,
  onSaved,
}: {
  initialType: DestinationType | null;
  catalog: DestinationType[];
  onClose: () => void;
  onSaved: (r: ApplyResult) => void;
}) {
  const [type, setType] = useState<DestinationType | null>(initialType);
  const [name, setName] = useState(initialType?.name ?? "");
  const [values, setValues] = useState<Record<string, string>>({});
  const [signals, setSignals] = useState<Signal[]>(initialType?.signals ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [test, setTest] = useState<{ ok: boolean; message: string } | null>(null);

  const pick = (t: DestinationType) => {
    setType(t);
    setName(t.name);
    setValues({});
    setSignals(t.signals);
    setTest(null);
    setError("");
  };

  const runTest = async () => {
    if (!type) return;
    setBusy(true);
    setError("");
    try {
      setTest(await api.post<{ ok: boolean; message: string }>("/api/observability/test", { type: type.type, settings: values, signals }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!type) return;
    setBusy(true);
    setError("");
    try {
      const r = await api.post<DestinationEntry & { apply: ApplyResult }>("/api/observability/destinations", {
        type: type.type,
        name,
        settings: values,
        signals,
      });
      onSaved(r.apply);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const vendors = Array.from(new Set(catalog.map((t) => t.vendor)));
  return (
    <Modal
      title={type ? `Add ${type.name}` : "Add a destination"}
      onClose={onClose}
      footer={
        type && (
          <>
            <Button variant="ghost" onClick={() => setType(null)}>
              Back
            </Button>
            <Button onClick={runTest} disabled={busy}>
              Test
            </Button>
            <Button variant="primary" onClick={save} disabled={busy || !name || signals.length === 0}>
              Save and apply
            </Button>
          </>
        )
      }
    >
      <Alert>{error}</Alert>
      {!type && (
        <div className="stack">
          <p className="muted">
            Send Posterra's traces, metrics, logs and alerts to the tools your operations team already uses. Each destination gets its own queue, so a slow one never holds up the others.
          </p>
          {vendors.map((v) => (
            <div key={v}>
              <div className="connector-tiles">
                {catalog
                  .filter((t) => t.vendor === v)
                  .map((t) => (
                    <button key={t.type} className="connector-tile" onClick={() => pick(t)}>
                      <strong>{t.name}</strong>
                      <span className="muted small">{t.description}</span>
                      <span className="small">{t.signals.map((s) => SIGNAL_LABELS[s]).join(" · ")}</span>
                    </button>
                  ))}
              </div>
            </div>
          ))}
        </div>
      )}
      {type && (
        <div className="stack">
          <p className="muted small">
            {type.description}{" "}
            {type.docs &&
              (type.docs.startsWith("http") ? (
                <a href={type.docs} target="_blank" rel="noreferrer">
                  Setup guide
                </a>
              ) : (
                <>
                  Setup guide: <code>{type.docs}</code> in the Posterra repository.
                </>
              ))}
          </p>
          <Field label="Name">
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <DestinationForm type={type} values={values} onChange={setValues} />
          <SignalPicker type={type} value={signals} onChange={setSignals} />
          <TestResult result={test} />
        </div>
      )}
    </Modal>
  );
}

// ------------------------------------------------------------ edit a destination
function EditDestination({
  dest,
  type,
  onClose,
  onSaved,
}: {
  dest: DestinationEntry;
  type: DestinationType;
  onClose: () => void;
  onSaved: (r: ApplyResult) => void;
}) {
  const [name, setName] = useState(dest.name);
  const [values, setValues] = useState<Record<string, string>>({ ...dest.settings });
  const [signals, setSignals] = useState<Signal[]>(dest.signals);
  const [enabled, setEnabled] = useState(dest.enabled);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [test, setTest] = useState<{ ok: boolean; message: string } | null>(dest.last_test);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const act = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const runTest = () =>
    act(async () => {
      setTest(await api.post("/api/observability/test", { id: dest.id, type: dest.type, settings: values, signals }));
    });
  const save = () =>
    act(async () => {
      const r = await api.patch<DestinationEntry & { apply: ApplyResult }>(`/api/observability/destinations/${dest.id}`, {
        name,
        settings: values,
        signals,
        enabled,
      });
      onSaved(r.apply);
    });
  const remove = () =>
    act(async () => {
      const r = await api.del<{ apply: ApplyResult }>(`/api/observability/destinations/${dest.id}`);
      onSaved(r.apply);
    });

  return (
    <Modal
      title={dest.name}
      onClose={onClose}
      footer={
        <>
          {confirmDelete ? (
            <Button variant="danger" onClick={remove} disabled={busy}>
              Yes, remove it
            </Button>
          ) : (
            <Button variant="ghost" onClick={() => setConfirmDelete(true)} disabled={busy}>
              Remove
            </Button>
          )}
          <Button onClick={runTest} disabled={busy}>
            Test
          </Button>
          <Button variant="primary" onClick={save} disabled={busy || !name || signals.length === 0}>
            Save and apply
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="stack">
        <p className="muted small">
          {type.name} · id <code>{dest.id}</code> · added by {dest.created_by || "the chart"}
        </p>
        <label className="row" style={{ gap: 8 }}>
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Send to this destination
        </label>
        <Field label="Name">
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <DestinationForm type={type} values={values} onChange={setValues} secretsSet={dest.secrets_set} />
        <SignalPicker type={type} value={signals} onChange={setSignals} />
        <TestResult result={test} />
        {confirmDelete && <Alert tone="info">Posterra stops sending to {dest.name}. Data already sent stays there.</Alert>}
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------ alerts
function Alerts() {
  const { data, error, reload } = useLoad(() => api.get<AlertEntry[]>("/api/observability/alerts?limit=200"), [], 30000);
  return (
    <>
      <Alert>{error}</Alert>
      <div className="row spread" style={{ marginBottom: 12 }}>
        <span className="muted small">Alerts from Posterra's built-in rules (service levels, errors, latency, spend, the telemetry pipeline), and where each was sent.</span>
        <Button onClick={reload}>Refresh</Button>
      </div>
      <Card className="flush">
        {data && data.length === 0 && <Empty>No alerts yet.</Empty>}
        {data && data.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Alert</th>
                  <th>Status</th>
                  <th>Sent to</th>
                </tr>
              </thead>
              <tbody>
                {data.map((a) => (
                  <tr key={a.id}>
                    <td className="muted small">{when(a.at)}</td>
                    <td>
                      <strong>{a.name}</strong> <Badge tone={a.severity === "critical" ? "bad" : "warn"}>{a.severity}</Badge>
                      <div className="small">{a.summary}</div>
                    </td>
                    <td>
                      <Badge tone={a.status === "resolved" ? "ok" : "bad"}>{a.status}</Badge>
                    </td>
                    <td className="small">
                      {Object.keys(a.delivered).length === 0 && <span className="muted">No alert destinations</span>}
                      {Object.entries(a.delivered).map(([id, r]) => (
                        <div key={id}>
                          <Badge tone={r.startsWith("ok") ? "ok" : "bad"}>{id}</Badge>
                          {!r.startsWith("ok") && <span className="muted"> {r.replace(/^failed: /, "")}</span>}
                        </div>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

// ------------------------------------------------------------------ page
export default function Observability() {
  const status = useLoad(() => api.get<ObservabilityStatus>("/api/observability"), [], 30000);
  const [tab, setTab] = useState<Tab>("destinations");
  const [adding, setAdding] = useState<DestinationType | "choose" | null>(null);
  const [openId, setOpenId] = useState("");
  const [applied, setApplied] = useState<ApplyResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [metric, setMetric] = useState<keyof typeof DELIVERY>("failed");
  const s = status.data;
  const exporters = s?.destinations.filter(d => d.enabled && d.signals.some(signal => signal !== "alerts")) ?? [];
  const measured = exporters.flatMap(d => {
    const value = d.stats?.[metric];
    return value == null ? [] : [{ label: d.name, value, key: d.id }];
  }).sort((a, b) => b.value - a.value);
  const typeOf = (t: string) => s?.catalog.find((c) => c.type === t);
  const open = s?.destinations.find((d) => d.id === openId);

  const saved = (r: ApplyResult) => {
    setAdding(null);
    setOpenId("");
    setApplied(r);
    status.reload();
  };

  const reapply = async () => {
    setBusy(true);
    setError("");
    try {
      setApplied(await api.post<ApplyResult>("/api/observability/apply"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHeader
        title="Observability"
        lead="Traces, metrics, logs and alerts for every agent, model call and tool call, in OpenTelemetry format. See them in Grafana, and send them to your AIOps tools."
        actions={
          <>
            {s?.links?.grafana && (
              <a className="btn btn-secondary" href={s.links.grafana} target="_blank" rel="noreferrer">
                Open Grafana
              </a>
            )}
            {s?.links?.traces && (
              <a className="btn btn-secondary" href={s.links.traces} target="_blank" rel="noreferrer">
                Open Langfuse
              </a>
            )}
            <Button variant="primary" onClick={() => setAdding("choose")} disabled={!s?.enabled}>
              Add a destination
            </Button>
          </>
        }
      />
      <Alert>{status.error || error}</Alert>
      <ApplyNote result={applied} />
      {s && !s.enabled && (
        <Card>
          <Empty>Observability is turned off for this installation. Turn on observability.enabled in the Helm values to collect telemetry.</Empty>
        </Card>
      )}
      {s?.enabled && (
        <>
          <Card
            title="Telemetry pipeline"
            actions={
              <Button onClick={reapply} disabled={busy} title="Write the destinations to the collector again and restart it">
                Apply again
              </Button>
            }
          >
            <div className="row" style={{ gap: 12, flexWrap: "wrap" }}>
              <Badge tone={s.collector?.ok ? "ok" : "bad"}>OpenTelemetry Collector: {s.collector?.message || "unknown"}</Badge>
              <Badge tone="info">{s.destinations.filter((d) => d.enabled).length} destinations on</Badge>
              <Badge tone="muted">Prompts and responses stay in Posterra</Badge>
            </div>
          </Card>
          {exporters.length > 0 && (
            <Card title="Exporter delivery" actions={
              <select aria-label="Delivery metric" value={metric} onChange={e => setMetric(e.target.value as keyof typeof DELIVERY)}>
                {Object.entries(DELIVERY).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            }>
              {metric !== "queue" && <p className="muted small">Counts include spans, metric points and log records.</p>}
              {measured.length > 0 && <BarList label={DELIVERY[metric]} items={measured} format={n => n.toLocaleString()} />}
              {exporters.filter(d => d.stats?.[metric] == null).map(d => <p key={d.id} className="muted small">{d.name} · No measurement</p>)}
            </Card>
          )}
          <div className="tabs">
            {(
              [
                ["destinations", "Destinations"],
                ["alerts", "Alerts"],
              ] as [Tab, string][]
            ).map(([id, label]) => (
              <button key={id} className={`tab ${tab === id ? "active" : ""}`} aria-pressed={tab === id} onClick={() => setTab(id)}>
                {label}
              </button>
            ))}
          </div>
          {tab === "destinations" && (
            <>
              {s.destinations.length === 0 && (
                <Card title="Connect your operations tools">
                  <p className="muted">
                    Grafana in this cluster already shows Posterra's dashboards and alerts. Add Azure Monitor, Splunk, Datadog, Dynatrace, ServiceNow, PagerDuty, Microsoft Teams or any OpenTelemetry (OTLP) backend to send them there too.
                  </p>
                  <div className="connector-tiles">
                    {s.catalog.map((t) => (
                      <button key={t.type} className="connector-tile" onClick={() => setAdding(t)}>
                        <strong>{t.name}</strong>
                        <span className="muted small">{t.signals.map((x) => SIGNAL_LABELS[x]).join(" · ")}</span>
                      </button>
                    ))}
                  </div>
                </Card>
              )}
              <div className="connection-cards">
                {s.destinations.map((d) => {
                  const t = d.last_test;
                  const failing = t && !t.ok;
                  return (
                    <button key={d.id} className="card connection-card" onClick={() => setOpenId(d.id)}>
                      <div className="row spread">
                        <strong>{d.name}</strong>
                        <Badge tone={!d.enabled ? "muted" : failing ? "bad" : t ? "ok" : "warn"}>
                          {!d.enabled ? "Off" : failing ? "Last test failed" : t ? "Last test passed" : "Not tested"}
                        </Badge>
                      </div>
                      <span className="muted small">{d.type_name}</span>
                      <div className="row small" style={{ flexWrap: "wrap", gap: 6 }}>
                        {d.signals.map((x) => (
                          <Badge key={x} tone="info">
                            {SIGNAL_LABELS[x]}
                          </Badge>
                        ))}
                      </div>
                      {t && <span className="muted small">Tested {when(t.at)}</span>}
                    </button>
                  );
                })}
              </div>
            </>
          )}
          {tab === "alerts" && <Alerts />}
        </>
      )}
      {adding && s && <AddDestination initialType={adding === "choose" ? null : adding} catalog={s.catalog} onClose={() => setAdding(null)} onSaved={saved} />}
      {open && typeOf(open.type) && <EditDestination dest={open} type={typeOf(open.type)!} onClose={() => setOpenId("")} onSaved={saved} />}
    </>
  );
}
