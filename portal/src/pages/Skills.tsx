// Skills: the organisation's library of tasks Posterra Code offers developers
// as cards (docs/posterra-code-next.md). A skill is an Agent Skills folder:
// SKILL.md with the instructions, and posterra.yaml with Posterra's settings.
// Every version is reviewed on Approvals before anyone gets it (a platform
// admin's own go live straight away), and goes only to the groups it names.
// Builders see this page in My workspace; admins under Build.
import { useEffect, useMemo, useState } from "react";
import { api, ApiError, type IdeAdmin, type SkillLibrary, type SkillReview, type SkillReviewQueue, type SkillVersionFiles, type SkillView } from "../api";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, bytes, useLoad, when } from "../ui";

const LEVEL: Record<string, string> = { guided: "Guided", standard: "Standard", expert: "Expert" };
const LEVEL_HINT: Record<string, string> = {
  guided: "plans first; every change and command is approved",
  standard: "every change is reviewed; tests and safe commands run alone",
  expert: "follows the developer's own settings",
};

const NEW_MD = `---
name: my-skill
description: What it does, in one sentence. Use when someone asks to ...
---

1. First, ...
2. Then, ...
3. Finish by ...
`;
const NEW_YAML = `title: My skill
level: guided
`;

function status(s: SkillView): { label: string; tone: "ok" | "warn" | "bad" | "muted" | "info" } {
  if (s.retired) return { label: "Retired", tone: "muted" };
  if (s.live && s.pending) return { label: `Live · v${s.pending} waiting`, tone: "ok" };
  if (s.live) return { label: "Live", tone: "ok" };
  if (s.pending) return { label: "Waiting for review", tone: "warn" };
  if (s.versions[0]?.status === "rejected") return { label: "Not approved", tone: "bad" };
  return { label: "Not live", tone: "muted" };
}

const VERSION_STATUS: Record<string, { label: string; tone: "ok" | "warn" | "bad" | "muted" | "info" }> = {
  pending: { label: "Waiting", tone: "warn" },
  approved: { label: "Approved", tone: "info" },
  rejected: { label: "Not approved", tone: "bad" },
  withdrawn: { label: "Replaced", tone: "muted" },
};

function Groups({ groups }: { groups: string[] }) {
  if (!groups.length) return <span className="small">Everyone with a coding-tools key</span>;
  return (
    <span className="chips">
      {groups.map((g) => (
        <span key={g} className="chip">
          {g}
        </span>
      ))}
    </span>
  );
}

// Text to base64 as UTF-8, in chunks (spreading a large array overflows the stack).
function toB64(data: Uint8Array): string {
  let s = "";
  for (let i = 0; i < data.length; i += 0x8000) s += String.fromCharCode(...data.subarray(i, i + 0x8000));
  return btoa(s);
}
const textB64 = (text: string) => toB64(new TextEncoder().encode(text));
const fileB64 = async (f: File) => toB64(new Uint8Array(await f.arrayBuffer()));

