// Policies: Rego policies checked by the gateway before every model call and
// by the Connector Hub before every action (Studio agents, MCP clients), and
// by coding agents before they run a command or write a file (/api/ide/actions/check).
// Write one, try it on a sample, replay it on past calls, then publish it to
// monitor (log only) or enforce.
import { useEffect, useState } from "react";
import { api, type PoliciesOverview, type PolicyFull, type PolicyMode, type PolicyPoint, type PolicyReplay, type PolicyTry } from "../api";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, useLoad, when } from "../ui";
import { BarChart, BarList, SERIES, STATUS } from "../charts";

const STARTER_GUARDRAILS = ["block-secrets", "no-personal-data-to-cloud", "block-jailbreaks"];

const MODE_LABEL: Record<PolicyMode, string> = { draft: "Draft", monitor: "Monitoring", enforce: "Enforcing", off: "Off" };
const MODE_TONE: Record<PolicyMode, "ok" | "warn" | "info" | "muted"> = { draft: "muted", monitor: "info", enforce: "ok", off: "muted" };

const POINTS = ["gateway", "connector", "ide"] as const;
const POINT_LABEL: Record<PolicyPoint, string> = { gateway: "Model calls", connector: "Connector actions", ide: "Coding agent actions" };
const POINT_HINT: Record<PolicyPoint, string> = {
  gateway: "Every chat call through the gateway, from people, apps and agents.",
  connector: "Every Connector Hub action, from Studio agents, MCP clients and the console.",
  ide: "Commands, file writes, MCP tools and web fetches that coding agents ask Posterra about before they run them.",
};

function pointsText(points: PolicyPoint[]) {
  return POINTS
    .filter((x) => points.includes(x))
    .map((x) => POINT_LABEL[x])
    .join(" and ");
}

function weekText(w: Record<string, number> | undefined) {
  if (!w) return "";
  const parts = [
    w.deny && `${w.deny} blocked`,
    w.redact && `${w.redact} redacted`,
    w.would_deny && `${w.would_deny} would block`,
    w.would_redact && `${w.would_redact} would redact`,
  ].filter(Boolean);
  return parts.join(", ");
}

