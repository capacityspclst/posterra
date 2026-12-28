// Calls to the Platform API. The browser is already signed in through Posterra
// (oauth2-proxy), which adds the person's token to every request.

import { DEMO_BLOCKED, DEMO_ONLY, DEMO_ONLY_BLOCKED, DEMO_PASSTHROUGH, isDemo } from "./demo";

/** An error from the Platform API, with its HTTP status and the message to show. */
export class ApiError extends Error {
  status: number;
  /** Each problem found, when the API lists them (for example a skill's checks). */
  problems: string[];
  constructor(status: number, message: string, problems: string[] = []) {
    super(message);
    this.status = status;
    this.problems = problems;
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (isDemo() && !DEMO_PASSTHROUGH.some((p) => path === p || path.startsWith(`${p}?`))) {
    if (DEMO_ONLY && method === "GET" && (path === "/api/releases" || path === "/api/me")) {
      const site = await import("./demo/site");
      return (path === "/api/me" ? site.me() : site.releases()) as T;
    }
    const demo = await import("./demo/data");
    const data = method === "GET" ? demo.demoGet(path) : demo.demoPost(path, body);
    if (data !== undefined) return data as T;
    if (method !== "GET") throw new ApiError(409, DEMO_ONLY ? DEMO_ONLY_BLOCKED : DEMO_BLOCKED);
    throw new ApiError(404, "This part of Posterra isn't in the demo data.");
  }
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    let message = typeof detail === "string" ? detail : "";
    if (!message && Array.isArray(detail))
      message = detail
        .map((d) => d?.msg)
        .filter(Boolean)
        .join(". ");
    let problems: string[] = [];
    if (!message && detail && typeof detail === "object" && !Array.isArray(detail)) {
      const d = detail as { message?: unknown; problems?: unknown };
      message = typeof d.message === "string" ? d.message : "";
      problems = Array.isArray(d.problems) ? d.problems.map(String) : [];
    }
    if (!message) message = res.status === 401 ? "Your sign-in has expired. Reload the page." : `Request failed (${res.status}).`;
    throw new ApiError(res.status, message, problems);
  }
  return data as T;
}

/**
 * GET, POST, PUT, PATCH and DELETE against the Platform API. In the demo, calls are answered from demo
 * data.
 */
export const api = {
  get: <T>(path: string) => call<T>("GET", path),
  post: <T>(path: string, body?: unknown) => call<T>("POST", path, body ?? {}),
  put: <T>(path: string, body: unknown) => call<T>("PUT", path, body),
  patch: <T>(path: string, body: unknown) => call<T>("PATCH", path, body),
  del: <T>(path: string) => call<T>("DELETE", path),
};

// ---- types (mirroring the Platform API)
export interface Me {
  username: string;
  name: string;
  roles: string[];
  is_admin: boolean;
  is_compliance: boolean;
  is_reviewer?: boolean;
  is_builder?: boolean;
  console_url?: string;
  studio_url: string;
  /** Which add-ons this installation runs (docs/install/add-ons.md). Missing means all, as before 0.8. */
  addons?: Record<AddOn, boolean>;
  tools?: { id: string; name: string; description: string; url: string }[];
  gateway_url: string;
  version: string;
}

/** The parts of Posterra a new install can do without: Essentials is everything else. */
export type AddOn = "studio" | "traces" | "dashboards";

/** A model Posterra knows, on a local server or a cloud provider (GET /api/models). */
export interface ModelEntry {
  id: string;
  source: string;
  served_name: string;
  type: "chat" | "embedding";
  status: string;
  status_detail: string;
  settings: Record<string, unknown>;
  used_by: string[];
  present_on_server?: boolean;
  live?: {
    size_bytes?: number;
    loaded?: boolean;
    memory_bytes?: number;
    gpu_memory_bytes?: number;
    max_model_len?: number;
    kv_cache_used_pct?: number | null;
    requests_running?: number | null;
  };
}

/** A model server: Ollama, an OpenAI-compatible server, a vLLM server Posterra runs, or a cloud provider. */
export interface ModelServer {
  id: string;
  name: string;
  kind: "ollama" | "openai" | "vllm-managed" | "cloud";
  url: string;
  reachable: boolean;
  error: string;
  version: string;
  models: ModelEntry[];
  untracked: string[];
}

/** A gateway alias with its models, fallbacks and live deployments (GET /api/gateway). */
export interface AliasEntry {
  name: string;
  type: "chat" | "embedding";
  description: string;
  models: { id: string; name: string; server: string; status: string }[];
  fallbacks: string[];
  live_deployments: number;
}

/** One recent gateway call (GET /api/gateway/spend). */
export interface SpendRow {
  at: string;
  alias: string;
  model: string;
  key_alias: string | null;
  tokens: number;
  spend_usd?: number | null;
  status: string;
  api_base: string;
}

/** A person in Keycloak with their roles and workspaces (GET /api/users). */
export interface UserEntry {
  id: string;
  username: string;
  email: string;
  first_name: string;
  last_name: string;
  enabled: boolean;
  federated: boolean;
  roles: string[];
  workspaces: string[];
}

/** One pod on the Health page. */
export interface HealthPod {
  name: string;
  component: string;
  phase: string;
  ready: boolean;
  restarts: number;
  reason: string;
  memory_bytes: number | null;
  started?: string | null;
}

/** How a service is doing, from its replicas and health probe. */
export type ServiceStatus = "healthy" | "degraded" | "down" | "restarting" | "stopped";

/** A Posterra service on the Health page, with what it does and whether it can be restarted. */
export interface ServiceEntry {
  id: string;
  component: string;
  name: string;
  role: string;
  impact: string;
  kind: "Deployment" | "StatefulSet" | "External";
  status: ServiceStatus;
  ready: number | null;
  desired: number | null;
  image: string;
  version: string;
  probe: { status: string; latency_ms: number | null; detail: string } | null;
  pods: HealthPod[];
  restarts: number;
  memory_bytes: number | null;
  reason: string;
  restarted_at: string;
  model_id: string;
  actions: { restart: { allowed: boolean; why: string } };
}

/** A service action (such as a restart) from the audit log. */
export interface ServiceAction {
  id: number;
  at: string;
  actor: string;
  action: string;
  target: string;
  outcome: "ok" | "failed" | "denied";
  reason: string;
  service: string;
  error: string;
  trace_id: string;
}

/** A recent Kubernetes event for a service or its pods. */
export interface ServiceEvent {
  at: string;
  type: string;
  reason: string;
  message: string;
  object: string;
  count: number;
}

