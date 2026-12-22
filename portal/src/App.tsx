// The console shell: navigation by role, the page router, the header with
// search, alerts and the account menu, and the counts that badge the menu.

import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { api, type AlertEntry, type InventoryOverview, type KeyRequestQueue, type Me, type ReviewQueue, type SkillReviewQueue } from "./api";
import Activity from "./pages/Activity";
import Approvals from "./pages/Approvals";
import Skills from "./pages/Skills";
import Connections from "./pages/Connections";
import Discovery from "./pages/Discovery";
import Docs from "./pages/Docs";
import { showSetup } from "./pages/Setup";
import { CodingAgents } from "./pages/CodingAgents";
import { CodingTools } from "./pages/CodingTools";
import { DEMO_ONLY, isDemo, setDemo } from "./demo";
import { DemoBanner } from "./demo/Banner";
import { Tour } from "./demo/Tour";
import Estate from "./pages/Estate";
import Usage from "./pages/Usage";
import Ledger from "./pages/Ledger";
import Value from "./pages/Value";
import FinOps from "./pages/FinOps";
import KeyGovernance from "./pages/KeyGovernance";
import Operations from "./pages/Operations";
import Policies from "./pages/Policies";
import Inventory, { MyAgents } from "./pages/Inventory";
import Savings from "./pages/Savings";
import Compliance from "./pages/Compliance";
import Copilot from "./pages/Copilot";
import { MyAiPanel } from "./pages/MyAi";
import Gateway from "./pages/Gateway";
import Health from "./pages/Health";
import Home from "./pages/Home";
import Models from "./pages/Models";
import Observability from "./pages/Observability";
import Releases from "./pages/Releases";
import Report from "./pages/Report";
import Studio from "./pages/Studio";
import Users from "./pages/Users";
import { AddOnOff, Alert, hasAddOn, PageHeader } from "./ui";

/** Every page in the console, as used in its address. */
export type PageId =
  | "home"
  | "report"
  | "health"
  | "aiops"
  | "estate"
  | "usage"
  | "ledger"
  | "value"
  | "finops"
  | "policies"
  | "inventory"
  | "approvals"
  | "savings"
  | "compliance"
  | "key-governance"
  | "copilot"
  | "my-ai"
  | "my-access"
  | "my-usage"
  | "models"
  | "gateway"
  | "coding-agents"
  | "skills"
  | "studio"
  | "connections"
  | "observability"
  | "users"
  | "activity"
  | "discovery"
  | "releases"
  | "docs";

const icon = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
);

/** The console's line icons, by name. */
export const ICONS = {
  search: icon("M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-3.5-3.5"),
  bell: icon("M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8M10 20a2 2 0 0 0 4 0"),
  menu: icon("M4 6h16M4 12h16M4 18h16"),
  collapse: icon("M15 6l-6 6 6 6M20 4v16"),
  expand: icon("M9 6l6 6-6 6M4 4v16"),
  tools: icon("M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"),
  external: icon("M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"),
  spend: icon("M12 2v20M17 6H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"),
  calls: icon("M4 6h16M4 12h16M4 18h10M18 15l3 3-3 3"),
  shield: icon("M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4"),
  share: icon("M12 3a9 9 0 1 0 9 9h-9z M14 3.3A9 9 0 0 1 20.7 10H14z"),
  agent: icon("M9 3h6M12 3v3M5 9a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v7a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM9.5 12h.01M14.5 12h.01M9 16h6"),
  pulse: icon("M3 12h4l3-8 4 16 3-8h4"),
  globe: icon("M3 12a9 9 0 1 0 18 0 9 9 0 0 0-18 0zM12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18M3.5 9h17M3.5 15h17"),
  check: icon("M9 3h6a1 1 0 0 1 1 1v1H8V4a1 1 0 0 1 1-1zM8 5H6a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-2M9 13l2 2 4-4"),
};

interface NavPage {
  id: PageId;
  label: string;
  icon: ReactNode;
  keywords?: string;
}

