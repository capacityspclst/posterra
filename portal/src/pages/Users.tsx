// Users: local accounts in Keycloak, their roles and workspaces.

import { useState } from "react";
import { api, type Me, type UserEntry } from "../api";
import { Alert, Badge, Button, Card, Copy, Empty, Field, Modal, PageHeader, useLoad } from "../ui";

interface UsersData {
  users: UserEntry[];
  roles: { group: string; label: string }[];
  workspaces: string[];
}

/** The Users page. */
export default function Users({ me }: { me: Me | null }) {
  const { data, error, reload } = useLoad(() => api.get<UsersData>("/api/users"));
  const [editing, setEditing] = useState<UserEntry | "new" | null>(null);
  const [secret, setSecret] = useState<{ user: string; password: string } | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [newWorkspace, setNewWorkspace] = useState("");

  const label = (g: string) => data?.roles.find((r) => r.group === g)?.label ?? g;

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMessage(null);
    try {
      await fn();
      setMessage({ tone: "ok", text: ok });
      reload();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    }
  };

  return (
    <>
      <PageHeader
        title="Users"
        lead="Local accounts, what each person can do, and which workspaces they belong to. Sign-in is shared by Studio, this console and traces."
        actions={
          <Button variant="primary" onClick={() => setEditing("new")}>
            Add a user
          </Button>
        }
      />
      <Alert>{error}</Alert>
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(260px, 1fr)", alignItems: "start" }}>
        <Card className="flush" title="People">
          {data && data.users.length === 0 && <Empty>No users yet.</Empty>}
          {data && data.users.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Person</th>
                    <th>Roles</th>
                    <th>Workspaces</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {data.users.map((u) => (
                    <tr key={u.id}>
                      <td>
                        <strong>{u.username}</strong> {!u.enabled && <Badge tone="muted">Turned off</Badge>}
                        {u.federated && <Badge tone="info">Entra ID</Badge>}
                        <div className="muted small">
                          {[u.first_name, u.last_name].filter(Boolean).join(" ")}
                          {u.email && ` · ${u.email}`}
                        </div>
                      </td>
                      <td>
                        <span className="row">
                          {u.roles.length ? u.roles.map((r) => <Badge key={r} tone={r === "posterra-platform-admins" ? "info" : "muted"}>{label(r)}</Badge>) : <span className="muted">No access</span>}
                        </span>
                      </td>
                      <td className="small">{u.workspaces.join(", ") || <span className="muted">None</span>}</td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => setEditing(u)}>
                          Edit
                        </Button>
                        <Button
                          variant="ghost"
                          onClick={async () => {
                            try {
                              const r = await api.post<{ temporary_password: string }>(`/api/users/${u.id}/reset-password`);
                              setSecret({ user: u.username, password: r.temporary_password });
                            } catch (e) {
                              setMessage({ tone: "bad", text: (e as Error).message });
                            }
                          }}
                        >
                          Reset password
                        </Button>
                        {u.username !== me?.username && (
                          <Button variant="ghost" onClick={() => run(() => api.patch(`/api/users/${u.id}`, { enabled: !u.enabled }), u.enabled ? `${u.username} can no longer sign in.` : `${u.username} can sign in again.`)}>
                            {u.enabled ? "Turn off" : "Turn on"}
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
        <div className="stack">
          <Card title="Workspaces">
            <p className="muted small" style={{ marginTop: 0 }}>
              One per team. A published agent's usage and budget roll up to its owner's workspace.
            </p>
            {data && data.workspaces.length === 0 && <p className="muted">No workspaces yet.</p>}
            <div className="stack" style={{ gap: 6 }}>
              {data?.workspaces.map((w) => (
                <div key={w} className="row spread">
                  <span>{w}</span>
                  <Button variant="ghost" onClick={() => run(() => api.del(`/api/workspaces/${encodeURIComponent(w)}`), `${w} deleted.`)}>
                    Delete
                  </Button>
                </div>
              ))}
            </div>
            <div className="row" style={{ marginTop: 12, flexWrap: "nowrap" }}>
              <input value={newWorkspace} onChange={(e) => setNewWorkspace(e.target.value)} placeholder="claims-team" aria-label="New workspace name" />
              <Button
                disabled={!newWorkspace.trim()}
                onClick={() =>
                  run(async () => {
                    await api.post("/api/workspaces", { name: newWorkspace.trim() });
                    setNewWorkspace("");
                  }, `${newWorkspace} created.`)
                }
              >
                Add
              </Button>
            </div>
          </Card>
          <Card title="Roles">
            <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
              <li><strong>Viewer</strong>: uses agents shared with them</li>
              <li><strong>Builder</strong>: builds and publishes agents in Studio</li>
              <li><strong>Workspace owner</strong>: manages a team and its cost</li>
              <li><strong>Reviewer</strong>: approves agents (Phase 2)</li>
              <li><strong>Platform admin</strong>: this console, and users and groups in Keycloak's admin console (<strong>Tools</strong> menu)</li>
              <li><strong>Compliance officer</strong>: legal discovery of prompts and responses. Platform admins don't have it unless you add it.</li>
            </ul>
          </Card>
        </div>
      </div>
      {editing && data && (
        <EditUser
          user={editing === "new" ? null : editing}
          data={data}
          isSelf={editing !== "new" && editing.username === me?.username}
          onClose={() => setEditing(null)}
          onDone={(text, password) => {
            const name = editing === "new" ? "" : editing.username;
            setEditing(null);
            setMessage({ tone: "ok", text });
            if (password) setSecret({ user: name || text.split(" ")[0], password });
            reload();
          }}
        />
      )}
      {secret && (
        <Modal title={`Temporary password for ${secret.user}`} onClose={() => setSecret(null)} footer={<Button variant="primary" onClick={() => setSecret(null)}>Done</Button>}>
          <p>Share this with {secret.user} privately. They'll choose their own password the first time they sign in. It won't be shown again.</p>
          <div className="row" style={{ flexWrap: "nowrap" }}>
            <div className="secret" style={{ flex: 1 }}>{secret.password}</div>
            <Copy text={secret.password} />
          </div>
        </Modal>
      )}
    </>
  );
}

function EditUser({
  user,
  data,
  isSelf,
  onClose,
  onDone,
}: {
  user: UserEntry | null;
  data: UsersData;
  isSelf: boolean;
  onClose: () => void;
  onDone: (text: string, password?: string) => void;
}) {
  const [username, setUsername] = useState(user?.username ?? "");
  const [email, setEmail] = useState(user?.email ?? "");
  const [first, setFirst] = useState(user?.first_name ?? "");
  const [last, setLast] = useState(user?.last_name ?? "");
  const [roles, setRoles] = useState<string[]>(user?.roles ?? ["posterra-builders"]);
  const [workspaces, setWorkspaces] = useState<string[]>(user?.workspaces ?? []);
  const [error, setError] = useState("");

  const toggle = (list: string[], set: (v: string[]) => void, v: string, on: boolean) => set(on ? [...list, v] : list.filter((x) => x !== v));

  const save = async () => {
    setError("");
    try {
      if (user) {
        await api.patch(`/api/users/${user.id}`, { email, first_name: first, last_name: last, roles, workspaces });
        onDone(`${user.username} updated.`);
      } else {
        const r = await api.post<{ temporary_password: string }>("/api/users", { username, email, first_name: first, last_name: last, roles, workspaces });
        onDone(`${username} added.`, r.temporary_password);
      }
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal
      title={user ? `Edit ${user.username}` : "Add a user"}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={!username}>
            {user ? "Save" : "Add user"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="Username">
          <input value={username} onChange={(e) => setUsername(e.target.value)} disabled={!!user} autoFocus={!user} />
        </Field>
        <Field label="Email">
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field label="First name">
          <input value={first} onChange={(e) => setFirst(e.target.value)} />
        </Field>
        <Field label="Last name">
          <input value={last} onChange={(e) => setLast(e.target.value)} />
        </Field>
        <div className="full">
          <div className="field" role="group" aria-label="Roles">
            <span className="field-label">Roles</span>
            <div className="checks">
              {data.roles.map((r) => (
                <label key={r.group}>
                  <input
                    type="checkbox"
                    checked={roles.includes(r.group)}
                    disabled={isSelf && r.group === "posterra-platform-admins"}
                    onChange={(e) => toggle(roles, setRoles, r.group, e.target.checked)}
                  />
                  {r.label}
                </label>
              ))}
            </div>
            {isSelf && <span className="field-hint">You can't remove your own platform admin role.</span>}
          </div>
        </div>
        <div className="full">
          <div className="field" role="group" aria-label="Workspaces">
            <span className="field-label">Workspaces</span>
            <div className="checks">
              {data.workspaces.length === 0 && <span className="muted">No workspaces yet.</span>}
              {data.workspaces.map((w) => (
                <label key={w}>
                  <input type="checkbox" checked={workspaces.includes(w)} onChange={(e) => toggle(workspaces, setWorkspaces, w, e.target.checked)} />
                  {w}
                </label>
              ))}
            </div>
          </div>
        </div>
      </div>
    </Modal>
  );
}
