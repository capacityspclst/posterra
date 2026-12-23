// The setup checklist on Home: the few things that turn a fresh install into a
// working platform. Each step checks itself off from live data, so it is never
// out of date. Admins can skip a step that doesn't apply, or hide the list.
import { useEffect, useState } from "react";
import {
  api,
  type EntraStatus,
  type InventoryOverview,
  type Ledger,
  type ObservabilityStatus,
  type PoliciesOverview,
  type ProviderAccount,
  type RecommendedSetup,
  type UserEntry,
} from "../api";
import type { PageId } from "../App";
import { isDemo, setDemo } from "../demo";
import { Button, useLoad } from "../ui";

import { firstAgentGuideUrl } from "./Inventory";
import { RecommendedSetupDialog } from "./RecommendedSetup";
import type { GatewayData, TestResult } from "./Gateway";
import type { CatalogData } from "./Studio";

const HIDE_KEY = "posterra.setup.hidden";
const SKIP_KEY = "posterra.setup.skipped";
const SHOW_EVENT = "posterra:show-setup";

function read<T>(key: string, fallback: T): T {
  try {
    const v = window.localStorage.getItem(key);
    return v == null ? fallback : (JSON.parse(v) as T);
  } catch {
    return fallback;
  }
}
function write(key: string, value: unknown) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private window: the choice lasts for this page only */
  }
}

// Called from the account menu to bring a hidden checklist back.
let askedFromMenu = false;
/** Bring the hidden setup checklist back. */
export function showSetup() {
  askedFromMenu = true;
  write(HIDE_KEY, false);
  window.dispatchEvent(new Event(SHOW_EVENT));
}

// The sign-ins the chart creates. Anyone else means the team has been added.
const STARTER_USERS = ["posterra-admin", "builder"];

interface Step {
  id: string;
  title: string;
  why: string;
  page?: PageId;
  href?: string;
  run?: () => void;
  action: string;
  done: boolean | null; // null: still loading, or the check failed
}

const month = () => new Date().toISOString().slice(0, 7);