const P: Record<PageId, NavPage> = {
  home: { id: "home", label: "Overview", icon: icon("M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"), keywords: "dashboard overview start" },
  copilot: {
    id: "copilot",
    label: "Ask Posterra",
    icon: icon("M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12zM9 11h.01M12 11h.01M15 11h.01"),
    keywords: "copilot aiops chat question",
  },
  estate: { id: "estate", label: "AI estate", icon: ICONS.globe, keywords: "shadow ai apps discovery entra" },
  usage: { id: "usage", label: "AI usage", icon: icon("M4 20V10M10 20V4M16 20v-7M22 20H2"), keywords: "tokens spend providers openai anthropic" },
  ledger: { id: "ledger", label: "AI ledger", icon: icon("M4 4h16v16H4zM4 9h16M9 9v11"), keywords: "cost chargeback finops focus invoices seats" },
  value: { id: "value", label: "Value", icon: icon("M3 17l6-6 4 4 8-8M15 7h6v6"), keywords: "roi return outcomes use cases hours saved investment" },
  finops: { id: "finops", label: "Budgets", icon: icon("M4 18a8 8 0 1 1 16 0M12 18l4-6M4 18h16"), keywords: "finops budget forecast anomaly alert overspend spending limits" },
  savings: { id: "savings", label: "Savings", icon: ICONS.spend, keywords: "shadow tests cheaper model" },
  policies: { id: "policies", label: "Policies", icon: ICONS.shield, keywords: "rego opa guardrails block redact" },
  inventory: { id: "inventory", label: "Agents", icon: ICONS.agent, keywords: "inventory risk owners kill switch attestation" },
  approvals: {
    id: "approvals",
    label: "Approvals",
    icon: icon("M9 11l3 3 8-8M20 12v7a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h11"),
    keywords: "review approve publish agents reviewer",
  },
  compliance: { id: "compliance", label: "Compliance", icon: ICONS.check, keywords: "eu ai act iso 42001 nist evidence" },
  "key-governance": {
    id: "key-governance",
    label: "Key governance",
    icon: icon("M15 7a4 4 0 1 1-3.9 4.9L4 19v2h3v-2h2v-2h2l1.1-1.1A4 4 0 0 1 15 7zM16 9h.01"),
    keywords: "keys rotation expiry leaked secret scanning identity agents credentials",
  },
  discovery: {
    id: "discovery",
    label: "Legal discovery",
    icon: icon("M12 3l8 3v6c0 4.5-3.4 8.4-8 9-4.6-.6-8-4.5-8-9V6l8-3zM10 11a2 2 0 1 0 4 0 2 2 0 0 0-4 0zM13.5 12.5L16 15"),
    keywords: "ediscovery holds prompts records",
  },
  models: { id: "models", label: "Models", icon: icon("M4 7l8-4 8 4-8 4-8-4zm0 5l8 4 8-4M4 17l8 4 8-4"), keywords: "ollama vllm providers deploy" },
  gateway: { id: "gateway", label: "Gateway", icon: ICONS.calls, keywords: "aliases keys budgets litellm routing model fallback" },
  "coding-agents": {
    id: "coding-agents",
    label: "Coding agents",
    icon: icon("M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"),
    keywords: "ide vscode claude code cline continue cursor developers rules harness",
  },
  skills: {
    id: "skills",
    label: "Skills",
    icon: icon("M12 3l2.5 5.5L20 9.3l-4 4 1 5.7-5-2.8-5 2.8 1-5.7-4-4 5.5-.8z"),
    keywords: "skills posterra code cards tasks agent skills skill.md library",
  },
  studio: { id: "studio", label: "Studio catalog", icon: icon("M4 5h7v7H4zM13 5h7v4h-7zM13 11h7v8h-7zM4 14h7v5H4z"), keywords: "approved components templates langflow manage" },
  connections: {
    id: "connections",
    label: "Connections",
    icon: icon("M9 7V3M15 7V3M7 7h10v4a5 5 0 0 1-10 0V7zM12 16v5"),
    keywords: "connectors mcp servicenow workday entra",
  },
  health: { id: "health", label: "Health", icon: ICONS.pulse, keywords: "services pods status restart" },
  aiops: {
    id: "aiops",
    label: "AI operations",
    icon: icon("M3 12h4l3-8 4 16 3-8h4"),
    keywords: "aiops agent runs traces latency errors slo health targets fallback reliability trace failed run",
  },
  observability: { id: "observability", label: "Observability", icon: icon("M3 3v18h18M7 15l4-4 3 3 5-6"), keywords: "alerts traces datadog destinations" },
  activity: { id: "activity", label: "Activity", icon: icon("M12 8v4l3 2M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z"), keywords: "audit log changes" },
  users: {
    id: "users",
    label: "Users",
    icon: icon("M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1M9 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM22 19v-1a4 4 0 0 0-3-3.9M16 4.1a3 3 0 0 1 0 5.8"),
    keywords: "people roles workspaces",
  },
  report: {
    id: "report",
    label: "Executive report",
    icon: icon("M7 3h7l5 5v13H7zM14 3v5h5M10 17v-3M13 17v-5M16 17v-2"),
    keywords: "board cfo monthly summary pdf print leadership",
  },
  "my-ai": { id: "my-ai", label: "My agents", icon: ICONS.agent },
  "my-access": { id: "my-access", label: "Access & requests", icon: ICONS.tools },
  "my-usage": { id: "my-usage", label: "My usage & privacy", icon: ICONS.shield },
  docs: {
    id: "docs",
    label: "Docs",
    icon: icon("M4 19V5a2 2 0 0 1 2-2h14v18H6a2 2 0 0 1 0-4h14M8 7h8M8 11h8"),
    keywords: "documentation help getting started setup guide entra microsoft graph",
  },
  releases: {
    id: "releases",
    label: "Releases",
    icon: icon("M7 7h.01M3 12.6V4a1 1 0 0 1 1-1h8.6a1 1 0 0 1 .7.3l7.4 7.4a1 1 0 0 1 0 1.4l-8.6 8.6a1 1 0 0 1-1.4 0l-7.4-7.4a1 1 0 0 1-.3-.7z"),
    keywords: "changelog what's new version",
  },
};

