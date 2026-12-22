// Health: every Posterra service, its pods and probes, node use, recent
// Kubernetes events, and safe restarts with a reason (audited).

import { useState } from "react";
import { api, type HealthData, type ServiceAction, type ServiceEntry, type ServiceEvent, type ServiceStatus } from "../api";
import { Alert, Badge, bytes, Button, Card, Copy, Empty, Field, Meter, Modal, PageHeader, useLoad, when } from "../ui";
import { BarList, Donut, Stat, STATUS as COLOR, pct } from "../charts";

const STATUS: Record<ServiceStatus, { label: string; tone: "ok" | "warn" | "bad" | "info" | "muted" }> = {
  healthy: { label: "Healthy", tone: "ok" },
  degraded: { label: "Degraded", tone: "warn" },
  down: { label: "Down", tone: "bad" },
  restarting: { label: "Restarting", tone: "info" },
  stopped: { label: "Stopped", tone: "muted" },
};

/** The Health page. */
export default function Health() {
  const [fast, setFast] = useState(false);
  const { data, error, reload, loading } = useLoad(
    async () => {
      const d = await api.get<HealthData>("/api/health");
      // Poll faster while a service is restarting, so its progress shows.
      setFast(d.services.some((s) => s.status === "restarting"));
      return d;
    },
    [fast],
    fast ? 3000 : 15000,
  );
  const [restarting, setRestarting] = useState<ServiceEntry | null>(null);
  const [details, setDetails] = useState<ServiceEntry | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [view, setView] = useState<"tiles" | "table">("tiles");

  const services = data?.services ?? [];
  const count = (s: ServiceStatus) => services.filter((x) => x.status === s).length;
  const measuredLatency = services.flatMap(s => s.probe?.latency_ms == null ? [] : [{ key: s.id, label: s.name, value: s.probe.latency_ms }]).sort((a, b) => b.value - a.value);
  const peakMemory = Math.max(1, ...services.map(s => s.memory_bytes ?? 0));
  const attention = services.filter((s) => s.status === "down" || s.status === "degraded");

  return (
    <>
      <PageHeader
        title="Health"
        lead="Every Posterra service at a glance, with safe admin actions. Refreshes every 15 seconds, and every 3 while a service restarts."
        actions={
          <>
            {data?.links.grafana && (
              <a className="btn btn-secondary" href={`${data.links.grafana.replace(/\/$/, "")}/d/posterra-overview`} target="_blank" rel="noreferrer">
                Open dashboards
              </a>
            )}
            <Button onClick={reload}>Refresh</Button>
          </>
        }
      />
      {data?.collected_at && <p>Last checked {when(data.collected_at)}</p>}
      <Alert>{error}</Alert>
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      {data && attention.length > 0 && <Alert tone="bad">Needs attention: {attention.map((s) => s.name).join(", ")}.</Alert>}
      {data && services.length > 0 && count("healthy") === services.length && !data.kubernetes.error && <Alert tone="ok">Everything is running.</Alert>}

      {data && services.length > 0 && (
        <div className="stats" style={{ marginBottom: 16 }}>
          <Stat
            label="Services healthy"
            value={`${count("healthy")} of ${services.length}`}
            tone={attention.length ? "warn" : "ok"}
            sub={attention.length ? `${attention.length} need${attention.length === 1 ? "s" : ""} attention` : "All running"}
          />
          <Stat
            label="Restarts since start"
            value={services.reduce((a, x) => a + (x.restarts || 0), 0)}
            sub="across every pod"
            tone={services.some((x) => x.restarts > 2) ? "warn" : undefined}
          />
          <Stat
            label="Slowest response"
            value={measuredLatency.length ? `${measuredLatency[0].value} ms` : "Unavailable"}
            sub={measuredLatency[0]?.label}
          />
          {data.nodes[0] && (
            <Stat
              label={`Memory on ${data.nodes[0].name}`}
              value={data.nodes[0].memory_used_bytes != null ? pct(data.nodes[0].memory_used_bytes / data.nodes[0].memory_bytes) : "–"}
              sub={`${bytes(data.nodes[0].memory_used_bytes)} of ${bytes(data.nodes[0].memory_bytes)}`}
              tone={data.nodes[0].memory_used_bytes != null && data.nodes[0].memory_used_bytes / data.nodes[0].memory_bytes > 0.9 ? "bad" : undefined}
            />
          )}
        </div>
      )}

      <Card
        title="Services"
        className={view === "table" ? "flush" : ""}
        actions={
          <div className="tabs" style={{ margin: 0, border: 0 }} role="tablist" aria-label="Show services as">
            <button className={`tab ${view === "tiles" ? "active" : ""}`} role="tab" aria-selected={view === "tiles"} onClick={() => setView("tiles")}>
              Tiles
            </button>
            <button className={`tab ${view === "table" ? "active" : ""}`} role="tab" aria-selected={view === "table"} onClick={() => setView("table")}>
              Table
            </button>
          </div>
        }
      >
        {!data && loading && <Empty>Checking services…</Empty>}
        {data && services.length === 0 && <Empty>No services found.</Empty>}
        {data && services.length > 0 && view === "tiles" && (
          <div className="tiles">
            {services.map((s) => {
              const tone = STATUS[s.status].tone;
              return (
                <button
                  key={s.id}
                  className={`tile ${tone === "bad" ? "tile-bad" : tone === "warn" ? "tile-warn" : ""}`}
                  onClick={() => (s.kind !== "External" ? setDetails(s) : undefined)}
                  title={s.impact}
                >
                  <div className="tile-top">
                    <span>{s.name}</span>
                    <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
                      <span className="small muted" style={{ fontWeight: 400 }}>
                        {STATUS[s.status].label}
                      </span>
                      <span className="dot" style={{ background: COLOR[tone] }} aria-hidden="true" />
                    </span>
                  </div>
                  <div className="muted small">{s.reason || s.role}</div>
                  <div className="row" style={{ gap: 8, flexWrap: "nowrap" }} title="Memory, against the largest service">
                    <div className="bar-list-track" style={{ flex: 1, height: 6 }}>
                      <div
                        className="bar-list-fill"
                        style={{
                          width: `${100 * (s.memory_bytes ?? 0) / peakMemory}%`,
                          background: "var(--chart-1)",
                        }}
                      />
                    </div>
                    <span className="small muted num">{s.memory_bytes != null ? bytes(s.memory_bytes) : "n/a"}</span>
                  </div>
                  <div className="row spread small muted">
                    <span>{s.desired != null ? `${s.ready}/${s.desired} ready` : "external"}</span>
                    <span>{s.probe?.latency_ms != null ? `${s.probe.latency_ms} ms` : ""}</span>
                    <span>{s.restarts ? `${s.restarts} restarts` : ""}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
        {data && services.length > 0 && view === "table" && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Service</th>
                  <th>Status</th>
                  <th>Ready</th>
                  <th>Response</th>
                  <th>Version</th>
                  <th>Memory</th>
                  <th>Restarts</th>
                  <th>Last restart</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {services.map((s) => (
                  <tr key={s.id}>
                    <td>
                      <strong>{s.name}</strong>
                      {s.role && <div className="muted small">{s.role}</div>}
                      {s.reason && (
                        <div className="small" style={{ color: "hsl(var(--destructive))" }}>
                          {s.reason}
                        </div>
                      )}
                      {!s.reason && s.probe && s.probe.status !== "up" && s.probe.detail && (
                        <div className="small" style={{ color: "hsl(var(--destructive))" }}>
                          Not answering: {s.probe.detail}
                        </div>
                      )}
                    </td>
                    <td>
                      <Badge tone={STATUS[s.status].tone}>{STATUS[s.status].label}</Badge>
                    </td>
                    <td className="num">{s.desired != null ? `${s.ready}/${s.desired}` : <span className="muted small">external</span>}</td>
                    <td className="num">{s.probe?.latency_ms != null ? `${s.probe.latency_ms} ms` : ""}</td>
                    <td className="mono">{s.version}</td>
                    <td className="num">{s.memory_bytes ? bytes(s.memory_bytes) : ""}</td>
                    <td className="num">{s.restarts || ""}</td>
                    <td className="small muted">{when(s.restarted_at)}</td>
                    <td>
                      <div className="row" style={{ gap: 6, flexWrap: "nowrap", justifyContent: "flex-end" }}>
                        {s.kind !== "External" && (
                          <Button variant="ghost" onClick={() => setDetails(s)}>
                            Details
                          </Button>
                        )}
                        <Button
                          onClick={() => setRestarting(s)}
                          disabled={!s.actions.restart.allowed}
                          title={s.actions.restart.allowed ? `Restart ${s.name}` : s.actions.restart.why}
                        >
                          Restart
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {data && services.length > 0 && (
        <div className="grid grid-2" style={{ marginTop: 16 }}>
          <Card title="Status">
            <Donut
              label="Services by status"
              format={(n) => String(n)}
              center={`${count("healthy")}/${services.length}`}
              centerLabel="healthy"
              items={(Object.keys(STATUS) as ServiceStatus[]).map((k) => ({ label: STATUS[k].label, value: count(k), color: COLOR[STATUS[k].tone] }))}
            />
          </Card>
          <Card title="Probe response time">
            {measuredLatency.length ? <BarList label="Latest probe response time by service" items={measuredLatency} format={n => `${n} ms`} /> : <Empty>No probe timings available.</Empty>}
          </Card>
          <Card title="Memory by service">
            <BarList
              label="Memory used by each service"
              format={(n) => bytes(n)}
              items={[...services]
                .filter((x) => x.memory_bytes != null)
                .sort((a, b) => (b.memory_bytes ?? 0) - (a.memory_bytes ?? 0))
                .slice(0, 6)
                .map((x) => ({ key: x.id, label: x.name, value: x.memory_bytes ?? 0 }))}
            />
          </Card>
        </div>
      )}

      <div className="grid grid-2" style={{ marginTop: 16 }}>
        <Card title="Machine">
          {data && !data.kubernetes.available && <Empty>Running outside Kubernetes, so machine details aren't available.</Empty>}
          {data?.nodes.map((n) => (
            <div key={n.name} className="stack" style={{ gap: 10 }}>
              <div className="row spread">
                <strong>{n.name}</strong>
                <Badge tone={n.ready ? "ok" : "bad"}>{n.ready ? "Ready" : "Not ready"}</Badge>
              </div>
              <div className="muted small">
                {n.os} · {n.arch} · Kubernetes {n.kubelet}
                {n.gpus > 0 && ` · ${n.gpus} GPU`}
              </div>
              <div>
                <div className="small muted">Memory (on a DGX Spark this is shared with the GPU)</div>
                <Meter value={n.memory_used_bytes} max={n.memory_bytes} label={`${bytes(n.memory_used_bytes)} of ${bytes(n.memory_bytes)}`} />
              </div>
              <div>
                <div className="small muted">CPU</div>
                <Meter
                  value={n.cpu_used_cores}
                  max={n.cpu_cores}
                  label={n.cpu_used_cores != null ? `${n.cpu_used_cores} of ${n.cpu_cores} cores` : undefined}
                />
              </div>
            </div>
          ))}
          {data?.kubernetes.error && <Alert>{data.kubernetes.error}</Alert>}
        </Card>

        <Card title="Recent admin actions">
          {data && data.recent_actions.length === 0 && <Empty>No service has been restarted from the console yet.</Empty>}
          {data && data.recent_actions.length > 0 && <ActionList actions={data.recent_actions} />}
          {data && !data.service_actions.enabled && (
            <div className="muted small" style={{ marginTop: 8 }}>
              Service actions are turned off for this installation (platform.serviceActions.enabled).
            </div>
          )}
        </Card>
      </div>

      {restarting && (
        <RestartService
          service={restarting}
          onClose={() => setRestarting(null)}
          onDone={(text) => {
            setRestarting(null);
            setMessage({ tone: "ok", text });
            reload();
          }}
        />
      )}
      {details && <ServiceDetails service={details} onClose={() => setDetails(null)} />}
    </>
  );
}

function ActionList({ actions }: { actions: ServiceAction[] }) {
  const tone = { ok: "ok", failed: "bad", denied: "warn" } as const;
  const label = { ok: "Restarted", failed: "Failed", denied: "Refused" };
  return (
    <div className="stack" style={{ gap: 10 }}>
      {actions.map((a) => (
        <div key={a.id} className="stack" style={{ gap: 2 }}>
          <div className="row spread">
            <span>
              <strong>{a.service}</strong> <span className="muted small">by {a.actor}</span>
            </span>
            <span className="row" style={{ gap: 6 }}>
              <Badge tone={tone[a.outcome] ?? "muted"}>{label[a.outcome] ?? a.outcome}</Badge>
              <span className="muted small">{when(a.at)}</span>
            </span>
          </div>
          {a.reason && <div className="small">“{a.reason}”</div>}
          {a.error && <div className="small muted">{a.error}</div>}
          {a.trace_id && (
            <div className="small muted row" style={{ gap: 4 }}>
              Trace <span className="mono">{a.trace_id.slice(0, 16)}…</span>
              <Copy text={a.trace_id} label="Copy trace id" />
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function RestartService({ service, onClose, onDone }: { service: ServiceEntry; onClose: () => void; onDone: (message: string) => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const single = (service.desired ?? 1) <= 1;

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await api.post<{ message: string }>(`/api/health/services/${encodeURIComponent(service.id)}/restart`, { reason: reason.trim() });
      onDone(r.message);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <Modal
      title={`Restart ${service.name}?`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="danger" onClick={submit} disabled={busy || reason.trim().length < 3}>
            {busy ? "Restarting…" : "Restart"}
          </Button>
        </>
      }
    >
      <div className="stack" style={{ gap: 12 }}>
        <p style={{ margin: 0 }}>
          Posterra replaces {single ? "its pod with a fresh one" : `its ${service.desired} pods with fresh ones`}, the same way an upgrade does.{" "}
          {single ? "With a single replica it is unavailable until the new pod is ready." : "Pods are replaced one at a time, so it stays up."}
        </p>
        {service.impact && <Alert tone="info">{service.impact}</Alert>}
        <Field label="Reason" hint="Recorded in the audit log with your name.">
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={2}
            maxLength={300}
            placeholder="For example: stuck after the network blip"
            autoFocus
          />
        </Field>
        <Alert>{error}</Alert>
      </div>
    </Modal>
  );
}

function ServiceDetails({ service, onClose }: { service: ServiceEntry; onClose: () => void }) {
  const { data, error, loading } = useLoad(() => api.get<{ events: ServiceEvent[] }>(`/api/health/services/${encodeURIComponent(service.id)}/events`));
  return (
    <Modal title={service.name} onClose={onClose} footer={<Button onClick={onClose}>Close</Button>}>
      <div className="stack" style={{ gap: 14 }}>
        <div className="muted small">
          {service.kind} <span className="mono">{service.id}</span>
          {service.image && (
            <>
              {" "}
              · <span className="mono">{service.image}</span>
            </>
          )}
        </div>
        {service.role && <div>{service.role}</div>}

        <div>
          <h3 style={{ margin: "0 0 6px" }}>Pods</h3>
          {service.pods.length === 0 && <Empty>No pods are running.</Empty>}
          {service.pods.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Pod</th>
                    <th>State</th>
                    <th>Restarts</th>
                    <th>Memory</th>
                    <th>Started</th>
                  </tr>
                </thead>
                <tbody>
                  {service.pods.map((p) => (
                    <tr key={p.name}>
                      <td className="mono small">{p.name}</td>
                      <td>
                        <Badge tone={p.ready ? "ok" : p.reason ? "bad" : "warn"}>{p.ready ? "Ready" : p.reason || p.phase}</Badge>
                      </td>
                      <td className="num">{p.restarts || ""}</td>
                      <td className="num">{p.memory_bytes ? bytes(p.memory_bytes) : ""}</td>
                      <td className="small muted">{when(p.started)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div>
          <h3 style={{ margin: "0 0 6px" }}>Recent events</h3>
          <Alert>{error}</Alert>
          {loading && !data && <Empty>Loading events…</Empty>}
          {data && data.events.length === 0 && <Empty>No recent events. Kubernetes keeps them for about an hour.</Empty>}
          {data && data.events.length > 0 && (
            <div className="stack" style={{ gap: 8 }}>
              {data.events.map((e, i) => (
                <div key={i} className="small">
                  <div className="row" style={{ gap: 6 }}>
                    <Badge tone={e.type === "Warning" ? "warn" : "muted"}>{e.reason}</Badge>
                    <span className="muted">
                      {when(e.at)}
                      {e.count > 1 && ` · ${e.count}×`} · <span className="mono">{e.object}</span>
                    </span>
                  </div>
                  <div>{e.message}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