/** Everything on the Health page (GET /api/health). */
export interface HealthData {
  collected_at?: string;
  services: ServiceEntry[];
  recent_actions: ServiceAction[];
  service_actions: { enabled: boolean; protected: string[] };
  links: { grafana: string; traces: string };
  components: { name: string; kind: string; status: string; detail: string; latency_ms: number | null }[];
  workloads: { component: string; name: string; ready: number; desired: number; image: string; version: string }[];
  nodes: {
    name: string;
    ready: boolean;
    arch: string;
    os: string;
    kubelet: string;
    cpu_cores: number;
    cpu_used_cores: number | null;
    memory_bytes: number;
    memory_used_bytes: number | null;
    gpus: number;
  }[];
  pods: HealthPod[];
  kubernetes: { available: boolean; error: string; namespace: string };
}

/** One audit log entry (GET /api/audit). */
export interface AuditEntry {
  id: number;
  at: string;
  actor: string;
  action: string;
  target: string;
  outcome: string;
  detail: Record<string, unknown>;
  trace_id: string;
}

// ---- connections (Connector Hub)
export interface ConnectorSetting {
  name: string;
  label: string;
  help: string;
  secret: boolean;
  required: boolean;
  default: string;
  placeholder: string;
  kind: "text" | "url" | "select" | "textarea" | "list";
  options: string[];
  when?: { setting: string; values: string[] };
}

/** One action a connector offers, with its parameters' JSON Schema. */
export interface ConnectorAction {
  name: string;
  title: string;
  description: string;
  params: { type: "object"; properties?: Record<string, { type?: string; description?: string; enum?: string[] }>; required?: string[] };
  write: boolean;
}

/**
 * A kind of business system Posterra can connect to, with its form fields and actions (GET
 * /api/connectors).
 */
export interface ConnectorType {
  type: string;
  name: string;
  vendor: string;
  description: string;
  icon: string;
  settings: ConnectorSetting[];
  actions: ConnectorAction[];
  dynamic: boolean;
  docs: string;
}

/** A configured connection to a business system (GET /api/connections). */
export interface ConnectionEntry {
  id: string;
  name: string;
  type: string;
  connector: string;
  icon: string;
  description: string;
  settings: Record<string, string>;
  secrets: Record<string, "" | "set" | "reference">;
  secret_refs: Record<string, string>;
  enabled: boolean;
  enabled_actions: string[];
  allow_write: boolean;
  workspaces: string[];
  draft_access: "none" | "read" | "full";
  rate_limit: number;
  actions: ConnectorAction[];
  status: "untested" | "ok" | "failed";
  status_detail: string;
  tested_at: string | null;
  created_by: string;
  updated_at: string;
  mcp_url: string;
  calls_24h?: number;
}

/** One Connector Hub action call, with who made it and the outcome (GET /api/connector-calls). */
export interface ConnectorCallEntry {
  id: number;
  at: string;
  connection: string;
  action: string;
  write: boolean;
  via: "flow" | "mcp" | "console";
  caller: string;
  agent: string;
  workspace: string;
  outcome: "ok" | "failed" | "denied";
  status_code: number;
  duration_ms: number;
  error: string;
  trace_id: string;
}

/**
 * Sign-in with Microsoft Entra ID: whether it is set up, and its group mappings (GET /api/identity/entra).
 */
export interface EntraStatus {
  configured: boolean;
  alias: string;
  enabled?: boolean;
  display_name?: string;
  tenant_id?: string;
  client_id?: string;
  group_mappings?: { entra_group_id: string; posterra_group: string }[];
  redirect_uri: string;
}

// ---- cloud providers
export interface ProviderField {
  name: string;
  label: string;
  kind: "text" | "secret" | "textarea-secret" | "select" | "url";
  required: boolean;
  placeholder: string;
  help: string;
  default: string;
  options: string[];
  secret: boolean;
}

/** A cloud model provider Posterra supports, with the fields its account needs. */
export interface ProviderCatalogEntry {
  id: string;
  name: string;
  description: string;
  fields: ProviderField[];
  can_discover: boolean;
  suggested: { id: string; type: "chat" | "embedding"; label: string }[];
  docs_url: string;
  model_hint: string;
  tags: string[];
}

/** A configured cloud provider account (POST /api/providers). */
export interface ProviderAccount {
  id: string;
  name: string;
  provider: string;
  provider_name: string;
  config: Record<string, string>;
  secrets: Record<string, { set: boolean; hint: string }>;
  last_test: { ok: boolean | null; at: string | null; message: string };
  models: {
    id: string;
    model: string;
    type: "chat" | "embedding";
    used_by: string[];
    pricing: { input_cost_per_mtok?: number; output_cost_per_mtok?: number; base_model?: string };
  }[];
  updated_at: string;
  created_by: string;
}

/** The result of testing a provider account, and how many models it found. */
export interface ProviderTest {
  ok: boolean;
  message: string;
  models_found: number;
  steps: { step: string; ok: boolean; message: string }[];
}

/** A model found on a provider account, ready to add. */
export interface DiscoveredModel {
  id: string;
  type: "chat" | "embedding";
  label: string;
  added: boolean;
  alias: string;
}

// ---- central key management
export type KeyKind = "user" | "workspace" | "service" | "agent";

/** A gateway key with its owner, models, budget and status. The secret is never included. */
export interface KeyEntry {
  access_reasons?: string[];
  id: string;
  lineage_id?: string;
  kind: KeyKind;
  owner: string;
  name: string;
  description: string;
  workspace: string;
  key_alias: string;
  key_hint: string;
  models: string[];
  budget_usd: number;
  budget_duration: string;
  spend_usd: number | null;
  budget_resets_at: string | null;
  tpm_limit: number;
  rpm_limit: number;
  expires_at: string | null;
  status: "active" | "blocked" | "frozen" | "retiring" | "revoked";
  revoke_at: string | null;
  replaced_by: string;
  rotated_from: string;
  created_by: string;
  created_at: string;
  can_revoke: boolean;
  flow_id?: string;
  last_rotated_at?: string | null;
}

/** A new or rotated key, with its secret shown this once. */
export interface IssuedKey extends KeyEntry {
  key: string;
  message?: string;
}

/** A workspace's gateway team, with its models and budget (GET /api/keys/teams). */
export interface TeamEntry {
  workspace: string;
  team_id: string;
  models: string[];
  budget_usd: number;
  budget_duration: string;
  tpm_limit: number;
  rpm_limit: number;
  spend_usd: number | null;
  budget_resets_at: string | null;
  updated_by: string;
}