/** The Policies page. */
export default function Policies() {
  const data = useLoad(() => api.get<PoliciesOverview>("/api/policies"), [], 30000);
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState<string | null>(null);
  const [mode, setMode] = useState<"all" | PolicyMode>("all");
  const d = data.data;
  const shownPolicies = d?.policies.filter((policy) => mode === "all" || policy.mode === mode) ?? [];

  if (open && d) {
    return (
      <Editor
        id={open}
        overview={d}
        onBack={() => {
          setOpen(null);
          data.reload();
        }}
      />
    );
  }

  return (
    <div className="stack">
      <PageHeader
        title="Policies"
        lead="Review and test rules that monitor, block, or redact model calls, connector actions and coding agent actions."
        actions={
          <Button variant="primary" onClick={() => setCreating("")} disabled={!d}>
            New policy
          </Button>
        }
      />
      <Alert>{data.error}</Alert>
      {data.loading && <p className="muted" role="status">Loading policies…</p>}
      {d?.engine === "rego-cpp" && (
        <Alert tone="info">Policies run in-process here (development). In a cluster they run on the Open Policy Agent sidecar.</Alert>
      )}

      {d && (
        <Card title="Start with a guardrail">
          <p>Choose a template, try it on example text, then publish it to monitor before enforcing.</p>
          <div className="row">
            {d.templates.filter((template) => STARTER_GUARDRAILS.includes(template.id)).map((template) => (
              <Button key={template.id} onClick={() => setCreating(template.id)}>{template.name}</Button>
            ))}
          </div>
        </Card>
      )}

      {d && d.policies.length > 0 && (
        <div className="dash dash-2-1">
          <Card title="Decisions per day" actions={<span className="muted small">last 14 days</span>}>
            <BarChart
              label="Policy decisions per day: blocked, redacted, or logged in monitoring"
              height={190}
              x="day"
              xLabel={(v) => new Date(`${v}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" })}
              data={(() => {
                const rows = new Map<string, { day: string; deny: number; redact: number; monitor: number }>();
                const t = new Date();
                for (let i = 13; i >= 0; i--) {
                  const k = new Date(t.getFullYear(), t.getMonth(), t.getDate() - i).toLocaleDateString("en-CA");
                  rows.set(k, { day: k, deny: 0, redact: 0, monitor: 0 });
                }
                for (const x of d.decisions) {
                  const r = rows.get(new Date(x.at).toLocaleDateString("en-CA"));
                  if (r) r[x.mode === "monitor" ? "monitor" : x.action]++;
                }
                return [...rows.values()];
              })()}
              series={[
                { key: "deny", label: "Blocked", color: STATUS.bad },
                { key: "redact", label: "Redacted", color: SERIES[0] },
                { key: "monitor", label: "Logged in monitoring", color: SERIES[1] },
              ]}
            />
          </Card>
          <Card title="Last 7 days by policy">
            <BarList
              label="Calls each policy acted on in the last 7 days"
              format={(n) => n.toLocaleString()}
              items={[...d.policies]
                .map((p) => ({ key: p.id, label: p.name, sub: MODE_LABEL[p.mode], value: Object.values(p.last_7_days ?? {}).reduce((a, b) => a + b, 0) }))
                .sort((a, b) => b.value - a.value)
                .slice(0, 6)}
            />
          </Card>
        </div>
      )}

      {d && (
        <Card
          className="flush"
          title="Policies"
          actions={d.policies.length > 0 && (
            <select aria-label="Policy status" value={mode} onChange={(e) => setMode(e.target.value as typeof mode)}>
              <option value="all">All statuses</option>
              {Object.entries(MODE_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          )}
        >
          {d.policies.length === 0 ? (
            <Empty>
              No policies yet. Start from a template: block secrets, keep personal data away from cloud models, block jailbreak attempts, limit models per
              workspace, or let MCP clients only read.
            </Empty>
          ) : shownPolicies.length === 0 ? (
            <Empty>No policies match this status.</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Policy</th>
                    <th>Applies to</th>
                    <th>Status</th>
                    <th>Last 7 days</th>
                    <th>Last replay</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {shownPolicies.map((p) => (
                    <tr key={p.id}>
                      <td>
                        <strong>{p.name}</strong>
                        <div className="muted small">{p.description}</div>
                      </td>
                      <td className="small">{pointsText(p.version > 0 ? p.points : p.draft_points)}</td>
                      <td>
                        <Badge tone={MODE_TONE[p.mode]}>{MODE_LABEL[p.mode]}</Badge>
                        {p.version > 0 && <span className="muted small"> v{p.version}</span>}
                        {p.unpublished_changes && p.version > 0 && <div className="muted small">Unpublished changes</div>}
                      </td>
                      <td className="small">{weekText(p.last_7_days) || <span className="muted">Nothing</span>}</td>
                      <td className="small">
                        <ReplayLine r={p.last_replay} stale={p.replay_stale} />
                      </td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => setOpen(p.id)}>
                          View policy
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

      {d && d.decisions.length > 0 && (
        <Card className="flush" title="Recent decisions">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Policy</th>
                  <th>What</th>
                  <th>Who</th>
                  <th>Model or action</th>
                </tr>
              </thead>
              <tbody>
                {d.decisions.map((x, i) => (
                  <tr key={i}>
                    <td className="small">{when(x.at)}</td>
                    <td>{d.policies.find((p) => p.id === x.policy_id)?.name ?? x.policy_id}</td>
                    <td>
                      <Badge tone={x.mode === "monitor" ? "info" : x.action === "deny" ? "bad" : "warn"}>
                        {x.mode === "monitor" ? `would ${x.action === "deny" ? "block" : "redact"}` : x.action === "deny" ? "blocked" : "redacted"}
                      </Badge>{" "}
                      <span className="small">{x.reasons.join(", ")}</span>
                    </td>
                    <td className="small">{[x.workspace, x.user || x.key, x.agent].filter(Boolean).join(" / ")}</td>
                    <td className="small mono">{x.point === "gateway" ? x.model : x.target}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {creating !== null && d && (
        <NewPolicy
          templates={d.templates}
          initialTemplate={creating}
          onClose={() => setCreating(null)}
          onDone={(id) => {
            setCreating(null);
            setOpen(id);
          }}
        />
      )}
    </div>
  );
}

function ReplayLine({ r, stale }: { r: PolicyReplay; stale: boolean }) {
  if (!r.status) return <span className="muted">Not replayed</span>;
  if (r.status === "running") return <Badge tone="info">Replaying…</Badge>;
  if (r.status === "failed") return <Badge tone="bad">Replay failed</Badge>;
  return (
    <span>
      {r.denied ?? 0} blocked, {r.redacted ?? 0} redacted of {r.evaluated ?? 0} calls ({r.days} days)
      {stale && <div className="muted">For an earlier version</div>}
    </span>
  );
}

function NewPolicy({ templates, initialTemplate, onClose, onDone }: {
  templates: PoliciesOverview["templates"];
  initialTemplate: string;
  onClose: () => void;
  onDone: (id: string) => void;
}) {
  const [template, setTemplate] = useState(initialTemplate || templates[0]?.id || "blank");
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const tpl = templates.find((t) => t.id === template);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const p = await api.post<PolicyFull>("/api/policies", { name: name || tpl?.name || "Policy", template });
      onDone(p.id);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="New policy"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy} onClick={save}>
            {busy ? "Creating…" : "Create draft"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <Field label="Start from" hint={tpl?.description}>
        <select value={template} onChange={(e) => setTemplate(e.target.value)} aria-label="Template">
          {templates.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Name">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder={tpl?.name} />
      </Field>
      <p className="muted small">
        {tpl && `Applies to ${pointsText(tpl.points).toLowerCase()}. `}It starts as a draft. Nothing is checked until you publish it.
      </p>
    </Modal>
  );
}

function Editor({ id, overview, onBack }: { id: string; overview: PoliciesOverview; onBack: () => void }) {
  const data = useLoad(() => api.get<PolicyFull>(`/api/policies/${id}`), [id]);
  const p = data.data;
  const [draft, setDraft] = useState<string | null>(null);
  const [points, setPoints] = useState<PolicyPoint[] | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [busy, setBusy] = useState("");
  const [days, setDays] = useState(30);
  const [withoutReplay, setWithoutReplay] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const text = draft ?? p?.draft ?? "";
  const pts = points ?? p?.draft_points ?? ["gateway"];
  const pointsDirty = p != null && points != null && [...points].sort().join() !== [...p.draft_points].sort().join();
  const dirty = p != null && ((draft != null && draft !== p.draft) || pointsDirty);
  const running = p?.last_replay.status === "running";

  // Follow a replay while it runs.
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => data.reload(), 2000);
    return () => window.clearInterval(t);
  }, [running]); // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (key: string, fn: () => Promise<unknown>, ok?: string, onSuccess?: () => void) => {
    setBusy(key);
    setMessage(null);
    try {
      await fn();
      if (onSuccess) {
        onSuccess();
        return;
      }
      if (ok) setMessage({ tone: "ok", text: ok });
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    } finally {
      setBusy("");
    }
    data.reload();
  };
  const save = () =>
    act(
      "save",
      async () => {
        await api.put(`/api/policies/${id}`, { draft: text, draft_points: pts });
        setDraft(null);
        setPoints(null);
      },
      "Draft saved.",
    );
  const replayFresh = p?.last_replay.status === "done" && !p.replay_stale && !dirty;

  return (
    <div className="stack">
      <PageHeader
        title={p?.name ?? "Policy"}
        lead={p?.description}
        actions={
          <>
            <Button onClick={onBack}>Back to policies</Button>
          </>
        }
      />
      <Alert>{data.error}</Alert>
      {data.loading && <p className="muted" role="status">Loading policy…</p>}
      {message && !confirmDelete && <Alert tone={message.tone}>{message.text}</Alert>}

      {p && (
        <Card
          title="Status"
          actions={
            p.version > 0 && (
              <span className="row" style={{ gap: 6 }}>
                {(["monitor", "enforce", "off"] as const).map((m) => (
                  <Button
                    key={m}
                    variant={p.mode === m ? "primary" : "secondary"}
                    disabled={busy !== "" || p.mode === m}
                    onClick={() => act("mode", () => api.post(`/api/policies/${id}/mode`, { mode: m }), `Now ${MODE_LABEL[m].toLowerCase()}.`)}
                  >
                    {m === "monitor" ? "Monitor" : m === "enforce" ? "Enforce" : "Turn off"}
                  </Button>
                ))}
              </span>
            )
          }
        >
          <div className="row" style={{ gap: 12, flexWrap: "wrap" }}>
            <Badge tone={MODE_TONE[p.mode]}>{MODE_LABEL[p.mode]}</Badge>
            <span className="small">
              {p.version > 0
                ? `Version ${p.version}, published ${when(p.published_at)} by ${p.published_by}. Checks ${pointsText(p.points).toLowerCase()}.`
                : "Never published."}
              {p.unpublished_changes && p.version > 0 && " The draft below has changes that aren't live yet."}
            </span>
          </div>
          <p className="muted small">Monitoring logs what this policy would do. Enforcement can block model calls, connector actions and coding agent actions, and can redact model calls.</p>
        </Card>
      )}

      {p && (
        <Card
          title="Policy (Rego)"
          actions={
            <Button disabled={!dirty || busy !== ""} onClick={save}>
              {busy === "save" ? "Saving…" : "Save draft"}
            </Button>
          }
        >
          <fieldset className="checks small" style={{ border: 0, padding: 0, margin: "0 0 10px", gap: 16 }}>
            <legend className="small" style={{ fontWeight: 600, marginBottom: 4 }}>
              Applies to
            </legend>
            {POINTS.map((x) => (
              <label key={x} title={POINT_HINT[x]}>
                <input
                  type="checkbox"
                  checked={pts.includes(x)}
                  disabled={pts.length === 1 && pts.includes(x)}
                  onChange={(e) => setPoints(e.target.checked ? [...pts, x] : pts.filter((y) => y !== x))}
                />{" "}
                {POINT_LABEL[x]}
              </label>
            ))}
          </fieldset>
          <div className="mono small muted">package posterra.policies.{id.replace(/[^a-z0-9_]/g, "_")} · import rego.v1</div>
          <textarea
            className="mono"
            value={text}
            onChange={(e) => setDraft(e.target.value)}
            spellCheck={false}
            rows={Math.min(30, Math.max(10, text.split("\n").length + 2))}
            style={{ width: "100%", fontSize: 13, marginTop: 8 }}
            aria-label="Policy source"
          />
          <p className="muted small">
            Define <code>deny contains reason if {"{ … }"}</code> to block a call, and <code>redact contains "EMAIL_ADDRESS" if {"{ … }"}</code> to replace
            detected types (model calls only). The input has <code>point</code>, the caller, the text, and <code>detections</code> (counts of personal data,
            secrets and a jailbreak score). Model calls add the model and where it runs (<code>model_location</code>). Connector actions add{" "}
            <code>connection</code>, <code>connector</code>, <code>action</code>, <code>access</code> (read or write), <code>via</code> (flow, mcp or console)
            and <code>agent_stage</code>, and the text is the action&apos;s arguments. Coding agent actions add <code>kind</code> (command, read, write,
            mcp, fetch or browser), <code>command</code>, <code>path</code>, <code>outside_workspace</code>, <code>tool</code> (server/tool),{" "}
            <code>url</code> and <code>client</code>.
          </p>
        </Card>
      )}

      {p && (
        <TryIt
          id={id}
          draft={text}
          example={overview.input_example}
          connectorExample={overview.connector_example}
          ideExample={overview.ide_example ?? {}}
          initial={pts[0]}
        />
      )}

      {p && (
        <Card
          title="Replay on past calls"
          actions={
            <span className="row" style={{ gap: 6 }}>
              <select value={days} onChange={(e) => setDays(Number(e.target.value))} style={{ width: "auto" }} aria-label="Days to replay">
                {[1, 7, 30].map((n) => (
                  <option key={n} value={n}>
                    Last {n} {n === 1 ? "day" : "days"}
                  </option>
                ))}
              </select>
              <Button disabled={dirty || running || busy !== ""} onClick={() => act("replay", () => api.post(`/api/policies/${id}/replay`, { days }))}>
                {running ? "Replaying…" : "Replay"}
              </Button>
            </span>
          }
        >
          {dirty && <Alert tone="info">Save the draft to replay it.</Alert>}
          <ReplayResult r={p.last_replay} stale={p.replay_stale} />
        </Card>
      )}

      {p && (
        <Card title="Publish">
          <p className="small">
            {replayFresh
              ? "This draft was replayed. Publish it to monitor first, or enforce it straight away."
              : "Replay this draft on past calls before publishing it, so you know what it will do."}
          </p>
          {!replayFresh && (
            <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
              <input type="checkbox" checked={withoutReplay} onChange={(e) => setWithoutReplay(e.target.checked)} />
              Publish without a replay (recorded in the audit log)
            </label>
          )}
          <div className="row" style={{ gap: 8, marginTop: 10 }}>
            {(["monitor", "enforce"] as const).map((m) => (
              <Button
                key={m}
                variant={m === "enforce" ? "primary" : "secondary"}
                disabled={dirty || busy !== "" || (!replayFresh && !withoutReplay)}
                onClick={() =>
                  act(
                    "publish",
                    () => api.post(`/api/policies/${id}/publish`, { mode: m, without_replay: !replayFresh && withoutReplay }),
                    m === "monitor" ? "Published. It logs what it would do." : "Published and enforcing.",
                  )
                }
              >
                {m === "monitor" ? "Publish to monitor" : "Publish and enforce"}
              </Button>
            ))}
            <span style={{ flex: 1 }} />
            <Button variant="ghost" disabled={!!busy} onClick={() => { setMessage(null); setConfirmDelete(true); }}>
              Delete policy…
            </Button>
          </div>
        </Card>
      )}
      {confirmDelete && p && (
        <Modal
          title="Delete policy?"
          onClose={() => { if (!busy) setConfirmDelete(false); }}
          footer={
            <>
              <Button disabled={!!busy} onClick={() => setConfirmDelete(false)}>Cancel</Button>
              <Button variant="danger" disabled={!!busy} onClick={() => act("delete", () => api.del(`/api/policies/${id}`), undefined, onBack)}>
                {busy === "delete" ? "Deleting…" : "Delete policy"}
              </Button>
            </>
          }
        >
          {message && <Alert tone={message.tone}>{message.text}</Alert>}
          <p>Delete {p.name} and its draft?</p>
          {(p.mode === "monitor" || p.mode === "enforce") && <p>This will also stop the published policy.</p>}
        </Modal>
      )}
    </div>
  );
}

const CONNECTOR_FIELDS = ["connection", "action", "access", "via", "agent_stage"] as const;
const IDE_FIELDS = ["kind", "command", "path", "tool", "url", "client", "workspace"] as const;
const IDE_KIND_LABEL: Record<string, string> = {
  command: "Run a command",
  write: "Write a file",
  read: "Read a file",
  mcp: "Call an MCP tool",
  fetch: "Fetch a web page",
  browser: "Open a browser",
};

// What a coding agent's action is about: the text that detections and policies see.
function ideText(v: Record<string, string>) {
  if (v.kind === "command") return v.command;
  if (v.kind === "mcp") return v.tool;
  if (v.kind === "fetch" || v.kind === "browser") return v.url;
  return v.path;
}

function TryIt({
  id,
  draft,
  example,
  connectorExample,
  ideExample,
  initial,
}: {
  id: string;
  draft: string;
  example: Record<string, unknown>;
  connectorExample: Record<string, unknown>;
  ideExample: Record<string, unknown>;
  initial: PolicyPoint;
}) {
  const [point, setPoint] = useState<PolicyPoint>(initial);
  const [model, setModelInput] = useState<Record<string, string>>({
    text: String(example.text ?? ""),
    model_location: String(example.model_location ?? "cloud"),
    workspace: String(example.workspace ?? ""),
    model: String(example.model ?? ""),
  });
  const [conn, setConnInput] = useState<Record<string, string>>(
    Object.fromEntries(["text", "workspace", "connector", ...CONNECTOR_FIELDS].map((k) => [k, String(connectorExample[k] ?? "")])),
  );
  const [ideIn, setIdeInput] = useState<Record<string, string>>({
    ...Object.fromEntries(IDE_FIELDS.map((k) => [k, String(ideExample[k] ?? "")])),
    kind: String(ideExample.kind ?? "command"),
    outside_workspace: ideExample.outside_workspace ? "true" : "",
  });
  const v = point === "gateway" ? model : point === "ide" ? ideIn : conn;
  const set = (k: string, value: string) =>
    point === "gateway"
      ? setModelInput({ ...model, [k]: value })
      : point === "ide"
        ? setIdeInput({ ...ideIn, [k]: value })
        : setConnInput({ ...conn, [k]: value });
  const [result, setResult] = useState<PolicyTry | null>(null);
  const [error, setError] = useState("");
  const run = async () => {
    setError("");
    try {
      const input = point === "ide" ? { ...v, text: ideText(v), outside_workspace: v.outside_workspace === "true", point } : { ...v, point };
      setResult(await api.post<PolicyTry>(`/api/policies/${id}/try`, { draft, input }));
    } catch (e) {
      setError((e as Error).message);
      setResult(null);
    }
  };
  const det = result?.input.detections;
  const found = det ? [...Object.entries(det.pii), ...Object.entries(det.secrets)].map(([k, n]) => `${k} ×${n}`) : [];
  return (
    <Card
      title="Try it"
      actions={
        <span className="row" style={{ gap: 6 }}>
          <select
            value={point}
            onChange={(e) => {
              setPoint(e.target.value as PolicyPoint);
              setResult(null);
            }}
            style={{ width: "auto" }}
            aria-label="What to try"
          >
            <option value="gateway">A model call</option>
            <option value="connector">A connector action</option>
            <option value="ide">A coding agent action</option>
          </select>
          <Button onClick={run}>Run</Button>
        </span>
      }
    >
      <Alert>{error}</Alert>
      {point === "ide" ? (
        <div className="form-grid">
          <Field label="The agent wants to">
            <select value={v.kind} onChange={(e) => set("kind", e.target.value)}>
              {Object.entries(IDE_KIND_LABEL).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </Field>
          {v.kind === "command" ? (
            <Field label="Command">
              <input className="mono" value={v.command} onChange={(e) => set("command", e.target.value)} />
            </Field>
          ) : v.kind === "mcp" ? (
            <Field label="Tool (server/tool)">
              <input className="mono" value={v.tool} onChange={(e) => set("tool", e.target.value)} />
            </Field>
          ) : v.kind === "fetch" || v.kind === "browser" ? (
            <Field label="Address">
              <input className="mono" value={v.url} onChange={(e) => set("url", e.target.value)} />
            </Field>
          ) : (
            <Field label="File">
              <input className="mono" value={v.path} onChange={(e) => set("path", e.target.value)} />
            </Field>
          )}
          {(v.kind === "write" || v.kind === "read") && (
            <Field label="Where">
              <select value={v.outside_workspace} onChange={(e) => set("outside_workspace", e.target.value)}>
                <option value="">Inside the workspace</option>
                <option value="true">Outside the workspace</option>
              </select>
            </Field>
          )}
          <Field label="Workspace (folder or repository)">
            <input value={v.workspace} onChange={(e) => set("workspace", e.target.value)} />
          </Field>
          <Field label="Client">
            <input value={v.client} onChange={(e) => set("client", e.target.value)} />
          </Field>
        </div>
      ) : (
        <Field label={point === "gateway" ? "Prompt" : "Arguments (JSON)"}>
          <textarea
            value={v.text}
            onChange={(e) => set("text", e.target.value)}
            rows={3}
            style={{ width: "100%" }}
            className={point === "gateway" ? undefined : "mono"}
          />
        </Field>
      )}
      {point === "ide" ? null : point === "gateway" ? (
        <div className="form-grid">
          <Field label="Model alias">
            <input value={v.model} onChange={(e) => set("model", e.target.value)} />
          </Field>
          <Field label="Runs on">
            <select value={v.model_location} onChange={(e) => set("model_location", e.target.value)}>
              <option value="cloud">A cloud model</option>
              <option value="local">A local model</option>
            </select>
          </Field>
          <Field label="Workspace">
            <input value={v.workspace} onChange={(e) => set("workspace", e.target.value)} />
          </Field>
        </div>
      ) : (
        <div className="form-grid">
          <Field label="Connection">
            <input value={v.connection} onChange={(e) => set("connection", e.target.value)} />
          </Field>
          <Field label="Connector type">
            <input value={v.connector} onChange={(e) => set("connector", e.target.value)} />
          </Field>
          <Field label="Action">
            <input value={v.action} onChange={(e) => set("action", e.target.value)} />
          </Field>
          <Field label="Access">
            <select value={v.access} onChange={(e) => set("access", e.target.value)}>
              <option value="read">Read</option>
              <option value="write">Write (changes data)</option>
            </select>
          </Field>
          <Field label="Called by">
            <select value={v.via} onChange={(e) => set("via", e.target.value)}>
              <option value="flow">A Studio agent</option>
              <option value="mcp">An MCP client</option>
              <option value="console">The console</option>
            </select>
          </Field>
          {v.via === "flow" && (
            <Field label="Agent">
              <select value={v.agent_stage} onChange={(e) => set("agent_stage", e.target.value)}>
                <option value="published">Published</option>
                <option value="draft">Draft</option>
              </select>
            </Field>
          )}
          <Field label="Workspace">
            <input value={v.workspace} onChange={(e) => set("workspace", e.target.value)} />
          </Field>
        </div>
      )}
      {result && (
        <div className="stack" style={{ gap: 6, marginTop: 8 }}>
          <div>
            {result.deny.length > 0 ? (
              <Badge tone="bad">Blocked: {result.deny.join("; ")}</Badge>
            ) : result.redact.length > 0 ? (
              <Badge tone="warn">Redacts {result.redact.join(", ")}</Badge>
            ) : (
              <Badge tone="ok">Allowed</Badge>
            )}
          </div>
          <div className="small muted">
            Found: {found.length ? found.join(", ") : "no personal data or secrets"}
            {det && det.jailbreak.score > 0 && ` · jailbreak score ${det.jailbreak.score} (${det.jailbreak.signals.join(", ")})`}
          </div>
          {result.redacted_text && (
            <pre className="mono small" style={{ whiteSpace: "pre-wrap" }}>
              {result.redacted_text}
            </pre>
          )}
        </div>
      )}
    </Card>
  );
}

function ReplayResult({ r, stale }: { r: PolicyReplay; stale: boolean }) {
  if (!r.status)
    return (
      <Empty>
        Not replayed yet. A replay runs this draft on past model calls (from the legal record), connector actions (from the Connector Hub&apos;s call log)
        and coding agent actions, and shows what it would have blocked or redacted. Nothing is changed.
      </Empty>
    );
  if (r.status === "running") return <p className="small">Replaying the last {r.days} days…</p>;
  if (r.status === "failed") return <Alert>{`Replay failed: ${r.message ?? ""}`}</Alert>;
  return (
    <div className="stack" style={{ gap: 10 }}>
      {stale && <Alert tone="info">This replay was for an earlier version of the draft or where it applies. Replay again.</Alert>}
      <div className="grid grid-4">
        <div className="kpi">
          <div className="kpi-label">Calls checked</div>
          <div className="kpi-value num">{r.evaluated}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Would block</div>
          <div className="kpi-value num">{r.denied}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Would redact</div>
          <div className="kpi-value num">{r.redacted}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Content purged</div>
          <div className="kpi-value num">{r.purged}</div>
        </div>
      </div>
      <p className="muted small">
        {r.records} calls since {r.from ? new Date(r.from).toLocaleDateString() : "?"}, replayed {when(r.finished_at)} by {r.by}.
        {r.capped && " Only the newest calls up to the replay limit were checked."}
        {r.points?.includes("connector") &&
          " The connector call log keeps no arguments, so checks on text and detections don't fire on past connector actions; checks on who called what do."}
        {r.points?.includes("ide") && " Secrets are removed from coding agent actions before they are kept, so checks on secrets don't fire on past ones."}
      </p>
      {r.reasons?.length || r.entities?.length ? (
        <div className="grid grid-2">
          <div>
            <h3>Why</h3>
            <ul className="small">
              {r.reasons?.map((x) => (
                <li key={x.reason}>
                  {x.reason}: {x.count}
                </li>
              ))}
              {r.entities?.map((x) => (
                <li key={x.entity}>
                  redact {x.entity}: {x.count}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3>Who it would affect</h3>
            <ul className="small">
              {r.by_workspace?.map((x) => (
                <li key={`w-${x.name}`}>
                  Workspace {x.name}: {x.count}
                </li>
              ))}
              {r.by_user?.map((x) => (
                <li key={`u-${x.name}`}>
                  {x.name}: {x.count}
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}
      {r.examples && r.examples.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Call</th>
                <th>When</th>
                <th>Who</th>
                <th>Model or action</th>
                <th>Would</th>
              </tr>
            </thead>
            <tbody>
              {r.examples.slice(0, 50).map((e) => (
                <tr key={`${e.source}-${e.record_id}`}>
                  <td className="mono small">
                    {e.source === "connector" ? `${e.via ?? "action"} #${e.record_id}` : e.source === "ide" ? `action #${e.record_id}` : e.record_id}
                  </td>
                  <td className="small">{when(e.at)}</td>
                  <td className="small">{[e.workspace, e.user || e.key, e.agent].filter(Boolean).join(" / ")}</td>
                  <td className="small mono">{e.source === "gateway" ? e.model : e.target}</td>
                  <td className="small">{e.deny.length ? `block: ${e.deny.join("; ")}` : `redact ${e.redact.join(", ")}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">Compliance officers can hold or export these calls by id in Legal discovery. This page never shows prompt text.</p>
        </div>
      )}
    </div>
  );
}
