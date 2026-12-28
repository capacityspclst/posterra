// Use Posterra in your coding tools: a developer requests a key, a platform
// admin approves it (with the organisation's ITSM ticket when set), and the
// developer collects it once here, then copies the setup for Posterra Code,
// Cline, Continue, Cursor or Claude Code. The snippets fill the key in until the page is left.
// Open in VS Code collects it straight into Posterra Code instead: the link carries a
// one-time code, never the key, and the extension swaps the code for the key.
import { useEffect, useState } from "react";
import { ApiError, api, type CodingTools as Info, type KeyRequest } from "../api";
import { Alert, Badge, Button, Card, Copy, Field, Meter, useLoad, usd, when } from "../ui";

type Tool = "posterra" | "cline" | "continue" | "cursor" | "claude" | "other";
const TOOLS: [Tool, string][] = [
  ["posterra", "Posterra Code"],
  ["cline", "Cline"],
  ["continue", "Continue"],
  ["cursor", "Cursor"],
  ["claude", "Claude Code"],
  ["other", "Other tools"],
];

interface Step {
  title: string;
  text?: string;
  link?: { href: string; label: string };
  code?: string;
}

// The Posterra Code version this console offers: each version is its own
// GitHub release (docs/runbooks/releasing.md). platform-api's
// test_releases.py keeps it equal to clients/vscode/package.json.
const POSTERRA_CODE_VERSION = "0.6.0";
const POSTERRA_CODE_RELEASE = `https://github.com/capacityspclst/posterra/releases/tag/posterra-code-v${POSTERRA_CODE_VERSION}`;

function steps(tool: Tool, d: Info, key: string, model: string): Step[] {
  const k = key || "<your key>";
  const mcpJson = (extra: Record<string, string> = {}) =>
    JSON.stringify({ mcpServers: { posterra: { ...extra, url: d.mcp_url, headers: { Authorization: `Bearer ${k}` } } } }, null, 2);
  const fast = d.chat_models.find((m) => /fast/.test(m)) ?? model;
  switch (tool) {
    case "posterra":
      return [
        {
          title: "Install",
          text: `Posterra Code is Posterra's own coding agent for VS Code. Download posterra-code-${POSTERRA_CODE_VERSION}.vsix, then in VS Code open Extensions, click ⋯ and choose Install from VSIX. If your organisation keeps its own copy, your Posterra admin will tell you where.`,
          link: { href: POSTERRA_CODE_RELEASE, label: `Posterra Code ${POSTERRA_CODE_VERSION} download` },
        },
        {
          title: "Sign in",
          text: `When your key is approved, click Open in VS Code above: VS Code opens and asks to sign Posterra Code in to ${host(d.gateway_url)}, with nothing to paste. To sign in by hand instead, click Sign in in the Posterra Code panel, and enter the gateway address exactly as shown, without /v1, then your key:`,
          code: `Gateway address: ${d.gateway_url}\nKey:             ${k}`,
        },
        {
          title: "Models and tools",
          text: "Nothing else to set up: Posterra Code reads the models on your key, your budget, the organisation's rules and its tools from Posterra.",
        },
      ];
    case "cline":
      return [
        {
          title: "Models",
          text: "In Cline, open Settings. Choose OpenAI Compatible as the API provider and fill in:",
          code: `Base URL: ${d.openai_base_url}\nAPI key:  ${k}\nModel ID: ${model}`,
        },
        {
          title: "Your organisation's tools (optional)",
          text: "In Cline, open MCP Servers, then Configure, and add this to cline_mcp_settings.json:",
          code: mcpJson({ type: "streamableHttp" }),
        },
      ];
    case "continue":
      return [
        {
          title: "Models and tools",
          text: "Add this to ~/.continue/config.yaml (or your Continue assistant):",
          code: [
            "name: Posterra",
            "version: 1.0.0",
            "schema: v1",
            "models:",
            `  - name: Posterra ${model}`,
            "    provider: openai",
            `    model: ${model}`,
            `    apiBase: ${d.openai_base_url}`,
            `    apiKey: ${k}`,
            "    roles: [chat, edit, apply]",
            "mcpServers:",
            "  - name: Posterra",
            "    type: streamable-http",
            `    url: ${d.mcp_url}`,
            "    requestOptions:",
            "      headers:",
            `        Authorization: Bearer ${k}`,
          ].join("\n"),
        },
      ];
    case "cursor":
      return [
        {
          title: "Models",
          text: `Open Cursor Settings, then Models. Paste the key as the OpenAI API key, turn on Override OpenAI Base URL, and add ${d.chat_models.join(", ")} as custom models.`,
          code: `Base URL: ${d.openai_base_url}\nAPI key:  ${k}`,
        },
        {
          title: "Your organisation's tools (optional)",
          text: "Add this to ~/.cursor/mcp.json:",
          code: mcpJson(),
        },
        {
          title: "Good to know",
          text: "Cursor sends these model calls from its own servers, so the gateway must be reachable from the internet. On a private network, use Cline or Continue. Tab completion still uses Cursor's own service.",
        },
      ];
    case "claude":
      return [
        {
          title: "Models",
          text: "Set these in your shell profile, or in the env section of ~/.claude/settings.json:",
          code: `export ANTHROPIC_BASE_URL=${d.gateway_url}\nexport ANTHROPIC_AUTH_TOKEN=${k}\nexport ANTHROPIC_MODEL=${model}\nexport ANTHROPIC_DEFAULT_HAIKU_MODEL=${fast}`,
        },
        {
          title: "Your organisation's tools (optional)",
          code: `claude mcp add --transport http posterra ${d.mcp_url} \\\n  --header "Authorization: Bearer ${k}"`,
        },
      ];
    default:
      return [
        {
          title: "Any OpenAI-compatible tool",
          text: "Aider, Zed, JetBrains AI Assistant, Open WebUI and the OpenAI SDKs all take a base URL and a key:",
          code: `export OPENAI_BASE_URL=${d.openai_base_url}\nexport OPENAI_API_KEY=${k}\n\ncurl $OPENAI_BASE_URL/chat/completions -H "Authorization: Bearer $OPENAI_API_KEY" \\\n  -H "Content-Type: application/json" -d '{"model": "${model}", "messages": [{"role": "user", "content": "Hi"}]}'`,
        },
        {
          title: "Your organisation's tools over MCP",
          text: "Any MCP client that speaks streamable HTTP can connect with the same key:",
          code: `URL:    ${d.mcp_url}\nHeader: Authorization: Bearer ${k}`,
        },
      ];
  }
}