/** A key's recent calls (GET /api/keys/{id}/activity). */
export interface KeyActivity {
  calls: { at: string; alias: string; model: string; tokens: number; spend_usd: number | null; status: string }[];
  history: { at: string; actor: string; action: string; outcome: string; detail: Record<string, unknown> }[];
  error: string;
}

// ---- observability (AIOps destinations)
export type Signal = "traces" | "metrics" | "logs" | "alerts";

/** One field on an observability destination's form. */
export interface DestinationField {
  name: string;
  label: string;
  help: string;
  secret: boolean;
  required: boolean;
  default: string;
  placeholder: string;
  kind: "text" | "url" | "select" | "textarea";
  options: string[];
}

/** A kind of observability destination and the signals it can take. */
export interface DestinationType {
  type: string;
  name: string;
  vendor: string;
  description: string;
  signals: Signal[];
  fields: DestinationField[];
  docs: string;
}

/** A configured observability destination. */
export interface DestinationEntry {
  id: string;
  name: string;
  type: string;
  type_name: string;
  settings: Record<string, string>;
  secrets_set: Record<string, boolean>;
  signals: Signal[];
  enabled: boolean;
  created_by: string;
  updated_at: string | null;
  last_test: { at: string; ok: boolean; message: string } | null;
  stats?: { sent?: number; failed?: number; queue?: number };
}

/** Whether the collector took the new destinations (POST /api/observability/apply). */
export interface ApplyResult {
  applied: boolean;
  message: string;
  hash?: string;
}

/** Observability destinations, their types and whether the collector is in step (GET /api/observability). */
export interface ObservabilityStatus {
  enabled: boolean;
  collector?: { ok: boolean; message: string };
  applied_hash?: string;
  links?: { grafana: string; traces: string };
  destinations: DestinationEntry[];
  catalog: DestinationType[];
}

/** One alert Posterra raised or received (GET /api/observability/alerts). */
export interface AlertEntry {
  id: number;
  at: string;
  name: string;
  status: "firing" | "resolved" | string;
  severity: string;
  summary: string;
  labels: Record<string, string>;
  delivered: Record<string, string>;
}

/** One release from CHANGELOG.md. */
export interface Release {
  version: string;
  date: string;
  title: string;
  summary: string;
  sections: { name: string; items: string[] }[];
}

/** The running version and the release notes (GET /api/releases). */
export interface ReleaseHistory {
  current: string;
  repository: string;
  releases: Release[];
}

// ---- AI estate (shadow AI discovery)
export type EstateStatus = "discovered" | "sanctioned" | "onboarded" | "blocked" | "ignored";

/** An AI app seen in the organisation, with its risk, usage and review state. */
export interface EstateApp {
  id: string;
  name: string;
  vendor: string;
  category: string;
  category_name: string;
  status: EstateStatus;
  owner: string;
  notes: string;
  decided_by: string;
  decided_at: string | null;
  first_seen: string | null;
  last_seen: string | null;
  people: number;
  events: number;
  bytes: number;
  sources: string[];
  entra_apps: { id: string; app_id: string; name: string; enabled: boolean }[];
  scopes: string[];
  org_consent: boolean;
  onboard: "gateway" | "sanction";
  setup: string;
  note: string;
  domains: string[];
  key_id: string;
  risk: { score: number; level: "low" | "medium" | "high"; reasons: string[] };
}

/** An AI app with the people seen using it (GET /api/estate/apps/{id}). */
export interface EstateAppDetail extends EstateApp {
  people_detail: { user: string; sources: string[]; events: number; bytes: number; first_seen: string | null; last_seen: string | null }[];
  history: { at: string; actor: string; action: string; outcome: string; detail: Record<string, unknown> }[];
}

/** One Entra ID scan or log import and what it found. */
export interface EstateScan {
  id: string;
  kind: "entra" | "log";
  source: string;
  started_at: string;
  finished_at: string | null;
  outcome: "ok" | "partial" | "failed";
  message: string;
  steps: { step: string; ok: boolean; count: number; message: string }[];
  apps_found: number;
  new_apps: number;
  by: string;
}

/** The AI estate page (GET /api/estate). */
export interface EstateOverview {
  summary: { apps: number; people: number; undecided_high_risk: number; onboardable: number; by_status: Record<EstateStatus, number> };
  apps: EstateApp[];
  scans: EstateScan[];
  entra_connections: { id: string; name: string; enabled: boolean; can_block: boolean }[];
}

/** One step of bringing an app under Posterra. */
export interface EstateStep {
  title: string;
  text: string;
  code: string;
}

// ---------------------------------------------------------------- AI usage
export type UsageKind = "openai" | "anthropic" | "otlp" | "csv" | "concur" | "ramp" | "brex" | "expenses_csv";
/** The usage source kinds that read an expense system. */
export const EXPENSE_PULL_KINDS: UsageKind[] = ["concur", "ramp", "brex"];

/** A source of AI usage outside Posterra: a provider's admin API, OTLP, a CSV or an expense system. */
export interface UsageSource {
  id: string;
  name: string;
  kind: UsageKind;
  kind_name: string;
  // usage: model use (tokens and cost); expenses: AI charges on cards and expense reports
  category: "usage" | "expenses";
  client_id: string;
  enabled: boolean;
  provider: string;
  base_url: string;
  includes_posterra: boolean;
  secret_set: boolean;
  secret_hint: string;
  ingest_url: string;
  last_sync_at: string | null;
  last_outcome: string;
  last_message: string;
  created_by: string;
  // only right after creating an OpenTelemetry source or rotating its token
  ingest_token?: string;
}

/** Requests, tokens and cost for one slice of usage. */
export interface UsageAmount {
  requests: number;
  tokens: number;
  cost_usd: number;
}

/** One day of usage, through Posterra and outside it. */
export type UsageDay = { day: string; posterra_tokens: number; posterra_cost_usd: number; outside_tokens: number; outside_cost_usd: number };
/** A day with no usage, to fill gaps in the chart. */
export const emptyUsageDay = (day: string): UsageDay => ({ day, posterra_tokens: 0, posterra_cost_usd: 0, outside_tokens: 0, outside_cost_usd: 0 });

