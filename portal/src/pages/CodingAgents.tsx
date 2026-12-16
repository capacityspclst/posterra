// Coding agents: how the agents developers run in their editors (Claude Code,
// Cline, Continue, the Posterra extension) are set up. Agents read this with
// the developer's own Posterra key from GET /api/ide/config, whatever provider
// answers behind the gateway (docs/ide-api.md, ADR-0022).
import { useEffect, useState } from "react";
import { api, type GuidanceLevel, type IdeAdmin, type IdeAgentCheck, type IdeAlias, type IdeCapabilities, type IdeRole, type IdeSettings } from "../api";
import type { PageId } from "../App";
import { Alert, Badge, Button, Card, Copy, Empty, Field, Modal, PageHeader, useLoad, when } from "../ui";

const ROLES: { role: IdeRole; label: string; hint: string }[] = [
  { role: "plan", label: "Planning", hint: "Thinking through a task before changing anything." },
  { role: "act", label: "Editing and tools", hint: "Writing code and running commands. Most calls use this one." },
  { role: "fast", label: "Quick calls", hint: "Small jobs such as titles, summaries and autocomplete." },
];

const RULES_MAX = 20_000;

const sameSettings = (a: IdeSettings, b: IdeSettings) =>
  a.rules.trim() === b.rules.trim() && a.fail === b.fail && ROLES.every(({ role }) => a.defaults[role] === b.defaults[role]);

// 131072 -> "131k", 1048576 -> "1M": how context windows are usually quoted.
const ctx = (n: number) => (n >= 1_000_000 ? `${+(n / 1_000_000).toFixed(1)}M` : `${Math.round(n / 1000)}k`);

function flag(v: boolean | null | undefined) {
  if (v == null) return <span className="muted">Unknown</span>;
  return v ? <Badge tone="ok">Yes</Badge> : <Badge tone="muted">No</Badge>;
}

function price(c: Partial<IdeCapabilities>) {
  const i = c.input_cost_per_mtok;
  const o = c.output_cost_per_mtok;
  if (i == null && o == null) return <span className="muted">Unknown</span>;
  if (!i && !o) return <span>Free</span>;
  const f = (n: number | null | undefined) => (n == null ? "?" : `$${n < 1 ? n.toFixed(2) : n.toFixed(n % 1 ? 2 : 0)}`);
  return (
    <span className="num" title="US dollars per million tokens, in and out">
      {f(i)} / {f(o)}
    </span>
  );
}

// Marks a value an admin set by hand, so it's clear why it differs from the gateway's.
function SetMark({ on }: { on: boolean }) {
  return on ? (
    <span className="muted small" title="Set by an admin">
      {" "}
      (set)
    </span>
  ) : null;
}

function CheckResult({ check }: { check: IdeAgentCheck | null | "running" }) {
  if (check === "running") return <span className="muted">Asking the model to use a tool…</span>;
  if (!check) return <span className="muted">Not checked</span>;
  const failed = check.steps.find((s) => !s.ok);
  return (
    <div className="small">
      <Badge tone={check.ok ? "ok" : "bad"}>{check.ok ? "Can drive an agent" : "Failed"}</Badge>{" "}
      <span className="muted">
        {when(check.at)}
        {check.ok && ` · ${(check.latency_ms / 1000).toFixed(1)} s`}
      </span>
      {failed && (
        <div style={{ marginTop: 4 }}>
          {failed.name === "tool call" ? "Calling the tool: " : "Using the result: "}
          {failed.detail}
        </div>
      )}
    </div>
  );
}

