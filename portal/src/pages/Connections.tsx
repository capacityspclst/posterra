// Connections: business systems the Connector Hub reaches (Entra ID,
// ServiceNow, Workday, Salesforce, REST and MCP), their actions, who may use
// them, and the call log.

import { useEffect, useMemo, useState } from "react";
import {
  api,
  type ConnectionEntry,
  type ConnectorAction,
  type ConnectorCallEntry,
  type ConnectorSetting,
  type ConnectorType,
  type EntraStatus,
} from "../api";
import { Alert, Badge, Button, Card, Copy, Empty, Field, Modal, PageHeader, useLoad, when } from "../ui";

type Tab = "connections" | "calls" | "entra";

const STATUS: Record<string, { tone: "ok" | "bad" | "warn"; label: string }> = {
  ok: { tone: "ok", label: "Working" },
  failed: { tone: "bad", label: "Failing" },
  untested: { tone: "warn", label: "Not tested" },
};

const OPTION_LABELS: Record<string, string> = {
  oauth2_client_credentials: "OAuth 2.0 client credentials (recommended)",
  oauth2_refresh_token: "OAuth 2.0 refresh token",
  basic: "Username and password",
  bearer: "Bearer token",
  api_key: "API key in a header",
  none: "No sign-in",
};

const POSTERRA_GROUPS = ["posterra-viewers", "posterra-builders", "posterra-workspace-owners", "posterra-reviewers", "posterra-platform-admins"];

// ------------------------------------------------------------------ helpers
function visible(s: ConnectorSetting, values: Record<string, string>, defaults: Record<string, string>): boolean {
  if (!s.when) return true;
  const v = values[s.when.setting] ?? defaults[s.when.setting] ?? "";
  return s.when.values.includes(v);
}

function exampleArgs(a: ConnectorAction): string {
  const out: Record<string, unknown> = {};
  for (const name of a.params.required ?? []) {
    const p = a.params.properties?.[name];
    out[name] = p?.enum?.[0] ?? (p?.type === "integer" ? 10 : p?.type === "object" ? {} : p?.type === "array" ? [] : "");
  }
  return JSON.stringify(out, null, 2);
}

function SettingsForm({
  connector,
  values,
  onChange,
  secrets,
}: {
  connector: ConnectorType;
  values: Record<string, string>;
  onChange: (v: Record<string, string>) => void;
  secrets?: ConnectionEntry["secrets"];
}) {
  const defaults = Object.fromEntries(connector.settings.map((s) => [s.name, s.default]));
  return (
    <div className="form-grid">
      {connector.settings
        .filter((s) => visible(s, values, defaults))
        .map((s) => {
          const state = secrets?.[s.name];
          const hint = (
            <>
              {s.help}
              {s.secret && (
                <>
                  {s.help ? " " : ""}
                  {state === "set" && "Saved. Leave empty to keep it. "}
                  {state === "reference" && "Read from a mounted Secret. "}
                  You can also write ${"{"}secret:name{"}"} to read it from the Connector Hub's mounted Secret.
                </>
              )}
            </>
          );
          const wide = s.kind === "textarea" || s.kind === "list" || s.kind === "url";
          const value = values[s.name] ?? "";
          const set = (v: string) => onChange({ ...values, [s.name]: v });
          return (
            <div key={s.name} className={wide ? "full" : ""}>
              <Field label={`${s.label}${s.required ? "" : " (optional)"}`} hint={hint}>
                {s.kind === "select" ? (
                  <select value={value || s.default} onChange={(e) => set(e.target.value)}>
                    {s.options.map((o) => (
                      <option key={o} value={o}>
                        {OPTION_LABELS[o] ?? o}
                      </option>
                    ))}
                  </select>
                ) : s.kind === "textarea" ? (
                  <textarea rows={3} value={value} placeholder={s.placeholder} onChange={(e) => set(e.target.value)} />
                ) : (
                  <input
                    type={s.secret ? "password" : "text"}
                    autoComplete="off"
                    value={value}
                    placeholder={s.secret && state ? "••••••••" : s.placeholder || s.default}
                    onChange={(e) => set(e.target.value)}
                  />
                )}
              </Field>
            </div>
          );
        })}
    </div>
  );
}

