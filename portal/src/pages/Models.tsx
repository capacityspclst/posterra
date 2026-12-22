// Models: local model servers and their models, cloud provider accounts
// (./Providers.tsx), and each model's status.

import { useState } from "react";
import { api, type ModelEntry, type ModelServer, type ProviderAccount, type ProviderCatalogEntry } from "../api";
import { Alert, Badge, bytes, Button, Card, Empty, Field, Meter, Modal, PageHeader, statusTone, useLoad } from "../ui";
import Providers from "./Providers";

interface ModelsData {
  servers: ModelServer[];
  can_deploy_vllm: boolean;
}

const KIND_LABEL: Record<ModelServer["kind"], string> = {
  ollama: "Ollama",
  openai: "Existing server (OpenAI-compatible)",
  "vllm-managed": "vLLM on this cluster",
  cloud: "Cloud provider",
};

function memory(m: ModelEntry): string {
  const live = m.live ?? {};
  if (live.memory_bytes) return `${bytes(live.memory_bytes)} loaded${live.gpu_memory_bytes ? ` (${bytes(live.gpu_memory_bytes)} GPU)` : ""}`;
  if (live.size_bytes) return `${bytes(live.size_bytes)} on disk, not loaded`;
  return "";
}

/** The Models page. */
export default function Models() {
  const { data, error, reload } = useLoad(() => api.get<ModelsData>("/api/models"), [], 8000);
  const cloud = useLoad(() => api.get<{ catalog: ProviderCatalogEntry[]; accounts: ProviderAccount[] }>("/api/providers"));
  const [tab, setTab] = useState<"local" | "cloud">(window.location.hash === "#cloud" ? "cloud" : "local");
  const [adding, setAdding] = useState<{ serverId?: string; source?: string } | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [busy, setBusy] = useState("");

  const act = async (label: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(label);
    setMessage(null);
    try {
      await fn();
      setMessage({ tone: "ok", text: ok });
      await reload();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    } finally {
      setBusy("");
    }
  };

  const servers = (data?.servers ?? []).filter((s) => s.kind !== "cloud");
  const total = servers.reduce((a, s) => a + s.models.length, 0);

  return (
    <>
      <PageHeader
        title="Models"
        lead="The models Posterra can use: local ones on your GPUs and frontier models from cloud providers. Builders never see these names, only the gateway aliases."
        actions={
          tab === "local" && (
          <>
            <Button onClick={() => setConnecting(true)}>Connect a server</Button>
            <Button variant="primary" onClick={() => setAdding({})} disabled={!servers.length}>
              Add a model
            </Button>
          </>
          )
        }
      />
      <div className="tabs" role="tablist">
        {(
          [
            ["local", "Local models"],
            ["cloud", `Cloud providers${cloud.data?.accounts.length ? ` (${cloud.data.accounts.length})` : ""}`],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            role="tab"
            aria-selected={tab === id}
            className={`tab ${tab === id ? "active" : ""}`}
            onClick={() => {
              setTab(id);
              window.history.replaceState({}, "", id === "cloud" ? "#cloud" : window.location.pathname);
            }}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === "cloud" && (
        <>
          <Alert>{cloud.error}</Alert>
          <Providers data={cloud.data} reload={() => { cloud.reload(); reload(); }} />
        </>
      )}
      {tab === "local" && (
      <>
      <Alert>{error}</Alert>
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      {data && total === 0 && (
        <Card>
          <Empty>No models connected yet. Add one to make it available to builders.</Empty>
        </Card>
      )}
      <div className="stack">
        {servers.map((s) => (
          <Card
            key={s.id}
            className="flush"
            title={
              <span className="row">
                {s.name}
                <Badge tone={s.reachable ? "ok" : "bad"}>{s.reachable ? "Connected" : "Not reachable"}</Badge>
                <span className="muted small">
                  {KIND_LABEL[s.kind]}
                  {s.version && ` ${s.version}`}
                  {s.url && <> · <code>{s.url}</code></>}
                </span>
              </span>
            }
            actions={
              <>
                <Button variant="ghost" onClick={() => setAdding({ serverId: s.id })}>
                  {s.kind === "ollama" ? "Pull a model" : s.kind === "vllm-managed" ? "Deploy a model" : "Add a served model"}
                </Button>
                {s.kind !== "vllm-managed" && s.models.length === 0 && (
                  <Button variant="danger" disabled={!!busy} onClick={() => act("srv", () => api.del(`/api/models/servers/${s.id}`), `${s.name} disconnected.`)}>
                    Disconnect
                  </Button>
                )}
              </>
            }
          >
            {!s.reachable && s.error && (
              <div style={{ padding: "0 16px" }}>
                <Alert>We couldn't reach this server: {s.error}</Alert>
              </div>
            )}
            {s.models.length === 0 ? (
              <Empty>No models on this server yet.</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Status</th>
                      <th>Used by</th>
                      <th>Memory</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {s.models.map((m) => (
                      <tr key={m.id}>
                        <td>
                          <span className="chip chip-model">{m.served_name}</span>
                          <div className="muted small">
                            {m.type === "embedding" ? "Embedding" : "Chat"}
                            {m.source !== m.served_name && <> · {m.source}</>}
                            {m.live?.max_model_len ? <> · context {m.live.max_model_len.toLocaleString()}</> : null}
                          </div>
                        </td>
                        <td>
                          <Badge tone={statusTone(m.status)}>{m.status}</Badge>
                          {m.status !== "ready" && m.status_detail && <div className="muted small">{m.status_detail}</div>}
                          {m.status === "ready" && m.present_on_server === false && s.reachable && (
                            <div className="small" style={{ color: "hsl(var(--posterra-warning))" }}>Not found on the server</div>
                          )}
                        </td>
                        <td>
                          {m.used_by.length ? (
                            <span className="row">{m.used_by.map((a) => <span key={a} className="chip chip-alias">{a}</span>)}</span>
                          ) : (
                            <span className="muted">Not used</span>
                          )}
                        </td>
                        <td>
                          {m.live?.kv_cache_used_pct != null ? (
                            <Meter value={m.live.kv_cache_used_pct} max={100} label={`KV cache ${m.live.kv_cache_used_pct}%`} />
                          ) : (
                            <span className="small">{memory(m)}</span>
                          )}
                        </td>
                        <td className="actions-cell">
                          {s.kind === "vllm-managed" && m.status === "ready" && (
                            <Button variant="ghost" disabled={!!busy} onClick={() => act(m.id, () => api.post(`/api/models/${m.id}/stop`), `${m.served_name} is stopping.`)}>
                              Stop
                            </Button>
                          )}
                          {s.kind === "vllm-managed" && m.status === "stopped" && (
                            <Button variant="ghost" disabled={!!busy} onClick={() => act(m.id, () => api.post(`/api/models/${m.id}/start`), `${m.served_name} is starting.`)}>
                              Start
                            </Button>
                          )}
                          {s.kind === "ollama" && m.status === "failed" && (
                            <Button variant="ghost" disabled={!!busy} onClick={() => act(m.id, () => api.post(`/api/models/${m.id}/retry`), `Downloading ${m.served_name} again.`)}>
                              Retry
                            </Button>
                          )}
                          <Button
                            variant="danger"
                            disabled={!!busy || m.used_by.length > 0}
                            title={m.used_by.length ? "Point its aliases at another model first" : undefined}
                            onClick={() => {
                              if (window.confirm(`Remove ${m.served_name}?${s.kind === "ollama" ? " This also deletes it from the Ollama server." : ""}`))
                                act(m.id, () => api.del(`/api/models/${m.id}`), `${m.served_name} removed.`);
                            }}
                          >
                            Remove
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {s.untracked.length > 0 && (
              <div className="row small" style={{ padding: "0 16px 14px" }}>
                <span className="muted">Also on this server:</span>
                {s.untracked.map((n) => (
                  <button key={n} className="chip" style={{ cursor: "pointer" }} onClick={() => setAdding({ serverId: s.id, source: n })}>
                    + {n}
                  </button>
                ))}
              </div>
            )}
          </Card>
        ))}
      </div>
      </>
      )}
      {adding && data && (
        <AddModel
          servers={servers}
          initialServer={adding.serverId}
          initialSource={adding.source}
          onClose={() => setAdding(null)}
          onDone={(text) => {
            setAdding(null);
            setMessage({ tone: "ok", text });
            reload();
          }}
        />
      )}
      {connecting && (
        <ConnectServer
          onClose={() => setConnecting(false)}
          onDone={(text, tone) => {
            setConnecting(false);
            setMessage({ tone, text });
            reload();
          }}
        />
      )}
    </>
  );
}

function AddModel({
  servers,
  initialServer,
  initialSource,
  onClose,
  onDone,
}: {
  servers: ModelServer[];
  initialServer?: string;
  initialSource?: string;
  onClose: () => void;
  onDone: (text: string) => void;
}) {
  const [serverId, setServerId] = useState(initialServer ?? servers[0]?.id ?? "");
  const [source, setSource] = useState(initialSource ?? "");
  const [type, setType] = useState<"chat" | "embedding">("chat");
  const [gpuShare, setGpuShare] = useState("0.3");
  const [maxLen, setMaxLen] = useState("16384");
  const [toolParser, setToolParser] = useState("hermes");
  const [search, setSearch] = useState<{ id: string; downloads: number; gated: boolean }[] | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const server = servers.find((s) => s.id === serverId);
  const kind = server?.kind;

  const submit = async () => {
    setSaving(true);
    setError("");
    try {
      const body: Record<string, unknown> = { server_id: serverId, source: source.trim(), type };
      if (kind === "vllm-managed") {
        body.gpu_memory_utilization = Number(gpuShare);
        body.max_model_len = Number(maxLen);
        if (toolParser) body.tool_parser = toolParser;
      }
      await api.post("/api/models", body);
      onDone(
        kind === "ollama"
          ? `Downloading ${source}. It becomes usable as soon as the download finishes.`
          : kind === "vllm-managed"
            ? `Deploying ${source} on vLLM. Large models can take several minutes to load.`
            : `${source} added.`,
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const doSearch = async () => {
    setError("");
    try {
      setSearch(await api.get(`/api/models/catalog/huggingface?q=${encodeURIComponent(source)}`));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal
      title="Add a model"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={submit} disabled={!source.trim() || saving}>
            {kind === "ollama" ? "Pull model" : kind === "vllm-managed" ? "Deploy model" : "Add model"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="Where it runs">
          <select value={serverId} onChange={(e) => setServerId(e.target.value)}>
            {servers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Kind">
          <select value={type} onChange={(e) => setType(e.target.value as "chat" | "embedding")}>
            <option value="chat">Chat (for agents)</option>
            <option value="embedding">Embedding (for knowledge search)</option>
          </select>
        </Field>
        <div className="full">
          <Field
            label={kind === "vllm-managed" ? "Hugging Face model" : kind === "ollama" ? "Ollama model" : "Model name the server serves"}
            hint={
              kind === "ollama" ? (
                <>For example qwen3:8b or bge-m3. Browse names at ollama.com/library.</>
              ) : kind === "vllm-managed" ? (
                <>For example Qwen/Qwen3-8B. Gated models need a Hugging Face token in the platform secrets.</>
              ) : (
                <>The id from the server's /v1/models list.</>
              )
            }
          >
            <div className="row" style={{ flexWrap: "nowrap" }}>
              <input value={source} onChange={(e) => setSource(e.target.value)} placeholder={kind === "ollama" ? "qwen3:8b" : kind === "vllm-managed" ? "Qwen/Qwen3-8B" : "gpt-oss-120b"} autoFocus />
              {kind === "vllm-managed" && (
                <Button onClick={doSearch} disabled={!source.trim()}>
                  Search
                </Button>
              )}
            </div>
          </Field>
          {search && (
            <div className="stack" style={{ gap: 4, marginTop: 8, maxHeight: 180, overflow: "auto" }}>
              {search.length === 0 && <span className="muted">No matches.</span>}
              {search.map((r) => (
                <button key={r.id} className="nav-item" onClick={() => { setSource(r.id); setSearch(null); }}>
                  <span className="mono">{r.id}</span>
                  <span className="muted small" style={{ marginLeft: "auto" }}>
                    {r.downloads?.toLocaleString()} downloads{r.gated ? " · gated" : ""}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
        {kind === "vllm-managed" && (
          <>
            <Field label="Share of GPU memory" hint="0.3 = 30%. Leave room for the other models and Posterra itself.">
              <input type="number" min="0.05" max="0.95" step="0.05" value={gpuShare} onChange={(e) => setGpuShare(e.target.value)} />
            </Field>
            <Field label="Context length (tokens)">
              <input type="number" min="1024" step="1024" value={maxLen} onChange={(e) => setMaxLen(e.target.value)} />
            </Field>
            <Field label="Tool-call format" hint="Needed for agents that use tools. hermes fits Qwen models; openai fits gpt-oss.">
              <select value={toolParser} onChange={(e) => setToolParser(e.target.value)}>
                <option value="">None</option>
                <option value="hermes">hermes</option>
                <option value="openai">openai</option>
                <option value="llama3_json">llama3_json</option>
                <option value="mistral">mistral</option>
              </select>
            </Field>
          </>
        )}
      </div>
    </Modal>
  );
}

function ConnectServer({ onClose, onDone }: { onClose: () => void; onDone: (text: string, tone: "ok" | "bad") => void }) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"ollama" | "openai">("openai");
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const submit = async () => {
    setError("");
    try {
      const r = await api.post<{ reachable: boolean; error: string }>("/api/models/servers", { name, kind, url });
      onDone(r.reachable ? `${name} connected.` : `${name} saved, but we couldn't reach it yet: ${r.error}`, r.reachable ? "ok" : "bad");
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Modal
      title="Connect a model server"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={submit} disabled={!name || !url}>
            Connect
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="Name">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="GPU server" autoFocus />
        </Field>
        <Field label="Type">
          <select value={kind} onChange={(e) => setKind(e.target.value as "ollama" | "openai")}>
            <option value="openai">vLLM or other OpenAI-compatible server</option>
            <option value="ollama">Ollama</option>
          </select>
        </Field>
        <div className="full">
          <Field label="Address" hint="As seen from inside the cluster, for example http://llm-stack-vllm-1:8000/v1">
            <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder={kind === "ollama" ? "http://ollama:11434" : "http://vllm:8000/v1"} />
          </Field>
        </div>
      </div>
    </Modal>
  );
}
