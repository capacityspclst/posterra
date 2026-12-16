// Gateway: the aliases agents and people call, which models answer each one,
// their fallbacks, a test call, recent spend, and the keys tab (./Keys.tsx).

import { useState } from "react";
import { type AliasEntry, api, type ModelServer, type SpendRow } from "../api";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, statusTone, usd, useLoad, when } from "../ui";
import Keys from "./Keys";

/** What GET /api/gateway returns. */
export interface GatewayData {
  gateway: { reachable: boolean; error: string };
  aliases: AliasEntry[];
}

/** The result of a test call to an alias. */
export interface TestResult {
  ok: boolean;
  latency_ms: number;
  answer: string;
  served_by: string;
  error: string;
}

/** The Gateway page, with aliases and keys as tabs. */
export default function Gateway({ keyRequests = 0, openApprovals }: { keyRequests?: number; openApprovals?: () => void }) {
  // /gateway#keys opens the keys tab
  const [tab, setTab] = useState<"aliases" | "keys" | "calls">(() => (window.location.hash === "#keys" ? "keys" : "aliases"));
  return (
    <>
      <PageHeader
        title="Gateway"
        lead="Agents and people only ask for an alias like agent-default. Here you decide which model answers, what happens when it fails, and who may use how much."
      />
      <div className="tabs" role="tablist">
        {(
          [
            ["aliases", "Aliases and fallbacks"],
            ["keys", "Keys and budgets"],
            ["calls", "Recent calls"],
          ] as const
        ).map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id} className={`tab ${tab === id ? "active" : ""}`} onClick={() => setTab(id)}>
            {label}
          </button>
        ))}
      </div>
      {tab === "aliases" && <Aliases />}
      {tab === "keys" && <Keys keyRequests={keyRequests} openApprovals={openApprovals} />}
      {tab === "calls" && <Calls />}
    </>
  );
}