/** The AI usage page (GET /api/usage). */
export interface UsageOverview {
  period: { days: number; from: string };
  totals: {
    posterra: UsageAmount;
    outside: UsageAmount;
    expenses: { charges: number; cost_usd: number };
    share_through_posterra: { by_cost: number | null; by_tokens: number | null };
  };
  daily: UsageDay[];
  by_source: (UsageAmount & { id: string; name: string; kind: UsageKind; cost_known: boolean; posterra_removed?: { tokens: number; cost_usd: number } })[];
  by_provider: { provider: string; posterra_tokens: number; posterra_cost_usd: number; outside_tokens: number; outside_cost_usd: number }[];
  top_models: { provider: string; model: string; tokens: number; requests: number; cost_usd: number }[];
  top_principals: { source: string; provider: string; principal: string; tokens: number; requests: number; cost_usd: number }[];
  overlap_providers: string[];
  expenses: ExpenseOverview;
  sources: UsageSource[];
  kinds: Record<UsageKind, string>;
}

/** One AI charge found in an expense system or file. */
export interface ExpenseCharge {
  id: number;
  day: string;
  merchant: string;
  amount: number;
  currency: string;
  employee: string;
  employee_name: string;
  // card | expense (on an expense report) | "" (not known)
  paid_with: string;
  app_id: string;
  app_name: string;
  source: string;
  report: string;
}

/** AI charges from expense systems, with totals by person and app. */
export interface ExpenseOverview {
  charges: number;
  cost_usd: number;
  people: number;
  unassigned: number;
  other_currencies: Record<string, number>;
  by_vendor: { app_id: string; name: string; vendor: string; provider: string; charges: number; people: number; cost_usd: number }[];
  by_person: { employee: string; name: string; charges: number; cost_usd: number; apps: string[]; uses_posterra: boolean }[];
  by_source: { id: string; charges: number; cost_usd: number }[];
  by_day: { day: string; cost_usd: number }[];
  recent: ExpenseCharge[];
}

// ---------------------------------------------------------------- AI ledger
export type LedgerCategory = "gateway" | "gpu" | "outside" | "seats" | "expenses";
/** What a cost rule, use case or budget matches on. */
export type LedgerMatch = "workspace" | "user" | "key" | "agent" | "outside_principal" | "outside_source" | "seat_plan" | "expense_vendor";

/** One cost line in the AI ledger. */
export interface LedgerLine {
  category: LedgerCategory;
  service: string;
  provider: string;
  model: string;
  who: string;
  workspace?: string;
  description?: string;
  idle?: boolean;
  quantity: number;
  unit: "tokens" | "seats" | "charges";
  app?: string;
  requests: number;
  cost_usd: number;
  cost_centre: string;
}

/** A cost centre's totals for the month, by category. */
export interface LedgerCentreTotals {
  id: string;
  name: string;
  code: string;
  owner: string;
  gateway: number;
  gpu: number;
  outside: number;
  seats: number;
  expenses: number;
  total_usd: number;
}

/** A seat-based AI subscription, with seats bought and in use. */
export interface SeatPlan {
  id: string;
  name: string;
  vendor: string;
  estate_app_id: string;
  seats: number;
  active_seats: number | null;
  price_per_seat_usd: number;
  cost_centre_id: string;
  starts_on: string;
  ends_on: string;
  notes: string;
}

/** The AI ledger for a month (GET /api/ledger). */
export interface Ledger {
  month: string;
  period: { from: string; to: string };
  totals: {
    total_usd: number;
    gateway_usd: number;
    gpu_usd: number;
    outside_usd: number;
    seats_usd: number;
    expenses_usd: number;
    unallocated_usd: number;
    allocated_share: number | null;
    idle_seats_usd: number;
    idle_gpu_usd: number;
  };
  unit_costs: {
    gateway_cloud_per_million_tokens: number | null;
    local_per_million_tokens: number | null;
    outside_per_million_tokens: number | null;
  };
  by_cost_centre: LedgerCentreTotals[];
  gpu: { server_id: string; server: string; monthly_usd: number; accrued_usd: number; tokens: number; usd_per_million_tokens: number | null }[];
  seats: (SeatPlan & { idle_seats: number | null; cost_usd: number; idle_cost_usd: number | null; cost_centre: string })[];
  reconciliation: {
    vendor: string;
    invoices: { id: string; vendor: string; amount_usd: number; reference: string; notes: string }[];
    invoiced_usd: number;
    measured_usd: number;
    difference_usd: number;
    difference_pct: number | null;
  }[];
  lines: LedgerLine[];
  line_count: number;
  unallocated_top: { match: LedgerMatch; value: string; cost_usd: number }[];
  cost_centres: { id: string; name: string; code: string; owner: string }[];
  rules: { id: string; cost_centre_id: string; match: LedgerMatch; pattern: string; position: number }[];
  matches: Record<LedgerMatch, string>;
  seat_plans: SeatPlan[];
  servers: { id: string; name: string; kind: string; monthly_usd: number; notes: string }[];
  estate_apps: { id: string; name: string }[];
}

// ---------------------------------------------------------------- Policies
export type PolicyMode = "draft" | "monitor" | "enforce" | "off";
// gateway: model calls. connector: Connector Hub actions (Studio agents, MCP clients, console).
// ide: what a coding agent is about to do (commands, file writes, MCP tools), checked through /api/ide/actions/check.
export type PolicyPoint = "gateway" | "connector" | "ide";

/** The result of replaying a policy draft against past calls. */
export interface PolicyReplay {
  status?: "running" | "done" | "failed";
  message?: string;
  sha?: string;
  points?: PolicyPoint[];
  days?: number;
  by?: string;
  started_at?: string;
  finished_at?: string;
  from?: string;
  records?: number;
  evaluated?: number;
  purged?: number;
  capped?: boolean;
  denied?: number;
  redacted?: number;
  by_source?: Partial<Record<PolicyPoint, number>>;
  reasons?: { reason: string; count: number }[];
  entities?: { entity: string; count: number }[];
  by_user?: { name: string; count: number }[];
  by_workspace?: { name: string; count: number }[];
  examples?: {
    source: PolicyPoint;
    record_id: string | number;
    at: string;
    user: string;
    key: string;
    workspace: string;
    agent: string;
    model: string;
    target: string;
    via?: string;
    deny: string[];
    redact: string[];
  }[];
}

/** A policy as the Policies list shows it. */
export interface PolicySummary {
  id: string;
  name: string;
  description: string;
  mode: PolicyMode;
  points: PolicyPoint[];
  draft_points: PolicyPoint[];
  version: number;
  published_at: string | null;
  published_by: string;
  unpublished_changes: boolean;
  last_replay: PolicyReplay;
  replay_stale: boolean;
  updated_by: string;
  updated_at: string | null;
  last_7_days?: Record<string, number>;
}

