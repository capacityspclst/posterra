// Cloud LLM providers: pick a provider, fill a short form, test, save, then
// add its models behind gateway aliases. Credentials are write-only.
import { useEffect, useState } from "react";
import { type AliasEntry, api, type DiscoveredModel, type ProviderAccount, type ProviderCatalogEntry, type ProviderTest } from "../api";
import { Alert, Badge, Button, Card, Empty, Field, Modal, when } from "../ui";

interface ProvidersData {
  catalog: ProviderCatalogEntry[];
  accounts: ProviderAccount[];
}

/** Cloud provider accounts on the Models page: connect, test and add models. */
export default function Providers({ data, reload }: { data: ProvidersData | null; reload: () => void }) {
  const [connecting, setConnecting] = useState<{ entry: ProviderCatalogEntry; account?: ProviderAccount } | null>(null);
  const [adding, setAdding] = useState<ProviderAccount | null>(null);
  const [pricing, setPricing] = useState<{ account: ProviderAccount; model: ProviderAccount["models"][number] } | null>(null);
  const [tests, setTests] = useState<Record<string, ProviderTest | "running">>({});
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  if (!data) return null;
  const byId = Object.fromEntries(data.catalog.map((c) => [c.id, c]));

  const test = async (a: ProviderAccount) => {
    setTests((t) => ({ ...t, [a.id]: "running" }));
    try {
      const r = await api.post<ProviderTest>(`/api/providers/${a.id}/test`);
      setTests((t) => ({ ...t, [a.id]: r }));
      reload();
    } catch (e) {
      setTests((t) => ({ ...t, [a.id]: { ok: false, message: (e as Error).message, models_found: 0, steps: [] } }));
    }
  };

  const disconnect = async (a: ProviderAccount) => {
    if (!window.confirm(`Disconnect ${a.name}? Its stored credentials are deleted.`)) return;
    try {
      await api.del(`/api/providers/${a.id}`);
      setMessage({ tone: "ok", text: `${a.name} disconnected and its credentials deleted.` });
      reload();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    }
  };

  const removeModel = async (a: ProviderAccount, m: ProviderAccount["models"][number]) => {
    try {
      await api.del(`/api/models/${m.id}`);
      setMessage({ tone: "ok", text: `${m.model} removed from ${a.name}.` });
      reload();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    }
  };

  return (
    <div className="stack">
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      {data.accounts.map((a) => {
        const t = tests[a.id];
        const last = t && t !== "running" ? t : null;
        const okNow = last ? last.ok : a.last_test.ok;
        return (
          <Card
            key={a.id}
            className="flush"
            title={
              <span className="row">
                {a.name}
                {okNow === true && <Badge tone="ok">Connected</Badge>}
                {okNow === false && <Badge tone="bad">Test failed</Badge>}
                {okNow == null && <Badge tone="muted">Not tested</Badge>}
                <span className="muted small">
                  {a.provider_name}
                  {a.config.api_base && <> · <code>{a.config.api_base}</code></>}
                  {a.config.aws_region_name && <> · {a.config.aws_region_name}</>}
                  {a.config.vertex_project && <> · {a.config.vertex_project}</>}
                </span>
              </span>
            }
            actions={
              <>
                <Button variant="ghost" onClick={() => test(a)} disabled={t === "running"}>
                  {t === "running" ? "Testing…" : "Test connection"}
                </Button>
                <Button variant="ghost" onClick={() => byId[a.provider] && setConnecting({ entry: byId[a.provider], account: a })}>
                  Credentials
                </Button>
                <Button variant="primary" onClick={() => setAdding(a)}>
                  Add models
                </Button>
              </>
            }
          >
            <div style={{ padding: "0 16px" }}>
              {last && <Alert tone={last.ok ? "ok" : "bad"}>{last.message}</Alert>}
              {!last && a.last_test.at && (
                <p className="muted small">
                  Last tested {when(a.last_test.at)}: {a.last_test.message}
                </p>
              )}
              <p className="muted small">
                {Object.entries(a.secrets).map(([k, v]) => (
                  <span key={k} style={{ marginRight: 12 }}>
                    {byId[a.provider]?.fields.find((f) => f.name === k)?.label ?? k}: {v.set ? (v.hint ? `•••• ${v.hint}` : "set") : "not set"}
                  </span>
                ))}
              </p>
            </div>
            {a.models.length === 0 ? (
              <Empty>No models added yet. Add models to put them behind gateway aliases.</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Used by</th>
                      <th>Price per million tokens</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {a.models.map((m) => (
                      <tr key={m.id}>
                        <td>
                          <span className="chip chip-model">{m.model}</span>
                          <div className="muted small">{m.type === "embedding" ? "Embedding" : "Chat"}</div>
                        </td>
                        <td>
                          {m.used_by.length ? (
                            <span className="row">{m.used_by.map((x) => <span key={x} className="chip chip-alias">{x}</span>)}</span>
                          ) : (
                            <span className="muted">Not used</span>
                          )}
                        </td>
                        <td className="small">
                          {m.pricing.input_cost_per_mtok != null
                            ? `$${m.pricing.input_cost_per_mtok} in / $${m.pricing.output_cost_per_mtok ?? m.pricing.input_cost_per_mtok} out`
                            : m.pricing.base_model
                              ? `Priced as ${m.pricing.base_model}`
                              : <span className="muted">Gateway price list</span>}
                        </td>
                        <td className="actions-cell">
                          <Button variant="ghost" onClick={() => setPricing({ account: a, model: m })}>
                            Price
                          </Button>
                          <Button
                            variant="danger"
                            disabled={m.used_by.length > 0}
                            title={m.used_by.length ? "Point its aliases at another model first" : undefined}
                            onClick={() => removeModel(a, m)}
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
            <div className="row small" style={{ padding: "0 16px 14px", justifyContent: "flex-end" }}>
              <Button variant="danger" onClick={() => disconnect(a)} disabled={a.models.some((m) => m.used_by.length > 0)}>
                Disconnect
              </Button>
            </div>
          </Card>
        );
      })}

      <Card title="Connect a provider">
        <p className="muted small" style={{ marginTop: 0 }}>
          Keys are stored encrypted and only the gateway uses them. Builders and agents never see them: they keep asking for aliases.
        </p>
        <div className="provider-grid">
          {data.catalog.map((c) => (
            <button key={c.id} className="provider-tile" onClick={() => setConnecting({ entry: c })}>
              <strong>{c.name}</strong>
              <span className="muted small">{c.description}</span>
              {data.accounts.some((a) => a.provider === c.id) && <Badge tone="ok">Connected</Badge>}
            </button>
          ))}
        </div>
      </Card>

      {connecting && (
        <ConnectProvider
          entry={connecting.entry}
          account={connecting.account}
          onClose={() => setConnecting(null)}
          onDone={(text, next) => {
            setConnecting(null);
            setMessage({ tone: "ok", text });
            reload();
            if (next) setAdding(next);
          }}
        />
      )}
      {adding && (
        <AddModels
          account={adding}
          onClose={() => setAdding(null)}
          onDone={(text, tone) => {
            setAdding(null);
            setMessage({ tone, text });
            reload();
          }}
        />
      )}
      {pricing && (
        <EditPrice
          account={pricing.account}
          model={pricing.model}
          onClose={() => setPricing(null)}
          onDone={(text) => {
            setPricing(null);
            setMessage({ tone: "ok", text });
            reload();
          }}
        />
      )}
    </div>
  );
}

function ConnectProvider({
  entry,
  account,
  onClose,
  onDone,
}: {
  entry: ProviderCatalogEntry;
  account?: ProviderAccount;
  onClose: () => void;
  onDone: (text: string, next?: ProviderAccount) => void;
}) {
  const [name, setName] = useState(account?.name ?? entry.name);
  const [values, setValues] = useState<Record<string, string>>(() => {
    const v: Record<string, string> = {};
    for (const f of entry.fields) if (!f.secret) v[f.name] = account?.config[f.name] ?? f.default ?? "";
    return v;
  });
  const [testModel, setTestModel] = useState("");
  const [test, setTest] = useState<ProviderTest | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const set = (k: string, v: string) => {
    setValues((x) => ({ ...x, [k]: v }));
    setTest(null);
  };

  const runTest = async () => {
    setBusy("test");
    setError("");
    try {
      setTest(await api.post<ProviderTest>("/api/providers/test", { provider: entry.id, values, test_model: testModel, server_id: account?.id ?? "" }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  };

  const save = async () => {
    setBusy("save");
    setError("");
    try {
      if (account) {
        await api.patch(`/api/providers/${account.id}`, { name, values });
        onDone(`${name} updated. The gateway now uses the new settings.`);
      } else {
        const created = await api.post<ProviderAccount>("/api/providers", { provider: entry.id, name, values });
        onDone(`${name} connected. Now pick the models to offer.`, created);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  };

  return (
    <Modal
      title={account ? `${account.name} settings` : `Connect ${entry.name}`}
      onClose={onClose}
      footer={
        <>
          <span className="muted small">
            {entry.docs_url && (
              <a href={entry.docs_url} target="_blank" rel="noreferrer">
                {entry.name} docs
              </a>
            )}
          </span>
          <span className="row">
            <Button onClick={runTest} disabled={!!busy}>
              {busy === "test" ? "Testing…" : "Test connection"}
            </Button>
            <Button variant="primary" onClick={save} disabled={!!busy}>
              {account ? "Save" : "Connect"}
            </Button>
          </span>
        </>
      }
    >
      <Alert>{error}</Alert>
      {test && (
        <Alert tone={test.ok ? "ok" : "bad"}>
          {test.steps.length > 1 ? test.steps.map((s) => <div key={s.step}>{s.message}</div>) : test.message}
        </Alert>
      )}
      <div className="form-grid">
        <Field label="Name" hint="How it shows up in Posterra, for example Anthropic production.">
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        {entry.fields.map((f) => {
          const stored = account?.secrets[f.name];
          const hint = f.secret && stored?.set ? `Stored${stored.hint ? ` (ends in ${stored.hint})` : ""}. Leave empty to keep it.` : f.help;
          return (
            <Field key={f.name} label={`${f.label}${f.required ? "" : " (optional)"}`} hint={hint}>
              {f.kind === "textarea-secret" ? (
                <textarea rows={4} value={values[f.name] ?? ""} onChange={(e) => set(f.name, e.target.value)} placeholder={stored?.set ? "••••••••" : f.placeholder} spellCheck={false} />
              ) : (
                <input
                  type={f.secret ? "password" : "text"}
                  autoComplete="off"
                  value={values[f.name] ?? ""}
                  onChange={(e) => set(f.name, e.target.value)}
                  placeholder={f.secret && stored?.set ? "••••••••" : f.placeholder || f.default}
                />
              )}
            </Field>
          );
        })}
        <Field
          label="Test with model (optional)"
          hint={entry.can_discover ? "Test checks the sign-in. Name a model to also make one real call through the gateway." : `${entry.model_hint}. Test makes one real call through the gateway.`}
        >
          <input value={testModel} onChange={(e) => setTestModel(e.target.value)} placeholder={entry.suggested[0]?.id ?? ""} />
        </Field>
      </div>
    </Modal>
  );
}

interface Pick {
  on: boolean;
  type: "chat" | "embedding";
  alias: string;
}

function AddModels({ account, onClose, onDone }: { account: ProviderAccount; onClose: () => void; onDone: (text: string, tone: "ok" | "bad") => void }) {
  const [found, setFound] = useState<{ source: string; error: string; model_hint: string; models: DiscoveredModel[] } | null>(null);
  const [aliases, setAliases] = useState<AliasEntry[]>([]);
  const [picks, setPicks] = useState<Record<string, Pick>>({});
  const [filter, setFilter] = useState("");
  const [custom, setCustom] = useState("");
  const [customType, setCustomType] = useState<"chat" | "embedding">("chat");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    api
      .get<typeof found>(`/api/providers/${account.id}/discover`)
      .then(setFound)
      .catch((e) => setError((e as Error).message));
    api
      .get<{ aliases: AliasEntry[] }>("/api/gateway")
      .then((g) => setAliases(g.aliases))
      .catch(() => undefined);
  }, [account.id]);

  const toggle = (m: DiscoveredModel) =>
    setPicks((p) => ({ ...p, [m.id]: p[m.id] ? { ...p[m.id], on: !p[m.id].on } : { on: true, type: m.type, alias: m.alias } }));
  const addCustom = () => {
    const id = custom.trim();
    if (!id) return;
    const alias = id.split("/").pop()!.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 63);
    setFound((f) => (f ? { ...f, models: [{ id, type: customType, label: id, added: false, alias }, ...f.models.filter((m) => m.id !== id)] } : f));
    setPicks((p) => ({ ...p, [id]: { on: true, type: customType, alias } }));
    setCustom("");
  };

  const save = async () => {
    const models = Object.entries(picks)
      .filter(([, p]) => p.on)
      .map(([id, p]) => ({ id, type: p.type, alias: p.alias.trim() }));
    if (!models.length) return setError("Pick at least one model.");
    setSaving(true);
    setError("");
    try {
      const r = await api.post<{ added: string[]; aliases: string[]; error: string }>(`/api/providers/${account.id}/models`, { models });
      const parts = [r.added.length ? `Added ${r.added.join(", ")}.` : "", r.aliases.length ? `Aliases: ${r.aliases.join("; ")}.` : ""];
      onDone(r.error || parts.filter(Boolean).join(" ") || "Nothing changed.", r.error ? "bad" : "ok");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const list = (found?.models ?? []).filter((m) => !filter || m.id.toLowerCase().includes(filter.toLowerCase()) || m.label.toLowerCase().includes(filter.toLowerCase()));
  const aliasNames = aliases.map((a) => a.name);
  const chosen = Object.values(picks).filter((p) => p.on).length;

  return (
    <Modal
      title={`Add models from ${account.name}`}
      onClose={onClose}
      footer={
        <>
          <span className="muted small">{chosen} selected</span>
          <Button variant="primary" onClick={save} disabled={saving || !chosen}>
            {saving ? "Adding…" : "Add models"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      {!found && !error && <p className="muted">Asking {account.provider_name} which models you can use…</p>}
      {found && (
        <>
          {found.error && <Alert>{found.error} Showing suggested models instead.</Alert>}
          <p className="muted small" style={{ marginTop: 0 }}>
            {found.source === "provider" ? `${found.models.length} models available to this account.` : "Suggested models. You can also type any model id."} Give a model
            an alias to make it usable now: an existing alias gets it as an extra model (load balanced), a new name creates the alias.
          </p>
          <div className="row" style={{ marginBottom: 10 }}>
            <input value={custom} onChange={(e) => setCustom(e.target.value)} placeholder={found.model_hint} onKeyDown={(e) => e.key === "Enter" && addCustom()} style={{ flex: 1 }} />
            <select value={customType} onChange={(e) => setCustomType(e.target.value as "chat" | "embedding")} style={{ width: "auto" }}>
              <option value="chat">Chat</option>
              <option value="embedding">Embedding</option>
            </select>
            <Button onClick={addCustom}>Add id</Button>
          </div>
          {found.models.length > 8 && <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter models" style={{ marginBottom: 10 }} />}
          <datalist id="alias-names">
            {aliasNames.map((a) => (
              <option key={a} value={a} />
            ))}
          </datalist>
          <div className="pick-list">
            {list.map((m) => {
              const p = picks[m.id];
              return (
                <div key={m.id} className="pick-row">
                  <label className="row" style={{ flex: 1, minWidth: 0 }}>
                    <input type="checkbox" checked={!!p?.on || false} disabled={m.added && !p} onChange={() => toggle(m)} />
                    <span className="mono small" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>
                      {m.id}
                    </span>
                    {m.label !== m.id && <span className="muted small">{m.label}</span>}
                    {m.type === "embedding" && <Badge tone="info">Embedding</Badge>}
                    {m.added && <Badge tone="muted">Added</Badge>}
                  </label>
                  {p?.on && (
                    <input
                      list="alias-names"
                      value={p.alias}
                      onChange={(e) => setPicks((x) => ({ ...x, [m.id]: { ...p, alias: e.target.value } }))}
                      placeholder="Alias (optional)"
                      style={{ width: 200 }}
                      aria-label={`Alias for ${m.id}`}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
    </Modal>
  );
}

function EditPrice({
  account,
  model,
  onClose,
  onDone,
}: {
  account: ProviderAccount;
  model: ProviderAccount["models"][number];
  onClose: () => void;
  onDone: (t: string) => void;
}) {
  const [input, setInput] = useState(model.pricing.input_cost_per_mtok?.toString() ?? "");
  const [output, setOutput] = useState(model.pricing.output_cost_per_mtok?.toString() ?? "");
  const [base, setBase] = useState(model.pricing.base_model ?? "");
  const [error, setError] = useState("");
  const save = async () => {
    try {
      await api.patch(`/api/providers/${account.id}/models/${model.id}`, {
        input_cost_per_mtok: input === "" ? null : Number(input),
        output_cost_per_mtok: output === "" ? null : Number(output),
        base_model: base.trim() || null,
      });
      onDone(`Price for ${model.model} saved. Budgets use it from the next call.`);
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Modal
      title={`Price for ${model.model}`}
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
      <p className="muted small" style={{ marginTop: 0 }}>
        The gateway knows the list price of most public models. Set a price here for custom deployments (Azure deployment names, Databricks endpoints) or negotiated rates, so dollar budgets stay accurate.
      </p>
      <div className="form-grid">
        <Field label="Input, $ per million tokens">
          <input type="number" min="0" step="0.01" value={input} onChange={(e) => setInput(e.target.value)} placeholder="Price list" />
        </Field>
        <Field label="Output, $ per million tokens">
          <input type="number" min="0" step="0.01" value={output} onChange={(e) => setOutput(e.target.value)} placeholder="Price list" />
        </Field>
        <Field label="Or price it as this model" hint="For example gpt-5 for an Azure deployment of GPT-5.">
          <input value={base} onChange={(e) => setBase(e.target.value)} />
        </Field>
      </div>
    </Modal>
  );
}
