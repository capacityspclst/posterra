// Legal discovery: search, review, hold and export prompt records.
// Only compliance officers reach this page; every call is audited by the API
// with the matter it was made for.
import { Fragment, useEffect, useState } from "react";
import { ApiError, api, type AuditEntry } from "../api";
import { DEMO_BLOCKED, isDemo } from "../demo";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, useLoad, when } from "../ui";

interface Overview {
  records: number;
  purged: number;
  awaiting_topic_index: number;
  oldest_record: string | null;
  active_holds: number;
  retention_days: number;
  retention_next_run: { expired: number; held: number; to_purge: number };
  topic_search: { alias: string; engine: string };
  roles: string[];
  export_max_records: number;
}

interface Facets {
  users: string[];
  keys: string[];
  workspaces: string[];
  models: string[];
  agents: { id: string; name: string }[];
}

interface HoldRef {
  id: string;
  name: string;
  matter: string;
}

interface Hit {
  record_id: string;
  seq: number;
  received_at: string;
  status: string;
  user: string;
  key_alias: string;
  posterra_key_id: string;
  agent_id: string;
  agent_name: string;
  workspace: string;
  model_alias: string;
  model: string;
  purged_at: string | null;
  snippet: string;
  score: number | null;
  holds: HoldRef[];
}

interface RecordFull extends Hit {
  request_id: string;
  call_type: string;
  key_hash: string;
  key_owner_type: string;
  session_id: string;
  provider: string;
  prompt_tokens: number;
  completion_tokens: number;
  cost: number;
  prompt: { role?: string; content?: unknown }[] | null;
  response: string;
  error: string;
  meta: Record<string, unknown>;
  content_sha256: string;
  prev_chain_sha256: string;
  chain_sha256: string;
  verification: { link_ok: boolean; content_ok: boolean };
}

interface Hold {
  id: string;
  name: string;
  matter: string;
  description: string;
  criteria: Record<string, unknown>;
  record_ids: string[];
  custodians: string[];
  status: "active" | "released";
  created_by: string;
  created_at: string;
  released_by: string;
  released_at: string | null;
  release_reason: string;
  records: number | null;
}

interface ExportEntry {
  id: string;
  matter: string;
  created_by: string;
  created_at: string;
  criteria: Record<string, unknown>;
  records: number;
  manifest_sha256: string;
  archive_sha256: string;
  pii_redacted: boolean;
}

interface Filters {
  users: string;
  keys: string;
  agents: string;
  workspaces: string;
  models: string;
  date_from: string;
  date_to: string;
  text: string;
  topic: string;
  min_score: number;
  status: string;
}

const EMPTY: Filters = { users: "", keys: "", agents: "", workspaces: "", models: "", date_from: "", date_to: "", text: "", topic: "", min_score: 0.45, status: "" };
const PAGE = 50;

const list = (s: string) =>
  s
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

function toBody(f: Filters) {
  return {
    users: list(f.users),
    keys: list(f.keys),
    agents: list(f.agents),
    workspaces: list(f.workspaces),
    models: list(f.models),
    date_from: f.date_from ? new Date(`${f.date_from}T00:00:00`).toISOString() : null,
    date_to: f.date_to ? new Date(`${f.date_to}T23:59:59.999`).toISOString() : null,
    text: f.text.trim(),
    status: f.status,
  };
}

function describeCriteria(c: Record<string, unknown>): string {
  const parts: string[] = [];
  const label: Record<string, string> = { users: "user", keys: "key", agents: "agent", workspaces: "workspace", models: "model", text: "words", topic: "topic", date_from: "from", date_to: "to", status: "status" };
  for (const [k, v] of Object.entries(c || {})) {
    if (v == null || v === "" || (Array.isArray(v) && v.length === 0)) continue;
    const value = Array.isArray(v) ? v.join(", ") : k.startsWith("date_") ? new Date(String(v)).toLocaleDateString() : String(v);
    parts.push(`${label[k] ?? k}: ${value}`);
  }
  return parts.join(" · ") || "No filters";
}