// --------------------------------------------------------------- add dialog
function AddConnection({ types, onClose, onCreated }: { types: ConnectorType[]; onClose: () => void; onCreated: (c: ConnectionEntry) => void }) {
  const [type, setType] = useState<ConnectorType | null>(null);
  const [name, setName] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const create = async () => {
    if (!type) return;
    setBusy(true);
    setError("");
    try {
      const conn = await api.post<ConnectionEntry>("/api/connections", { type: type.type, name: name || type.name, settings: values });
      await api.post(`/api/connections/${conn.id}/test`).catch(() => undefined);
      onCreated(conn);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={type ? `Connect ${type.name}` : "Add a connection"}
      onClose={onClose}
      footer={
        type && (
          <>
            <Button onClick={() => setType(null)}>Back</Button>
            <Button variant="primary" onClick={create} disabled={busy}>
              {busy ? "Connecting…" : "Connect and test"}
            </Button>
          </>
        )
      }
    >
      <Alert>{error}</Alert>
      {!type && (
        <div className="connector-tiles">
          {types.map((t) => (
            <button key={t.type} className="connector-tile" onClick={() => (setType(t), setName(t.name))}>
              <strong>{t.name}</strong>
              <span className="muted small">{t.description}</span>
            </button>
          ))}
        </div>
      )}
      {type && (
        <div className="stack">
          <Field label="Name" hint="What builders see in Studio.">
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          {type.type === "microsoft-graph" && <p><a href="/docs#entra">Microsoft Entra ID setup guide</a></p>}
          <SettingsForm connector={type} values={values} onChange={setValues} />
          <p className="muted small" style={{ margin: 0 }}>
            Read actions are turned on and changes are off until you allow them. Secrets are encrypted and never shown again.
          </p>
        </div>
      )}
    </Modal>
  );
}

// ------------------------------------------------------------- detail view
function ConnectionDetail({
  conn,
  connector,
  workspaces,
  onBack,
  onChanged,
}: {
  conn: ConnectionEntry;
  connector: ConnectorType;
  workspaces: string[];
  onBack: () => void;
  onChanged: (c: ConnectionEntry | null) => void;
}) {
  const [values, setValues] = useState<Record<string, string>>({ ...conn.settings, ...conn.secret_refs });
  const [actions, setActions] = useState(new Set(conn.enabled_actions));
  const [rules, setRules] = useState({
    enabled: conn.enabled,
    allow_write: conn.allow_write,
    workspaces: conn.workspaces,
    draft_access: conn.draft_access,
    rate_limit: conn.rate_limit,
  });
  const [message, setMessage] = useState<{ tone: "ok" | "bad" | "info"; text: string } | null>(null);
  const [busy, setBusy] = useState("");
  const [tryAction, setTryAction] = useState(conn.enabled_actions[0] ?? "");
  const [tryArgs, setTryArgs] = useState("{}");
  const [tryResult, setTryResult] = useState("");
  const calls = useLoad(() => api.get<ConnectorCallEntry[]>(`/api/connector-calls?connection=${conn.id}&limit=20`), [conn.id, conn.updated_at]);

  // Pick up the saved state after a save or a test.
  useEffect(() => {
    setValues({ ...conn.settings, ...conn.secret_refs });
    setActions(new Set(conn.enabled_actions));
    setRules({
      enabled: conn.enabled,
      allow_write: conn.allow_write,
      workspaces: conn.workspaces,
      draft_access: conn.draft_access,
      rate_limit: conn.rate_limit,
    });
  }, [conn]);

  useEffect(() => {
    const a = conn.actions.find((x) => x.name === tryAction);
    if (a) setTryArgs(exampleArgs(a));
  }, [tryAction, conn.actions]);

  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label);
    setMessage(null);
    try {
      await fn();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    } finally {
      setBusy("");
    }
  };

  const save = () =>
    run("save", async () => {
      const changedSettings = Object.fromEntries(
        Object.entries(values).filter(([k, v]) => {
          const s = connector.settings.find((x) => x.name === k);
          if (!s) return false;
          if (s.secret) return v !== "" && v !== conn.secret_refs[k];
          return v !== (conn.settings[k] ?? "");
        }),
      );
      const updated = await api.patch<ConnectionEntry>(`/api/connections/${conn.id}`, {
        ...rules,
        enabled_actions: [...actions],
        settings: Object.keys(changedSettings).length ? changedSettings : undefined,
      });
      onChanged(updated);
      setMessage({ tone: "ok", text: "Saved." });
    });

  const test = () =>
    run("test", async () => {
      const r = await api.post<{ ok: boolean; message: string; connection: ConnectionEntry }>(`/api/connections/${conn.id}/test`);
      onChanged(r.connection);
      setMessage({ tone: r.ok ? "ok" : "bad", text: r.message });
    });

  const tryIt = () =>
    run("try", async () => {
      setTryResult("");
      let args: unknown;
      try {
        args = JSON.parse(tryArgs || "{}");
      } catch {
        throw new Error("The arguments aren't valid JSON.");
      }
      const r = await api.post<{ result: unknown }>(`/api/connections/${conn.id}/try`, { action: tryAction, args });
      setTryResult(JSON.stringify(r.result, null, 2));
      calls.reload();
    });

  const remove = () =>
    run("delete", async () => {
      if (!window.confirm(`Delete ${conn.name}? Agents that use it will stop working.`)) return;
      await api.del(`/api/connections/${conn.id}`);
      onChanged(null);
    });

  const markTool = (tool: string, write: boolean) =>
    run("tool", async () => {
      onChanged(await api.put<ConnectionEntry>(`/api/connections/${conn.id}/tools/${encodeURIComponent(tool)}`, { write }));
    });

  const st = STATUS[conn.status] ?? STATUS.untested;
  const enabledWrites = conn.actions.filter((a) => a.write && actions.has(a.name));

  return (
    <>
      <PageHeader
        title={conn.name}
        lead={`${connector.name} · ${connector.description}`}
        actions={
          <>
            <Button onClick={onBack}>All connections</Button>
            <Button onClick={test} disabled={!!busy}>
              {busy === "test" ? "Testing…" : "Test connection"}
            </Button>
            <Button variant="primary" onClick={save} disabled={!!busy}>
              {busy === "save" ? "Saving…" : "Save"}
            </Button>
          </>
        }
      />
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(280px, 2fr)", alignItems: "start" }}>
        <div className="stack">
          <Card title="Status" actions={<Badge tone={st.tone}>{st.label}</Badge>}>
            <p className="small" style={{ margin: 0 }}>
              {conn.status_detail || "Test the connection to check the settings."}
              {conn.tested_at && <span className="muted"> · tested {when(conn.tested_at)}</span>}
            </p>
          </Card>
          <Card title="Settings">
            {connector.type === "microsoft-graph" && <p><a href="/docs#entra">Microsoft Entra ID setup guide</a></p>}
            <SettingsForm connector={connector} values={values} onChange={setValues} secrets={conn.secrets} />
          </Card>
          <Card title="Actions agents may use">
            {conn.actions.length === 0 && <Empty>Test the connection to load the server's tools.</Empty>}
            <div className="action-list">
              {conn.actions.map((a) => (
                <label key={a.name} className="action-row">
                  <input
                    type="checkbox"
                    checked={actions.has(a.name)}
                    onChange={(e) => {
                      const next = new Set(actions);
                      if (e.target.checked) next.add(a.name);
                      else next.delete(a.name);
                      setActions(next);
                    }}
                  />
                  <span className="action-text">
                    <span className="row" style={{ gap: 8 }}>
                      <strong>{a.title}</strong>
                      <Badge tone={a.write ? "warn" : "muted"}>{a.write ? "Makes changes" : "Read"}</Badge>
                    </span>
                    <span className="muted small">{a.description}</span>
                  </span>
                  {connector.dynamic && (
                    <Button variant="ghost" onClick={() => markTool(a.name, !a.write)} title="Change how this tool counts">
                      Mark as {a.write ? "read" : "change"}
                    </Button>
                  )}
                </label>
              ))}
            </div>
            {enabledWrites.length > 0 && !rules.allow_write && (
              <p className="muted small">Actions that make changes stay blocked until you allow changes under Who can use it.</p>
            )}
          </Card>
          <Card title="Try an action" actions={<span className="muted small">Runs as you, with the rules above.</span>}>
            <div className="stack">
              <Field label="Action">
                <select value={tryAction} onChange={(e) => setTryAction(e.target.value)}>
                  {conn.actions
                    .filter((a) => conn.enabled_actions.includes(a.name))
                    .map((a) => (
                      <option key={a.name} value={a.name}>
                        {a.title}
                      </option>
                    ))}
                </select>
              </Field>
              <Field label="Arguments (JSON)">
                <textarea className="mono" rows={5} value={tryArgs} onChange={(e) => setTryArgs(e.target.value)} />
              </Field>
              <div>
                <Button onClick={tryIt} disabled={!tryAction || !!busy}>
                  {busy === "try" ? "Running…" : "Run"}
                </Button>
              </div>
              {tryResult && <pre className="result">{tryResult}</pre>}
            </div>
          </Card>
        </div>
        <div className="stack">
          <Card title="Who can use it">
            <div className="stack">
              <label className="checks">
                <input type="checkbox" checked={rules.enabled} onChange={(e) => setRules({ ...rules, enabled: e.target.checked })} />
                Connection is on
              </label>
              <label className="checks">
                <input type="checkbox" checked={rules.allow_write} onChange={(e) => setRules({ ...rules, allow_write: e.target.checked })} />
                Allow actions that make changes
              </label>
              <Field label="Workspaces" hint="Published agents in these workspaces can use it. None ticked means every workspace.">
                <div className="checks">
                  {workspaces.length === 0 && <span className="muted small">No workspaces yet (Users page).</span>}
                  {workspaces.map((w) => (
                    <label key={w}>
                      <input
                        type="checkbox"
                        checked={rules.workspaces.includes(w)}
                        onChange={(e) =>
                          setRules({ ...rules, workspaces: e.target.checked ? [...rules.workspaces, w] : rules.workspaces.filter((x) => x !== w) })
                        }
                      />
                      {w}
                    </label>
                  ))}
                </div>
              </Field>
              <Field label="Draft agents" hint="What agents can do before they're published.">
                <select value={rules.draft_access} onChange={(e) => setRules({ ...rules, draft_access: e.target.value as ConnectionEntry["draft_access"] })}>
                  <option value="read">Read only</option>
                  <option value="full">Same as published agents</option>
                  <option value="none">Nothing</option>
                </select>
              </Field>
              <Field label="Calls per minute" hint="Across all agents. 0 means no limit.">
                <input type="number" min={0} value={rules.rate_limit} onChange={(e) => setRules({ ...rules, rate_limit: Number(e.target.value) })} />
              </Field>
            </div>
          </Card>
          <Card title="Use it from any MCP client">
            <p className="small" style={{ marginTop: 0 }}>
              Builders sign in with their Posterra account. They only see the actions approved here.
            </p>
            <div className="row">
              <code className="secret" style={{ flex: 1 }}>
                {conn.mcp_url}
              </code>
              <Copy text={conn.mcp_url} />
            </div>
          </Card>
          <Card title="Recent calls" className="flush">
            {calls.data && calls.data.length === 0 && <Empty>No calls yet.</Empty>}
            {calls.data && calls.data.length > 0 && <CallTable calls={calls.data} compact />}
          </Card>
          <div>
            <Button variant="danger" onClick={remove} disabled={!!busy}>
              Delete connection
            </Button>
          </div>
        </div>
      </div>
    </>
  );
}