/** A policy with its draft and live Rego (GET /api/policies/{id}). */
export interface PolicyFull extends PolicySummary {
  draft: string;
  rego: string;
}

/** One policy decision from the log. */
export interface PolicyDecisionRow {
  at: string;
  policy_id: string;
  mode: "enforce" | "monitor";
  action: "deny" | "redact";
  reasons: string[];
  user: string;
  key: string;
  workspace: string;
  agent: string;
  model: string;
  point: PolicyPoint;
  target: string;
}

/** The Policies page: the engine, every policy and recent decisions (GET /api/policies). */
/** One item of the recommended setup (GET /api/setup/recommended). */
export interface RecommendedItem {
  id: string;
  title: string;
  what: string;
  /** done: in place; todo: can be applied now; later: needs a part Posterra doesn't have yet. */
  state: "done" | "todo" | "later";
  now: string;
  page?: string;
  budget_usd?: number;
  budget_duration?: string;
}

/** The recommended setup: its items, how many that apply are in place, and the last apply's results. */
export interface RecommendedSetup {
  audience: string;
  items: RecommendedItem[];
  done: number;
  of: number;
  results?: Record<string, { ok: boolean; message: string }>;
}

export interface PoliciesOverview {
  engine: "opa" | "rego-cpp";
  policies: PolicySummary[];
  decisions: PolicyDecisionRow[];
  templates: { id: string; name: string; description: string; rego: string; points: PolicyPoint[] }[];
  input_example: Record<string, unknown>;
  connector_example: Record<string, unknown>;
  ide_example?: Record<string, unknown>;
}

/** What a policy decides for a test input, with what detection found (POST /api/policies/{id}/try). */
export interface PolicyTry {
  input: Record<string, unknown> & { detections: { pii: Record<string, number>; secrets: Record<string, number>; jailbreak: { score: number; signals: string[] } } };
  deny: string[];
  redact: string[];
  redacted_text: string | null;
}

// ---------------------------------------------------------------- Agent inventory
export type InventoryKind =
  | "studio"
  | "app"
  | "mcp"
  | "ide"
  | "foundry"
  | "copilot-studio"
  | "salesforce"
  | "databricks"
  | "servicenow"
  | "bedrock"
  | "vertex"
  | "oracle"
  | "workday"
  | "other";
// How much Posterra knows about an agent: full (its own records), logged (the platform keeps call logs),
// config (the platform's definition only) or import (an export)
export type Telemetry = "full" | "logged" | "config" | "import";
/** The agent platforms Posterra can read an inventory from. */
export type AgentPlatform = "copilot-studio" | "salesforce" | "databricks" | "servicenow" | "bedrock" | "vertex" | "foundry";

/** A connected agent platform that feeds the inventory. */
export interface AgentSource {
  id: string;
  name: string;
  platform: AgentPlatform;
  platform_name: string;
  config: Record<string, string | string[]>;
  secret_hint: string;
  enabled: boolean;
  agents: number;
  last_sync_at: string | null;
  last_outcome: string;
  last_message: string;
  created_by: string;
}
/** Whether an agent's owner still works here, from the HR directory. */
export type OwnerStatus = "active" | "left" | "not_found" | "unknown";

/** One agent in the inventory, from Studio, an app or coding-tool key, or another platform. */
export interface InventoryAgent {
  id: string;
  kind: InventoryKind;
  name: string;
  description: string;
  workspace: string;
  owner: string;
  owner_email: string;
  owner_status: OwnerStatus;
  owner_checked_at: string | null;
  status: "active" | "retired";
  state: "active" | "retired" | "killed" | "frozen";
  killed: boolean;
  killed_at: string | null;
  killed_by: string;
  kill_reason: string;
  frozen: boolean;
  frozen_at: string | null;
  attested_at: string | null;
  attested_by: string;
  attestation_note: string;
  attestation_due: string;
  attestation_overdue: boolean;
  risk_score: number;
  risk_level: "low" | "medium" | "high";
  risk_reasons: { points: number; reason: string }[];
  signals: {
    model_calls: number;
    actions: number;
    error_rate: number;
    spend_usd: number;
    models: string[];
    providers: string[];
    writes: { target: string; count: number }[];
    can_write: string[];
    data: string[];
    policy_hits: number;
    budget_usd: number | null;
    last_used: string | null;
  };
  imported: Record<string, unknown>;
  telemetry: Telemetry;
  first_seen: string | null;
  last_seen: string | null;
}

/**
 * Inventory settings: HR connections for leaver checks, the owner email domain and how often owners
 * confirm.
 */
export interface InventorySettings {
  hr_connections: string[];
  owner_domain: string;
  attest_days: number;
}

/** The Agent inventory page (GET /api/inventory). */
export interface InventoryOverview {
  agents: InventoryAgent[];
  summary: {
    total: number;
    by_kind: Partial<Record<InventoryKind, number>>;
    high_risk: number;
    no_owner: number;
    owner_left: number;
    attestation_overdue: number;
    switched_off: number;
  };
  settings: InventorySettings;
  hr_sources: { id: string; name: string; type: string }[];
}

/** The result of checking agent owners against HR (POST /api/inventory/check-leavers). */
export interface LeaverCheck {
  checked: number;
  left: number;
  frozen: number;
  sources: string[];
  errors: string[];
}

// ---------------------------------------------------------------- Savings (shadow tests)
export interface ShadowResults {
  samples: number;
  scored: number;
  errors: number;
  quality: number | null;
  verdicts: { better_or_same: number; acceptable: number; worse: number };
  avg_cost_current: number;
  avg_cost_candidate: number;
  cost_change: number | null;
  p50_ms_current: number;
  p50_ms_candidate: number;
  monthly_calls: number;
  projected_monthly_saving: number;
  recommendation: "waiting" | "collecting" | "switch" | "no_saving" | "keep";
  calls_since_applied: number;
  estimated_saved_since_applied: number;
}

/** A shadow test of a cheaper model against an alias, with its results. */
export interface ShadowTest {
  id: string;
  name: string;
  source_alias: string;
  candidate_alias: string;
  judge_alias: string;
  sample_rate: number;
  max_samples: number;
  workspaces: string[];
  quality_bar: number;
  status: "running" | "paused" | "done";
  message: string;
  last_run_at: string | null;
  applied_at: string | null;
  applied_by: string;
  created_by: string;
  created_at: string | null;
  results: ShadowResults;
}