function short(hash: string) {
  return hash ? `${hash.slice(0, 10)}…${hash.slice(-6)}` : "";
}

function textOf(content: unknown): string {
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content)) return content.map((p) => (typeof p === "string" ? p : (p as { text?: string })?.text ?? JSON.stringify(p))).join("\n");
  return JSON.stringify(content, null, 2);
}

async function download(path: string, body: unknown): Promise<{ name: string; sha: string }> {
  if (isDemo()) throw new ApiError(409, DEMO_BLOCKED);
  const res = await fetch(path, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) {
    let message = `Export failed (${res.status}).`;
    try {
      const d = await res.json();
      if (typeof d?.detail === "string") message = d.detail;
    } catch {
      /* keep the default */
    }
    throw new ApiError(res.status, message);
  }
  const blob = await res.blob();
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "")?.[1] ?? "posterra-discovery.zip";
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 5000);
  return { name, sha: res.headers.get("X-Posterra-Archive-Sha256") || "" };
}

type Tab = "search" | "holds" | "exports" | "audit" | "integrity";

function useMatter(): [string, (v: string) => void] {
  const [matter, setMatter] = useState(() => {
    try {
      return sessionStorage.getItem("posterra.discovery.matter") || "";
    } catch {
      return "";
    }
  });
  useEffect(() => {
    try {
      sessionStorage.setItem("posterra.discovery.matter", matter);
    } catch {
      /* private mode */
    }
  }, [matter]);
  return [matter, setMatter];
}

/** The Legal discovery page, for compliance officers. */
export default function Discovery() {
  const [tab, setTab] = useState<Tab>("search");
  const [matter, setMatter] = useMatter();
  const overview = useLoad(() => api.get<Overview>("/api/discovery/overview"));
  const ready = matter.trim().length >= 2;
  const o = overview.data;

  return (
    <>
      <PageHeader
        title="Legal discovery"
        lead="Search and review every prompt and response that went through the gateway, place legal holds, and export with a chain of custody. Everything you do here is recorded in the audit trail."
      />
      <Alert>{overview.error}</Alert>
      {o && (
        <div className="grid grid-4" style={{ marginBottom: 16 }}>
          <Card className="kpi">
            <div className="kpi-label">Records</div>
            <div className="kpi-value num">{o.records.toLocaleString()}</div>
            <div className="small muted">{o.oldest_record ? `since ${new Date(o.oldest_record).toLocaleDateString()}` : "none yet"}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Active legal holds</div>
            <div className="kpi-value num">{o.active_holds}</div>
            <div className="small muted">{o.retention_next_run.held.toLocaleString()} expired records kept by holds</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Retention</div>
            <div className="kpi-value num">{o.retention_days ? `${o.retention_days} days` : "Forever"}</div>
            <div className="small muted">
              {o.retention_next_run.to_purge.toLocaleString()} due for purge · {o.purged.toLocaleString()} purged so far
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Topic search</div>
            <div className="kpi-value num">{o.awaiting_topic_index ? `${o.awaiting_topic_index.toLocaleString()} queued` : "Up to date"}</div>
            <div className="small muted">
              {o.topic_search.alias} · {o.topic_search.engine}
            </div>
          </Card>
        </div>
      )}
      <Card>
        <div className="form-grid">
          <Field label="Matter or case reference" hint="Required. Every search, view, hold and export is recorded against it.">
            <input value={matter} onChange={(e) => setMatter(e.target.value)} placeholder="e.g. 2026-LIT-014 Acme v. Contoso" />
          </Field>
        </div>
      </Card>
      <div className="tabs">
        {(
          [
            ["search", "Search"],
            ["holds", "Legal holds"],
            ["exports", "Exports"],
            ["audit", "Audit trail"],
            ["integrity", "Integrity"],
          ] as [Tab, string][]
        ).map(([id, label]) => (
          <button key={id} className={`tab ${tab === id ? "active" : ""}`} aria-pressed={tab === id} onClick={() => setTab(id)}>
            {label}
          </button>
        ))}
      </div>
      {tab === "search" && <SearchTab matter={matter} ready={ready} maxExport={o?.export_max_records ?? 5000} onChange={overview.reload} />}
      {tab === "holds" && <HoldsTab matter={matter} ready={ready} onChange={overview.reload} />}
      {tab === "exports" && <ExportsTab />}
      {tab === "audit" && <AuditTab matter={matter} />}
      {tab === "integrity" && <IntegrityTab />}
    </>
  );
}