// -------------------------------------------------------------- call table
function CallTable({ calls, compact = false }: { calls: ConnectorCallEntry[]; compact?: boolean }) {
  const tone = { ok: "ok", failed: "bad", denied: "warn" } as const;
  const via = { flow: "Studio", mcp: "MCP", console: "Console" };
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>When</th>
            {!compact && <th>Connection</th>}
            <th>Action</th>
            <th>Who</th>
            <th>Result</th>
            {!compact && <th className="num">Time</th>}
          </tr>
        </thead>
        <tbody>
          {calls.map((c) => (
            <tr key={c.id} title={c.trace_id ? `Trace ${c.trace_id}` : undefined}>
              <td className="muted small">{when(c.at)}</td>
              {!compact && <td>{c.connection}</td>}
              <td>
                {c.action} {c.write && <Badge tone="warn">change</Badge>}
              </td>
              <td className="small">
                {c.agent || c.caller}
                <span className="muted"> · {via[c.via]}</span>
              </td>
              <td>
                <Badge tone={tone[c.outcome]}>{c.outcome}</Badge>
                {c.error && <div className="muted small">{c.error}</div>}
              </td>
              {!compact && <td className="num small">{c.duration_ms} ms</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Calls() {
  const [outcome, setOutcome] = useState("");
  const { data, error, reload } = useLoad(() => api.get<ConnectorCallEntry[]>(`/api/connector-calls?limit=300${outcome ? `&outcome=${outcome}` : ""}`), [outcome], 15000);
  return (
    <>
      <Alert>{error}</Alert>
      <div className="row spread" style={{ marginBottom: 12 }}>
        <div className="tabs" style={{ margin: 0 }}>
          {[
            ["", "All"],
            ["ok", "Worked"],
            ["failed", "Failed"],
            ["denied", "Blocked"],
          ].map(([id, label]) => (
            <button key={id} className={`tab ${outcome === id ? "active" : ""}`} onClick={() => setOutcome(id)}>
              {label}
            </button>
          ))}
        </div>
        <Button onClick={reload}>Refresh</Button>
      </div>
      <Card className="flush">
        {data && data.length === 0 && <Empty>No calls yet. They appear here when agents use a connection.</Empty>}
        {data && data.length > 0 && <CallTable calls={data} />}
      </Card>
    </>
  );
}

// ---------------------------------------------------------- Entra sign-in
function EntraSignIn({ connections }: { connections: ConnectionEntry[] }) {
  const status = useLoad(() => api.get<EntraStatus>("/api/identity/entra"));
  const graphConns = connections.filter((c) => c.type === "microsoft-graph");
  const [form, setForm] = useState({ enabled: true, tenant_id: "", client_id: "", client_secret: "", from_connection: "", display_name: "Microsoft Entra ID" });
  const [maps, setMaps] = useState<{ entra_group_id: string; posterra_group: string }[]>([]);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const s = status.data;
    if (!s?.configured) return;
    setForm((f) => ({ ...f, enabled: !!s.enabled, tenant_id: s.tenant_id ?? "", client_id: s.client_id ?? "", display_name: s.display_name || f.display_name }));
    setMaps(s.group_mappings ?? []);
  }, [status.data]);

  const save = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const s = await api.put<EntraStatus>("/api/identity/entra", { ...form, group_mappings: maps.filter((m) => m.entra_group_id.trim()) });
      setMessage({ tone: "ok", text: s.enabled ? "Saved. The sign-in page now offers Microsoft Entra ID." : "Saved. Entra ID sign-in is off." });
      setForm((f) => ({ ...f, client_secret: "" }));
      status.reload();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const reuse = !!form.from_connection;
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(280px, 2fr)", alignItems: "start" }}>
      <div className="stack">
        <Alert>{status.error}</Alert>
        {message && <Alert tone={message.tone}>{message.text}</Alert>}
        <Card
          title="Sign in with Microsoft Entra ID"
          actions={status.data && <Badge tone={status.data.configured && status.data.enabled ? "ok" : "muted"}>{status.data.configured ? (status.data.enabled ? "On" : "Off") : "Not set up"}</Badge>}
        >
          <div className="stack">
            <p className="small" style={{ margin: 0 }}>
              People sign in to Posterra with their work account. Posterra accounts keep working for break-glass access. Entra ID groups decide each person's Posterra role.
            </p>
            <label className="checks">
              <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
              Offer Entra ID on the sign-in page
            </label>
            {graphConns.length > 0 && (
              <Field label="App registration" hint="One app registration can serve both sign-in and the Entra ID connection.">
                <select value={form.from_connection} onChange={(e) => setForm({ ...form, from_connection: e.target.value })}>
                  <option value="">Enter the details below</option>
                  {graphConns.map((c) => (
                    <option key={c.id} value={c.id}>
                      Same as the {c.name} connection
                    </option>
                  ))}
                </select>
              </Field>
            )}
            {!reuse && (
              <div className="form-grid">
                <Field label="Directory (tenant) ID">
                  <input value={form.tenant_id} onChange={(e) => setForm({ ...form, tenant_id: e.target.value })} />
                </Field>
                <Field label="Application (client) ID">
                  <input value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })} />
                </Field>
                <div className="full">
                  <Field label="Client secret" hint={status.data?.configured ? "Saved in Keycloak. Leave empty to keep it." : undefined}>
                    <input type="password" autoComplete="off" value={form.client_secret} onChange={(e) => setForm({ ...form, client_secret: e.target.value })} />
                  </Field>
                </div>
              </div>
            )}
            <Field label="Button text">
              <input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} />
            </Field>
          </div>
        </Card>
        <Card title="Map Entra ID groups to Posterra roles" actions={<Button onClick={() => setMaps([...maps, { entra_group_id: "", posterra_group: "posterra-builders" }])}>Add a group</Button>}>
          {maps.length === 0 && <Empty>No groups mapped. People can sign in but get no Posterra role until you map their groups.</Empty>}
          <div className="stack">
            {maps.map((m, i) => (
              <div key={i} className="row">
                <input
                  style={{ flex: 2 }}
                  placeholder="Entra ID group object ID"
                  value={m.entra_group_id}
                  onChange={(e) => setMaps(maps.map((x, j) => (j === i ? { ...x, entra_group_id: e.target.value } : x)))}
                />
                <select style={{ flex: 1 }} value={m.posterra_group} onChange={(e) => setMaps(maps.map((x, j) => (j === i ? { ...x, posterra_group: e.target.value } : x)))}>
                  {POSTERRA_GROUPS.map((g) => (
                    <option key={g} value={g}>
                      {g}
                    </option>
                  ))}
                </select>
                <Button variant="ghost" onClick={() => setMaps(maps.filter((_, j) => j !== i))}>
                  Remove
                </Button>
              </div>
            ))}
          </div>
        </Card>
        <div>
          <Button variant="primary" onClick={save} disabled={busy}>
            {busy ? "Saving…" : "Save"}
          </Button>
        </div>
      </div>
      <div className="stack">
        <Card title="In the Entra admin center">
          <ol className="small steps">
            <li>App registrations, New registration. Single tenant.</li>
            <li>
              Add this Web redirect URI:
              <div className="row" style={{ marginTop: 6 }}>
                <code className="secret" style={{ flex: 1 }}>
                  {status.data?.redirect_uri ?? "…"}
                </code>
                {status.data && <Copy text={status.data.redirect_uri} />}
              </div>
            </li>
            <li>Certificates and secrets: create a client secret.</li>
            <li>Token configuration: add the groups claim (security groups, as group IDs).</li>
            <li>API permissions: openid, profile and email (delegated), with admin consent.</li>
            <li>For the Entra ID connection on the same app, also add the Graph application permissions it needs (User.Read.All, GroupMember.Read.All).</li>
          </ol>
        </Card>
      </div>
    </div>
  );
}

