// Activity: the audit log of every change made through Posterra, filtered
// by area, with charts of who did what.

import { Fragment, useMemo, useState } from "react";
import { api, type AuditEntry } from "../api";
import { Alert, Badge, Button, Card, Empty, PageHeader, useLoad, when } from "../ui";
import { BarChart, BarList, Donut, OTHER, SERIES, STATUS, top } from "../charts";

const AREA_LABEL: Record<string, string> = Object.fromEntries(AREAS_LIST());
function AREAS_LIST(): [string, string][] {
  return [
    ["models", "Models"],
    ["gateway", "Gateway"],
    ["agents", "Agents"],
    ["users", "Users"],
    ["workspaces", "Workspaces"],
    ["studio", "Studio"],
    ["discovery", "Legal discovery"],
    ["policy", "Policies"],
    ["inventory", "Agents"],
    ["key", "Keys"],
    ["keys", "Keys"],
    ["connections", "Connections"],
    ["estate", "AI estate"],
    ["ledger", "AI ledger"],
    ["compliance", "Compliance"],
  ];
}

function Overview({ rows }: { rows: AuditEntry[] }) {
  const days = useMemo(() => {
    const out = new Map<string, { day: string; ok: number; failed: number }>();
    const today = new Date();
    for (let i = 13; i >= 0; i--) {
      const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() - i).toLocaleDateString("en-CA");
      out.set(d, { day: d, ok: 0, failed: 0 });
    }
    for (const r of rows) {
      const k = new Date(r.at).toLocaleDateString("en-CA");
      const v = out.get(k);
      if (v) v[r.outcome === "ok" ? "ok" : "failed"]++;
    }
    return [...out.values()];
  }, [rows]);
  const areas = top(
    rows,
    (r) => AREA_LABEL[r.action.split(".")[0]] ?? r.action.split(".")[0],
    () => 1,
    5,
  );
  const people = top(
    rows,
    (r) => r.actor,
    () => 1,
    5,
  );
  const shortDay = (s: string) => new Date(`${s}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return (
    <div className="dash dash-2-1" style={{ marginBottom: 16 }}>
      <Card title="Changes per day" actions={<span className="muted small">last 14 days, from the rows below</span>}>
        <BarChart
          label="Changes per day, done and failed"
          data={days}
          x="day"
          xLabel={shortDay}
          height={190}
          series={[
            { key: "ok", label: "Done", color: SERIES[0] },
            { key: "failed", label: "Failed", color: STATUS.bad },
          ]}
        />
      </Card>
      <Card title="Where and who">
        <div className="stack" style={{ gap: 16 }}>
          <Donut
            label="Changes by area"
            size={116}
            format={(n) => String(n)}
            centerLabel="changes"
            items={areas.map((a, i) => ({ ...a, color: a.label === "Other" ? OTHER : SERIES[i] }))}
          />
          <BarList label="Most active people" format={(n) => String(n)} items={people.map((p) => ({ ...p, key: p.label }))} />
        </div>
      </Card>
    </div>
  );
}

const AREAS: [string, string][] = [
  ["", "Everything"],
  ["models", "Models"],
  ["gateway", "Gateway"],
  ["agents", "Agents"],
  ["users", "Users"],
  ["workspaces", "Workspaces"],
  ["studio", "Studio"],
  ["discovery", "Legal discovery"],
];

function describe(e: AuditEntry): string {
  const verbs: Record<string, string> = {
    "models.pull": "started downloading",
    "models.pull.done": "finished downloading",
    "models.deploy": "deployed",
    "models.register": "added",
    "models.remove": "removed",
    "models.stop": "stopped",
    "models.start": "started",
    "models.retry": "retried",
    "models.server.add": "connected the server",
    "models.server.remove": "disconnected the server",
    "gateway.alias.update": "changed the alias",
    "gateway.alias.delete": "deleted the alias",
    "gateway.alias.test": "tested the alias",
    "gateway.reconcile": "re-applied the gateway settings",
    "gateway.key.update": "changed the limits of",
    "agents.publish": "published",
    "agents.republish": "republished",
    "agents.retire": "retired",
    "users.create": "added the user",
    "users.update": "changed the user",
    "users.delete": "deleted the user",
    "users.reset_password": "reset the password of",
    "workspaces.create": "created the workspace",
    "workspaces.delete": "deleted the workspace",
    "studio.catalog": "changed the approved components in",
    "discovery.search": "ran a legal discovery search",
    "discovery.view": "opened a prompt record",
    "discovery.export": "exported prompt records",
    "discovery.hold.create": "placed a legal hold",
    "discovery.hold.release": "released a legal hold",
    "discovery.denied": "was refused legal discovery access",
    "discovery.retention.purge": "purged expired prompt records",
    "discovery.overview": "opened legal discovery",
    "discovery.facets": "loaded the legal discovery filters",
    "discovery.holds.list": "listed legal holds",
    "discovery.hold.records": "changed the records in a legal hold",
    "discovery.exports.list": "listed discovery exports",
    "discovery.export.verify": "checked a discovery export",
    "discovery.integrity": "checked prompt record integrity",
  };
  return `${e.actor} ${verbs[e.action] ?? e.action.replace(/[._]/g, " ")} ${e.target}`.trim();
}

/** The Activity page. */
export default function Activity() {
  const [area, setArea] = useState("");
  const { data, error, reload, loading } = useLoad(() => api.get<AuditEntry[]>(`/api/audit?limit=200${area ? `&action=${area}` : ""}`), [area]);
  const [open, setOpen] = useState<number | null>(null);
  return (
    <>
      <PageHeader
        title="Activity"
        lead="Every change made through Posterra: who did it, when, and whether it worked."
        actions={<Button onClick={reload} disabled={loading}>Refresh</Button>}
      />
      <Alert>{error}</Alert>
      {loading && <p className="muted" role="status">Loading activity…</p>}
      {!loading && data && data.length > 0 && <Overview rows={data} />}
      <div className="tabs">
        {AREAS.map(([id, label]) => (
          <button key={id} className={`tab ${area === id ? "active" : ""}`} aria-pressed={area === id} disabled={loading} onClick={() => { setArea(id); setOpen(null); }}>
            {label}
          </button>
        ))}
      </div>
      <Card className="flush">
        {!loading && data && data.length === 0 && <Empty>{area ? "No activity in this area." : "No activity yet."}</Empty>}
        {!loading && data && data.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>What happened</th>
                  <th>Result</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.map((e) => (
                  <Fragment key={e.id}>
                    <tr>
                      <td className="small" title={new Date(e.at).toLocaleString()}>
                        {when(e.at)}
                      </td>
                      <td>{describe(e)}</td>
                      <td>
                        <Badge tone={e.outcome === "ok" ? "ok" : "bad"}>{e.outcome === "ok" ? "Done" : "Failed"}</Badge>
                      </td>
                      <td className="actions-cell">
                        {Object.keys(e.detail || {}).length > 0 && (
                          <Button variant="ghost" onClick={() => setOpen(open === e.id ? null : e.id)}>
                            {open === e.id ? "Hide details" : "Details"}
                          </Button>
                        )}
                      </td>
                    </tr>
                    {open === e.id && (
                      <tr>
                        <td colSpan={4}>
                          <pre className="secret small" style={{ margin: 0, whiteSpace: "pre-wrap" }}>
                            {JSON.stringify(e.detail, null, 2)}
                          </pre>
                          {e.trace_id && (
                            <div className="muted small row" style={{ marginTop: 8 }}>
                              Trace ID <code>{e.trace_id}</code>
                            </div>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