/** One sampled call in a shadow test, with both answers and the judge's verdict. */
export interface ShadowSampleRow {
  id: number;
  record_id: string;
  at: string;
  workspace: string;
  score: number | null;
  verdict: "better_or_same" | "acceptable" | "worse" | "error";
  reason: string;
  error: string;
  cost_current: number;
  cost_candidate: number;
  ms_current: number;
  ms_candidate: number;
  candidate_answer: string;
}

/** The Savings page: shadow tests, chat aliases and totals (GET /api/savings). */
export interface SavingsOverview {
  tests: ShadowTest[];
  aliases: { name: string; location: "local" | "cloud" | ""; providers: string[]; calls_30d: number; cost_30d: number }[];
  totals: { projected_monthly_saving: number; saved_since_applied: number; running: number; applied: number };
}

// ---------------------------------------------------------------- Compliance (evidence packs)
export type ControlStatus = "met" | "attested" | "partial" | "gap" | "manual";

/** One control in a framework, with its status and evidence. */
export interface ComplianceControl {
  id: string;
  ref: string;
  title: string;
  asks: string;
  evidence: string[];
  status: ControlStatus;
  findings: string[];
  note: { text: string; by: string; at: string } | null;
}

/** A compliance framework and how many of its controls are met. */
export interface ComplianceFramework {
  id: string;
  name: string;
  short: string;
  scope: string;
  summary: Record<ControlStatus, number>;
  controls: ComplianceControl[];
}

/** A signed evidence pack. */
export interface CompliancePack {
  id: string;
  framework: string;
  framework_name: string;
  period_start: string;
  period_end: string;
  created_by: string;
  created_at: string;
  summary: Record<ControlStatus, number>;
  sha256: string;
}

/** The Compliance page (GET /api/compliance). */
export interface ComplianceOverview {
  period: { start: string; end: string; days: number };
  frameworks: ComplianceFramework[];
  packs: CompliancePack[];
}

/** The result of verifying a downloaded evidence pack (POST /api/compliance/packs/verify). */
export interface PackCheck {
  content_ok: boolean;
  signature_ok: boolean;
  on_record: boolean;
  ok: boolean;
}

// ---------------------------------------------------------------- AIOps copilot
export interface CopilotOverview {
  settings: { alias: string; connection_id: string };
  aliases: string[];
  servicenow: { id: string; name: string; ready: boolean }[];
  suggestions: string[];
  traces_url: string;
}

/** An incident the copilot proposes to open in ServiceNow. */
export interface CopilotIncident {
  short_description: string;
  description: string;
  urgency: "1" | "2" | "3";
}

/** The copilot's answer, the tools it used and any incident it proposes (POST /api/copilot/ask). */
export interface CopilotAnswer {
  answer: string;
  steps: { tool: string; args: Record<string, unknown>; summary: string }[];
  incident: CopilotIncident | null;
  alias: string;
  trace_id: string;
}

// ---------------------------------------------------------------- My usage & privacy (was My AI)
export interface MyAi {
  username: string;
  days: number;
  usage: {
    calls: number;
    spend_usd: number;
    tokens: number;
    by_day: { day: string; calls: number; spend_usd: number }[];
    by_model: { alias: string; provider: string; calls: number; spend_usd: number }[];
    by_app: { name: string; kind: "agent" | "key" | "direct"; calls: number; spend_usd: number }[];
  };
  keys: { id?: string; name: string; hint: string; status: string; models: string[]; budget_usd: number; budget_duration: string; spent_30d_usd: number; expires_at: string | null }[];
  policies: { name: string; description: string; mode: "enforce" | "monitor"; points: string[] }[];
  decisions: { at: string; policy: string; mode: string; action: "deny" | "redact"; reasons: string[]; model: string; target: string }[];
  apps: { name: string; status: string; label: string; last_seen: string | null; note: string }[];
  record: { enabled: boolean; retention_days: number };
}

// Approval before publishing
export interface AgentReview {
  flow_id: string;
  revision: string;
  name: string;
  owner: string;
  workspace: string;
  status: "pending" | "approved" | "rejected" | "published" | "retired";
  requested_at: string | null;
  reviewed_by: string;
  reviewed_at: string | null;
  review_note: string;
  description: string;
  components: string[];
  component_count: number;
  would_get: { models: string[]; budget_usd: number; budget_duration: string };
}

/** Agents waiting for approval before publishing (GET /api/agents/reviews). */
export interface ReviewQueue {
  required: boolean;
  can_change: boolean;
  me: string;
  pending: AgentReview[];
  decided: AgentReview[];
}

// Coding tools: a developer requests a key for Cline, Continue, Cursor, Claude
// Code; a platform admin approves it (with ServiceNow as the record when set).
export type KeyRequestStatus = "pending" | "approved" | "collected" | "rejected" | "cancelled" | "expired";
/** A request for a coding-tool key or a change to one. */
export interface KeyRequest {
  change_request?: boolean;
  id: string;
  status: KeyRequestStatus;
  tool: string;
  purpose: string;
  models: string[];
  budget_usd: number;
  ticket: string;
  ticket_kind: "" | "catalog" | "incident";
  ticket_link: string;
  ticket_approval: string;
  decided_by: string;
  /** The group that approved it automatically, or "" when an admin decided. */
  auto_group: string;
  decided_at: string | null;
  note: string;
  collect_by: string | null;
  collected_at: string | null;
  created_at: string;
}
/**
 * A person's Coding tools card: their key, latest request and how to set up each tool (GET /api/my-
 * ai/coding-tools).
 */
export interface CodingTools {
  gateway_url: string;
  openai_base_url: string;
  mcp_url: string;
  models: string[];
  chat_models: string[];
  offered_models: string[];
  itsm: { kind: "" | "catalog" | "incident"; name: string };
  /** Whether this person's new-key request is approved at once (group is "" when not), and up to what budget. */
  auto: { group: string; budget_usd: number; budget_duration: string };
  request: KeyRequest | null;
  key: {
    hint: string;
    status: string;
    models: string[];
    created_at: string;
    expires_at: string | null;
    budget_usd: number;
    budget_duration: string;
    id?: string;
    access_reasons?: string[];
    spend_usd?: number | null;
    checked_at?: string;
    budget_resets_at?: string;
    spent_30d_usd: number;
  } | null;
}
/** A key request as an admin reviews it, with who asked. */
export interface AdminKeyRequest extends KeyRequest {
  requester: string;
  requester_name: string;
  requester_email: string;
  ticket_state: string;
  ticket_error: string;
  key_id: string;
  waiting_on_itsm: boolean;
  can_approve: boolean;
  /** Still waiting on ServiceNow, but an admin may approve ahead of it with a reason. */
  can_override?: boolean;
  current_key: { budget_usd?: number; budget_duration?: string; expires_at?: string | null; id: string; hint: string; status: string; models: string[] } | null;
}
/** Where key requests are tracked: a ServiceNow connection or Posterra alone. */
export interface ItsmSettings {
  connection: string;
  connection_id: string;
  connection_name: string;
  catalog_item: string;
  wait_for_approval: boolean;
  kind: "" | "catalog" | "incident";
  problem: string;
  connections: { id: string; name: string; enabled: boolean }[];
}
/** Key requests waiting and recently decided (GET /api/key-requests). */
export interface KeyRequestQueue {
  /** Groups whose new-key requests are approved automatically, and the groups seen on requests and keys. */
  auto: { groups: string[]; groups_seen: string[] };
  pending: AdminKeyRequest[];
  recent: AdminKeyRequest[];
  itsm: ItsmSettings;
  offered_models: string[];
  defaults: { budget_usd: number; budget_duration: string; days: number; collect_days: number };
}