// ---------------------------------------------------------------------------

function SearchTab({ matter, ready, maxExport, onChange }: { matter: string; ready: boolean; maxExport: number; onChange: () => void }) {
  const facets = useLoad(() => api.get<Facets>("/api/discovery/facets"));
  const [f, setF] = useState<Filters>(EMPTY);
  const [result, setResult] = useState<{ total: number; hits: Hit[]; offset: number; ran: Filters } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [holding, setHolding] = useState(false);
  const [maskPii, setMaskPii] = useState(false);
  const set = (k: keyof Filters) => (e: { target: { value: string } }) => setF({ ...f, [k]: k === "min_score" ? Number(e.target.value) : e.target.value });

  const run = async (offset = 0, filters = f, keepNote = false) => {
    setBusy(true);
    setError("");
    if (!keepNote) setNote("");
    try {
      const r = await api.post<{ total: number; hits: Hit[] }>("/api/discovery/search", {
        ...toBody(filters),
        matter,
        topic: filters.topic.trim(),
        min_score: filters.min_score,
        limit: PAGE,
        offset,
      });
      setResult({ ...r, offset, ran: filters });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const exportResults = async () => {
    if (!result) return;
    setError("");
    try {
      const { name, sha } = await download("/api/discovery/export", {
        ...toBody(result.ran),
        matter,
        topic: result.ran.topic.trim(),
        min_score: result.ran.min_score,
        redact_pii: maskPii,
      });
      setNote(`Downloaded ${name}. SHA-256 of the file: ${sha}`);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const fd = facets.data;
  const pages = result ? Math.ceil(Math.min(result.total, 100000) / PAGE) : 0;
  return (
    <>
      <Card title="Find records">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            run(0);
          }}
        >
          <div className="form-grid">
            <Field label="People" hint="Usernames, separated by commas">
              <input value={f.users} onChange={set("users")} list="disc-users" placeholder="alice, bob" />
            </Field>
            <Field label="Keys" hint="Key name, Posterra key id or LiteLLM key hash">
              <input value={f.keys} onChange={set("keys")} list="disc-keys" />
            </Field>
            <Field label="Agents" hint="Agent name or id">
              <input value={f.agents} onChange={set("agents")} list="disc-agents" />
            </Field>
            <Field label="Workspaces">
              <input value={f.workspaces} onChange={set("workspaces")} list="disc-workspaces" />
            </Field>
            <Field label="From">
              <input type="date" value={f.date_from} onChange={set("date_from")} />
            </Field>
            <Field label="To">
              <input type="date" value={f.date_to} onChange={set("date_to")} />
            </Field>
            <Field label="Words" hint='Exact words. Use "quotes" for a phrase, OR for either, -word to exclude.'>
              <input value={f.text} onChange={set("text")} placeholder='"price increase" OR discount' />
            </Field>
            <Field label="Topic" hint="Describe what you're looking for; finds records with similar meaning even without the same words.">
              <input value={f.topic} onChange={set("topic")} placeholder="sharing customer data with a competitor" />
            </Field>
            {f.topic.trim() && (
              <Field label={`Topic match at least ${Math.round(f.min_score * 100)}%`} hint="Lower finds more, less closely related records.">
                <input type="range" min={0.2} max={0.9} step={0.05} value={f.min_score} onChange={set("min_score")} />
              </Field>
            )}
            <Field label="Models" hint="Alias or model name">
              <input value={f.models} onChange={set("models")} list="disc-models" />
            </Field>
          </div>
          <datalist id="disc-users">{fd?.users.map((u) => <option key={u} value={u} />)}</datalist>
          <datalist id="disc-keys">{fd?.keys.map((u) => <option key={u} value={u} />)}</datalist>
          <datalist id="disc-agents">{fd?.agents.map((a) => <option key={a.id} value={a.id} label={a.name} />)}</datalist>
          <datalist id="disc-workspaces">{fd?.workspaces.map((u) => <option key={u} value={u} />)}</datalist>
          <datalist id="disc-models">{fd?.models.map((u) => <option key={u} value={u} />)}</datalist>
          <div className="row" style={{ marginTop: 12 }}>
            <Button type="submit" variant="primary" disabled={!ready || busy}>
              {busy ? "Searching…" : "Search"}
            </Button>
            <Button
              onClick={() => {
                setF(EMPTY);
                setResult(null);
              }}
            >
              Clear
            </Button>
            {!ready && <span className="small muted">Enter the matter first.</span>}
          </div>
        </form>
      </Card>
      <Alert>{error}</Alert>
      {note && <Alert tone="ok">{note}</Alert>}
      {result && (
        <Card
          className="flush"
          title={`${result.total.toLocaleString()} record${result.total === 1 ? "" : "s"}${result.ran.topic.trim() ? " about this topic" : ""}`}
          actions={
            <>
              <Button onClick={() => setHolding(true)} disabled={!result.total || !!result.ran.topic.trim()} title={result.ran.topic.trim() ? "Holds use exact filters. Remove the topic, or add records to a hold one by one." : undefined}>
                Place a legal hold
              </Button>
              <label className="small" title="Mask emails, phone, card and SSN-like numbers in the export. Stored records are never changed.">
                <input type="checkbox" checked={maskPii} onChange={(e) => setMaskPii(e.target.checked)} /> Mask PII
              </label>
              <Button onClick={exportResults} disabled={!result.total || result.total > maxExport} title={result.total > maxExport ? `Exports are limited to ${maxExport} records. Narrow the dates.` : undefined}>
                Export
              </Button>
            </>
          }
        >
          {result.hits.length === 0 && <Empty>Nothing matches. Try fewer filters or a lower topic match.</Empty>}
          {result.hits.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Who</th>
                    <th>Agent / workspace</th>
                    <th>What was said</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {result.hits.map((h) => (
                    <tr key={h.record_id}>
                      <td className="small" title={new Date(h.received_at).toLocaleString()}>
                        {new Date(h.received_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                      </td>
                      <td>
                        <div>{h.user || <span className="muted">unknown</span>}</div>
                        <div className="small muted mono">{h.key_alias}</div>
                      </td>
                      <td>
                        <div>{h.agent_name || h.agent_id || <span className="muted">no agent</span>}</div>
                        <div className="small muted">{h.workspace}</div>
                      </td>
                      <td style={{ maxWidth: 520 }}>
                        <div className="small" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                          {h.purged_at ? <em className="muted">Content purged by retention</em> : h.snippet}
                        </div>
                        <div className="row" style={{ gap: 6, marginTop: 4 }}>
                          {h.score != null && <Badge tone="info">{Math.round(h.score * 100)}% match</Badge>}
                          {h.status === "failed" && <Badge tone="bad">Failed call</Badge>}
                          {h.holds.map((x) => (
                            <Badge key={x.id} tone="warn">
                              Hold: {x.name}
                            </Badge>
                          ))}
                        </div>
                      </td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => setOpen(h.record_id)}>
                          Open
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {pages > 1 && (
            <div className="row spread" style={{ padding: 12 }}>
              <Button disabled={result.offset === 0 || busy} onClick={() => run(Math.max(0, result.offset - PAGE), result.ran)}>
                Previous
              </Button>
              <span className="small muted">
                Page {Math.floor(result.offset / PAGE) + 1} of {pages}
              </span>
              <Button disabled={result.offset + PAGE >= result.total || busy} onClick={() => run(result.offset + PAGE, result.ran)}>
                Next
              </Button>
            </div>
          )}
        </Card>
      )}
      {open && <RecordModal id={open} matter={matter} onClose={() => setOpen(null)} onChange={() => result && run(result.offset, result.ran, true)} />}
      {holding && result && (
        <NewHold
          matter={matter}
          criteria={toBody(result.ran)}
          onClose={() => setHolding(false)}
          onDone={(h) => {
            setHolding(false);
            setNote(`Legal hold "${h.name}" placed on ${h.records ?? 0} records.`);
            onChange();
            run(result.offset, result.ran, true);
          }}
        />
      )}
    </>
  );
}

function RecordModal({ id, matter, onClose, onChange }: { id: string; matter: string; onClose: () => void; onChange: () => void }) {
  const rec = useLoad(() => api.get<RecordFull>(`/api/discovery/records/${id}?matter=${encodeURIComponent(matter)}`), [id]);
  const holds = useLoad(() => api.get<Hold[]>("/api/discovery/holds"));
  const [target, setTarget] = useState("");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const r = rec.data;
  const active = (holds.data || []).filter((h) => h.status === "active");

  const addToHold = async () => {
    try {
      await api.post(`/api/discovery/holds/${target}/records`, { add: [id] });
      setMsg({ tone: "ok", text: "Added to the hold." });
      rec.reload();
      onChange();
    } catch (e) {
      setMsg({ tone: "bad", text: (e as Error).message });
    }
  };

  return (
    <Modal title="Prompt record" onClose={onClose} footer={<Button onClick={onClose}>Close</Button>}>
      <Alert>{rec.error}</Alert>
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {r && (
        <div className="stack">
          <div className="row" style={{ gap: 6 }}>
            <Badge tone={r.verification.link_ok && r.verification.content_ok ? "ok" : "bad"}>
              {r.verification.link_ok && r.verification.content_ok ? "Integrity verified" : "Integrity check failed"}
            </Badge>
            {r.purged_at && <Badge tone="muted">Content purged {when(r.purged_at)}</Badge>}
            {r.holds.map((h) => (
              <Badge key={h.id} tone="warn">
                Hold: {h.name} ({h.matter})
              </Badge>
            ))}
          </div>
          <table className="small">
            <tbody>
              {(
                [
                  ["When", new Date(r.received_at).toLocaleString()],
                  ["Person", r.user || "unknown"],
                  ["Key", `${r.key_alias}${r.posterra_key_id ? ` (Posterra key ${r.posterra_key_id})` : ""}${r.key_owner_type ? `, ${r.key_owner_type} key` : ""}`],
                  ["Agent", r.agent_name ? `${r.agent_name} (${r.agent_id})` : r.agent_id || "none"],
                  ["Workspace", r.workspace || "none"],
                  ["Model", `${r.model_alias} → ${r.model}${r.provider ? ` (${r.provider})` : ""}`],
                  ["Tokens", `${r.prompt_tokens} in, ${r.completion_tokens} out`],
                  ["Request id", r.request_id],
                ] as [string, string][]
              ).map(([k, v]) => (
                <tr key={k}>
                  <th style={{ width: 120 }}>{k}</th>
                  <td style={{ overflowWrap: "anywhere" }}>{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!r.purged_at && (
            <>
              <h3 style={{ margin: "8px 0 0" }}>Conversation</h3>
              {(r.prompt || []).map((m, i) => (
                <div key={i} className="secret small" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                  <strong>{m.role ?? "message"}</strong>
                  {"\n"}
                  {textOf(m.content)}
                </div>
              ))}
              <div className="secret small" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                <strong>response</strong>
                {"\n"}
                {r.response || r.error || "(none)"}
              </div>
            </>
          )}
          <details>
            <summary className="small">Hashes</summary>
            <div className="small mono" style={{ overflowWrap: "anywhere" }}>
              <div>content {r.content_sha256}</div>
              <div>previous {r.prev_chain_sha256}</div>
              <div>chain {r.chain_sha256}</div>
            </div>
          </details>
          {active.length > 0 && (
            <div className="row" style={{ flexWrap: "nowrap" }}>
              <select value={target} onChange={(e) => setTarget(e.target.value)} aria-label="Legal hold">
                <option value="">Add to a legal hold…</option>
                {active.map((h) => (
                  <option key={h.id} value={h.id}>
                    {h.name} ({h.matter})
                  </option>
                ))}
              </select>
              <Button disabled={!target} onClick={addToHold}>
                Add
              </Button>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

function NewHold({ matter, criteria, onClose, onDone }: { matter: string; criteria: Record<string, unknown>; onClose: () => void; onDone: (h: Hold) => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [custodians, setCustodians] = useState(((criteria.users as string[]) || []).join(", "));
  const [error, setError] = useState("");
  const save = async () => {
    setError("");
    try {
      onDone(await api.post<Hold>("/api/discovery/holds", { name, matter, description, criteria, custodians: list(custodians) }));
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Modal
      title="Place a legal hold"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={name.trim().length < 2}>
            Place hold
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <p className="small">
        Records matching <strong>{describeCriteria(criteria)}</strong> won't be purged by retention while this hold is active, including records recorded later that match.
      </p>
      <div className="form-grid">
        <Field label="Name">
          <input value={name} onChange={(e) => setName(e.target.value)} autoFocus placeholder="Acme litigation hold" />
        </Field>
        <Field label="Custodians" hint="People whose records are held (for the record)">
          <input value={custodians} onChange={(e) => setCustodians(e.target.value)} />
        </Field>
        <div className="full">
          <Field label="Notes">
            <textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={3} />
          </Field>
        </div>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------

function HoldsTab({ matter, ready, onChange }: { matter: string; ready: boolean; onChange: () => void }) {
  const { data, error, reload } = useLoad(() => api.get<Hold[]>("/api/discovery/holds"));
  const [releasing, setReleasing] = useState<Hold | null>(null);
  const [reason, setReason] = useState("");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [maskPii, setMaskPii] = useState(false);

  const exportHold = async (h: Hold) => {
    setMsg(null);
    try {
      const { name, sha } = await download("/api/discovery/export", { matter, hold_id: h.id, redact_pii: maskPii });
      setMsg({ tone: "ok", text: `Downloaded ${name}. SHA-256 of the file: ${sha}` });
    } catch (e) {
      setMsg({ tone: "bad", text: (e as Error).message });
    }
  };

  const release = async () => {
    if (!releasing) return;
    try {
      await api.post(`/api/discovery/holds/${releasing.id}/release`, { reason });
      setMsg({ tone: "ok", text: `Released "${releasing.name}". Its records follow normal retention again.` });
      setReleasing(null);
      setReason("");
      reload();
      onChange();
    } catch (e) {
      setMsg({ tone: "bad", text: (e as Error).message });
    }
  };

  return (
    <>
      <Alert>{error}</Alert>
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card className="flush" title="Legal holds" actions={
          <>
            <span className="small muted">Place a hold from search results.</span>
            <label className="small">
              <input type="checkbox" checked={maskPii} onChange={(e) => setMaskPii(e.target.checked)} /> Mask PII in exports
            </label>
          </>
        }>
        {data && data.length === 0 && <Empty>No legal holds yet.</Empty>}
        {data && data.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Hold</th>
                  <th>Covers</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.map((h) => (
                  <tr key={h.id}>
                    <td>
                      <div>
                        <strong>{h.name}</strong>
                      </div>
                      <div className="small muted">
                        {h.matter} · by {h.created_by} {when(h.created_at)}
                      </div>
                      {h.custodians.length > 0 && <div className="small">Custodians: {h.custodians.join(", ")}</div>}
                    </td>
                    <td className="small">
                      <div>{describeCriteria(h.criteria)}</div>
                      {h.record_ids.length > 0 && <div>+ {h.record_ids.length} records added by hand</div>}
                      {h.records != null && <div className="muted">{h.records.toLocaleString()} records now</div>}
                    </td>
                    <td>
                      {h.status === "active" ? (
                        <Badge tone="warn">Active</Badge>
                      ) : (
                        <span title={h.release_reason}>
                          <Badge tone="muted">Released {when(h.released_at)}</Badge>
                        </span>
                      )}
                    </td>
                    <td className="actions-cell">
                      <Button variant="ghost" disabled={!ready} onClick={() => exportHold(h)} title={ready ? undefined : "Enter the matter first"}>
                        Export
                      </Button>
                      {h.status === "active" && (
                        <Button variant="ghost" onClick={() => setReleasing(h)}>
                          Release
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {releasing && (
        <Modal
          title={`Release "${releasing.name}"`}
          onClose={() => setReleasing(null)}
          footer={
            <>
              <Button onClick={() => setReleasing(null)}>Cancel</Button>
              <Button variant="danger" onClick={release} disabled={reason.trim().length < 3}>
                Release hold
              </Button>
            </>
          }
        >
          <p className="small">
            Its {releasing.records?.toLocaleString() ?? ""} records go back to normal retention, so expired ones can be purged on the next run. This can't be undone for records that get purged.
          </p>
          <Field label="Reason (recorded)">
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} placeholder="Matter settled, counsel approved release on …" />
          </Field>
        </Modal>
      )}
    </>
  );
}

function ExportsTab() {
  const { data, error } = useLoad(() => api.get<ExportEntry[]>("/api/discovery/exports"));
  const [manifest, setManifest] = useState("");
  const [signature, setSignature] = useState("");
  const [check, setCheck] = useState<{ signature_ok: boolean; recorded: boolean; export_id: string | null; exported_by: string | null } | null>(null);
  const [checkError, setCheckError] = useState("");
  const verify = async () => {
    setCheck(null);
    setCheckError("");
    try {
      setCheck(await api.post("/api/discovery/exports/verify", { manifest, signature }));
    } catch (e) {
      setCheckError((e as Error).message);
    }
  };
  return (
    <>
      <Alert>{error}</Alert>
      <Card className="flush" title="Exports produced">
        {data && data.length === 0 && <Empty>No exports yet.</Empty>}
        {data && data.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Matter</th>
                  <th>Records</th>
                  <th>File SHA-256</th>
                </tr>
              </thead>
              <tbody>
                {data.map((e) => (
                  <tr key={e.id}>
                    <td className="small">
                      {new Date(e.created_at).toLocaleString()}
                      <div className="muted">by {e.created_by}</div>
                    </td>
                    <td>
                      {e.matter}
                      <div className="small muted">{describeCriteria(e.criteria)}</div>
                    </td>
                    <td className="num">
                      {e.records.toLocaleString()} {e.pii_redacted && <Badge tone="info">PII masked</Badge>}
                    </td>
                    <td className="small mono" title={e.archive_sha256}>
                      {short(e.archive_sha256)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Card title="Check an export">
        <p className="small">Paste manifest.json and manifest.sig from an export to confirm it was produced by this Posterra and hasn't been changed.</p>
        <div className="form-grid">
          <div className="full">
            <Field label="manifest.json">
              <textarea rows={5} value={manifest} onChange={(e) => setManifest(e.target.value)} className="mono" />
            </Field>
          </div>
          <Field label="manifest.sig">
            <input value={signature} onChange={(e) => setSignature(e.target.value)} className="mono" />
          </Field>
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          <Button onClick={verify} disabled={!manifest || signature.trim().length < 64}>
            Check
          </Button>
        </div>
        <Alert>{checkError}</Alert>
        {check && (
          <Alert tone={check.signature_ok && check.recorded ? "ok" : "bad"}>
            {check.signature_ok && check.recorded
              ? `Genuine and unchanged: export ${check.export_id} by ${check.exported_by}.`
              : check.signature_ok
                ? "The signature is valid but this manifest isn't in the export register."
                : "The signature doesn't match. The manifest was changed or didn't come from this Posterra."}
          </Alert>
        )}
      </Card>
    </>
  );
}

function AuditTab({ matter }: { matter: string }) {
  const [onlyMatter, setOnlyMatter] = useState(false);
  const { data, error, reload } = useLoad(
    () => api.get<AuditEntry[]>(`/api/discovery/audit?limit=500${onlyMatter && matter ? `&matter=${encodeURIComponent(matter)}` : ""}`),
    [onlyMatter, matter],
  );
  const [open, setOpen] = useState<number | null>(null);
  return (
    <>
      <Alert>{error}</Alert>
      <Card
        className="flush"
        title="Who did what in legal discovery"
        actions={
          <>
            <label className="small">
              <input type="checkbox" checked={onlyMatter} onChange={(e) => setOnlyMatter(e.target.checked)} /> Only this matter
            </label>
            <Button onClick={reload}>Refresh</Button>
          </>
        }
      >
        {data && data.length === 0 && <Empty>Nothing yet.</Empty>}
        {data && data.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Who</th>
                  <th>Action</th>
                  <th>Matter / target</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.map((e) => (
                  <Fragment key={e.id}>
                    <tr>
                      <td className="small">{new Date(e.at).toLocaleString()}</td>
                      <td>{e.actor}</td>
                      <td>
                        <span className="mono small">{e.action.replace("discovery.", "")}</span> {e.outcome !== "ok" && <Badge tone="bad">{e.outcome}</Badge>}
                      </td>
                      <td className="small">{String((e.detail as { matter?: string })?.matter ?? e.target ?? "")}</td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => setOpen(open === e.id ? null : e.id)}>
                          {open === e.id ? "Hide" : "Details"}
                        </Button>
                      </td>
                    </tr>
                    {open === e.id && (
                      <tr>
                        <td colSpan={5}>
                          <pre className="secret small" style={{ margin: 0, whiteSpace: "pre-wrap" }}>
                            {JSON.stringify(e.detail, null, 2)}
                          </pre>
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

function IntegrityTab() {
  const [result, setResult] = useState<{ ok: boolean; checked: number; purged: number; head: string; problems: { record_id: string; problem: string }[]; verified_at: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async () => {
    setBusy(true);
    setError("");
    try {
      setResult(await api.get("/api/discovery/integrity"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card title="Record integrity">
      <p className="small">
        Every record carries a SHA-256 of its content and is chained to the record before it. Checking the chain proves that no record was changed, removed or
        inserted after it was recorded. Retention removes content but keeps the hashes, so the chain still checks out.
      </p>
      <Button variant="primary" onClick={run} disabled={busy}>
        {busy ? "Checking…" : "Check the whole chain"}
      </Button>
      <Alert>{error}</Alert>
      {result && (
        <div style={{ marginTop: 12 }}>
          <Alert tone={result.ok ? "ok" : "bad"}>
            {result.ok
              ? `All ${result.checked.toLocaleString()} records check out (${result.purged.toLocaleString()} purged).`
              : `${result.problems.length} problem${result.problems.length === 1 ? "" : "s"} found in ${result.checked.toLocaleString()} records.`}
          </Alert>
          <div className="small mono" style={{ overflowWrap: "anywhere" }}>
            Chain head {result.head}
          </div>
          {result.problems.length > 0 && (
            <ul className="small">
              {result.problems.map((p, i) => (
                <li key={i}>
                  <span className="mono">{p.record_id}</span>: {p.problem}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}