const TOOL_NAMES = ["Posterra Code", "Cline", "Continue", "Cursor", "Claude Code", "Other"];

function host(url: string) {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** An Open in VS Code link: the gateway and a one-time code, never the key. */
interface VscodeLink {
  link: string;
  gateway_url: string;
  expires_at: string;
}

/** The Coding tools card in My workspace: a developer's key, requests and setup for each tool. */
export function CodingTools() {
  const info = useLoad(() => api.get<Info>("/api/my-ai/coding-tools").catch((e) => (e instanceof ApiError && e.status === 403 ? null : Promise.reject(e))));
  const [key, setKey] = useState("");
  const [tool, setTool] = useState<Tool>("posterra");
  const [model, setModel] = useState("");
  const [changing, setChanging] = useState(false);
  const [notice, setNotice] = useState(() => localStorage.getItem("posterra.key.notices") !== "off");
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [vscode, setVscode] = useState<VscodeLink | null>(null);
  const [signedIn, setSignedIn] = useState(false);
  const d = info.data;
  const waiting = d?.request?.status === "approved";
  // While VS Code signs in, look every few seconds for the key to be collected,
  // until the link's code stops working.
  useEffect(() => {
    if (!vscode) return;
    if (!waiting) {
      setVscode(null);
      setSignedIn(true);
      return;
    }
    const left = Date.parse(vscode.expires_at) - Date.now();
    const poll = window.setInterval(() => void info.reload(), 3000);
    const stop = window.setTimeout(() => window.clearInterval(poll), Math.max(0, left));
    return () => {
      window.clearInterval(poll);
      window.clearTimeout(stop);
    };
  }, [vscode, waiting, info.reload]);
  if (!d) return info.error ? <Alert>{info.error}</Alert> : null;
  const chosen = model || d.chat_models.find((m) => /reason|frontier/.test(m)) || d.chat_models[0] || "agent-default";
  const req = d.request;
  const open = req && (req.status === "pending" || req.status === "approved");

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      info.reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const collect = (r: KeyRequest) =>
    run(async () => {
      const out = await api.post<{ key: string }>(`/api/my-ai/coding-tools/requests/${r.id}/collect`, {});
      setKey(out.key);
    });
  const openVscode = (r: KeyRequest) =>
    run(async () => {
      const out = await api.post<VscodeLink>(`/api/my-ai/coding-tools/requests/${r.id}/vscode`, {});
      setVscode(out);
      window.location.href = out.link;
    });
  const withdraw = (r: KeyRequest) => window.confirm("Withdraw your key request?") && run(() => api.del(`/api/my-ai/coding-tools/requests/${r.id}`).then(() => undefined));
  const revoke = () =>
    window.confirm("Revoke your coding-tools key? Every tool using it stops working, and you'll need to request a new one.") &&
    run(async () => {
      await api.del("/api/my-ai/coding-tools/key");
      setKey("");
    });

  return (
    <Card
      className="coding-tools"
      title="Coding tools"
      actions={
        <>
          {d.key && !key && (
            <Button variant="ghost" disabled={busy} onClick={revoke}>
              Revoke my key
            </Button>
          )}
          {d.key?.id && !open && !asking && <Button onClick={() => { setChanging(true); setAsking(true); }}>Request model access, budget or renewal</Button>}
          {!open && !asking && (
            <Button variant={d.key ? "secondary" : "primary"} disabled={busy} onClick={() => { setChanging(false); setAsking(true); }}>
              {d.key ? "Request a new key" : "Connect a coding tool"}
            </Button>
          )}
        </>
      }
    >
      <p className="small" style={{ marginTop: 0 }}>
        Point Cline, Continue, Cursor, Claude Code or any OpenAI-compatible tool at Posterra with your own key. Your coding then uses the models your organisation approved, counts against your budget, follows its policies,
        and shows up on this page. The same key gives your coding agent your organisation's connections as MCP tools.
      </p>
      <Alert>{error}</Alert>
      {signedIn && !key && (
        <Alert tone="ok">Posterra Code is signed in. Your key went straight to VS Code, and Posterra doesn't keep it. To use it in another tool too, request a new key.</Alert>
      )}
      {key ? (
        <div className="coding-key">
          <div className="small">
            <strong>Your key.</strong> Copy it now: Posterra shows it only once and doesn't keep it. The setup below already includes it.
          </div>
          <div className="row" style={{ gap: 8 }}>
            <code className="secret">{key}</code>
            <Copy text={key} />
          </div>
        </div>
      ) : asking ? (
        <RequestForm
          d={d}
          changing={changing}
          replacing={!!d.key && !changing}
          onCancel={() => setAsking(false)}
          onDone={() => {
            setAsking(false);
            info.reload();
          }}
        />
      ) : req && open ? (
        <RequestStatus r={req} itsm={d.itsm} busy={busy} vscode={vscode} onVscode={() => openVscode(req)} onCollect={() => collect(req)} onWithdraw={() => withdraw(req)} />
      ) : (
        <>
          {req && <ClosedRequest r={req} />}
          {d.key ? (
            <div className="small muted">
              Your key <code>{d.key.hint}</code> <Badge tone={d.key.status === "active" ? "ok" : "bad"}>{d.key.status}</Badge> · created {when(d.key.created_at)}
              {d.key.expires_at && ` · expires ${when(d.key.expires_at)}`}. Allowed models: {d.key.models.join(", ")}.
              {d.key.access_reasons?.map(reason => <div key={reason}><Badge tone="warn">{reason.replaceAll("_", " ")}</Badge></div>)}
              <div>{d.key.budget_usd ? d.key.spend_usd == null ? "Current budget usage unavailable" : <Meter value={d.key.spend_usd} max={d.key.budget_usd} label={`${usd(d.key.spend_usd)} of ${usd(d.key.budget_usd)} · ${usd(Math.max(0,d.key.budget_usd-d.key.spend_usd))} remaining`} /> : "No key budget limit"}</div>
              {d.key.checked_at && <small>Checked {when(d.key.checked_at)} {d.key.budget_resets_at && ` · resets ${when(d.key.budget_resets_at)}`}</small>}
              <div><label><input type="checkbox" checked={notice} onChange={e => { setNotice(e.target.checked); localStorage.setItem("posterra.key.notices", e.target.checked ? "on" : "off"); }} /> Show budget and expiry reminders on this device</label></div>
              {notice && ((d.key.budget_usd > 0 && (d.key.spend_usd ?? 0) >= 0.8 * d.key.budget_usd) || (d.key.expires_at && Date.parse(d.key.expires_at) < Date.now() + 7 * 86400000)) && <Alert tone="info">Review your key’s budget and expiry. You can request a change here.</Alert>}
            </div>
          ) : (
            !req && <div className="small muted">Choose your tool and request access. Once approved, return here to finish connecting it.</div>
          )}
        </>
      )}

      <div className="coding-head">
        <div className="tabs" role="tablist" aria-label="Coding tool">
          {TOOLS.map(([id, label]) => (
            <button key={id} role="tab" aria-selected={tool === id} className={`tab ${tool === id ? "active" : ""}`} onClick={() => setTool(id)}>
              {label}
            </button>
          ))}
        </div>
        {d.chat_models.length > 1 && tool !== "posterra" && (
          <label className="small muted row" style={{ gap: 6 }}>
            Model
            <select value={chosen} onChange={(e) => setModel(e.target.value)} style={{ width: "auto" }}>
              {d.chat_models.map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </label>
        )}
      </div>
      <ol className="steps">
        {steps(tool, d, key, chosen).map((s) => (
          <li key={s.title}>
            <strong>{s.title}</strong>
            {s.text && <div className="small">{s.text}</div>}
            {s.link && (
              <div className="small">
                <a href={s.link.href} target="_blank" rel="noreferrer">
                  {s.link.label} ↗
                </a>
              </div>
            )}
            {s.code && (
              <>
                <pre className="result">{s.code}</pre>
                <Copy text={s.code} />
              </>
            )}
          </li>
        ))}
      </ol>
    </Card>
  );
}

function periodWords(duration: string) {
  return { "1d": "a day", "7d": "a week", "30d": "every 30 days" }[duration] ?? `every ${duration}`;
}

function itsmName(itsm: Info["itsm"]) {
  return itsm.name.replace(/\s*\(demo\)$/i, "") || "ServiceNow";
}

const MIN_PURPOSE = 10;

function RequestForm({ d, changing, replacing, onCancel, onDone }: { d: Info; changing: boolean; replacing: boolean; onCancel: () => void; onDone: () => void }) {
  const [toolName, setToolName] = useState("");
  const [purpose, setPurpose] = useState("");
  const [models, setModels] = useState<string[]>(changing && d.key ? d.key.models : d.offered_models.filter((m) => !m.startsWith("embed")).slice(0, 2));
  const [budget, setBudget] = useState(changing && d.key ? String(d.key.budget_usd) : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const purposeLength = purpose.trim().length;
  // Say what's missing instead of leaving Send greyed out with no reason.
  const missing = [
    !toolName && "your coding tool",
    purposeLength < MIN_PURPOSE && (purposeLength ? `${MIN_PURPOSE - purposeLength} more characters in what you'll use it for` : "what you'll use it for"),
    !models.length && "at least one model",
  ].filter(Boolean) as string[];
  const send = async () => {
    setBusy(true);
    setError("");
    try {
      await api.post("/api/my-ai/coding-tools/requests", { change_key_id: changing ? d.key?.id : undefined, tool: toolName, purpose, models, budget_usd: Number(budget || 0) });
      onDone();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <div className="coding-request">
      <div className="small">
        {changing ? "Describe the change or renewal you need. An admin reviews it and your existing secret stays the same." : d.auto.group
          ? `You're in ${d.auto.group}, so your key is approved as soon as you send this, with a budget of ${usd(d.auto.budget_usd)} ${periodWords(d.auto.budget_duration)}. Ask for more than that and an admin decides instead.`
          : d.itsm.kind
          ? `Your request goes to ${itsmName(d.itsm)} as a ${d.itsm.kind === "catalog" ? "catalog request" : "ticket"} and to Posterra's platform admins. You get the key here once they approve it.`
          : "Posterra's platform admins approve each request. You get the key here once they do."}
        {replacing && " The new key replaces your current one when it's approved."}
      </div>
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="Tool">
          <select value={toolName} onChange={(e) => setToolName(e.target.value)}>
            <option value="">Choose a coding tool</option>
            {TOOL_NAMES.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </Field>
        <div className="full">
          <Field label="What you'll use it for" hint={`At least ${MIN_PURPOSE} characters, so the approver knows what the key is for.`}>
            <textarea rows={3} value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="For example: refactoring the payments service and writing its tests" />
          </Field>
        </div>
        <details className="full" open={changing || !models.length || undefined}>
          <summary>Model access and budget</summary>
          <Field label={changing ? `Requested budget per ${d.key?.budget_duration} (US$)` : "Monthly budget you expect (US$)"} hint="Optional. The admin sets the actual limit.">
            <input type="number" min={0} value={budget} onChange={(e) => setBudget(e.target.value)} placeholder="No preference" />
          </Field>
          <fieldset>
            <legend>Requested models</legend>
            <div className="checks">
              {d.offered_models.map((m) => (
                <label key={m}>
                  <input type="checkbox" checked={models.includes(m)} onChange={(e) => setModels(e.target.checked ? [...models, m] : models.filter((x) => x !== m))} />
                  <span className="chip chip-alias">{m}</span>
                </label>
              ))}
            </div>
          </fieldset>
        </details>
      </div>
      <div className="actions">
        <Button onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
        <Button variant="primary" onClick={send} disabled={busy || missing.length > 0}>
          Send request
        </Button>
      </div>
      {missing.length > 0 && (
        <div className="small muted" role="status" style={{ textAlign: "right" }}>
          To send, add {missing.join(" and ")}.
        </div>
      )}
    </div>
  );
}

function Ticket({ r }: { r: KeyRequest }) {
  if (!r.ticket) return null;
  return r.ticket_link ? (
    <a href={r.ticket_link} target="_blank" rel="noreferrer">
      {r.ticket}
    </a>
  ) : (
    <code>{r.ticket}</code>
  );
}

function RequestStatus({
  r,
  itsm,
  busy,
  vscode,
  onVscode,
  onCollect,
  onWithdraw,
}: {
  r: KeyRequest;
  itsm: Info["itsm"];
  busy: boolean;
  vscode: VscodeLink | null;
  onVscode: () => void;
  onCollect: () => void;
  onWithdraw: () => void;
}) {
  if (r.status === "approved")
    return (
      <div className="coding-key">
        <div className="small">
          <strong>Your key is approved</strong>
          {r.auto_group ? ` automatically: you're in ${r.auto_group}` : r.decided_by && ` by ${r.decided_by}`}. Open it in VS Code to sign Posterra Code in, or show it once to set up another tool below. Collect it by {when(r.collect_by)}, or it is switched off.
          {r.note && <div className="muted">Note: {r.note}</div>}
        </div>
        <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
          <Button variant="primary" disabled={busy} onClick={onVscode}>
            Open in VS Code
          </Button>
          <Button variant="secondary" disabled={busy} onClick={onCollect}>
            Show my key
          </Button>
        </div>
        {vscode && (
          <div className="small vscode-wait" role="status">
            <div>
              VS Code should open and ask to sign in to Posterra at <strong>{host(vscode.gateway_url)}</strong>. Choose Sign in there, and this page updates.
            </div>
            <div className="muted">
              Didn't open? Install{" "}
              <a href={POSTERRA_CODE_RELEASE} target="_blank" rel="noreferrer">
                Posterra Code {POSTERRA_CODE_VERSION}
              </a>{" "}
              or later first, then <a href={vscode.link}>open VS Code again</a>. The link works until {new Date(vscode.expires_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}.
            </div>
          </div>
        )}
      </div>
    );
  const inItsm = r.ticket_kind === "catalog" && r.ticket_approval !== "approved";
  return (
    <div className="coding-request">
      <div className="row" style={{ justifyContent: "space-between", gap: 8 }}>
        <div className="small">
          <Badge tone="warn">Waiting</Badge> You asked for a key for {r.tool || "your coding tools"} {when(r.created_at)}
          {r.ticket && (
            <>
              {" "}
              · {itsmName(itsm)} <Ticket r={r} />
            </>
          )}
          .{" "}
          {inItsm ? `It's waiting for its approval in ${itsmName(itsm)}, then a Posterra admin issues the key.` : "A Posterra admin will approve it or say why not."}
          <div className="muted">Models: {r.models.join(", ")}{r.budget_usd ? ` · budget ${usd(r.budget_usd)} a month` : ""}</div>
        </div>
        <Button variant="ghost" disabled={busy} onClick={onWithdraw}>
          Withdraw
        </Button>
      </div>
    </div>
  );
}

const CLOSED: Record<string, string> = {
  updated: "Your change was approved and applied to your existing key",
  rejected: "Your last key request wasn't approved",
  cancelled: "Your last key request was withdrawn",
  expired: "Your approved key wasn't collected in time, so it was switched off",
  collected: "Your key was collected",
};

function ClosedRequest({ r }: { r: KeyRequest }) {
  if (r.status === "collected") return null;
  return (
    <Alert tone={r.status === "rejected" ? "bad" : "info"}>
      {CLOSED[r.status] ?? "Your last key request is closed"}
      {r.decided_by && r.status === "rejected" && ` (${r.decided_by})`}
      {r.note ? `: ${r.note}` : "."} You can send a new request.
    </Alert>
  );
}