// ---------------------------------------------------------------- Value
export type UseCaseMeasure = "manual" | "requests";
/** A rule that assigns costs to a use case. */
export interface UseCaseRule {
  match: LedgerMatch;
  pattern: string;
}
/** A use case with its cost, outcomes and value for the month. */
export interface UseCase {
  id: string;
  name: string;
  description: string;
  owner: string;
  outcome_name: string;
  measure: UseCaseMeasure;
  value_per_outcome_usd: number;
  minutes_saved_per_outcome: number;
  hourly_cost_usd: number;
  rules: UseCaseRule[];
  cost_usd: number;
  cost_by_category: Partial<Record<LedgerCategory, number>>;
  outcomes: number;
  cost_per_outcome_usd: number | null;
  value_usd: number;
  hours_saved: number;
  roi: number | null;
  has_value: boolean;
}
/** The Value page (GET /api/value). */
export interface ValueOverview {
  month: string;
  period: { from: string; to: string };
  use_cases: UseCase[];
  totals: {
    ai_cost_usd: number;
    assigned_usd: number;
    unassigned_usd: number;
    assigned_share: number | null;
    value_usd: number;
    hours_saved: number;
    roi: number | null;
    measured_cost_usd: number;
  };
  unassigned_top: { match: LedgerMatch; value: string; cost_usd: number }[];
  matches: Record<LedgerMatch, string>;
  measures: Record<UseCaseMeasure, string>;
}
/** One recorded outcome for a use case. */
export interface UseCaseOutcomeRow {
  id: number;
  use_case_id: string;
  day: string;
  count: number;
  note: string;
  created_by: string;
}

// ---------------------------------------------------------------- FinOps
export type BudgetScope = "total" | "cost_centre" | "use_case" | LedgerMatch;
/** A budget with what was spent, the forecast and its status. */
export interface BudgetRow {
  id: string;
  name: string;
  scope: BudgetScope;
  target: string;
  target_name: string;
  monthly_usd: number;
  thresholds: number[];
  alert_on_forecast: boolean;
  owner: string;
  spent_usd: number;
  forecast_usd: number;
  used: number | null;
  forecast_share: number | null;
  status: "ok" | "near" | "will_exceed" | "over";
  alerted: string[];
}
/** A day's spend well above its usual level. */
export interface SpendAnomaly {
  day: string;
  match: LedgerMatch;
  match_name: string;
  value: string;
  spent_usd: number;
  usual_usd: number;
  times: number | null;
}
/** The Budgets page: forecast, budgets and anomalies (GET /api/finops). */
export interface FinOpsOverview {
  month: string;
  forecast: { month_to_date_usd: number; forecast_usd: number; elapsed: number; days_left: number };
  by_category: Record<LedgerCategory, number>;
  budgets: BudgetRow[];
  totals: { budgeted_usd: number; at_risk: number };
  anomalies: SpendAnomaly[];
  scopes: Record<BudgetScope, string>;
  min_anomaly_usd: number;
}
/** One way to save money, with its estimated or measured saving. */
export interface SavingSuggestion {
  id: string;
  kind: "switch_model" | "test_model" | "idle_seats" | "paid_twice" | "team_plan" | "idle_gpu" | "repeated_calls" | "failed_calls";
  title: string;
  detail: string;
  monthly_saving_usd: number | null;
  spend_usd: number | null;
  confidence: "measured" | "estimated";
  page: string;
  action: string;
  dismissed: boolean;
}
/** Every way to save found, with totals (GET /api/finops/suggestions). */
export interface SavingSuggestions {
  suggestions: SavingSuggestion[];
  totals: { monthly_saving_usd: number; measured_usd: number; count: number; dismissed: number };
}

// ---------------------------------------------------------------- AI operations
export interface OpsStats {
  count: number;
  errors: number;
  error_rate: number | null;
  p50_ms: number | null;
  p95_ms: number | null;
  cost_usd: number;
  cost_per_run_usd: number | null;
  model_calls?: number;
  tool_calls?: number;
  failed_calls?: number;
  last_run?: string;
}
/** What a health target watches. */
export type HealthMetric = "error_rate" | "p95_ms" | "cost_per_run_usd";
/** What a health target covers. */
export type HealthScope = "all" | "agent" | "alias" | "key" | "workspace";
/** A reliability target with its current value and state. */
export interface HealthTargetRow {
  id: string;
  name: string;
  scope: HealthScope;
  target: string;
  metric: HealthMetric;
  threshold: number;
  window_minutes: number;
  min_volume: number;
  enabled: boolean;
  owner: string;
  state: "ok" | "breached" | "no_data";
  state_since: string | null;
  last_value: number | null;
  checked_at: string | null;
}
/** A recent failed agent run, with its trace. */
export interface FailedRun {
  trace_id: string;
  agent: string;
  at: string;
  duration_ms: number;
  error: string;
  model_calls: number;
  tool_calls: number;
  failed_calls: number;
}
/** The AI operations page (GET /api/aiops). */
export interface OpsOverview {
  hours: number;
  totals: {
    runs: OpsStats | null;
    calls: OpsStats | null;
    agents: number;
    traced_agents: number;
    targets_breached: number;
    aliases_without_fallback: number;
  };
  by_hour: { hour: string; calls: number; failed: number; runs: number; failed_runs: number }[];
  agents: { agent: string; owner: string; traced: boolean; runs: OpsStats | null; calls: OpsStats | null }[];
  aliases: { alias: string; fallbacks: string[]; calls: OpsStats | null }[];
  failed_runs: FailedRun[];
  targets: HealthTargetRow[];
  scopes: Record<HealthScope, string>;
  metrics: Record<HealthMetric, string>;
}