/** The setup checklist on Home. */
export function SetupChecklist({ go, studioUrl, studio = true, dashboards = true }: {
  go: (id: PageId) => void;
  studioUrl?: string;
  /** Add-ons this installation runs (docs/install/add-ons.md). */
  studio?: boolean;
  dashboards?: boolean;
}) {
  const [hidden, setHidden] = useState(() => read(HIDE_KEY, false));
  const [skipped, setSkipped] = useState<string[]>(() => read(SKIP_KEY, []));
  // Opened from the account menu: show it even when every step is settled.
  const [asked, setAsked] = useState(() => askedFromMenu);
  useEffect(() => {
    const show = () => {
      setHidden(false);
      setAsked(true);
    };
    window.addEventListener(SHOW_EVENT, show);
    return () => window.removeEventListener(SHOW_EVENT, show);
  }, []);

  const providers = useLoad(() => api.get<{ accounts: ProviderAccount[] }>("/api/providers"));
  const users = useLoad(() => api.get<{ users: UserEntry[] }>("/api/users"));
  const entra = useLoad(() => api.get<EntraStatus>("/api/identity/entra"));
  const policies = useLoad(() => api.get<PoliciesOverview>("/api/policies"));
  const recommended = useLoad(() => api.get<RecommendedSetup>("/api/setup/recommended"));
  const [reviewing, setReviewing] = useState(false);
  const ledger = useLoad(() => api.get<Ledger>(`/api/ledger?month=${month()}`));
  const inventory = useLoad(() => api.get<InventoryOverview>("/api/inventory"));
  const obs = useLoad(() => (dashboards ? api.get<ObservabilityStatus>("/api/observability") : Promise.resolve(null)));

  const gateway = useLoad(() => api.get<GatewayData>("/api/gateway"));
  const catalog = useLoad(() => (studio ? api.get<CatalogData>("/api/studio/catalog") : Promise.resolve(null)));
  const [modelTest, setModelTest] = useState<{ alias: string; result: TestResult } | null>(null);
  const [testing, setTesting] = useState(false);
  const [testError, setTestError] = useState("");
  const chatAliases = gateway.data?.aliases.filter((alias) => alias.type === "chat" && alias.models.length);
  const alias = chatAliases?.find((item) => item.name === "agent-default") ?? chatAliases?.[0];
  const testModel = async () => {
    if (!alias) return;
    setTesting(true);
    setTestError("");
    try {
      const result = await api.post<TestResult>(`/api/gateway/aliases/${encodeURIComponent(alias.name)}/test`);
      setModelTest({ alias: alias.name, result });
      if (!result.ok) setTestError(result.error || "The model test failed. Check your routing settings.");
    } catch (e) {
      setTestError((e as Error).message);
    } finally {
      setTesting(false);
    }
  };
  const launchBuilder = studioUrl && !isDemo();
  const firstAgentLive = inventory.data?.agents.some((a) => a.kind === "studio" && a.state === "active") ?? false;
  const firstAgent: Step = {
    id: "agent",
    title: "Get your first agent running",
    why: "Choose an approved template, test it in the Playground, then publish when ready.",
    action: "Open agent builder",
    href: launchBuilder ? firstAgentGuideUrl(studioUrl) : undefined,
    done: firstAgentLive,
  };
  if (!studio) {
    // Essentials: agents come from coding tools and other platforms, or from Studio once it's added.
    firstAgent.why = "Studio, the agent builder, is an add-on. Turn it on to build agents here, or register the agents your teams run elsewhere.";
    firstAgent.page = "studio";
    firstAgent.action = "About Studio";
    firstAgent.href = undefined;
    firstAgent.done = firstAgentLive || (inventory.data?.agents.length ?? 0) > 0;
  } else if (catalog.error || (catalog.data && (!catalog.data.in_sync || !catalog.data.templates.some((t) => t.approved)))) {
    firstAgent.why = catalog.error ? "Posterra couldn’t check the template catalog." : "Apply the Studio catalog with at least one approved template.";
    firstAgent.page = "studio";
    firstAgent.action = "Manage Studio catalog";
    firstAgent.href = undefined;
  } else if (gateway.error || (gateway.data && (!gateway.data.gateway.reachable || !alias))) {
    firstAgent.why = "A working chat model is needed. Check the gateway and configure a chat alias if needed.";
    firstAgent.page = "gateway";
    firstAgent.action = "Check model routing";
    firstAgent.href = undefined;
  } else if (alias && catalog.data && !firstAgentLive && !(modelTest?.alias === alias.name && modelTest.result.ok) && !isDemo()) {
    firstAgent.why = `Send a sample prompt through ${alias.name} to check that it returns a response.`;
    firstAgent.action = testing ? "Testing model…" : "Test the model";
    firstAgent.run = testModel;
    firstAgent.href = undefined;
  }
  if (!firstAgent.page && ((!gateway.data && !gateway.error) || (!catalog.data && !catalog.error))) {
    firstAgent.why = "Checking the template catalog and available models…";
    firstAgent.href = undefined;
  } else if (!firstAgent.page && isDemo()) {
    firstAgent.why = "In a live workspace, choose an approved template and test it in the Playground.";
    firstAgent.page = "studio";
    firstAgent.action = "View sample Studio catalog";
  }

  const check = <T,>(l: { data: T | null }, f: (d: T) => boolean) => (l.data ? f(l.data) : null);
  const allSteps: Step[] = [
    {
      id: "recommended",
      title: "Apply the recommended setup",
      why: "Block secrets in monitor mode, approval before publishing and a budget per person: what a company of 50 to 500 people starts with, in one click.",
      action: "Review and apply",
      run: () => setReviewing(true),
      done: check(recommended, (d) => d.done === d.of),
    },
    firstAgent,
    {
      id: "models",
      title: "Connect an additional model provider",
      why: "Add Anthropic, OpenAI, Azure OpenAI or another provider next to the local models, behind the same aliases.",
      page: "models",
      action: "Connect a provider",
      done: check(providers, (d) => d.accounts.length > 0),
    },
    {
      id: "signin",
      title: "Let people sign in with Microsoft",
      why: "Connect Entra ID so people use their work account and their groups decide what they can do.",
      page: "connections",
      action: "Set up Entra ID",
      done: check(entra, (d) => !!d.enabled),
    },
    {
      id: "team",
      title: "Add your team",
      why: "Give builders, reviewers and other admins their own sign-in and roles.",
      page: "users",
      action: "Add people",
      done: check(users, (d) => d.users.some((u) => !STARTER_USERS.includes(u.username))),
    },
    {
      id: "policy",
      title: "Turn on a policy",
      why: "Start from a template, such as no personal data to cloud models, and replay it on past calls first.",
      page: "policies",
      action: "Choose a policy",
      done: check(policies, (d) => d.policies.some((p) => p.mode === "enforce" || p.mode === "monitor")),
    },
    {
      id: "costs",
      title: "Add your cost centres",
      why: "Charge AI spend back to the teams that use it, from the first day.",
      page: "ledger",
      action: "Add cost centres",
      done: check(ledger, (d) => d.cost_centres.length > 0),
    },
    {
      id: "alerts",
      title: "Send alerts where people look",
      why: "Route alerts to Teams, PagerDuty, ServiceNow or your monitoring tool.",
      page: "observability",
      action: "Add a destination",
      done: check(obs, (d) => d.destinations.some((x) => x.enabled)),
    },
  ];
  // Alert destinations need the Dashboards add-on.
  // The recommended setup needs an API that has it (0.8 or later).
  const steps = allSteps.filter((s) => (dashboards || s.id !== "alerts") && (s.id !== "recommended" || !recommended.error));

  const settled = steps.filter((s) => s.done || skipped.includes(s.id)).length;
  const loading = steps.every((s) => s.done === null);
  if (hidden || loading || (settled === steps.length && !asked)) return null;

  const skip = (id: string) => {
    const next = skipped.includes(id) ? skipped.filter((x) => x !== id) : [...skipped, id];
    setSkipped(next);
    write(SKIP_KEY, next);
  };
  const next = steps.find((s) => !s.done && !skipped.includes(s.id));

  return (
    <section className="card setup" aria-label="Set up Posterra">
      <div className="setup-head">
        <div>
          <h2>Get Posterra ready for your organisation</h2>
          <p className="muted small">
            {settled === steps.length
              ? "All set. Skipped steps stay here if you want to come back to them."
              : `${settled} of ${steps.length} done. Each step ticks itself off when it's set up.`}{" "}
            Want to look around first?{" "}
            <button className="link-btn" onClick={() => setDemo(true)}>
              Show demo data
            </button>
          </p>
        </div>
        <button
          className="link-btn"
          onClick={() => {
            setHidden(true);
            write(HIDE_KEY, true);
          }}
        >
          Hide
        </button>
      </div>
      <div className="setup-bar" role="progressbar" aria-valuemin={0} aria-valuemax={steps.length} aria-valuenow={settled}>
        <span style={{ width: `${(100 * settled) / steps.length}%` }} />
      </div>
      {next && (
        <div className="setup-next-card">
          <div className="setup-text">
            <div className="small muted">Next step</div>
            <div className="setup-next-title">{next.title}</div>
            <div className="muted small">{next.why}</div>
          </div>
          <div className="setup-actions">
            <button className="link-btn muted" onClick={() => skip(next.id)}>
              Skip
            </button>
            {next.href ? <a className="btn btn-primary" href={next.href}>{next.action}</a> :
              <Button variant="primary" disabled={testing || (!next.page && !next.run)}
                onClick={next.run ?? (() => next.page && go(next.page))}>{next.action}</Button>}
          </div>
        </div>
      )}
      {reviewing && recommended.data && (
        <RecommendedSetupDialog data={recommended.data} go={go} onClose={() => setReviewing(false)}
          onApplied={() => { recommended.reload(); policies.reload(); }} />
      )}
      {testError && <p role="alert">{testError}</p>}
      {modelTest?.result.ok && <p role="status">The model returned a response. You can test a template in the Playground.</p>}
      <ol className="setup-steps">
        {steps.map((s) => {
          const isSkipped = !s.done && skipped.includes(s.id);
          const state = s.done ? "done" : isSkipped ? "skipped" : s === next ? "next" : "todo";
          const label = <>
                <span className="setup-mark" aria-hidden="true">
                  {s.done ? (
                    <svg viewBox="0 0 24 24">
                      <path d="M5 12.5l4.5 4.5L19 7.5" />
                    </svg>
                  ) : null}
                </span>
                <span className="setup-title">
                  {s.title}
                  {s.done && <span className="sr-only"> (done)</span>}
                </span>
          </>;
          return (
            <li key={s.id} className={`setup-step setup-${state}`}>
              {s.href ? <a className="setup-link" href={s.href} title={s.why}>{label}</a> :
                <button className="setup-link" disabled={!s.page && !s.run || !!s.run && testing}
                  onClick={s.run ?? (() => s.page && go(s.page))} title={s.why}>{label}</button>}
              {isSkipped && (
                <button className="link-btn muted" onClick={() => skip(s.id)} aria-label={`Undo skipping ${s.title}`}>
                  Undo skip
                </button>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