/** The front matter's name and description, and posterra.yaml's title, for the preview. */
function preview(md: string, yml: string) {
  const front = /^---\s*\n([\s\S]*?)\n---/.exec(md)?.[1] ?? "";
  const field = (text: string, key: string) => new RegExp(`^${key}:\\s*(.+)$`, "m").exec(text)?.[1]?.trim().replace(/^["']|["']$/g, "") ?? "";
  return { name: field(front, "name"), description: field(front, "description"), title: field(yml, "title"), level: field(yml, "level") || "guided" };
}

type Source = "write" | "zip" | "folder";

/** Write or upload a skill, or a new version of one, and check it before it goes for review. */
export function SkillEditor({
  base,
  isAdmin,
  knownGroups = [],
  onClose,
  onDone,
}: {
  base?: { name: string; md: string; yml: string; groups: string[] };
  isAdmin: boolean;
  knownGroups?: string[];
  onClose: () => void;
  onDone: (s: SkillView) => void;
}) {
  const [source, setSource] = useState<Source>("write");
  const [md, setMd] = useState(base?.md ?? NEW_MD);
  const [yml, setYml] = useState(base?.yml ?? NEW_YAML);
  const [groups, setGroups] = useState((base?.groups ?? []).join(", "));
  const [note, setNote] = useState("");
  const [upload, setUpload] = useState<{ zip?: File; files?: File[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [problems, setProblems] = useState<string[]>([]);
  const p = preview(md, yml);

  const submit = async () => {
    setBusy(true);
    setError("");
    setProblems([]);
    try {
      const body: Record<string, unknown> = {
        groups: groups.split(/[,\n]/).map((g) => g.trim()).filter(Boolean),
        change_note: note.trim(),
      };
      if (source === "write") {
        body.files = [{ path: "SKILL.md", content_b64: textB64(md) }, ...(yml.trim() ? [{ path: "posterra.yaml", content_b64: textB64(yml) }] : [])];
      } else if (source === "zip" && upload?.zip) {
        body.zip_b64 = await fileB64(upload.zip);
      } else if (source === "folder" && upload?.files?.length) {
        body.files = await Promise.all(upload.files.map(async (f) => ({ path: f.webkitRelativePath || f.name, content_b64: await fileB64(f) })));
      } else {
        setError(source === "zip" ? "Choose a zip file." : "Choose the skill's folder.");
        setBusy(false);
        return;
      }
      const path = base ? `/api/skills/${encodeURIComponent(base.name)}/versions` : "/api/skills";
      onDone(await api.post<SkillView>(path, body));
    } catch (e) {
      setError((e as Error).message);
      setProblems(e instanceof ApiError ? e.problems : []);
      setBusy(false);
    }
  };

  return (
    <Modal
      title={base ? `New version of ${base.name}` : "Add a skill"}
      onClose={onClose}
      footer={
        <>
          <span className="muted small grow">{isAdmin ? "As a platform admin, your version goes live without review." : "A reviewer checks it on Approvals before anyone gets it."}</span>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} disabled={busy}>
            {busy ? "Sending…" : isAdmin ? "Publish" : "Send for review"}
          </Button>
        </>
      }
    >
      <div className="stack skill-editor">
        <div className="tabs" role="tablist" aria-label="Where the skill comes from">
          {(
            [
              ["write", "Write it here"],
              ["zip", "Zip file"],
              ["folder", "Folder"],
            ] as [Source, string][]
          ).map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={source === id} className={`tab ${source === id ? "active" : ""}`} onClick={() => setSource(id)}>
              {label}
            </button>
          ))}
        </div>
        {source === "write" ? (
          <>
            <Field label="SKILL.md" hint="The Agent Skills standard: a name and description between the --- lines, then the steps for the agent.">
              <textarea className="mono" rows={11} value={md} onChange={(e) => setMd(e.target.value)} spellCheck={false} />
            </Field>
            <Field label="posterra.yaml" hint="Optional: the card's title, the most it may do alone (level), the questions it asks and the tools it needs.">
              <textarea className="mono" rows={5} value={yml} onChange={(e) => setYml(e.target.value)} spellCheck={false} />
            </Field>
            {(p.title || p.name) && (
              <div className="skill-preview" aria-label="Card preview">
                <div className="muted small">Developers see</div>
                <strong>{p.title || p.name}</strong>
                <div className="small">{p.description || <span className="muted">No description yet</span>}</div>
                <div className="muted small">
                  {LEVEL[p.level] ?? p.level}: {LEVEL_HINT[p.level] ?? ""}
                </div>
              </div>
            )}
          </>
        ) : (
          <Field
            label={source === "zip" ? "Zip file" : "Folder"}
            hint={source === "zip" ? "A zip of the skill's folder, with SKILL.md at the top or one folder down. Up to 1 MB." : "The skill's folder, with SKILL.md in it. Up to 100 files and 1 MB."}
          >
            {source === "zip" ? (
              <input type="file" accept=".zip,application/zip" onChange={(e) => setUpload({ zip: e.target.files?.[0] })} />
            ) : (
              <input type="file" multiple {...{ webkitdirectory: "" }} onChange={(e) => setUpload({ files: [...(e.target.files ?? [])] })} />
            )}
          </Field>
        )}
        <Field label="Who gets it" hint="Group names, separated by commas. Leave it empty for everyone with a coding-tools key.">
          <input value={groups} onChange={(e) => setGroups(e.target.value)} list="skill-groups" placeholder="Everyone" />
        </Field>
        {knownGroups.length > 0 && (
          <datalist id="skill-groups">
            {knownGroups.map((g) => (
              <option key={g} value={g} />
            ))}
          </datalist>
        )}
        <Field label={base ? "What changed" : "Note for the reviewer"}>
          <input value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} placeholder={base ? "For example: asks which test fails first" : "Optional"} />
        </Field>
        <Alert>{error}</Alert>
        {problems.length > 0 && (
          <ul className="problems small" aria-label="Problems found">
            {problems.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        )}
      </div>
    </Modal>
  );
}

function SkillDetail({ s, lib, onChange, onNewVersion }: { s: SkillView; lib: SkillLibrary; onChange: (msg: string) => void; onNewVersion: (base: { md: string; yml: string }) => void }) {
  const shown = s.live ?? s.versions[0];
  const files = useLoad(() => api.get<SkillVersionFiles>(`/api/skills/${encodeURIComponent(s.name)}/versions/${shown.version}`), [s.name, shown.version]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const text = (path: string) => files.data?.contents.find((c) => c.path === path)?.text ?? "";

  const act = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      onChange(msg);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      title={
        <span>
          {shown.title} <code className="muted">{s.name}</code>
        </span>
      }
      actions={
        <div className="row" style={{ gap: 6 }}>
          {s.can_change && !s.retired && (
            <Button disabled={busy || !files.data} onClick={() => onNewVersion({ md: text("SKILL.md"), yml: text("posterra.yaml") })}>
              New version
            </Button>
          )}
          {s.can_change && !s.retired && (
            <Button variant="ghost" disabled={busy} onClick={() => act(() => api.post(`/api/skills/${s.name}/retire`), `${shown.title} is retired. Nobody gets it now.`)}>
              Retire
            </Button>
          )}
          {lib.is_admin && s.retired && s.live_version > 0 && (
            <Button disabled={busy} onClick={() => act(() => api.post(`/api/skills/${s.name}/restore`), `${shown.title} is offered again.`)}>
              Restore
            </Button>
          )}
        </div>
      }
    >
      <div className="stack">
        <p style={{ margin: 0 }}>{shown.description}</p>
        <div className="skill-facts">
          <div>
            <div className="muted small">Most it does alone</div>
            <div className="small">
              {LEVEL[shown.level]}
              {shown.read_only ? " · reads and answers only" : ""}
            </div>
          </div>
          <div>
            <div className="muted small">Who gets it</div>
            <Groups groups={shown.groups} />
          </div>
          <div>
            <div className="muted small">Tools it needs</div>
            <div className="small">{shown.tools.length ? shown.tools.join(", ") : "None"}</div>
          </div>
          <div>
            <div className="muted small">Added by</div>
            <div className="small">{s.owner}</div>
          </div>
        </div>
        {s.retired && <Alert tone="info">Retired: no developer gets this skill. Its versions are kept{lib.is_admin ? ", and you can restore it." : "."}</Alert>}
        <Alert>{error || files.error}</Alert>
        <details className="skill-files">
          <summary>
            Instructions and files in version {shown.version} ({shown.files.length} {shown.files.length === 1 ? "file" : "files"}, {bytes(shown.size)})
          </summary>
          {files.data?.contents.map((c) => (
            <div key={c.path} className="skill-file">
              <div className="mono small">{c.path}</div>
              {c.text !== null ? <pre className="secret small">{c.text}</pre> : <div className="muted small">{bytes(c.size)}, not text</div>}
            </div>
          ))}
        </details>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Version</th>
                <th>Status</th>
                <th>Who gets it</th>
                <th>Sent by</th>
                <th>Decided</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {s.versions.map((v) => {
                const st = VERSION_STATUS[v.status] ?? VERSION_STATUS.approved;
                const live = v.version === s.live_version;
                return (
                  <tr key={v.version}>
                    <td className="num">
                      {v.version}
                      {v.change_note && <div className="muted small">{v.change_note}</div>}
                    </td>
                    <td>{live ? <Badge tone="ok">Live</Badge> : <Badge tone={st.tone}>{st.label}</Badge>}</td>
                    <td>
                      <Groups groups={v.groups} />
                    </td>
                    <td className="small">
                      {v.submitted_by}
                      <div className="muted">{when(v.submitted_at)}</div>
                    </td>
                    <td className="small">
                      {v.reviewed_by ? `${v.reviewed_by}, ${when(v.reviewed_at)}` : "–"}
                      {v.review_note && <div className="muted">{v.review_note}</div>}
                    </td>
                    <td>
                      {lib.is_admin && !live && v.status === "approved" && (
                        <Button
                          variant="ghost"
                          disabled={busy}
                          onClick={() => act(() => api.put(`/api/skills/${s.name}/live`, { version: v.version }), `Version ${v.version} of ${shown.title} is live again.`)}
                        >
                          Make live
                        </Button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </Card>
  );
}

/** The Skills page. */
export default function Skills() {
  const q = useLoad(() => api.get<SkillLibrary>("/api/skills"));
  const [knownGroups, setKnownGroups] = useState<string[]>([]);
  // Admins pick groups from those seen on coding-tools keys.
  useEffect(() => {
    if (q.data?.is_admin)
      api
        .get<IdeAdmin>("/api/ide/settings")
        .then((d) => setKnownGroups(d.known_groups ?? []))
        .catch(() => undefined);
  }, [q.data?.is_admin]);
  const [selected, setSelected] = useState("");
  const [editing, setEditing] = useState<{ name: string; md: string; yml: string; groups: string[] } | "new" | null>(null);
  const [message, setMessage] = useState("");
  const lib = q.data;
  const current = useMemo(() => lib?.skills.find((s) => s.name === selected) ?? null, [lib, selected]);

  const done = (s: SkillView) => {
    setEditing(null);
    setSelected(s.name);
    setMessage(s.message ?? "Saved.");
    q.reload();
  };

  return (
    <div className="stack">
      <PageHeader
        title="Skills"
        lead="Tasks Posterra Code offers developers as cards, such as Query the sales warehouse or Draft a Jira ticket. Each version is checked by a reviewer on Approvals before anyone gets it, and goes only to the groups you choose."
        actions={
          <Button variant="primary" onClick={() => setEditing("new")}>
            Add a skill
          </Button>
        }
      />
      <Alert>{q.error}</Alert>
      <Alert tone="ok">{message}</Alert>
      {q.loading && !lib ? (
        <Empty>Loading…</Empty>
      ) : !lib ? null : lib.skills.length === 0 ? (
        <Empty>
          No skills yet. Posterra Code comes with eight everyday ones built in. Add your organisation's own here: write one in the page, or upload a folder in the
          Agent Skills format.
        </Empty>
      ) : (
        <Card className="flush">
          <div className="table-wrap">
            <table className="skills-table">
              <thead>
                <tr>
                  <th>Skill</th>
                  <th>Who gets it</th>
                  <th>Most it does alone</th>
                  <th>Status</th>
                  <th>Updated</th>
                </tr>
              </thead>
              <tbody>
                {lib.skills.map((s) => {
                  const v = s.live ?? s.versions[0];
                  const st = status(s);
                  return (
                    <tr
                      key={s.name}
                      className={`clickable ${selected === s.name ? "selected" : ""}`}
                      onClick={() => setSelected(selected === s.name ? "" : s.name)}
                    >
                      <td>
                        <button
                          type="button"
                          className="link-btn"
                          aria-expanded={selected === s.name}
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelected(selected === s.name ? "" : s.name);
                          }}
                        >
                          {v?.title ?? s.name}
                        </button>
                        <div className="muted small mono">{s.name}</div>
                      </td>
                      <td>{v && <Groups groups={v.groups} />}</td>
                      <td className="small">
                        {v ? LEVEL[v.level] : "–"}
                        {v?.read_only ? <div className="muted">reads only</div> : null}
                      </td>
                      <td>
                        <Badge tone={st.tone}>{st.label}</Badge>
                      </td>
                      <td className="small">
                        v{s.live_version || v?.version} · {when(s.updated_at)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      {current && lib && (
        <SkillDetail
          key={current.name}
          s={current}
          lib={lib}
          onChange={(msg) => {
            setMessage(msg);
            q.reload();
          }}
          onNewVersion={(b) => setEditing({ name: current.name, ...b, groups: (current.live ?? current.versions[0]).groups })}
        />
      )}
      {editing && lib && (
        <SkillEditor
          base={editing === "new" ? undefined : editing}
          isAdmin={lib.is_admin}
          knownGroups={knownGroups}
          onClose={() => setEditing(null)}
          onDone={done}
        />
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Approvals

function SkillRequest({ r, done }: { r: SkillReview; done: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const decide = async (approve: boolean) => {
    if (!approve && !note.trim()) {
      setError("Say what to change, so the author knows.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api.post(`/api/skills/${encodeURIComponent(r.name)}/${approve ? "approve" : "reject"}`, { version: r.version, note });
      done();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const widened = r.live && (r.groups.length === 0 ? r.live.groups.length > 0 : r.live.groups.length > 0 && r.groups.some((g) => !r.live!.groups.includes(g)));
  const raised = r.live && ["guided", "standard", "expert"].indexOf(r.level) > ["guided", "standard", "expert"].indexOf(r.live.level);
  return (
    <section className="card review" aria-label={`Review ${r.title} version ${r.version}`}>
      <div className="review-head">
        <div>
          <h3>
            {r.title} <span className="muted small">v{r.version}</span>
          </h3>
          <div className="muted small">
            <span className="mono">{r.name}</span> · {r.live ? `changes live version ${r.live.version}` : "new skill"} · from {r.submitted_by} · {when(r.submitted_at)}
          </div>
        </div>
        <Badge tone="warn">Waiting</Badge>
      </div>
      <p>{r.description}</p>
      {r.change_note && (
        <p className="small" style={{ marginTop: 0 }}>
          <span className="muted">Note: </span>
          {r.change_note}
        </p>
      )}
      <div className="review-facts">
        <div>
          <div className="muted small">Who gets it</div>
          <Groups groups={r.groups} />
          {widened && <div className="small text-warn">Reaches more people than the live version</div>}
          <div className="muted small" style={{ marginTop: 8 }}>
            {r.live ? `Changed since version ${r.live.version}` : `Files (${r.files.length})`}
          </div>
          <div className="chips">
            {(r.live ? r.changed : r.files.map((f) => f.path)).map((p) => (
              <span key={p} className="chip">
                {p}
              </span>
            ))}
            {r.live && r.changed.length === 0 && <span className="muted small">Only who gets it</span>}
          </div>
        </div>
        <div>
          <div className="muted small">Most it does alone</div>
          <div className="small">
            {LEVEL[r.level]}
            {r.read_only ? " · reads and answers only" : ""}
          </div>
          {raised && <div className="small text-warn">Higher than the live version ({LEVEL[r.live!.level]})</div>}
          <div className="muted small" style={{ marginTop: 8 }}>
            Tools it needs
          </div>
          <div className="small">{r.tools.length ? r.tools.join(", ") : "None"}</div>
        </div>
      </div>
      <details className="skill-files">
        <summary>Read the instructions (SKILL.md{r.posterra_yaml ? " and posterra.yaml" : ""})</summary>
        <pre className="secret small">{r.skill_md}</pre>
        {r.posterra_yaml && <pre className="secret small">{r.posterra_yaml}</pre>}
      </details>
      {r.mine ? (
        <p className="muted small">You sent this version, so another reviewer has to decide.</p>
      ) : (
        <div className="review-decide">
          <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note for the author (needed if you don't approve)" aria-label={`Note for the author of ${r.title}`} />
          <div className="actions">
            <Button variant="danger" disabled={busy} onClick={() => decide(false)}>
              Don't approve
            </Button>
            <Button variant="primary" disabled={busy} onClick={() => decide(true)}>
              Approve
            </Button>
          </div>
        </div>
      )}
      <Alert>{error}</Alert>
    </section>
  );
}

/** The skills section of Approvals: versions waiting for a reviewer. */
export function SkillReviews({ onChange }: { onChange?: () => void }) {
  const q = useLoad(() => api.get<SkillReviewQueue>("/api/skills/reviews/queue"));
  const d = q.data;
  return (
    <>
      <h2 className="section-title" id="skills">
        Skills{d && d.pending.length > 0 ? ` (${d.pending.length})` : ""}
      </h2>
      <p className="muted small" style={{ marginTop: -4 }}>
        Instructions Posterra Code follows for developers. Check what each one tells the agent to do, who gets it and how much it may do alone. Approved versions go
        live at once.
      </p>
      <Alert>{q.error}</Alert>
      {q.loading && !d ? (
        <Empty>Loading…</Empty>
      ) : !d ? null : d.pending.length === 0 ? (
        <Empty>No skills are waiting. New ones and new versions appear here when builders send them.</Empty>
      ) : (
        <div className="stack" style={{ gap: 12 }}>
          {d.pending.map((r) => (
            <SkillRequest
              key={`${r.name}:${r.version}`}
              r={r}
              done={() => {
                q.reload();
                onChange?.();
              }}
            />
          ))}
        </div>
      )}
    </>
  );
}