// ---------------------------------------------------------------- Key governance
export type KeyFindingCode =
  | "leaked"
  | "frozen"
  | "expiring"
  | "rotation_due"
  | "no_expiry"
  | "shared_by_agents"
  | "person_key_in_agent"
  | "shared_by_people"
  | "unused";
/** One problem with a key, such as leaked or no expiry. */
export interface KeyFinding {
  code: KeyFindingCode;
  label: string;
  severity: "critical" | "high" | "medium" | "low";
  detail: string;
}
/** A gateway key with its hygiene findings. */
export interface KeyHygieneRow {
  id: string;
  record_id: string;
  kind: KeyKind;
  name: string;
  owner: string;
  workspace: string;
  key_hint: string;
  blocked: boolean;
  created_at: string | null;
  rotated_at: string | null;
  expires_at: string | null;
  age_days: number;
  last_used: string | null;
  calls_30d: number;
  agents_30d: string[];
  findings: KeyFinding[];
}
/** The key policy: age, idle and expiry limits, leak blocking and prompt scanning. */
export interface KeyPolicy {
  max_age_days: number;
  warn_days: number;
  idle_days: number;
  require_expiry: boolean;
  max_expiry_days: number;
  auto_block_leaked: boolean;
  scan_prompts: boolean;
}
/** A leaked key that was found or reported. */
export interface KeyLeakRow {
  id: number;
  key_id: string;
  key_name: string;
  found_in: "prompt" | "report";
  where: string;
  reported_by: string;
  action: "blocked" | "alerted";
  found_at: string;
  resolved_at: string | null;
  resolved_by: string;
}
/** The Key governance page (GET /api/key-governance). */
export interface KeyGovernance {
  policy: KeyPolicy;
  keys: KeyHygieneRow[];
  leaks: KeyLeakRow[];
  totals: { keys: number; clean: number; needs_attention: number; by_finding: Record<KeyFindingCode, number>; agents_with_own_key: number; open_leaks: number };
  findings: Record<KeyFindingCode, string>;
}

// Coding agents (docs/ide-api.md): the admin view of GET /api/ide/settings.
export type IdeRole = "plan" | "act" | "fast";
/** What a model behind an alias can do, as coding agents need to know. */
export interface IdeCapabilities {
  context_window: number | null;
  max_output_tokens: number | null;
  tool_calling: boolean | null;
  vision: boolean | null;
  reasoning: boolean | null;
  input_cost_per_mtok: number | null;
  output_cost_per_mtok: number | null;
}
/** The last check that an alias works for coding agents. */
export interface IdeAgentCheck {
  ok: boolean;
  at: string;
  latency_ms: number;
  steps: { name: string; ok: boolean; detail?: string }[];
}
/** An alias offered to coding agents, with its capabilities and last check. */
export interface IdeAlias {
  alias: string;
  description: string;
  capabilities: Partial<IdeCapabilities>;
  set: Partial<IdeCapabilities>;
  agent_check: IdeAgentCheck | null;
}
/** A coding agent seen recently: who used it, with which client and model. */
export interface IdeClientRow {
  agent: string;
  user: string;
  client: string;
  version: string;
  first_seen: string;
  last_seen: string;
  checks: number;
  denied: number;
}
/** The most a coding agent may do without asking the developer. */
export type GuidanceLevel = "guided" | "standard" | "expert";
/**
 * Coding agent settings: shared rules, default aliases per role, and what happens when Posterra can't be
 * reached.
 */
export interface IdeSettings {
  rules: string;
  defaults: Record<IdeRole, string>;
  fail: "open" | "closed";
  /** The most a developer's agent may do alone: by group (the highest of theirs applies), else the default ("" leaves it to them). */
  levels?: { default: GuidanceLevel | ""; groups: Record<string, GuidanceLevel> };
  /** Where Posterra Code may take skills from besides the organisation's library. */
  skill_sources?: { built_in: boolean; repository: boolean; user: boolean };
}
/** The Coding agents page (GET /api/ide/settings). */
export interface IdeAdmin {
  settings: IdeSettings;
  /** Groups seen on live coding-tools keys. */
  known_groups?: string[];
  /** Skills live in the organisation's library. */
  skills_live?: number;
  automatic: Record<IdeRole, string>;
  gateway_url: string;
  config_url: string;
  policies: { id: string; name: string; mode: string }[];
  aliases: IdeAlias[];
  clients: IdeClientRow[];
}

// Skills: the organisation's library for Posterra Code (/api/skills).
export interface SkillSettings {
  title: string;
  icon: string;
  level: GuidanceLevel;
  read_only: boolean;
  tools: string[];
  ask: { id: string; question: string }[];
  cost_hint_usd: [number, number] | null;
}
/** One version of a skill, with its review state. */
export interface SkillVersionView {
  version: number;
  title: string;
  description: string;
  level: GuidanceLevel;
  read_only: boolean;
  tools: string[];
  settings: SkillSettings;
  groups: string[];
  files: { path: string; size: number }[];
  sha256: string;
  size: number;
  change_note: string;
  /** pending | approved | rejected | withdrawn */
  status: string;
  submitted_by: string;
  submitted_at: string;
  reviewed_by: string;
  reviewed_at: string | null;
  review_note: string;
}
/** A skill in the library with its versions. */
export interface SkillView {
  name: string;
  owner: string;
  retired: boolean;
  live_version: number;
  live: SkillVersionView | null;
  pending: number | null;
  versions: SkillVersionView[];
  created_at: string;
  updated_at: string;
  can_change: boolean;
  message?: string;
}
/** The Skills page (GET /api/skills). */
export interface SkillLibrary {
  me: string;
  is_admin: boolean;
  can_review: boolean;
  skills: SkillView[];
}
/** A skill version with its files. */
export interface SkillVersionFiles extends SkillVersionView {
  name: string;
  contents: { path: string; size: number; text: string | null }[];
}
/** A skill version waiting for review, with its SKILL.md. */
export interface SkillReview extends SkillVersionView {
  name: string;
  owner: string;
  skill_md: string;
  posterra_yaml: string;
  live: { version: number; groups: string[]; level: GuidanceLevel } | null;
  changed: string[];
  mine: boolean;
}
/** Skill versions waiting for review and recently decided (GET /api/skills/reviews/queue). */
export interface SkillReviewQueue {
  me: string;
  pending: SkillReview[];
  decided: (SkillVersionView & { name: string })[];
}