function Aliases() {
  const { data, error, reload } = useLoad(() => api.get<GatewayData>("/api/gateway"));
  const models = useLoad(() => api.get<{ servers: ModelServer[] }>("/api/models"));
  const [editing, setEditing] = useState<AliasEntry | "new" | null>(null);
  const [addingFallback, setAddingFallback] = useState(false);
  const [tests, setTests] = useState<Record<string, TestResult | "running">>({});
  const [message, setMessage] = useState("");

  const test = async (name: string) => {
    setTests((t) => ({ ...t, [name]: "running" }));
    try {
      const r = await api.post<TestResult>(`/api/gateway/aliases/${name}/test`);
      setTests((t) => ({ ...t, [name]: r }));
    } catch (e) {
      setTests((t) => ({ ...t, [name]: { ok: false, latency_ms: 0, answer: "", served_by: "", error: (e as Error).message } }));
    }
  };

  return (
    <>
      <Alert>{error}</Alert>
      {data && !data.gateway.reachable && <Alert>We couldn't reach the gateway. Your settings are saved and will be applied when it is back. {data.gateway.error}</Alert>}
      <Alert tone="ok">{message}</Alert>
      <Card
        className="flush"
        title="Aliases"
        actions={
          <>
            <Button onClick={() => setAddingFallback(true)} disabled={!data || !models.data}>
              Set up local fallback
            </Button>
            <Button variant="primary" onClick={() => setEditing("new")}>
              New alias
            </Button>
          </>
        }
      >
        {data && data.aliases.length === 0 && <Empty>No aliases yet. Create agent-default so builders have a model to pick.</Empty>}
        {data && data.aliases.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Alias</th>
                  <th>Answered by</th>
                  <th>If it fails, try</th>
                  <th>Check</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.aliases.map((a) => {
                  const t = tests[a.name];
                  return (
                    <tr key={a.name}>
                      <td>
                        <span className="chip chip-alias">{a.name}</span>
                        <div className="muted small">
                          {a.type === "embedding" ? "Embedding" : "Chat"}
                          {a.description && ` · ${a.description}`}
                        </div>
                      </td>
                      <td>
                        <div className="stack" style={{ gap: 4 }}>
                          {a.models.length === 0 && <Badge tone="bad">No model</Badge>}
                          {a.models.map((m) => (
                            <span key={m.id} className="row">
                              <span className="chip chip-model">{m.name}</span>
                              <span className="muted small">{m.server}</span>
                              {m.status !== "ready" && <Badge tone={statusTone(m.status)}>{m.status}</Badge>}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td>
                        {a.fallbacks.length ? (
                          <span className="pipeline">
                            {a.fallbacks.map((f, i) => (
                              <span key={f} className="row">
                                {i > 0 && <span className="arrow">→</span>}
                                <span className="chip chip-alias">{f}</span>
                              </span>
                            ))}
                          </span>
                        ) : (
                          <span className="muted">Nothing</span>
                        )}
                      </td>
                      <td style={{ maxWidth: 320 }}>
                        {t === "running" && <span className="muted">Asking the model…</span>}
                        {t && t !== "running" && (
                          <div className="small">
                            <Badge tone={t.ok ? "ok" : "bad"}>{t.ok ? `${t.latency_ms} ms` : "Failed"}</Badge>{" "}
                            {t.ok ? (
                              <>
                                <span className="muted">via {t.served_by}</span>
                                <div>{t.answer}</div>
                              </>
                            ) : (
                              <div>We couldn't reach the model. {t.error}</div>
                            )}
                          </div>
                        )}
                      </td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => test(a.name)} disabled={t === "running"}>
                          Test
                        </Button>
                        <Button variant="ghost" onClick={() => setEditing(a)}>
                          Edit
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
      {addingFallback && data && models.data && (
        <LocalFallback
          aliases={data.aliases}
          servers={models.data.servers}
          onClose={() => setAddingFallback(false)}
          onDone={(text) => {
            setAddingFallback(false);
            setMessage(text);
            reload();
          }}
        />
      )}
      {editing && data && models.data && (
        <EditAlias
          alias={editing === "new" ? null : editing}
          aliases={data.aliases}
          servers={models.data.servers}
          onClose={() => setEditing(null)}
          onDone={(text) => {
            setEditing(null);
            setMessage(text);
            reload();
          }}
        />
      )}
    </>
  );
}

function LocalFallback({ aliases, servers, onClose, onDone }: {
  aliases: AliasEntry[];
  servers: ModelServer[];
  onClose: () => void;
  onDone: (text: string) => void;
}) {
  const cloudIds = new Set(servers.filter((server) => server.kind === "cloud").flatMap((server) => server.models.map((model) => model.id)));
  const cloudAliases = aliases.filter((alias) => alias.type === "chat" && alias.models.length > 0 && alias.models.every((model) => cloudIds.has(model.id)));
  const localModels = servers
    .filter((server) => server.kind !== "cloud" && server.reachable)
    .flatMap((server) => server.models
      .filter((model) => model.type === "chat" && model.status === "ready")
      .map((model) => ({ ...model, server: server.name })));
  const [primary, setPrimary] = useState(cloudAliases[0]?.name ?? "");
  const [modelId, setModelId] = useState(localModels[0]?.id ?? "");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const result = await api.post<{ fallback: string }>(`/api/gateway/aliases/${primary}/local-fallback`, { model_id: modelId });
      onDone(`${primary} now tries ${result.fallback} first when the cloud route fails. Use Test on the local alias to check that the local model responds.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal title="Set up local fallback" onClose={onClose} footer={
      <>
        <Button onClick={onClose}>Close</Button>
        <Button variant="primary" onClick={save} disabled={saving || !primary || !modelId}>
          {saving ? "Saving…" : "Save local fallback"}
        </Button>
      </>
    }>
      <Alert>{error}</Alert>
      <p>Keep using the same chat alias. When the provider returns a retryable error such as a quota or rate-limit error, the gateway can try your local model.</p>
      {cloudAliases.length > 0 ? (
        <Field label="Cloud chat alias">
          <select value={primary} onChange={(event) => setPrimary(event.target.value)}>
            {cloudAliases.map((alias) => <option key={alias.name}>{alias.name}</option>)}
          </select>
        </Field>
      ) : <p><a href="/models#cloud">Connect a cloud provider</a> and assign a chat model to an alias first.</p>}
      {localModels.length > 0 ? (
        <Field label="Ready local chat model">
          <select value={modelId} onChange={(event) => setModelId(event.target.value)}>
            {localModels.map((model) => <option key={model.id} value={model.id}>{model.served_name} · {model.server}</option>)}
          </select>
        </Field>
      ) : <p>Make a chat model available under <a href="/models">Models → Local models</a> first.</p>}
      <p className="small muted">Posterra key budgets and model permissions still apply. If a restricted key needs access to the local alias, update it under Keys and budgets.</p>
    </Modal>
  );
}

function EditAlias({
  alias,
  aliases,
  servers,
  onClose,
  onDone,
}: {
  alias: AliasEntry | null;
  aliases: AliasEntry[];
  servers: ModelServer[];
  onClose: () => void;
  onDone: (text: string) => void;
}) {
  const [name, setName] = useState(alias?.name ?? "");
  const [type, setType] = useState<"chat" | "embedding">(alias?.type ?? "chat");
  const [description, setDescription] = useState(alias?.description ?? "");
  const [modelIds, setModelIds] = useState<string[]>(alias?.models.map((m) => m.id) ?? []);
  const [fallbacks, setFallbacks] = useState<string[]>(alias?.fallbacks ?? []);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const candidates = servers.flatMap((s) => s.models.filter((m) => m.type === type).map((m) => ({ ...m, server: s.name })));
  const otherAliases = aliases.filter((a) => a.name !== name && a.type === type).map((a) => a.name);

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      await api.put(`/api/gateway/aliases/${name}`, { type, description, model_ids: modelIds, fallbacks });
      onDone(`${name} updated. Agents using it switch over on their next request, with no change on their side.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const remove = async () => {
    try {
      await api.del(`/api/gateway/aliases/${name}`);
      onDone(`${name} deleted.`);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal
      title={alias ? `Edit ${alias.name}` : "New alias"}
      onClose={onClose}
      footer={
        <>
          {alias && (
            <span style={{ marginRight: "auto" }}>
              {confirmDelete ? (
                <Button variant="danger" onClick={remove}>
                  Yes, delete {alias.name}
                </Button>
              ) : (
                <Button variant="ghost" onClick={() => setConfirmDelete(true)}>
                  Delete alias
                </Button>
              )}
            </span>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={!name || saving}>
            Save and apply
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="Alias" hint="What agents ask for. Lowercase, numbers and dashes.">
          <input value={name} onChange={(e) => setName(e.target.value)} disabled={!!alias} placeholder="agent-default" autoFocus={!alias} />
        </Field>
        <Field label="Kind">
          <select value={type} onChange={(e) => { setType(e.target.value as "chat" | "embedding"); setModelIds([]); setFallbacks([]); }} disabled={!!alias}>
            <option value="chat">Chat</option>
            <option value="embedding">Embedding</option>
          </select>
        </Field>
        <div className="full">
          <Field label="Description (optional)">
            <input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Good default for most agents" />
          </Field>
        </div>
        <div className="full">
          <Field label="Answered by" hint="Pick one model, or several to share the load between them.">
            <div className="stack" style={{ gap: 6 }}>
              {candidates.length === 0 && <span className="muted">No {type} models yet. Add one on the Models page.</span>}
              {candidates.map((m) => (
                <label key={m.id} className="row">
                  <input
                    type="checkbox"
                    checked={modelIds.includes(m.id)}
                    onChange={(e) => setModelIds(e.target.checked ? [...modelIds, m.id] : modelIds.filter((x) => x !== m.id))}
                  />
                  <span className="chip chip-model">{m.served_name}</span>
                  <span className="muted small">{m.server}</span>
                  {m.status !== "ready" && <Badge tone={statusTone(m.status)}>{m.status}</Badge>}
                </label>
              ))}
            </div>
          </Field>
        </div>
        <div className="full">
          <Field label="If it fails, try these aliases in order">
            <div className="stack" style={{ gap: 6 }}>
              {fallbacks.map((f, i) => (
                <div key={f} className="row">
                  <span className="muted num">{i + 1}.</span>
                  <span className="chip chip-alias">{f}</span>
                  <Button variant="ghost" onClick={() => setFallbacks(fallbacks.filter((x) => x !== f))}>
                    Remove
                  </Button>
                </div>
              ))}
              {otherAliases.filter((a) => !fallbacks.includes(a)).length > 0 && (
                <select value="" onChange={(e) => e.target.value && setFallbacks([...fallbacks, e.target.value])}>
                  <option value="">Add a fallback…</option>
                  {otherAliases
                    .filter((a) => !fallbacks.includes(a))
                    .map((a) => (
                      <option key={a} value={a}>
                        {a}
                      </option>
                    ))}
                </select>
              )}
            </div>
          </Field>
        </div>
      </div>
    </Modal>
  );
}

function Calls() {
  const { data, error, reload } = useLoad(() => api.get<SpendRow[]>("/api/gateway/spend"), [], 15000);
  return (
    <>
      <Alert>{error}</Alert>
      <Card className="flush" title="Recent calls through the gateway" actions={<Button onClick={reload}>Refresh</Button>}>
        {data && data.length === 0 && <Empty>No calls yet. They show up here within a minute of being made.</Empty>}
        {data && data.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Key</th>
                  <th>Alias</th>
                  <th>Answered by</th>
                  <th>Tokens</th>
                  <th>Cost</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {data.map((r, i) => (
                  <tr key={i}>
                    <td className="small">{when(r.at)}</td>
                    <td className="mono small">{r.key_alias || "admin / builder"}</td>
                    <td>
                      <span className="chip chip-alias">{r.alias}</span>
                    </td>
                    <td className="mono small">{r.model}</td>
                    <td className="num">{r.tokens}</td>
                    <td className="num">{usd(r.spend_usd)}</td>
                    <td>
                      <Badge tone={r.status === "success" ? "ok" : "bad"}>{r.status === "success" ? "OK" : "Failed"}</Badge>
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
