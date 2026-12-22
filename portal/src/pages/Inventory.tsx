import Fleet from "./Fleet";
// Agent inventory: every agent in one list (Studio agents, apps holding Posterra
// keys, MCP clients, agents read from Copilot Studio, Agentforce, Databricks and
// ServiceNow, and imported Foundry and other agents), with a risk
// score, an owner who re-attests each quarter, a kill switch, and leaver
// detection from Workday or Entra ID.
import { useMemo, useState } from "react";
import {
  api,
  type AgentPlatform,
  type AgentSource,
  type InventoryAgent,
  type InventoryKind,
  type Telemetry,
  type InventoryOverview,
  type InventorySettings,
  type LeaverCheck,
  type OwnerStatus,
} from "../api";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, useLoad, usd, when } from "../ui";
import { BarList, Donut, OTHER, SERIES, STATUS, money } from "../charts";

const KIND_LABEL: Record<InventoryKind, string> = {
  studio: "Studio agent",
  app: "App with a Posterra key",
  mcp: "MCP client",
  ide: "Coding agent",
  foundry: "Azure AI Foundry",
  "copilot-studio": "Copilot Studio",
  salesforce: "Salesforce Agentforce",
  databricks: "Databricks",
  servicenow: "ServiceNow AI agent",
  bedrock: "Amazon Bedrock",
  vertex: "Google Vertex AI",
  oracle: "Oracle AI agent",
  workday: "Workday agent",
  other: "Imported",
};
const KIND_COUNT: Record<InventoryKind, string> = {
  studio: "Studio",
  app: "apps with keys",
  mcp: "MCP",
  ide: "coding agents",
  foundry: "Foundry",
  "copilot-studio": "Copilot Studio",
  salesforce: "Agentforce",
  databricks: "Databricks",
  servicenow: "ServiceNow",
  bedrock: "Bedrock",
  vertex: "Vertex AI",
  oracle: "Oracle",
  workday: "Workday",
  other: "imported",
};
const TELEMETRY: Record<Telemetry, { label: string; tone: "ok" | "muted" | "warn"; note: string }> = {
  full: { label: "", tone: "ok", note: "" },
  logged: {
    label: "Platform logs",
    tone: "muted",
    note: "Read from the platform's definition, which also keeps call logs there (for example a Databricks inference table). Posterra doesn't see its calls.",
  },
  config: {
    label: "Definition only",
    tone: "warn",
    note: "Read from the platform's definition: who built it, its models, tools, knowledge and who can use it. Posterra doesn't see its calls, so the score uses what it can do, not what it did.",
  },
  import: { label: "Imported", tone: "warn", note: "From an export. The score is only as current as the last import." },
};
const RISK_TONE = { high: "bad", medium: "warn", low: "muted" } as const;
const OWNER_LABEL: Record<OwnerStatus, string> = { active: "", left: "Left", not_found: "Not in HR", unknown: "" };

function StateBadge({ a }: { a: InventoryAgent }) {
  if (a.killed) return <Badge tone="bad">Switched off</Badge>;
  if (a.frozen) return <Badge tone="bad">Frozen</Badge>;
  if (a.status === "retired") return <Badge tone="muted">Retired</Badge>;
  return <Badge tone="ok">Active</Badge>;
}

function Owner({ a }: { a: InventoryAgent }) {
  if (!a.owner) return <Badge tone="warn">No owner</Badge>;
  return (
    <>
      {a.owner} {OWNER_LABEL[a.owner_status] && <Badge tone={a.owner_status === "left" ? "bad" : "warn"}>{OWNER_LABEL[a.owner_status]}</Badge>}
    </>
  );
}

/** The Agent inventory page: Agent fleet by default, or the list with ?view=list. */
export default function Inventory() {
  return new URLSearchParams(window.location.search).get("view") === "list" ? <InventoryList /> : <Fleet />;
}