const SECTIONS: { label: string; pages: PageId[]; icon?: ReactNode }[] = [
  { label: "Overview", pages: ["home", "approvals"] },
  { label: "AI usage & costs", icon: ICONS.spend, pages: ["estate", "usage", "finops", "ledger", "savings", "value", "report"] },
  { label: "Governance", icon: ICONS.shield, pages: ["inventory", "policies", "key-governance", "compliance", "discovery"] },
  { label: "Platform settings", icon: ICONS.tools, pages: ["models", "gateway", "studio", "connections", "coding-agents", "skills", "users", "aiops", "health", "observability", "activity"] },
  { label: "Help", icon: P.docs.icon, pages: ["copilot", "docs", "releases"] },
];

// See docs/feature-validation.md for the evidence and exit checks for each workflow.
const betaPages = new Set<PageId>([
  "estate", "usage", "ledger", "savings",
  "models",
  "connections",
]);

function BetaBadge() {
  return <span className="feature-beta">Beta</span>;
}

const sectionOf = (id: PageId) => SECTIONS.find((s) => s.pages.includes(id))?.label ?? "";

// Platform admins see everything except legal discovery; compliance officers
// see legal discovery and compliance, and reviewers see Approvals (and only
// those, unless they're also admins). Everyone who can open the console sees
// Releases, Docs and personal pages. Personal pages are in My workspace.
function allowed(me: Me | null): PageId[] {
  const all = Object.keys(P) as PageId[];
  if (!me) return all.filter((p) => p !== "discovery");
  return all.filter((p) =>
    p === "releases" || p === "my-ai" || p === "my-access" || p === "my-usage" || p === "docs"
      ? true
      : p === "discovery"
        ? me.is_compliance
        : p === "compliance"
          ? me.is_admin || me.is_compliance
          : p === "approvals"
            ? me.is_admin || !!me.is_reviewer
            : me.is_admin,
  );
}

function pageFromPath(): PageId {
  if (window.location.pathname === "/spark-bots") {
    window.history.replaceState({}, "", "/inventory?view=fleet");
    return "inventory";
  }
  const p = window.location.pathname.replace(/^\/+/, "").split("/")[0];
  return (p in P ? p : "home") as PageId;
}