// -------------------------------------------------------------------- page
export default function Connections() {
  const [tab, setTab] = useState<Tab>("connections");
  const types = useLoad(() => api.get<ConnectorType[]>("/api/connectors"));
  const conns = useLoad(() => api.get<ConnectionEntry[]>("/api/connections"), [], 30000);
  const users = useLoad(() => api.get<{ workspaces: string[] }>("/api/users"));
  const [adding, setAdding] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const byType = useMemo(() => Object.fromEntries((types.data ?? []).map((t) => [t.type, t])), [types.data]);
  const open = conns.data?.find((c) => c.id === openId) ?? null;

  if (open && byType[open.type]) {
    return (
      <ConnectionDetail
        key={open.id}
        conn={open}
        connector={byType[open.type]}
        workspaces={users.data?.workspaces ?? []}
        onBack={() => setOpenId(null)}
        onChanged={(c) => {
          if (!c) setOpenId(null);
          conns.reload();
        }}
      />
    );
  }

  return (
    <>
      <PageHeader
        title="Connections"
        lead="Connect Posterra to your business systems once. Builders use the actions you approve as tools in Studio, and any MCP client can use them too. Every call is checked and recorded."
        actions={
          <>
            <a href="/docs#entra">Microsoft Entra ID setup guide</a>
            <Button variant="primary" onClick={() => setAdding(true)} disabled={!types.data}>
              Add a connection
            </Button>
          </>
        }
      />
      <Alert>{types.error || conns.error}</Alert>
      <div className="tabs">
        {(
          [
            ["connections", "Connections"],
            ["calls", "Calls"],
            ["entra", "Entra ID sign-in"],
          ] as [Tab, string][]
        ).map(([id, label]) => (
          <button key={id} className={`tab ${tab === id ? "active" : ""}`} aria-pressed={tab === id} onClick={() => setTab(id)}>
            {label}
          </button>
        ))}
      </div>
      {tab === "connections" && (
        <>
          {conns.data && conns.data.length === 0 && (
            <Card title="Start with a system your agents need">
              <div className="connector-tiles">
                {(types.data ?? []).map((t) => (
                  <button key={t.type} className="connector-tile" onClick={() => setAdding(true)}>
                    <strong>{t.name}</strong>
                    <span className="muted small">{t.description}</span>
                  </button>
                ))}
              </div>
            </Card>
          )}
          <div className="connection-cards">
            {conns.data?.map((c) => {
              const st = STATUS[c.status] ?? STATUS.untested;
              return (
                <button key={c.id} className="card connection-card" onClick={() => setOpenId(c.id)}>
                  <div className="row spread">
                    <strong>{c.name}</strong>
                    <Badge tone={c.enabled ? st.tone : "muted"}>{c.enabled ? st.label : "Off"}</Badge>
                  </div>
                  <span className="muted small">{c.connector}</span>
                  <div className="row small" style={{ flexWrap: "wrap", gap: 6 }}>
                    <Badge tone="info">
                      {c.enabled_actions.length} of {c.actions.length} actions
                    </Badge>
                    <Badge tone={c.allow_write ? "warn" : "muted"}>{c.allow_write ? "Changes allowed" : "Read only"}</Badge>
                    <Badge tone="muted">{c.workspaces.length ? c.workspaces.join(", ") : "All workspaces"}</Badge>
                  </div>
                  <span className="muted small">{c.calls_24h ?? 0} calls in the last 24 hours</span>
                </button>
              );
            })}
          </div>
        </>
      )}
      {tab === "calls" && <Calls />}
      {tab === "entra" && <EntraSignIn connections={conns.data ?? []} />}
      {adding && types.data && (
        <AddConnection
          types={types.data}
          onClose={() => setAdding(false)}
          onCreated={(c) => {
            setAdding(false);
            conns.reload();
            setOpenId(c.id);
          }}
        />
      )}
    </>
  );
}