function InventoryList() {
  const data = useLoad(() => api.get<InventoryOverview>("/api/inventory"), [], 60000);
  const [kind, setKind] = useState<InventoryKind | "">("");
  const [risk, setRisk] = useState("");
  const [q, setQ] = useState("");
  const [showRetired, setShowRetired] = useState(false);
  const [open, setOpen] = useState<string | null>(() => new URLSearchParams(window.location.search).get("agent"));
  const [importing, setImporting] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [checking, setChecking] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const sources = useLoad(() => api.get<{ sources: AgentSource[]; platforms: Record<AgentPlatform, string> }>("/api/inventory/sources"), [], 120000);
  const [syncing, setSyncing] = useState("");
  const d = data.data;

  const syncSource = async (s: AgentSource) => {
    setSyncing(s.id);
    try {
      const r = await api.post<AgentSource>(`/api/inventory/sources/${s.id}/sync`);
      setMessage({ tone: "ok", text: `${s.name}: ${r.last_message}` });
    } catch (e) {
      setMessage({ tone: "bad", text: `${s.name}: ${(e as Error).message}` });
    }
    setSyncing("");
    sources.reload();
    data.reload();
  };

  const rows = useMemo(() => {
    const term = q.trim().toLowerCase();
    return (d?.agents ?? []).filter(
      (a) =>
        (showRetired || a.status === "active") &&
        (!kind || a.kind === kind) &&
        (!risk || a.risk_level === risk || (risk === "attention" && (a.attestation_overdue || a.owner_status === "left" || !a.owner))) &&
        (!term || [a.name, a.owner, a.workspace, a.description].some((x) => x.toLowerCase().includes(term))),
    );
  }, [d, kind, risk, q, showRetired]);

  const checkLeavers = async () => {
    setChecking(true);
    setMessage(null);
    try {
      const r = await api.post<LeaverCheck>("/api/inventory/check-leavers");
      const errs = r.errors.length ? ` ${r.errors.join("; ")}` : "";
      setMessage({
        tone: r.errors.length && !r.checked ? "bad" : "ok",
        text: `Checked ${r.checked} owner${r.checked === 1 ? "" : "s"} in ${r.sources.join(" and ") || "no source"}: ${r.left} left, ${r.frozen} agent${r.frozen === 1 ? "" : "s"} frozen.${errs}`,
      });
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    }
    setChecking(false);
    data.reload();
  };

  const current = d?.agents.find((a) => a.id === open);

  return (
    <div className="stack">
      <PageHeader
        title="Agents"
        lead="Every agent that acts for the company, wherever it was built: Studio agents, apps holding Posterra keys, MCP clients, and agents in Copilot Studio, Salesforce Agentforce, Databricks, ServiceNow and other platforms. Each has a risk score, an owner who confirms it every quarter, and a switch to turn it off."
        actions={
          <>
            <a className="btn btn-secondary" href="/inventory">Fleet view</a>
            <Button onClick={() => setSettingsOpen(true)}>Owner checks</Button>
            <Button onClick={() => setImporting(true)}>Import agents</Button>
            <Button variant="primary" onClick={() => setConnecting(true)}>
              Connect a platform
            </Button>
          </>
        }
      />
      <Alert>{data.error}</Alert>
      {message && <Alert tone={message.tone}>{message.text}</Alert>}

      {d && (
        <div className="grid grid-4">
          <Card className="kpi">
            <div className="kpi-label">Agents</div>
            <div className="kpi-value num">{d.summary.total}</div>
            <div className="muted small">
              {(Object.entries(d.summary.by_kind) as [InventoryKind, number][]).map(([k, n]) => `${n} ${KIND_COUNT[k]}`).join(", ") || "None yet"}
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">High risk</div>
            <div className="kpi-value num">{d.summary.high_risk}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Owner left or missing</div>
            <div className="kpi-value num">{d.summary.owner_left + d.summary.no_owner}</div>
            <div className="muted small">
              {d.settings.hr_connections.length ? (
                <Button variant="ghost" onClick={checkLeavers} disabled={checking}>
                  {checking ? "Checking…" : "Check owners now"}
                </Button>
              ) : (
                "Choose an HR source under Owner checks"
              )}
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Attestation overdue</div>
            <div className="kpi-value num">{d.summary.attestation_overdue}</div>
            <div className="muted small">Owners confirm every {d.settings.attest_days} days</div>
          </Card>
        </div>
      )}

      {d && d.agents.length > 0 && (
        <div className="dash dash-3">
          <Card title="Risk">
            <Donut
              label="Agents by risk level"
              size={116}
              format={(n) => String(n)}
              centerLabel="agents"
              items={[
                { label: "High", value: d.agents.filter((a) => a.risk_level === "high" && a.state !== "retired").length, color: STATUS.bad },
                { label: "Medium", value: d.agents.filter((a) => a.risk_level === "medium" && a.state !== "retired").length, color: STATUS.warn },
                { label: "Low", value: d.agents.filter((a) => a.risk_level === "low" && a.state !== "retired").length, color: STATUS.ok },
              ]}
            />
          </Card>
          <Card title="Riskiest agents">
            <BarList
              label="Agents with the highest risk score"
              format={(n) => String(n)}
              max={100}
              onSelect={(id) => setOpen(id)}
              items={[...d.agents]
                .filter((a) => a.state !== "retired")
                .sort((a, b) => b.risk_score - a.risk_score)
                .slice(0, 5)
                .map((a) => ({
                  key: a.id,
                  label: a.name,
                  sub: a.owner,
                  value: a.risk_score,
                  color: a.risk_level === "high" ? STATUS.bad : a.risk_level === "medium" ? STATUS.warn : STATUS.ok,
                }))}
            />
          </Card>
          <Card title="Spend, last 30 days">
            <BarList
              label="Agents that spent the most in 30 days"
              format={money}
              onSelect={(id) => setOpen(id)}
              items={[...d.agents]
                .filter((a) => a.signals.spend_usd > 0)
                .sort((a, b) => b.signals.spend_usd - a.signals.spend_usd)
                .slice(0, 5)
                .map((a, i) => ({ key: a.id, label: a.name, sub: KIND_LABEL[a.kind], value: a.signals.spend_usd, color: i < 5 ? SERIES[0] : OTHER }))}
            />
          </Card>
        </div>
      )}

      {d && (
        <Card
          className="flush"
          title="Inventory"
          actions={
            <span className="row" style={{ gap: 6, flexWrap: "wrap" }}>
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search" aria-label="Search agents" style={{ width: 160 }} />
              <select value={kind} onChange={(e) => setKind(e.target.value as InventoryKind | "")} aria-label="Kind" style={{ width: "auto" }}>
                <option value="">All kinds</option>
                {(Object.keys(KIND_LABEL) as InventoryKind[]).map((k) => (
                  <option key={k} value={k}>
                    {KIND_LABEL[k]}
                  </option>
                ))}
              </select>
              <select value={risk} onChange={(e) => setRisk(e.target.value)} aria-label="Risk" style={{ width: "auto" }}>
                <option value="">Any risk</option>
                <option value="high">High risk</option>
                <option value="medium">Medium risk</option>
                <option value="low">Low risk</option>
                <option value="attention">Needs an owner's attention</option>
              </select>
              <label className="small row" style={{ gap: 4 }}>
                <input type="checkbox" checked={showRetired} onChange={(e) => setShowRetired(e.target.checked)} /> Retired
              </label>
            </span>
          }
        >
          {rows.length === 0 ? (
            <Empty>
              {d.agents.length === 0
                ? "No agents yet. Posterra lists Studio agents when they're published, apps when they get a Posterra key, and MCP clients when they first use a connection. Import Foundry or Copilot Studio agents from an export."
                : "No agents match."}
            </Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Agent</th>
                    <th>Owner</th>
                    <th>Risk</th>
                    <th>Last 30 days</th>
                    <th>Attestation</th>
                    <th>State</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((a) => (
                    <tr key={a.id}>
                      <td>
                        <strong>{a.name}</strong>
                        <div className="muted small">
                          {KIND_LABEL[a.kind]}
                          {a.workspace && ` · ${a.workspace}`}
                        </div>
                        {TELEMETRY[a.telemetry]?.label && <Badge tone={TELEMETRY[a.telemetry].tone}>{TELEMETRY[a.telemetry].label}</Badge>}
                      </td>
                      <td className="small">
                        <Owner a={a} />
                      </td>
                      <td>
                        <Badge tone={RISK_TONE[a.risk_level]}>
                          {a.risk_level} · {a.risk_score}
                        </Badge>
                        <div className="muted small">{a.risk_reasons[0]?.reason}</div>
                      </td>
                      <td className="small">
                        {[
                          a.signals.model_calls && `${a.signals.model_calls} model calls`,
                          a.signals.actions && `${a.signals.actions} actions`,
                          a.signals.spend_usd > 0 && usd(a.signals.spend_usd),
                        ]
                          .filter(Boolean)
                          .join(", ") || <span className="muted">{a.telemetry === "full" || !a.telemetry ? "No activity" : "Not visible to Posterra"}</span>}
                      </td>
                      <td className="small">
                        {a.status !== "active" ? (
                          <span className="muted">n/a</span>
                        ) : a.attestation_overdue ? (
                          <Badge tone="warn">Overdue</Badge>
                        ) : (
                          <span>Due {new Date(a.attestation_due).toLocaleDateString()}</span>
                        )}
                      </td>
                      <td>
                        <StateBadge a={a} />
                      </td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => setOpen(a.id)}>
                          Open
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

      <Card className="flush" title="Platforms Posterra reads agents from">
        {!sources.data?.sources.length ? (
          <div className="stack" style={{ gap: 10, padding: 16 }}>
            <p className="small" style={{ margin: 0 }}>
              Agents built in Copilot Studio, Salesforce Agentforce, Databricks or ServiceNow don't send their calls through Posterra. Connect the platform and
              Posterra reads each agent&apos;s definition every 6 hours: who built it, its models, tools and knowledge, and who can talk to it. New agents
              appear here on their own, and deleted ones are retired. For any other platform, use Import agents.
            </p>
            <div>
              <Button onClick={() => setConnecting(true)}>Connect a platform</Button>
            </div>
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Platform</th>
                  <th className="num">Agents</th>
                  <th>Last read</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {sources.data.sources.map((s) => (
                  <tr key={s.id}>
                    <td>
                      <strong>{s.name}</strong> {!s.enabled && <Badge>off</Badge>}
                      <div className="muted small">{s.platform_name}</div>
                    </td>
                    <td className="num">{s.agents}</td>
                    <td className="small">
                      {s.last_outcome && <Badge tone={s.last_outcome === "ok" ? "ok" : "bad"}>{s.last_outcome}</Badge>} {when(s.last_sync_at)}
                      {s.last_message && <div className="muted small">{s.last_message}</div>}
                    </td>
                    <td className="actions-cell">
                      <Button variant="ghost" disabled={syncing === s.id} onClick={() => syncSource(s)}>
                        {syncing === s.id ? "Reading…" : "Read now"}
                      </Button>
                      <Button
                        variant="ghost"
                        onClick={async () => {
                          try {
                            await api.del(`/api/inventory/sources/${s.id}`);
                            setMessage({ tone: "ok", text: `${s.name} disconnected. Its agents are kept as retired.` });
                          } catch (e) {
                            setMessage({ tone: "bad", text: (e as Error).message });
                          }
                          sources.reload();
                          data.reload();
                        }}
                      >
                        Disconnect
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {connecting && (
        <ConnectPlatform
          onClose={() => setConnecting(false)}
          onDone={(s) => {
            setConnecting(false);
            sources.reload();
            syncSource(s);
          }}
        />
      )}
      {current && (
        <AgentDetail
          a={current}
          onClose={() => setOpen(null)}
          onChanged={(text) => {
            setMessage(text ? { tone: "ok", text } : null);
            data.reload();
          }}
        />
      )}
      {importing && (
        <ImportAgents
          onClose={() => setImporting(false)}
          onDone={(text) => {
            setImporting(false);
            setMessage({ tone: "ok", text });
            data.reload();
          }}
        />
      )}
      {settingsOpen && d && (
        <OwnerChecks
          settings={d.settings}
          sources={d.hr_sources}
          onClose={() => setSettingsOpen(false)}
          onDone={() => {
            setSettingsOpen(false);
            data.reload();
          }}
        />
      )}
    </div>
  );
}

function AgentDetail({ a, onClose, onChanged }: { a: InventoryAgent; onClose: () => void; onChanged: (text: string) => void }) {
  const [reason, setReason] = useState("");
  const [owner, setOwner] = useState(a.owner);
  const [email, setEmail] = useState(a.owner_email);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const s = a.signals;
  const act = async (key: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(key);
    setError("");
    try {
      const r = (await fn()) as { errors?: string[]; outside_posterra?: boolean } | undefined;
      const extra = r?.errors?.length
        ? ` Some keys couldn't be changed: ${r.errors.join("; ")}`
        : r?.outside_posterra
          ? " Turn it off where it runs too: Posterra can't reach it."
          : "";
      onChanged(ok + extra);
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy("");
  };
  const enc = encodeURIComponent(a.id);
  return (
    <Modal
      title={a.name}
      onClose={onClose}
      footer={
        <>
          {a.kind !== "studio" && a.kind !== "app" && a.kind !== "mcp" && a.kind !== "ide" && (
            <Button
              variant="ghost"
              disabled={busy !== ""}
              onClick={() => act("delete", () => api.del(`/api/inventory/${enc}`), `${a.name} removed from the inventory.`).then(onClose)}
            >
              Remove
            </Button>
          )}
          <span style={{ flex: 1 }} />
          <Button onClick={onClose}>Close</Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <StateBadge a={a} />
        <Badge tone={RISK_TONE[a.risk_level]}>
          {a.risk_level} risk · {a.risk_score}/100
        </Badge>
        <span className="muted small">
          {KIND_LABEL[a.kind]}
          {a.workspace && ` · ${a.workspace}`} · first seen {when(a.first_seen)}
        </span>
      </div>
      {a.description && <p className="small">{a.description}</p>}
      {TELEMETRY[a.telemetry]?.note && (
        <Alert tone="info">
          {TELEMETRY[a.telemetry].note}
          {typeof a.imported.url === "string" && a.imported.url && (
            <>
              {" "}
              <a href={a.imported.url} target="_blank" rel="noreferrer">
                Open it in {KIND_LABEL[a.kind]}
              </a>
              .
            </>
          )}
        </Alert>
      )}
      {a.killed && (
        <Alert tone="info">
          Switched off {when(a.killed_at)} by {a.killed_by}: {a.kill_reason}
        </Alert>
      )}
      {a.frozen && <Alert tone="info">Frozen {when(a.frozen_at)} because its owner left. Give it a new owner to unfreeze it.</Alert>}

      <h3>Why this score</h3>
      {a.risk_reasons.length ? (
        <ul className="small">
          {a.risk_reasons.map((r) => (
            <li key={r.reason}>
              {r.reason} <span className="muted">+{r.points}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="small muted">Nothing that adds risk.</p>
      )}

      <h3>Last 30 days</h3>
      <ul className="small">
        {a.telemetry && a.telemetry !== "full" && !s.spend_usd ? (
          <li>Posterra doesn&apos;t see this agent&apos;s calls or spend.</li>
        ) : (
          <li>
            {s.model_calls} model calls, {s.actions} connector actions, {Math.round(s.error_rate * 100)}% failed, {usd(s.spend_usd)} spent
            {s.budget_usd != null && (s.budget_usd ? ` (limit ${usd(s.budget_usd)})` : " (no limit)")}
          </li>
        )}
        {s.models.length > 0 && <li>Models: {s.models.join(", ")}</li>}
        {s.writes.length > 0 && <li>Changed data: {s.writes.map((w) => `${w.target} ×${w.count}`).join(", ")}</li>}
        {s.can_write.length > 0 && <li>Can change data in: {s.can_write.join(", ")}</li>}
        {s.data.length > 0 && <li>Reaches: {s.data.join(", ")}</li>}
        {s.policy_hits > 0 && <li>{s.policy_hits} policy blocks or flags</li>}
        {(a.telemetry === "full" || !a.telemetry) && <li>Last used {s.last_used ? when(s.last_used) : "never"}</li>}
      </ul>

      <h3>Owner</h3>
      <p className="small">
        {a.owner_status === "left" && "Workday or Entra ID says this owner has left. "}
        {a.owner_status === "not_found" && "This owner wasn't found in Workday or Entra ID. Check the email. "}
        {a.owner_checked_at && `Checked ${when(a.owner_checked_at)}. `}
        {a.attested_at
          ? `Confirmed ${when(a.attested_at)} by ${a.attested_by}${a.attestation_note ? `: "${a.attestation_note}"` : ""}. `
          : "Not confirmed yet. "}
        Next confirmation due {new Date(a.attestation_due).toLocaleDateString()}.
      </p>
      <div className="form-grid">
        <Field label="Owner">
          <input value={owner} onChange={(e) => setOwner(e.target.value)} />
        </Field>
        <Field label="Email used for HR checks">
          <input value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
      </div>
      <div className="row" style={{ gap: 8 }}>
        <Button
          disabled={busy !== "" || (owner === a.owner && email === a.owner_email)}
          onClick={() =>
            act(
              "owner",
              () => api.put(`/api/inventory/${enc}`, { owner, ...(email !== a.owner_email ? { owner_email: email } : {}) }),
              owner !== a.owner && a.frozen ? `${a.name} has a new owner and is unfrozen.` : "Owner saved.",
            )
          }
        >
          Save owner
        </Button>
        {a.status === "active" && (
          <Button
            disabled={busy !== ""}
            onClick={() =>
              act(
                "attest",
                () => api.post(`/api/inventory/${enc}/attest`, { still_needed: true, note: "Confirmed by an admin" }),
                "Confirmed for another period.",
              )
            }
          >
            Confirm for the owner
          </Button>
        )}
      </div>

      <h3 style={{ marginTop: 16 }}>Kill switch</h3>
      {a.killed ? (
        <Button disabled={busy !== ""} onClick={() => act("restore", () => api.post(`/api/inventory/${enc}/restore`), `${a.name} is switched back on.`)}>
          {busy === "restore" ? "Switching on…" : "Switch back on"}
        </Button>
      ) : (
        <>
          <p className="small muted">
            {a.kind === "studio" || a.kind === "app"
              ? "Blocks its gateway keys"
              : a.kind === "ide"
                ? "Blocks this person's coding-tools key, so their coding agents stop at the next call"
              : a.kind === "mcp"
                ? "Stops this person's MCP clients using Posterra's connections"
                : "Records the decision. Posterra can't reach this agent, so turn it off where it runs too"}
            {a.kind === "studio" && " and stops it running connector actions"}. You can switch it back on.
          </p>
          <div className="row" style={{ gap: 8 }}>
            <input
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Why (recorded in the audit log)"
              aria-label="Reason"
              style={{ flex: 1 }}
            />
            <Button
              variant="danger"
              disabled={busy !== "" || !reason.trim()}
              onClick={() => act("kill", () => api.post(`/api/inventory/${enc}/kill`, { reason }), `${a.name} is switched off.`)}
            >
              {busy === "kill" ? "Switching off…" : "Switch off"}
            </Button>
          </div>
        </>
      )}
    </Modal>
  );
}

type PlatformField = { key: string; label: string; hint?: string; secret?: boolean; list?: boolean; optional?: boolean };
const PLATFORM_FIELDS: Record<AgentPlatform, { intro: string; fields: PlatformField[] }> = {
  "copilot-studio": {
    intro:
      "Posterra reads agents from each environment's Dataverse, signed in as an Entra ID app. Register an app with a client secret, then add it as an application user with read access to the Copilot (bot) and Copilot component tables in each environment.",
    fields: [
      { key: "tenant_id", label: "Tenant ID" },
      { key: "client_id", label: "App (client) ID" },
      { key: "client_secret", label: "Client secret", secret: true },
      { key: "environments", label: "Environment URLs", list: true, hint: "One per line, like https://contoso.crm.dynamics.com" },
    ],
  },
  salesforce: {
    intro:
      "Posterra lists the org's agents (BotDefinition) over the REST API. Use a connected app with the client credentials flow and a run-as user who can view setup, or paste an access token.",
    fields: [
      { key: "instance_url", label: "My Domain URL", hint: "Like https://acme.my.salesforce.com" },
      { key: "client_id", label: "Consumer key", optional: true },
      { key: "client_secret", label: "Consumer secret", secret: true, optional: true },
      { key: "access_token", label: "Or an access token", secret: true, optional: true },
    ],
  },
  databricks: {
    intro:
      "Posterra lists Mosaic AI agent endpoints in the workspace (model serving endpoints deployed by the Agent Framework or tagged agent). Use a service principal's OAuth secret, or a personal access token.",
    fields: [
      { key: "host", label: "Workspace URL", hint: "Like https://adb-1234567890.12.azuredatabricks.net" },
      { key: "client_id", label: "Service principal client ID", optional: true, hint: "Leave empty to use a personal access token." },
      { key: "token", label: "Secret or personal access token", secret: true },
    ],
  },
  servicenow: {
    intro: "Posterra reads AI Agent Studio agents (sn_aia_agent) and their tools over the Table API, as an integration user with read access to those tables.",
    fields: [
      { key: "instance_url", label: "Instance URL", hint: "Like https://acme.service-now.com" },
      { key: "username", label: "Integration user" },
      { key: "password", label: "Password", secret: true },
    ],
  },
  bedrock: {
    intro:
      "Posterra lists Bedrock Agents and AgentCore runtimes in each region, signed with an IAM user's access key. Give the user read-only access (bedrock:ListAgents, GetAgent, ListAgentActionGroups, ListTagsForResource and bedrock-agentcore:ListAgentRuntimes). Tag agents with owner to fill in who owns them.",
    fields: [
      { key: "access_key_id", label: "Access key ID" },
      { key: "secret_access_key", label: "Secret access key", secret: true },
      { key: "regions", label: "Regions", list: true, hint: "One per line, like us-east-1" },
    ],
  },
  vertex: {
    intro:
      "Posterra lists Agent Engine agents in each location of the project, signed in as a service account with the Vertex AI Viewer role. Add an owner label (like dee_at_acme_dot_com) to fill in who owns each agent.",
    fields: [
      { key: "project_id", label: "Project ID" },
      { key: "locations", label: "Locations", list: true, optional: true, hint: "One per line. Leave empty for us-central1." },
      { key: "service_account_json", label: "Service account JSON key", secret: true, list: true },
    ],
  },
  foundry: {
    intro: "Posterra lists the agents in each Foundry project, signed in as an Entra ID app. Give the app the Azure AI User role on each project.",
    fields: [
      { key: "tenant_id", label: "Tenant ID" },
      { key: "client_id", label: "App (client) ID" },
      { key: "client_secret", label: "Client secret", secret: true },
      { key: "projects", label: "Project endpoints", list: true, hint: "One per line, like https://contoso.services.ai.azure.com/api/projects/sales" },
    ],
  },
};

function ConnectPlatform({ onClose, onDone }: { onClose: () => void; onDone: (s: AgentSource) => void }) {
  const [platform, setPlatform] = useState<AgentPlatform>("copilot-studio");
  const [name, setName] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const spec = PLATFORM_FIELDS[platform];
  const ready = spec.fields.every((f) => f.optional || values[f.key]?.trim());
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const body: Record<string, unknown> = { platform, name };
      for (const f of spec.fields) {
        const v = values[f.key] ?? "";
        body[f.key] = f.list && !f.secret ? v.split(/\s+/).filter(Boolean) : v;
      }
      onDone(await api.post<AgentSource>("/api/inventory/sources", body));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Connect a platform"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy || !ready} onClick={save}>
            {busy ? "Connecting…" : "Connect and read"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <Field label="Platform" hint={spec.intro}>
        <select
          value={platform}
          onChange={(e) => {
            setPlatform(e.target.value as AgentPlatform);
            setValues({});
          }}
        >
          <option value="copilot-studio">Microsoft Copilot Studio</option>
          <option value="salesforce">Salesforce Agentforce</option>
          <option value="databricks">Databricks Mosaic AI</option>
          <option value="servicenow">ServiceNow AI agents</option>
          <option value="bedrock">Amazon Bedrock</option>
          <option value="vertex">Google Vertex AI</option>
          <option value="foundry">Azure AI Foundry</option>
        </select>
      </Field>
      <Field label="Name" hint="Optional, for example the environment or org name.">
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      {spec.fields.map((f) => (
        <Field key={f.key} label={f.label} hint={f.secret ? `${f.hint ?? ""} Stored encrypted. Posterra only reads.`.trim() : f.hint}>
          {f.list ? (
            <textarea rows={3} value={values[f.key] ?? ""} onChange={(e) => setValues({ ...values, [f.key]: e.target.value })} />
          ) : (
            <input
              type={f.secret ? "password" : "text"}
              autoComplete="off"
              value={values[f.key] ?? ""}
              onChange={(e) => setValues({ ...values, [f.key]: e.target.value })}
            />
          )}
        </Field>
      ))}
    </Modal>
  );
}

function ImportAgents({ onClose, onDone }: { onClose: () => void; onDone: (text: string) => void }) {
  const [platform, setPlatform] = useState("copilot-studio");
  const [text, setText] = useState("");
  const [replace, setReplace] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const trimmed = text.trim();
      const body = trimmed.startsWith("[") ? { platform, agents: JSON.parse(trimmed), replace } : { platform, csv: trimmed, replace };
      const r = await api.post<{ added: number; updated: number; retired: number }>("/api/inventory/import", body);
      onDone(`Imported: ${r.added} new, ${r.updated} updated${r.retired ? `, ${r.retired} retired` : ""}.`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Import agents"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy || !text.trim()} onClick={save}>
            {busy ? "Importing…" : "Import"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <Field label="From">
        <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
          <option value="copilot-studio">Copilot Studio</option>
          <option value="foundry">Azure AI Foundry</option>
          <option value="salesforce">Salesforce Agentforce</option>
          <option value="databricks">Databricks</option>
          <option value="servicenow">ServiceNow</option>
          <option value="bedrock">Amazon Bedrock</option>
          <option value="vertex">Google Vertex AI</option>
          <option value="oracle">Oracle Fusion AI agents</option>
          <option value="workday">Workday agents</option>
          <option value="other">Another platform</option>
        </select>
      </Field>
      <Field
        label="CSV or JSON"
        hint="A header row with id (or botid), name, owner, environment, model, writes_to, data_classes. For Oracle AI Agent Studio and Workday agents, export the agent list from the admin pages to CSV."
      >
        <textarea className="mono" value={text} onChange={(e) => setText(e.target.value)} rows={8} style={{ width: "100%" }} />
      </Field>
      <label className="checks small">
        <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> Retire this platform&apos;s agents that aren&apos;t in this
        import
      </label>
    </Modal>
  );
}

function OwnerChecks({
  settings,
  sources,
  onClose,
  onDone,
}: {
  settings: InventorySettings;
  sources: InventoryOverview["hr_sources"];
  onClose: () => void;
  onDone: () => void;
}) {
  const [hr, setHr] = useState(settings.hr_connections);
  const [domain, setDomain] = useState(settings.owner_domain);
  const [days, setDays] = useState(settings.attest_days);
  const [error, setError] = useState("");
  const save = async () => {
    setError("");
    try {
      await api.put("/api/inventory/settings", { hr_connections: hr, owner_domain: domain, attest_days: days });
      onDone();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Modal
      title="Owner checks"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save}>
            Save
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <Field
        label="Where to check that owners still work here"
        hint="Posterra looks owners up once a day. When one has left, their agents are frozen: keys blocked and connector actions refused until you give them a new owner."
      >
        {sources.length === 0 ? (
          <p className="small muted">Add a Workday or Microsoft Entra ID connection on the Connections page first.</p>
        ) : (
          <div className="checks">
            {sources.map((s) => (
              <label key={s.id}>
                <input type="checkbox" checked={hr.includes(s.id)} onChange={(e) => setHr(e.target.checked ? [...hr, s.id] : hr.filter((x) => x !== s.id))} />{" "}
                {s.name} <span className="muted small">({s.type === "workday" ? "Workday" : "Entra ID"})</span>
              </label>
            ))}
          </div>
        )}
      </Field>
      <div className="form-grid">
        <Field label="Email domain" hint="For owners known only by username: sam becomes sam@this-domain.">
          <input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="acme.example" />
        </Field>
        <Field label="Owners confirm every" hint="Days">
          <input type="number" min={7} max={366} value={days} onChange={(e) => setDays(Number(e.target.value))} />
        </Field>
      </div>
    </Modal>
  );
}

/** The Studio address that opens the first-agent guide. */
export function firstAgentGuideUrl(studioUrl: string) {
  const url = new URL(studioUrl, window.location.href);
  url.searchParams.set("guide", "first-agent");
  return url.href;
}

interface AgentPublication {
  flow_id: string;
  name: string;
  status: string;
  reviewed_by: string;
  review_note: string;
}

const REVIEW_STATUS = {
  pending: { label: "Waiting for review", step: "In review", action: "Open draft", tone: "info" },
  approved: { label: "Ready to publish", step: "Ready to publish", action: "Open draft to publish", tone: "ok" },
  rejected: { label: "Changes requested", step: "Changes requested", action: "Edit draft", tone: "warn" },
} as const;

function hasReviewStatus(agent: AgentPublication): agent is AgentPublication & { status: keyof typeof REVIEW_STATUS } {
  return Object.hasOwn(REVIEW_STATUS, agent.status);
}

function MyAgentReviews({ studioUrl }: { studioUrl?: string }) {
  const { data, error } = useLoad(() => api.get<AgentPublication[]>("/api/agents?mine=true"), [], 30000);
  const reviews = data?.filter(hasReviewStatus) ?? [];
  if (!error && reviews.length === 0) return null;
  return <Card title="Publishing requests">
    <Alert>{error}</Alert>
    <div className="workspace-agent-grid">
      {reviews.map((agent) => {
        const status = REVIEW_STATUS[agent.status];
        const href = studioUrl && `${studioUrl.replace(/\/$/, "")}/flow/${encodeURIComponent(agent.flow_id)}`;
        return <article className="workspace-agent" key={agent.flow_id}>
          <div className="row spread">
            <h3>{agent.name}</h3>
            <Badge tone={status.tone}>{status.label}</Badge>
          </div>
          <ol className="workspace-agent-progress" aria-label={`Publishing progress for ${agent.name}`}>
            <li data-complete="true"><span aria-hidden="true">✓</span> Submitted</li>
            <li aria-current="step"><span aria-hidden="true">●</span> {status.step}</li>
            <li><span aria-hidden="true">○</span> Live</li>
          </ol>
          <div className="row">
            {href && <a className={`btn btn-${agent.status === "pending" ? "secondary" : "primary"}`} href={href}>{status.action}</a>}
          </div>
          {(agent.review_note || agent.reviewed_by) && <details className="workspace-agent-details">
            <summary>Reviewer feedback</summary>
            {agent.reviewed_by && <div className="muted small">{agent.reviewed_by}</div>}
            {agent.review_note && <p>{agent.review_note}</p>}
          </details>}
        </article>;
      })}
    </div>
  </Card>;
}

// Workspace ownership checks and publication status.
export function MyAgents({ studioUrl, demoBuilder }: { studioUrl?: string; demoBuilder?: boolean }) {
  const data = useLoad(() => api.get<InventoryAgent[]>("/api/inventory/mine"), []);
  const [message, setMessage] = useState("");
  const [switchingOff, setSwitchingOff] = useState<InventoryAgent | null>(null);
  const [busy, setBusy] = useState(false);
  const attest = async (a: InventoryAgent, still: boolean) => {
    setBusy(true);
    setMessage("");
    try {
      await api.post(`/api/inventory/${encodeURIComponent(a.id)}/attest`, { still_needed: still });
      setSwitchingOff(null);
      setMessage(still ? `Thanks. ${a.name} is confirmed for another quarter.` : `${a.name} is switched off.`);
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
    data.reload();
  };
  return (
    <>
      {studioUrl && <div className="row">
        <a className="btn btn-primary" href={firstAgentGuideUrl(studioUrl)}>Create an agent</a>
        <a className="btn btn-secondary" href={studioUrl}>Open Studio drafts</a>
      </div>}
      {(studioUrl || demoBuilder) && <MyAgentReviews studioUrl={studioUrl} />}
      <Card title="Agents you own">
        <Alert>{data.error}</Alert>
        {data.loading && !data.data && <p role="status">Loading your agents…</p>}
        {data.data?.length === 0 && <Empty>{demoBuilder
          ? "This demo uses sample data. In a live workspace you can create an agent from an approved template."
          : studioUrl ? "Start from an approved template or resume a draft in the agent builder." : "Agents assigned to you will appear here."}</Empty>}
        {message && <Alert tone="info">{message}</Alert>}
        {!!data.data?.length && <div className="workspace-agent-grid">
          {[...data.data].sort((a, b) => Number(b.attestation_overdue && b.state === "active") - Number(a.attestation_overdue && a.state === "active"))
            .map((agent) => (
              <article className="workspace-agent" key={agent.id}>
                <div className="row spread">
                  <h3>{agent.name}</h3>
                  {agent.state === "active" && agent.kind === "studio" ? <Badge tone="ok">Live</Badge> : <StateBadge a={agent} />}
                </div>
                <div className="muted small">{KIND_LABEL[agent.kind]}</div>
                {agent.state === "active" && <>
                  {agent.attestation_overdue && <div className="row spread">
                    <Badge tone="warn">Confirmation overdue</Badge>
                    <Button variant="primary" disabled={busy} onClick={() => attest(agent, true)}>Confirm still needed</Button>
                  </div>}
                  <details className="workspace-agent-details">
                    <summary>Ownership settings</summary>
                    {!agent.attestation_overdue && <>
                      <p className="muted small">Confirmed until {new Date(agent.attestation_due).toLocaleDateString()}</p>
                      <Button disabled={busy} onClick={() => attest(agent, true)}>Confirm still needed</Button>
                    </>}
                    <Button variant="ghost" disabled={busy} onClick={() => { setMessage(""); setSwitchingOff(agent); }}>Switch off agent</Button>
                  </details>
                </>}
              </article>
            ))}
        </div>}
      </Card>
      {switchingOff && <Modal title={`Switch off ${switchingOff.name}?`} onClose={() => !busy && setSwitchingOff(null)}
        footer={<>
          <Button disabled={busy} onClick={() => setSwitchingOff(null)}>Cancel</Button>
          <Button variant="danger" disabled={busy} onClick={() => attest(switchingOff, false)}>
            {busy ? "Switching off…" : "Switch off agent"}
          </Button>
        </>}>
        <p>This switches off the agent. People and workflows that rely on it may stop working.</p>
        <Alert>{message}</Alert>
      </Modal>}
    </>
  );
}