/** The Coding agents page. */
export function CodingAgents({ go }: { go: (id: PageId, hash?: string) => void }) {
  const { data, error, reload, loading } = useLoad(() => api.get<IdeAdmin>("/api/ide/settings"));
  const [form, setForm] = useState<IdeSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [message, setMessage] = useState("");
  const [checks, setChecks] = useState<Record<string, IdeAgentCheck | "running">>({});
  const [checkError, setCheckError] = useState("");
  const [editing, setEditing] = useState<IdeAlias | null>(null);

  useEffect(() => {
    if (data && !form) setForm(data.settings);
  }, [data, form]);

  const dirty = !!data && !!form && !sameSettings(form, data.settings);

  const save = async () => {
    if (!form) return;
    setSaving(true);
    setSaveError("");
    setMessage("");
    try {
      // Levels and skill sources have their own card and save: leave them out here.
      const next = await api.put<IdeAdmin>("/api/ide/settings", { rules: form.rules.trim(), defaults: form.defaults, fail: form.fail });
      setForm(next.settings);
      setMessage("Saved. Coding agents pick up the change at their next refresh, within a minute or two.");
      reload();
    } catch (e) {
      setSaveError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const runCheck = async (alias: string) => {
    setChecks((c) => ({ ...c, [alias]: "running" }));
    setCheckError("");
    try {
      const r = await api.post<IdeAgentCheck & { alias: string }>(`/api/ide/aliases/${encodeURIComponent(alias)}/agent-check`);
      setChecks((c) => ({ ...c, [alias]: r }));
      reload();
    } catch (e) {
      setChecks((c) => {
        const { [alias]: _, ...rest } = c;
        return rest;
      });
      setCheckError(`${alias}: ${(e as Error).message}`);
    }
  };

  const enforced = data?.policies.filter((p) => p.mode === "enforce") ?? [];
  const monitored = data?.policies.filter((p) => p.mode === "monitor") ?? [];

  return (
    <div className="stack">
      <PageHeader
        title="Coding agents"
        lead="How the coding agents your developers run in their editors are set up: which model each kind of work uses, the rules every agent follows, and what each model can do. Agents read this with the developer's own Posterra key, so the setup is the same whichever provider answers behind the gateway."
      />
      <Alert>{error}</Alert>
      <Alert tone="ok">{message}</Alert>

      <div className="grid grid-2">
        <Card title="How agents connect">
          {data && (
            <div className="stack" style={{ gap: 10 }}>
              <p className="muted small" style={{ margin: 0 }}>
                A developer needs only a coding-tools key, which they request in My workspace under Access & requests. Agents read their setup from this address with that key and
                send model calls to the gateway.
              </p>
              <div className="row" style={{ justifyContent: "space-between", flexWrap: "nowrap", gap: 8 }}>
                <code style={{ overflowWrap: "anywhere", minWidth: 0 }}>{data.config_url}</code>
                <Copy text={data.config_url} />
              </div>
              <div className="muted small">
                Developers copy the setup for each tool from <a href="/my-access">Access &amp; requests</a>. The full API is in docs/ide-api.md.
              </div>
            </div>
          )}
        </Card>
        <Card title="Action checks">
          {data && (
            <div className="stack" style={{ gap: 10 }}>
              {data.policies.length === 0 ? (
                <p className="small" style={{ margin: 0 }}>
                  No live policy covers coding agent actions, so agents skip the checks. Start from a template such as{" "}
                  <em>Block risky commands</em> on the Policies page.
                </p>
              ) : (
                <>
                  <p className="small" style={{ margin: 0 }}>
                    Agents ask Posterra before they run a command, change a file outside the project or call a tool.
                    {enforced.length > 0 && ` ${enforced.length} ${enforced.length === 1 ? "policy blocks" : "policies block"} what breaks the rules.`}
                    {monitored.length > 0 && ` ${monitored.length} ${monitored.length === 1 ? "policy only records" : "policies only record"} what ${monitored.length === 1 ? "it" : "they"} would block.`}
                  </p>
                  <div className="row" style={{ gap: 6 }}>
                    {data.policies.map((p) => (
                      <span key={p.id} className="row" style={{ gap: 4 }}>
                        <span className="small">{p.name}</span>
                        <Badge tone={p.mode === "enforce" ? "ok" : "warn"}>{p.mode === "enforce" ? "Enforced" : "Monitoring"}</Badge>
                      </span>
                    ))}
                  </div>
                </>
              )}
              <div>
                <Button variant="ghost" onClick={() => go("policies")}>
                  Open Policies
                </Button>
              </div>
            </div>
          )}
        </Card>
      </div>

      <Card title="Defaults and rules">
        {loading && !form && <span className="muted">Loading…</span>}
        {data && form && (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              save();
            }}
          >
            {data.aliases.length === 0 && (
              <Alert tone="info">
                There are no chat aliases yet. Add one on the <a href="/gateway">Gateway</a> page before choosing models here.
              </Alert>
            )}
            <div className="grid grid-3">
              {ROLES.map(({ role, label, hint }) => (
                <Field key={role} label={label} hint={hint}>
                  <select value={form.defaults[role]} onChange={(e) => setForm({ ...form, defaults: { ...form.defaults, [role]: e.target.value } })}>
                    <option value="">Automatic{data.automatic[role] ? ` (${data.automatic[role]})` : ""}</option>
                    {data.aliases.map((a) => (
                      <option key={a.alias} value={a.alias}>
                        {a.alias}
                      </option>
                    ))}
                  </select>
                </Field>
              ))}
            </div>
            <p className="muted small" style={{ margin: 0 }}>
              An agent only uses an alias the developer's key allows. When the key doesn't have the one chosen here, the agent uses
              agent-reasoning, agent-default or agent-fast if the key has them, and otherwise its editing model.
            </p>
            <Field
              label="Rules for every coding agent"
              hint={
                <>
                  Agents add these to their instructions, like a shared rules file. Plain text or Markdown.{" "}
                  <span className={form.rules.length > RULES_MAX ? "text-bad" : ""}>
                    {form.rules.length.toLocaleString()} / {RULES_MAX.toLocaleString()}
                  </span>
                </>
              }
            >
              <textarea
                rows={7}
                value={form.rules}
                maxLength={RULES_MAX}
                placeholder={"For example:\n- Never commit secrets or .env files.\n- Use the internal package registry, not public mirrors.\n- Ask before running database migrations."}
                onChange={(e) => setForm({ ...form, rules: e.target.value })}
              />
            </Field>
            <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className="field-label">If Posterra can't answer an action check</legend>
              <div className="checks">
                <label>
                  <input type="radio" name="ide-fail" checked={form.fail === "open"} onChange={() => setForm({ ...form, fail: "open" })} />
                  Go ahead <span className="muted small">(developers keep working)</span>
                </label>
                <label>
                  <input type="radio" name="ide-fail" checked={form.fail === "closed"} onChange={() => setForm({ ...form, fail: "closed" })} />
                  Stop <span className="muted small">(the agent waits until Posterra is back)</span>
                </label>
              </div>
            </fieldset>
            <Alert>{saveError}</Alert>
            <div className="row">
              <Button type="submit" variant="primary" disabled={!dirty || saving || form.rules.length > RULES_MAX}>
                {saving ? "Saving…" : "Save"}
              </Button>
              {dirty && (
                <Button variant="ghost" onClick={() => setForm(data.settings)} disabled={saving}>
                  Discard changes
                </Button>
              )}
            </div>
          </form>
        )}
      </Card>

      {data && <LevelsCard data={data} saved={reload} go={go} />}

      <Card className="flush" title="What each model can do">
        <div style={{ padding: "0 16px" }}>
          <p className="muted small" style={{ marginTop: 0 }}>
            Agents adapt to these: how much code fits in one request, whether the model can call tools, see images or reason step
            by step. Posterra reads them from the gateway and the model servers. The agent check runs a real tool call through the
            gateway, which is where many local models fall short.
          </p>
          <Alert>{checkError}</Alert>
        </div>
        {data && data.aliases.length === 0 && <Empty>No chat aliases yet.</Empty>}
        {data && data.aliases.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Alias</th>
                  <th>Context</th>
                  <th>Tools</th>
                  <th>Images</th>
                  <th>Reasoning</th>
                  <th>Price per M tokens</th>
                  <th>Agent check</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.aliases.map((a) => {
                  const c = a.capabilities;
                  const check = checks[a.alias] ?? a.agent_check;
                  return (
                    <tr key={a.alias}>
                      <td>
                        <span className="chip chip-alias" style={{ whiteSpace: "nowrap" }}>
                          {a.alias}
                        </span>
                        {a.description && <div className="muted small">{a.description}</div>}
                      </td>
                      <td className="num">
                        {c.context_window ? ctx(c.context_window) : <span className="muted">Unknown</span>}
                        <SetMark on={a.set.context_window != null} />
                      </td>
                      <td>
                        {flag(c.tool_calling)}
                        <SetMark on={a.set.tool_calling != null} />
                      </td>
                      <td>
                        {flag(c.vision)}
                        <SetMark on={a.set.vision != null} />
                      </td>
                      <td>
                        {flag(c.reasoning)}
                        <SetMark on={a.set.reasoning != null} />
                      </td>
                      <td>
                        {price(c)}
                        <SetMark on={a.set.input_cost_per_mtok != null || a.set.output_cost_per_mtok != null} />
                      </td>
                      <td style={{ maxWidth: 300 }}>
                        <CheckResult check={check} />
                      </td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => runCheck(a.alias)} disabled={check === "running"}>
                          {a.agent_check ? "Check again" : "Run check"}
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

      <Card className="flush" title="Developers using coding agents">
        {data && data.clients.length === 0 && (
          <Empty>No coding agent has connected yet. Agents appear here the first time they read their setup or check an action.</Empty>
        )}
        {data && data.clients.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Developer</th>
                  <th>Tool</th>
                  <th>First seen</th>
                  <th>Last seen</th>
                  <th className="num">Checks</th>
                  <th className="num">Denied</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.clients.map((c) => (
                  <tr key={`${c.agent}:${c.client}`}>
                    <td>{c.user}</td>
                    <td>
                      {c.client === "unknown" ? <span className="muted">Not reported</span> : c.client}
                      {c.version && <span className="muted small"> {c.version}</span>}
                    </td>
                    <td>{when(c.first_seen)}</td>
                    <td>{when(c.last_seen)}</td>
                    <td className="num">{c.checks.toLocaleString()}</td>
                    <td className="num">{c.denied ? <Badge tone="warn">{c.denied.toLocaleString()}</Badge> : <span className="muted">0</span>}</td>
                    <td className="actions-cell">
                      <Button variant="ghost" onClick={() => go("inventory", `?view=list&agent=${encodeURIComponent(c.agent)}`)} title="Owner, spend and the kill switch">
                        Open in Agents
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {editing && (
        <CapabilitiesModal
          alias={editing}
          onClose={() => setEditing(null)}
          onSaved={(name) => {
            setEditing(null);
            setMessage(`Saved what ${name} can do.`);
            reload();
          }}
        />
      )}
    </div>
  );
}

type Draft = Record<keyof IdeCapabilities, string>;
const NUMBER_FIELDS: { key: keyof IdeCapabilities; label: string; hint: string; step?: string }[] = [
  { key: "context_window", label: "Context window (tokens)", hint: "How much the model reads in one request." },
  { key: "max_output_tokens", label: "Longest answer (tokens)", hint: "The most the model writes in one answer." },
  { key: "input_cost_per_mtok", label: "Price in ($ per M tokens)", hint: "0 for a model on your own servers.", step: "0.01" },
  { key: "output_cost_per_mtok", label: "Price out ($ per M tokens)", hint: "", step: "0.01" },
];
const FLAG_FIELDS: { key: keyof IdeCapabilities; label: string }[] = [
  { key: "tool_calling", label: "Calls tools" },
  { key: "vision", label: "Reads images" },
  { key: "reasoning", label: "Reasons step by step" },
];

function CapabilitiesModal({ alias, onClose, onSaved }: { alias: IdeAlias; onClose: () => void; onSaved: (name: string) => void }) {
  const toText = (v: unknown) => (v == null ? "" : String(v));
  const [draft, setDraft] = useState<Draft>(() => {
    const d = {} as Draft;
    for (const f of [...NUMBER_FIELDS, ...FLAG_FIELDS]) d[f.key] = toText(alias.set[f.key]);
    return d;
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    const body: Partial<Record<keyof IdeCapabilities, number | boolean>> = {};
    for (const f of NUMBER_FIELDS) {
      const raw = draft[f.key].trim();
      if (!raw) continue;
      const n = Number(raw);
      const whole = f.key === "context_window" || f.key === "max_output_tokens";
      if (!Number.isFinite(n) || n < 0 || (whole && (!Number.isInteger(n) || n < 1))) {
        setError(`${f.label}: enter ${whole ? "a whole number above 0" : "a number, 0 or more"}, or leave it empty.`);
        return;
      }
      body[f.key] = n;
    }
    for (const f of FLAG_FIELDS) if (draft[f.key]) body[f.key] = draft[f.key] === "true";
    setSaving(true);
    setError("");
    try {
      await api.put(`/api/ide/aliases/${encodeURIComponent(alias.alias)}/capabilities`, body);
      onSaved(alias.alias);
    } catch (e) {
      setError((e as Error).message);
      setSaving(false);
    }
  };

  const worked = (key: keyof IdeCapabilities) => {
    if (alias.set[key] != null) return "";
    const v = alias.capabilities[key];
    if (v == null) return "Posterra doesn't know.";
    if (typeof v === "boolean") return `Posterra works out: ${v ? "yes" : "no"}.`;
    return `Posterra works out: ${key.includes("cost") ? `$${v}` : v.toLocaleString()}.`;
  };

  return (
    <Modal
      title={`What ${alias.alias} can do`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button variant="primary" onClick={save} disabled={saving}>
            {saving ? "Saving…" : "Save"}
          </Button>
        </>
      }
    >
      <p className="muted small" style={{ marginTop: 0 }}>
        Set a value only when Posterra gets it wrong or doesn't know it. Leave a field empty, or on Automatic, to use what Posterra
        works out from the gateway, the model server and the agent check.
      </p>
      <div className="form-grid">
        {NUMBER_FIELDS.map((f) => (
          <Field key={f.key} label={f.label} hint={[f.hint, worked(f.key)].filter(Boolean).join(" ")}>
            <input
              type="number"
              inputMode="decimal"
              min={0}
              step={f.step ?? "1"}
              value={draft[f.key]}
              placeholder="Automatic"
              onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
            />
          </Field>
        ))}
        {FLAG_FIELDS.map((f) => (
          <Field key={f.key} label={f.label} hint={worked(f.key)}>
            <select value={draft[f.key]} onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}>
              <option value="">Automatic</option>
              <option value="true">Yes</option>
              <option value="false">No</option>
            </select>
          </Field>
        ))}
      </div>
      <Alert>{error}</Alert>
    </Modal>
  );
}

const LEVELS: { level: GuidanceLevel; label: string; hint: string }[] = [
  { level: "guided", label: "Guided", hint: "Plans first. The developer approves every change and every command. Only tools that read." },
  { level: "standard", label: "Standard", hint: "The developer reviews every change. Tests and read-only commands run on their own." },
  { level: "expert", label: "Expert", hint: "Follows the developer's own auto-approve settings. Your policies still check every action." },
];
const SOURCES: { key: "built_in" | "repository" | "user"; label: string; hint: string }[] = [
  { key: "built_in", label: "Built-in skills", hint: "the eight that come with Posterra Code" },
  { key: "repository", label: "Repository skills", hint: "in a project's .posterra/skills or .claude/skills" },
  { key: "user", label: "Developers' own skills", hint: "in ~/.posterra/skills on their computer" },
];

/** Guidance levels per group, and where else skills may come from. */
function LevelsCard({ data, saved, go }: { data: IdeAdmin; saved: () => void; go: (id: PageId, hash?: string) => void }) {
  const initial = () => ({
    def: data.settings.levels?.default ?? "",
    rows: Object.entries(data.settings.levels?.groups ?? {}).map(([group, level]) => ({ group, level })),
    sources: data.settings.skill_sources ?? { built_in: true, repository: true, user: true },
  });
  const [form, setForm] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const groupsOf = (rows: { group: string; level: GuidanceLevel }[]) =>
    Object.fromEntries(rows.filter((r) => r.group.trim()).map((r) => [r.group.trim().replace(/^\/+/, ""), r.level]));
  const before = initial();
  const dirty =
    form.def !== before.def ||
    JSON.stringify(groupsOf(form.rows)) !== JSON.stringify(groupsOf(before.rows)) ||
    SOURCES.some(({ key }) => form.sources[key] !== before.sources[key]);
  const names = form.rows.map((r) => r.group.trim().replace(/^\/+/, "")).filter(Boolean);
  const duplicate = names.find((n, i) => names.indexOf(n) !== i);

  const save = async () => {
    setSaving(true);
    setError("");
    setMessage("");
    try {
      const s = data.settings;
      await api.put<IdeAdmin>("/api/ide/settings", {
        rules: s.rules,
        defaults: s.defaults,
        fail: s.fail,
        levels: { default: form.def, groups: groupsOf(form.rows) },
        skill_sources: form.sources,
      });
      setMessage("Saved. Posterra Code picks up the change at its next refresh, within a minute or two.");
      saved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="Guidance levels and skills">
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <p className="small" style={{ margin: 0 }}>
          The most a developer's agent may do without asking. Developers can choose a lower level in Posterra Code, never a higher one, and Posterra checks it on
          every action. When someone is in several groups, the highest of their levels applies.
        </p>
        <div className="levels-grid">
          {LEVELS.map((l) => (
            <div key={l.level} className="level-card">
              <strong>{l.label}</strong>
              <span className="muted small">{l.hint}</span>
            </div>
          ))}
        </div>
        <Field label="Everyone else" hint="For developers in none of the groups below.">
          <select value={form.def} onChange={(e) => setForm({ ...form, def: e.target.value as GuidanceLevel | "" })}>
            <option value="">The developer chooses</option>
            {LEVELS.map((l) => (
              <option key={l.level} value={l.level}>
                At most {l.label}
              </option>
            ))}
          </select>
        </Field>
        <div className="stack" style={{ gap: 6 }}>
          <span className="field-label">By group</span>
          {form.rows.length === 0 && <span className="muted small">No group levels yet.</span>}
          {form.rows.map((r, i) => (
            <div key={i} className="level-row">
              <input
                aria-label="Group"
                value={r.group}
                list="ide-groups"
                placeholder="Group name"
                onChange={(e) => setForm({ ...form, rows: form.rows.map((x, j) => (j === i ? { ...x, group: e.target.value } : x)) })}
              />
              <select
                aria-label={`Level for ${r.group || "this group"}`}
                value={r.level}
                onChange={(e) => setForm({ ...form, rows: form.rows.map((x, j) => (j === i ? { ...x, level: e.target.value as GuidanceLevel } : x)) })}
              >
                {LEVELS.map((l) => (
                  <option key={l.level} value={l.level}>
                    At most {l.label}
                  </option>
                ))}
              </select>
              <Button variant="ghost" onClick={() => setForm({ ...form, rows: form.rows.filter((_, j) => j !== i) })}>
                Remove
              </Button>
            </div>
          ))}
          <div>
            <Button variant="ghost" onClick={() => setForm({ ...form, rows: [...form.rows, { group: "", level: "guided" }] })}>
              Add a group
            </Button>
          </div>
          <datalist id="ide-groups">
            {(data.known_groups ?? []).map((g) => (
              <option key={g} value={g} />
            ))}
          </datalist>
          <span className="muted small">
            Groups come from each developer's coding-tools key, as they were when the key was issued.
            {(data.known_groups ?? []).length > 0 && ` Seen on keys: ${(data.known_groups ?? []).slice(0, 6).join(", ")}${(data.known_groups ?? []).length > 6 ? "…" : ""}.`}
          </span>
        </div>
        <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
          <legend className="field-label">Skills Posterra Code may offer besides your library</legend>
          <div className="checks checks-stack">
            {SOURCES.map((s) => (
              <label key={s.key}>
                <input type="checkbox" checked={form.sources[s.key]} onChange={(e) => setForm({ ...form, sources: { ...form.sources, [s.key]: e.target.checked } })} />
                {s.label} <span className="muted small">({s.hint})</span>
              </label>
            ))}
          </div>
          <span className="field-hint">
            Your library has {data.skills_live ?? 0} live {data.skills_live === 1 ? "skill" : "skills"}.{" "}
            <a
              href="/skills"
              onClick={(e) => {
                e.preventDefault();
                go("skills");
              }}
            >
              Open Skills
            </a>
          </span>
        </fieldset>
        {form.def && <p className="muted small" style={{ margin: 0 }}>With a level set, Posterra Code checks every action with Posterra, even when no policy covers coding agents.</p>}
        <Alert>{error || (duplicate ? `${duplicate} is listed twice.` : "")}</Alert>
        <Alert tone="ok">{message}</Alert>
        <div className="row">
          <Button type="submit" variant="primary" disabled={!dirty || saving || !!duplicate}>
            {saving ? "Saving…" : "Save"}
          </Button>
          {dirty && (
            <Button variant="ghost" onClick={() => setForm(initial())} disabled={saving}>
              Discard changes
            </Button>
          )}
        </div>
      </form>
    </Card>
  );
}