function useDarkMode() {
  const [dark, setDark] = useState(() => window.matchMedia("(prefers-color-scheme: dark)").matches);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.classList.toggle("dark", mq.matches);
      setDark(mq.matches);
    };
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, []);
  return dark;
}

function useClickAway(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && close();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, close]);
  return ref;
}

const initials = (me: Me | null) =>
  (me?.name || me?.username || "?")
    .split(/[\s._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((s) => s[0]?.toUpperCase())
    .join("");

function Palette({ pages, onGo, onClose, tools }: { pages: PageId[]; onGo: (id: PageId) => void; onClose: () => void; tools: Me["tools"] }) {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const items = useMemo(() => {
    const words = q.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
    const matches = (text: string) => words.every((word) => text.toLowerCase().includes(word));
    const pageItems = pages
      .map((id) => P[id])
      .filter((p) => matches(`${p.label} ${sectionOf(p.id)} ${p.keywords ?? ""}`))
      .map((p) => ({ key: p.id, label: p.label, hint: betaPages.has(p.id) ? `${sectionOf(p.id)} · Beta` : sectionOf(p.id), icon: p.icon, run: () => onGo(p.id) }));
    const toolItems = (tools ?? [])
      .filter((t) => matches(`${t.name} ${t.description} tools`))
      .map((t) => ({
        key: `tool-${t.id}`,
        label: `Open ${t.name}`,
        hint: "Tools",
        icon: ICONS.external,
        run: () => window.open(t.url, "_blank", "noreferrer"),
      }));
    return [...pageItems, ...toolItems];
  }, [q, pages, tools, onGo]);
  useEffect(() => setSel(0), [q]);
  return (
    <div className="palette-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Go to a page">
        <input
          autoFocus
          placeholder="Go to a page or tool…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Search pages"
          onKeyDown={(e) => {
            if (e.key === "Escape") onClose();
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setSel((n) => Math.min(items.length - 1, n + 1));
            }
            if (e.key === "ArrowUp") {
              e.preventDefault();
              setSel((n) => Math.max(0, n - 1));
            }
            if (e.key === "Enter" && items[sel]) {
              items[sel].run();
              onClose();
            }
          }}
        />
        <ul role="listbox" aria-label="Results">
          {items.length === 0 && (
            <li className="muted small" style={{ padding: "10px 12px" }}>
              Nothing matches “{q}”.
            </li>
          )}
          {items.map((it, i) => (
            <li key={it.key} role="option" aria-selected={i === sel}>
              <button
                className={i === sel ? "on" : ""}
                onMouseEnter={() => setSel(i)}
                onClick={() => {
                  it.run();
                  onClose();
                }}
              >
                {it.icon}
                {it.label}
                <span className="hint">{it.hint}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

// Everyone has My workspace. Staff can switch to the console for their role;
// the last choice is kept per browser.
type View = "admin" | "workspace";
const WORKSPACE_PAGES: PageId[] = ["my-ai", "my-access", "my-usage", "skills", "releases", "docs"];
// Skills in My workspace: for builders, who add skills for review.
const workspacePages = (me: Me): PageId[] => WORKSPACE_PAGES.filter((p) => p !== "skills" || me.is_builder || me.is_admin || me.is_reviewer);
const VIEW_KEY = "posterra.view";

function storedView(): View {
  try {
    return localStorage.getItem(VIEW_KEY) === "workspace" ? "workspace" : "admin";
  } catch {
    return "admin";
  }
}

// Personal pages always open in My workspace; Releases and Docs open in
// whichever view you are in; every other page is the console.
const viewFor = (id: PageId, current: View): View => {
  if (id === "my-ai" || id === "my-access" || id === "my-usage") return "workspace";
  return WORKSPACE_PAGES.includes(id) ? current : "admin";
};

const isStaff = (me: Me | null) => !!me && (me.is_admin || me.is_compliance || !!me.is_reviewer);
const consoleName = (me: Me) => (me.is_admin ? "Admin console" : me.is_compliance ? "Compliance" : "Reviews");

function ViewSwitch({ me, view, count, onChange }: { me: Me; view: View; count: number; onChange: (v: View) => void }) {
  return (
    <div className="view-switch" role="group" aria-label="Choose a view">
      <button type="button" aria-pressed={view === "admin"} onClick={() => onChange("admin")}>
        <span className="vs-long">{consoleName(me)}</span>
        <span className="vs-short">{me.is_admin ? "Admin" : consoleName(me)}</span>
        {count > 0 && view !== "admin" && (
          <span className="nav-count" aria-label={`${count} waiting for you`}>
            {count}
          </span>
        )}
      </button>
      <button type="button" aria-pressed={view === "workspace"} onClick={() => onChange("workspace")}>
        <span className="vs-long">My workspace</span>
        <span className="vs-short">Workspace</span>
      </button>
    </div>
  );
}

function AccountMenu({ me, go }: { me: Me; go: (id: PageId) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useClickAway(open, () => setOpen(false));
  const staff = isStaff(me);
  const pick = (fn: () => void) => () => {
    setOpen(false);
    fn();
  };
  return (
    <div className="menu-wrap" ref={ref}>
      <button className="avatar-btn" onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-haspopup="menu" aria-label="Account menu">
        <span className="avatar">{initials(me)}</span>
      </button>
      {open && (
        <div className="menu" role="menu">
          <div className="menu-head">
            <div style={{ fontWeight: 600 }}>{me.name || me.username}</div>
            <div className="muted small">{me.is_admin ? "Platform admin" : me.is_compliance ? "Compliance officer" : me.is_reviewer ? "Reviewer" : me.username}</div>
          </div>
          {(me.is_builder || me.is_admin) && !isDemo() && me.studio_url && <a role="menuitem" href={me.studio_url}>
            Open agent builder <span className="muted">↗</span>
          </a>}
          {me.is_admin && (
            <button
              role="menuitem"
              onClick={pick(() => {
                showSetup();
                go("home");
              })}
            >
              Setup checklist
            </button>
          )}
          {staff && !DEMO_ONLY && (
            <button role="menuitem" onClick={pick(() => setDemo(!isDemo()))}>
              {isDemo() ? "Leave demo mode" : "Show demo data"}
            </button>
          )}
          <button role="menuitem" onClick={pick(() => go("releases"))}>
            What's new <span className="muted small">Posterra {me.version}</span>
          </button>
          {!DEMO_ONLY && (
            <>
              <div className="menu-sep" />
              <a role="menuitem" href="/oauth2/sign_out?rd=/">
                Sign out
              </a>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** The console: who is signed in, the menu they see, and the page they are on. */
export default function App() {
  const dark = useDarkMode();
  const [page, setPage] = useState<PageId>(() => {
    if (window.location.pathname === "/" && storedView() === "workspace") {
      window.history.replaceState({}, "", "/my-ai");
      return "my-ai";
    }
    return pageFromPath();
  });
  const [view, setView] = useState<View>(() => viewFor(page, storedView()));
  const lastConsolePage = useRef<PageId | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState("");
  const [palette, setPalette] = useState(false);
  const [toolsMenu, setToolsMenu] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const [openGroup, setOpenGroup] = useState<string | null | undefined>(undefined);
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem("posterra.nav.collapsed") === "1";
    } catch {
      return false;
    }
  });
  const [badges, setBadges] = useState<{ agents: number; alerts: number; approvals: number; keys: number; skills: number }>({
    agents: 0,
    alerts: 0,
    approvals: 0,
    keys: 0,
    skills: 0,
  });
  const toolsRef = useClickAway(toolsMenu, () => setToolsMenu(false));

  useEffect(() => {
    api
      .get<Me>("/api/me")
      .then(setMe)
      .catch((e) => setError(e.message));
    const onPop = () => show(pageFromPath());
    window.addEventListener("popstate", onPop);
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPalette((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("popstate", onPop);
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  // Counts on the sidebar and the alerts bell. Best effort: a failure just hides them.
  const loadApprovals = () =>
    api
      .get<ReviewQueue>("/api/agents/reviews")
      .then((q) => {
        // Count outside the updater: it runs while rendering, where a throw isn't caught here.
        const approvals = q.pending.filter((a) => a.owner !== q.me).length;
        setBadges((b) => ({ ...b, approvals }));
      })
      .catch(() => undefined);
  const loadSkillReviews = () =>
    api
      .get<SkillReviewQueue>("/api/skills/reviews/queue")
      .then((q) => {
        const skills = q.pending.filter((r) => !r.mine).length;
        setBadges((b) => ({ ...b, skills }));
      })
      .catch(() => undefined);
  const loadKeyRequests = () =>
    api
      .get<KeyRequestQueue>("/api/key-requests")
      .then((q) => {
        const keys = q.pending.filter((r) => r.can_approve).length;
        setBadges((b) => ({ ...b, keys }));
      })
      .catch(() => undefined);
  useEffect(() => {
    if (me?.is_admin || me?.is_reviewer) {
      loadApprovals();
      loadSkillReviews();
    }
    if (!me?.is_admin) return;
    loadKeyRequests();
    api
      .get<InventoryOverview>("/api/inventory")
      .then((d) => setBadges((b) => ({ ...b, agents: d.summary.high_risk + d.summary.owner_left + d.summary.attestation_overdue })))
      .catch(() => undefined);
    api
      .get<AlertEntry[]>("/api/observability/alerts/firing")
      .then((a) => setBadges((b) => ({ ...b, alerts: a.length })))
      .catch(() => undefined);
  }, [me]);

  function show(id: PageId) {
    setPage(id);
    setOpenGroup(undefined);
    setView((v) => viewFor(id, v));
  }
  const go = (id: PageId, hash = "") => {
    window.history.pushState({}, "", `/${id}${hash}`);
    show(id);
    setNavOpen(false);
    window.scrollTo(0, 0);
  };

  const toggleCollapsed = () => {
    setCollapsed((c) => {
      try {
        localStorage.setItem("posterra.nav.collapsed", c ? "0" : "1");
      } catch {
        /* per-browser convenience only */
      }
      return !c;
    });
  };

  const pages = allowed(me);
  const staff = isStaff(me);
  const consoleHome = (): PageId => (me?.is_admin ? "home" : pages.includes("compliance") ? "compliance" : "approvals");
  useEffect(() => {
    if (!me || pages.includes(page)) return;
    if (!staff && workspacePages(me).includes(page)) return;
    show(staff ? consoleHome() : "my-ai");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me]);
  useEffect(() => {
    if (!WORKSPACE_PAGES.includes(page)) lastConsolePage.current = page;
  }, [page]);
  useEffect(() => {
    if (!staff) return;
    try {
      localStorage.setItem(VIEW_KEY, view);
    } catch {
      /* per-browser convenience only */
    }
  }, [view, staff]);
  const switchView = (v: View) => {
    if (v === "workspace") go("my-ai");
    else {
      setView("admin");
      const last = lastConsolePage.current;
      go(last && pages.includes(last) ? last : consoleHome());
    }
  };
  const waiting = badges.approvals + badges.keys + badges.skills;

  useEffect(() => {
    document.title = `${P[page]?.label ?? "Admin"} · Posterra`;
  }, [page]);

  const tools = me?.tools ?? [];
  const brandMark = <img src={dark ? "/theme/posterra-mark-dark.svg" : "/theme/posterra-mark.svg"} alt="" />;
  const switcher = me && staff && <ViewSwitch me={me} view={view} count={waiting} onChange={switchView} />;

  const workspace = me && (!staff || view === "workspace") && (
    <div className="ws">
      <header className="topbar ws-top">
        <a
          className="ws-brand"
          href="/my-ai"
          onClick={(e) => {
            e.preventDefault();
            go("my-ai");
          }}
        >
          {brandMark}
          <span className="wordmark">posterra</span>
        </a>
        <div className="ws-right">
          {switcher}
          <AccountMenu me={me} go={go} />
        </div>
      </header>
      <main className="ws-main">
        {isDemo() && <DemoBanner />}
        <nav className="tabs ws-tabs" aria-label="Your pages">
          {workspacePages(me).map((id) => {
            const current = id === "my-ai" ? !workspacePages(me).includes(page) || page === id : page === id;
            return (
              <a
                key={id}
                href={`/${id}`}
                className={`tab ${current ? "active" : ""}`}
                aria-current={current ? "page" : undefined}
                onClick={(e) => {
                  e.preventDefault();
                  go(id);
                }}
              >
                {P[id].label} {betaPages.has(id) && <BetaBadge />}
              </a>
            );
          })}
        </nav>
        <Alert>{error}</Alert>
        {page === "docs" ? (
          <Docs />
        ) : page === "skills" && workspacePages(me).includes("skills") ? (
          <Skills />
        ) : page === "releases" ? (
          <Releases />
        ) : page === "my-access" ? (
          <div className="stack"><h1>Access &amp; requests</h1><CodingTools /></div>
        ) : page === "my-usage" ? (
          <div className="stack"><h1>My usage &amp; privacy</h1><MyAiPanel /></div>
        ) : (
          <div className="stack">
            <h1>My agents</h1>
            <MyAgents studioUrl={!isDemo() && (me.is_builder || me.is_admin) ? me.studio_url : undefined}
              demoBuilder={isDemo() && !!me.is_builder} />
          </div>
        )}
      </main>
    </div>
  );

  const adminConsole = (
    <div className={`shell ${collapsed ? "collapsed" : ""} ${navOpen ? "nav-open" : ""}`}>
      <div className="nav-scrim" onClick={() => setNavOpen(false)} />
      <nav className="sidebar" aria-label="Admin sections">
        <div className="brand">
          {brandMark}
          <span className="wordmark">posterra</span>
          <span className="brand-sub">{me ? consoleName(me).replace(" console", "") : "Admin"}</span>
        </div>
        {SECTIONS.map((section, index) => {
          const visible = section.pages.filter((id) => pages.includes(id));
          if (visible.length === 0) return null;
          const expanded = (openGroup === undefined ? sectionOf(page) : openGroup) === section.label;
          const groupId = `console-nav-${index}`;
          const links = visible.map((id) => {
            const item = P[id];
            const count = id === "inventory" ? badges.agents : id === "approvals" ? waiting : 0;
            const label = `${item.label}${betaPages.has(id) ? " (Beta)" : ""}${count ? `, ${count} need attention` : ""}`;
            return (
              <a key={id} href={`/${id}`} className={`nav-item ${page === id ? "active" : ""}`}
                aria-current={page === id ? "page" : undefined} aria-label={label} title={collapsed ? label : undefined}
                onClick={(event) => {
                  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                  event.preventDefault();
                  go(id);
                }}>
                {item.icon}
                <span className="nav-label">{item.label}</span>
                {betaPages.has(id) && <BetaBadge />}
                {count > 0 && <span className="nav-count">{count}</span>}
              </a>
            );
          });
          if (!section.icon) return <div key={section.label} className="nav-section">{links}</div>;
          return (
            <div key={section.label} className="nav-section nav-disclosure">
              <button className="nav-item nav-section-toggle" aria-expanded={expanded} aria-controls={groupId}
                onClick={() => setOpenGroup(expanded ? null : section.label)}>
                {section.icon}
                <span>{section.label}</span>
                <span className="nav-chevron" aria-hidden="true" />
              </button>
              <div className="nav-children" id={groupId} data-expanded={expanded}>{links}</div>
            </div>
          );
        })}
        <button className="nav-item collapse-btn" onClick={toggleCollapsed} aria-label={collapsed ? "Expand the sidebar" : "Collapse the sidebar"}>
          {collapsed ? ICONS.expand : ICONS.collapse}
          <span className="nav-label">Collapse</span>
        </button>
      </nav>
      <div className="main-col">
        <header className="topbar">
          <button className="top-btn menu-toggle" onClick={() => setNavOpen(true)} aria-label="Open navigation">
            {ICONS.menu}
          </button>
          <div className="crumbs">
            {page !== "home" && <span className="crumbs-group">{sectionOf(page)} / </span>}
            <strong>{P[page]?.label}</strong>
            {betaPages.has(page) && <BetaBadge />}
          </div>
          {switcher}
          <button className="search-btn" onClick={() => setPalette(true)} aria-label="Go to a page (Ctrl K)">
            {ICONS.search}
            <span className="search-text">Go to a page or tool…</span>
            <kbd>Ctrl K</kbd>
          </button>
          <a className="top-btn top-install" href="/docs#install" aria-label="Install guide" title="Install guide">
            {P.docs.icon}
            <span className="top-label">Install guide</span>
          </a>
          {tools.length > 0 && (
            <div className="menu-wrap" ref={toolsRef}>
              <button className="top-btn" onClick={() => setToolsMenu((v) => !v)} aria-expanded={toolsMenu} aria-haspopup="menu">
                {ICONS.tools}
                <span className="top-label">Tools</span>
              </button>
              {toolsMenu && (
                <div className="menu" role="menu">
                  {tools.map((t) => (
                    <a key={t.id} href={t.url} target="_blank" rel="noreferrer" role="menuitem" onClick={() => setToolsMenu(false)}>
                      <span>
                        <span style={{ display: "block" }}>{t.name}</span>
                        <span className="muted small">{t.description}</span>
                      </span>
                      <span aria-hidden="true" className="muted">
                        ↗
                      </span>
                    </a>
                  ))}
                </div>
              )}
            </div>
          )}
          {pages.includes("observability") && (
            <button
              className="top-btn icon-only"
              onClick={() => go("observability")}
              aria-label={badges.alerts ? `${badges.alerts} alerts firing` : "Alerts"}
              title={badges.alerts ? `${badges.alerts} alerts firing` : "No alerts firing"}
            >
              {ICONS.bell}
              {badges.alerts > 0 && <span className="top-dot" />}
            </button>
          )}
          {me && <AccountMenu me={me} go={go} />}
        </header>
        <main>
          {isDemo() && <DemoBanner />}
          <Alert>{error}</Alert>
          {pages.includes(page) && (
            <>
              {page === "home" && <Home me={me} go={go} accessRequests={badges.keys} skillRequests={badges.skills} />}
              {page === "report" && <Report go={go} />}
              {page === "health" && <Health />}
              {page === "aiops" && <Operations go={go} />}
              {page === "estate" && <Estate />}
              {page === "usage" && <Usage />}
              {page === "ledger" && <Ledger />}
              {page === "value" && <Value />}
              {page === "finops" && <FinOps go={go} />}
              {page === "policies" && <Policies />}
              {page === "inventory" && <Inventory />}
              {page === "approvals" && (
                <Approvals
                  isAdmin={!!me?.is_admin}
                  onChange={() => {
                    loadApprovals();
                    loadSkillReviews();
                    if (me?.is_admin) loadKeyRequests();
                  }}
                />
              )}
              {page === "savings" && <Savings go={go} />}
              {page === "compliance" && <Compliance />}
              {page === "key-governance" && <KeyGovernance go={go} />}
              {page === "copilot" && <Copilot />}
              {page === "models" && <Models />}
              {page === "gateway" && <Gateway keyRequests={badges.keys} openApprovals={() => go("approvals", "#key-requests")} />}
              {page === "coding-agents" && <CodingAgents go={go} />}
              {page === "skills" && <Skills />}
              {page === "studio" && (hasAddOn(me, "studio") ? <Studio /> : <div className="stack"><PageHeader title="Studio catalog" /><AddOnOff addOn="studio" /></div>)}
              {page === "connections" && <Connections />}
              {page === "observability" && <Observability />}
              {page === "users" && <Users me={me} />}
              {page === "activity" && <Activity />}
              {page === "discovery" && <Discovery />}
              {page === "releases" && <Releases />}
              {page === "docs" && <Docs />}
            </>
          )}
        </main>
      </div>
    </div>
  );

  // The tour stays mounted while the view changes under it.
  return (
    <>
      {workspace || (me || error ? adminConsole : null)}
      {isDemo() && <Tour go={go} />}
      {palette && <Palette pages={pages} tools={tools} onGo={go} onClose={() => setPalette(false)} />}
    </>
  );
}
