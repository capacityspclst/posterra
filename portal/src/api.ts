// Calls to the Platform API. The browser is already signed in through Posterra
// (oauth2-proxy), which adds the person's token to every request.

import { DEMO_BLOCKED, DEMO_ONLY, DEMO_ONLY_BLOCKED, DEMO_PASSTHROUGH, isDemo } from "./demo";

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
  tools?: { id: string; name: string; description: string; url: string }[];
  gateway_url: string;
  version: string;
}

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

export interface AliasEntry {
  name: string;
  type: "chat" | "embedding";
  description: string;
  models: { id: string; name: string; server: string; status: string }[];
  fallbacks: string[];
  live_deployments: number;
}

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

export type ServiceStatus = "healthy" | "degraded" | "down" | "restarting" | "stopped";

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

export interface ServiceEvent {
  at: string;
  type: string;
  reason: string;
  message: string;
  object: string;
  count: number;
}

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

export interface ConnectorAction {
  name: string;
  title: string;
  description: string;
  params: { type: "object"; properties?: Record<string, { type?: string; description?: string; enum?: string[] }>; required?: string[] };
  write: boolean;
}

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

export interface EntraStatus {
  configured: boolean;
  alias: string;
  enabled?: boolean;
  display_name?: string;
  tenant_id?: string;
  client_id?: string;
  group_mappings?: { entra_group_id: string; loom_group: string }[];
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

export interface ProviderTest {
  ok: boolean;
  message: string;
  models_found: number;
  steps: { step: string; ok: boolean; message: string }[];
}

export interface DiscoveredModel {
  id: string;
  type: "chat" | "embedding";
  label: string;
  added: boolean;
  alias: string;
}

// ---- central key management
export type KeyKind = "user" | "workspace" | "service" | "agent";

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

export interface IssuedKey extends KeyEntry {
  key: string;
  message?: string;
}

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

export interface KeyActivity {
  calls: { at: string; alias: string; model: string; tokens: number; spend_usd: number | null; status: string }[];
  history: { at: string; actor: string; action: string; outcome: string; detail: Record<string, unknown> }[];
  error: string;
}

// ---- observability (AIOps destinations)
export type Signal = "traces" | "metrics" | "logs" | "alerts";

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

export interface DestinationType {
  type: string;
  name: string;
  vendor: string;
  description: string;
  signals: Signal[];
  fields: DestinationField[];
  docs: string;
}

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

export interface ApplyResult {
  applied: boolean;
  message: string;
  hash?: string;
}

export interface ObservabilityStatus {
  enabled: boolean;
  collector?: { ok: boolean; message: string };
  applied_hash?: string;
  links?: { grafana: string; traces: string };
  destinations: DestinationEntry[];
  catalog: DestinationType[];
}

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

export interface Release {
  version: string;
  date: string;
  title: string;
  summary: string;
  sections: { name: string; items: string[] }[];
}

export interface ReleaseHistory {
  current: string;
  repository: string;
  releases: Release[];
}

// ---- AI estate (shadow AI discovery)
export type EstateStatus = "discovered" | "sanctioned" | "onboarded" | "blocked" | "ignored";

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

export interface EstateAppDetail extends EstateApp {
  people_detail: { user: string; sources: string[]; events: number; bytes: number; first_seen: string | null; last_seen: string | null }[];
  history: { at: string; actor: string; action: string; outcome: string; detail: Record<string, unknown> }[];
}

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

export interface EstateOverview {
  summary: { apps: number; people: number; undecided_high_risk: number; onboardable: number; by_status: Record<EstateStatus, number> };
  apps: EstateApp[];
  scans: EstateScan[];
  entra_connections: { id: string; name: string; enabled: boolean; can_block: boolean }[];
}

export interface EstateStep {
  title: string;
  text: string;
  code: string;
}

// ---------------------------------------------------------------- AI usage
export type UsageKind = "openai" | "anthropic" | "otlp" | "csv" | "concur" | "ramp" | "brex" | "expenses_csv";
export const EXPENSE_PULL_KINDS: UsageKind[] = ["concur", "ramp", "brex"];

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
  includes_loom: boolean;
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

export interface UsageAmount {
  requests: number;
  tokens: number;
  cost_usd: number;
}

export type UsageDay = { day: string; loom_tokens: number; loom_cost_usd: number; outside_tokens: number; outside_cost_usd: number };
export const emptyUsageDay = (day: string): UsageDay => ({ day, loom_tokens: 0, loom_cost_usd: 0, outside_tokens: 0, outside_cost_usd: 0 });

export interface UsageOverview {
  period: { days: number; from: string };
  totals: {
    loom: UsageAmount;
    outside: UsageAmount;
    expenses: { charges: number; cost_usd: number };
    share_through_loom: { by_cost: number | null; by_tokens: number | null };
  };
  daily: UsageDay[];
  by_source: (UsageAmount & { id: string; name: string; kind: UsageKind; cost_known: boolean; loom_removed?: { tokens: number; cost_usd: number } })[];
  by_provider: { provider: string; loom_tokens: number; loom_cost_usd: number; outside_tokens: number; outside_cost_usd: number }[];
  top_models: { provider: string; model: string; tokens: number; requests: number; cost_usd: number }[];
  top_principals: { source: string; provider: string; principal: string; tokens: number; requests: number; cost_usd: number }[];
  overlap_providers: string[];
  expenses: ExpenseOverview;
  sources: UsageSource[];
  kinds: Record<UsageKind, string>;
}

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
export type LedgerMatch = "workspace" | "user" | "key" | "agent" | "outside_principal" | "outside_source" | "seat_plan" | "expense_vendor";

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

export interface PolicyFull extends PolicySummary {
  draft: string;
  rego: string;
}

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

export interface PoliciesOverview {
  engine: "opa" | "rego-cpp";
  policies: PolicySummary[];
  decisions: PolicyDecisionRow[];
  templates: { id: string; name: string; description: string; rego: string; points: PolicyPoint[] }[];
  input_example: Record<string, unknown>;
  connector_example: Record<string, unknown>;
  ide_example?: Record<string, unknown>;
}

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
export type AgentPlatform = "copilot-studio" | "salesforce" | "databricks" | "servicenow" | "bedrock" | "vertex" | "foundry";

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
export type OwnerStatus = "active" | "left" | "not_found" | "unknown";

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

export interface InventorySettings {
  hr_connections: string[];
  owner_domain: string;
  attest_days: number;
}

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

export interface SavingsOverview {
  tests: ShadowTest[];
  aliases: { name: string; location: "local" | "cloud" | ""; providers: string[]; calls_30d: number; cost_30d: number }[];
  totals: { projected_monthly_saving: number; saved_since_applied: number; running: number; applied: number };
}

// ---------------------------------------------------------------- Compliance (evidence packs)
export type ControlStatus = "met" | "attested" | "partial" | "gap" | "manual";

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

export interface ComplianceFramework {
  id: string;
  name: string;
  short: string;
  scope: string;
  summary: Record<ControlStatus, number>;
  controls: ComplianceControl[];
}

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

export interface ComplianceOverview {
  period: { start: string; end: string; days: number };
  frameworks: ComplianceFramework[];
  packs: CompliancePack[];
}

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

export interface CopilotIncident {
  short_description: string;
  description: string;
  urgency: "1" | "2" | "3";
}

export interface CopilotAnswer {
  answer: string;
  steps: { tool: string; args: Record<string, unknown>; summary: string }[];
  incident: CopilotIncident | null;
  alias: string;
  trace_id: string;
}

// ---------------------------------------------------------------- My AI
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
  decided_at: string | null;
  note: string;
  collect_by: string | null;
  collected_at: string | null;
  created_at: string;
}
export interface CodingTools {
  gateway_url: string;
  openai_base_url: string;
  mcp_url: string;
  models: string[];
  chat_models: string[];
  offered_models: string[];
  itsm: { kind: "" | "catalog" | "incident"; name: string };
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
export interface KeyRequestQueue {
  pending: AdminKeyRequest[];
  recent: AdminKeyRequest[];
  itsm: ItsmSettings;
  offered_models: string[];
  defaults: { budget_usd: number; budget_duration: string; days: number; collect_days: number };
}

// ---------------------------------------------------------------- Value
export type UseCaseMeasure = "manual" | "requests";
export interface UseCaseRule {
  match: LedgerMatch;
  pattern: string;
}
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
export interface SpendAnomaly {
  day: string;
  match: LedgerMatch;
  match_name: string;
  value: string;
  spent_usd: number;
  usual_usd: number;
  times: number | null;
}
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
export type HealthMetric = "error_rate" | "p95_ms" | "cost_per_run_usd";
export type HealthScope = "all" | "agent" | "alias" | "key" | "workspace";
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
export interface KeyFinding {
  code: KeyFindingCode;
  label: string;
  severity: "critical" | "high" | "medium" | "low";
  detail: string;
}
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
export interface KeyPolicy {
  max_age_days: number;
  warn_days: number;
  idle_days: number;
  require_expiry: boolean;
  max_expiry_days: number;
  auto_block_leaked: boolean;
  scan_prompts: boolean;
}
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
export interface KeyGovernance {
  policy: KeyPolicy;
  keys: KeyHygieneRow[];
  leaks: KeyLeakRow[];
  totals: { keys: number; clean: number; needs_attention: number; by_finding: Record<KeyFindingCode, number>; agents_with_own_key: number; open_leaks: number };
  findings: Record<KeyFindingCode, string>;
}

// Coding agents (docs/ide-api.md): the admin view of GET /api/ide/settings.
export type IdeRole = "plan" | "act" | "fast";
export interface IdeCapabilities {
  context_window: number | null;
  max_output_tokens: number | null;
  tool_calling: boolean | null;
  vision: boolean | null;
  reasoning: boolean | null;
  input_cost_per_mtok: number | null;
  output_cost_per_mtok: number | null;
}
export interface IdeAgentCheck {
  ok: boolean;
  at: string;
  latency_ms: number;
  steps: { name: string; ok: boolean; detail?: string }[];
}
export interface IdeAlias {
  alias: string;
  description: string;
  capabilities: Partial<IdeCapabilities>;
  set: Partial<IdeCapabilities>;
  agent_check: IdeAgentCheck | null;
}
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
export type GuidanceLevel = "guided" | "standard" | "expert";
export interface IdeSettings {
  rules: string;
  defaults: Record<IdeRole, string>;
  fail: "open" | "closed";
  /** The most a developer's agent may do alone: by group (the highest of theirs applies), else the default ("" leaves it to them). */
  levels?: { default: GuidanceLevel | ""; groups: Record<string, GuidanceLevel> };
  /** Where Posterra Code may take skills from besides the organisation's library. */
  skill_sources?: { built_in: boolean; repository: boolean; user: boolean };
}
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
export interface SkillLibrary {
  me: string;
  is_admin: boolean;
  can_review: boolean;
  skills: SkillView[];
}
export interface SkillVersionFiles extends SkillVersionView {
  name: string;
  contents: { path: string; size: number; text: string | null }[];
}
export interface SkillReview extends SkillVersionView {
  name: string;
  owner: string;
  skill_md: string;
  posterra_yaml: string;
  live: { version: number; groups: string[]; level: GuidanceLevel } | null;
  changed: string[];
  mine: boolean;
}
export interface SkillReviewQueue {
  me: string;
  pending: SkillReview[];
  decided: (SkillVersionView & { name: string })[];
}
