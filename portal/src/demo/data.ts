// @ts-nocheck -- sample data, shaped like the Platform API's responses.
// Demo mode: a sample organisation ("Acme") for demos and evaluations. It is
// generated in the browser, relative to today, and never written anywhere.
import complianceJson from "./compliance.json";
import inventoryJson from "./inventory.json";
import ledgerJson from "./ledger.json";
import policiesJson from "./policies.json";
import { demoRole } from ".";

const now = Date.now();
// The JSON fixtures were captured at this moment; move their dates to today.
const CAPTURED = Date.parse("2026-12-02T01:25:47.673Z");
const ISO = /^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(\.\d+)?Z)?$/;
function shift(v) {
  if (typeof v === "string" && ISO.test(v)) {
    const t = new Date(Date.parse(v.length === 10 ? v + "T12:00:00Z" : v) + (now - CAPTURED)).toISOString();
    return v.length === 10 ? t.slice(0, 10) : t;
  }
  if (Array.isArray(v)) return v.map(shift);
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, shift(x)]));
  return v;
}
// Mock Platform API responses for screenshots of every console page.
const iso = (d) => new Date(now - d * 864e5).toISOString();
const day = (d) => iso(d).slice(0, 10);
const wave = (i, base, amp, seed = 1) => Math.max(0, base + amp * Math.sin(i / 2.3 + seed) + ((i * 37 * seed) % 11) - 5);


const pod = (name, component, o = {}) => ({ name, component, phase: 'Running', ready: true, restarts: 0, reason: '', memory_bytes: 3e8, started: iso(3), ...o });
const svc = (id, name, role, o = {}) => ({ id, component: id, name, role, impact: `${name} stops working.`, kind: 'Deployment', status: 'healthy', ready: 1, desired: 1, image: `ghcr.io/x/${id}:0.4.0`, version: '0.4.0', probe: { status: 'ok', latency_ms: 12 + id.length, detail: '' }, pods: [pod(`${id}-7d9f-abc`, id)], restarts: 0, memory_bytes: 4.2e8, reason: '', restarted_at: '', model_id: '', actions: { restart: { allowed: true, why: '' } }, ...o });
const health = {
  services: [svc('gateway', 'Gateway', 'Routes every model call'), svc('platform-api', 'Platform API', 'Runs this console'), svc('studio', 'Studio', 'Builds agents'), svc('keycloak', 'Keycloak', 'Sign-in', { kind: 'StatefulSet' }), svc('postgres', 'Postgres', 'Stores everything', { kind: 'StatefulSet' }),
    svc('ollama', 'Ollama', 'Serves local models', { status: 'degraded', restarts: 3, reason: 'High memory', memory_bytes: 2.1e10 }), svc('langfuse', 'Langfuse', 'Traces'), svc('grafana', 'Grafana', 'Dashboards'), svc('connector-hub', 'Connector Hub', 'Calls business systems'), svc('opa', 'OPA', 'Checks policies'), svc('otel', 'OTel collector', 'Ships telemetry')],
  recent_actions: [{ id: 1, at: iso(0.2), actor: 'admin', action: 'restart', target: 'ollama', outcome: 'ok', reason: 'High memory', service: 'ollama', error: '', trace_id: '' }],
  service_actions: { enabled: true, protected: ['postgres'] }, links: { grafana: '#', traces: '#' },
  components: [{ name: 'Gateway', kind: 'http', status: 'ok', detail: '', latency_ms: 14 }, { name: 'Postgres', kind: 'db', status: 'ok', detail: '', latency_ms: 3 }],
  workloads: [], nodes: [{ name: 'gpu-node-1', ready: true, arch: 'arm64', os: 'Ubuntu 24.04', kubelet: 'v1.31', cpu_cores: 20, cpu_used_cores: 6.4, memory_bytes: 128e9, memory_used_bytes: 71e9, gpus: 1 }],
  pods: [], kubernetes: { available: true, error: '', namespace: 'posterra' },
};

const daily = Array.from({ length: 30 }, (_, i) => ({ day: day(29 - i), posterra_tokens: Math.round(wave(i, 40, 12) * 1e6), posterra_cost_usd: wave(i, 180, 50), outside_tokens: Math.round(wave(i, 22, 8, 2) * 1e6), outside_cost_usd: wave(i, 120, 30, 2) }));
const usage = { period: { days: 30, from: day(30) }, totals: { posterra: { requests: 412000, tokens: 1.21e9, cost_usd: 5420 }, outside: { requests: 190000, tokens: 6.6e8, cost_usd: 3610 }, share_through_posterra: { by_cost: 0.6, by_tokens: 0.65 } }, daily,
  by_source: [{ id: 'oa', name: 'OpenAI org', kind: 'openai', requests: 120000, tokens: 4e8, cost_usd: 2400, cost_known: true, posterra_removed: { tokens: 1e8, cost_usd: 400 } }, { id: 'an', name: 'Anthropic org', kind: 'anthropic', requests: 70000, tokens: 2.6e8, cost_usd: 1210, cost_known: true }],
  by_provider: [{ provider: 'anthropic', posterra_tokens: 6e8, posterra_cost_usd: 3100, outside_tokens: 2.6e8, outside_cost_usd: 1210 }, { provider: 'openai', posterra_tokens: 3e8, posterra_cost_usd: 1500, outside_tokens: 4e8, outside_cost_usd: 2400 }, { provider: 'local', posterra_tokens: 3.1e8, posterra_cost_usd: 820, outside_tokens: 0, outside_cost_usd: 0 }],
  top_models: [{ provider: 'anthropic', model: 'claude-sonnet', tokens: 5e8, requests: 200000, cost_usd: 2900 }, { provider: 'openai', model: 'gpt-5', tokens: 3e8, requests: 90000, cost_usd: 1800 }, { provider: 'local', model: 'llama-4', tokens: 3.1e8, requests: 80000, cost_usd: 820 }],
  top_principals: [{ source: 'OpenAI org', provider: 'openai', principal: 'key_marketing_ops', tokens: 1.2e8, requests: 30000, cost_usd: 640 }, { source: 'Anthropic org', provider: 'anthropic', principal: 'data-science', tokens: 9e7, requests: 20000, cost_usd: 410 }],
  overlap_providers: ['openai'], sources: [{ id: 'oa', name: 'OpenAI org', kind: 'openai', kind_name: 'OpenAI', enabled: true, provider: 'openai', base_url: '', includes_posterra: true, secret_set: true, secret_hint: 'sk-…9f', ingest_url: '', last_sync_at: iso(0.05), last_outcome: 'ok', last_message: '', created_by: 'admin' }],
  kinds: { openai: 'OpenAI', anthropic: 'Anthropic', otlp: 'OpenTelemetry', csv: 'CSV' } };

// AI paid for on corporate cards and expense reports (Concur and Ramp in the demo)
const charge = (id, ago, merchant, amount, employee, employee_name, app_id, app_name, paid_with, source, report = "") => ({ id, day: day(ago), merchant, amount, currency: "USD", employee, employee_name, paid_with, app_id, app_name, source, report });
const charges = [
  charge(1, 1, "OPENAI *CHATGPT SUBSCR", 20, "priya.shah@acme.example", "Priya Shah", "chatgpt", "ChatGPT", "card", "Ramp"),
  charge(2, 2, "CURSOR USAGE", 212.4, "marco.diaz@acme.example", "Marco Diaz", "cursor", "Cursor", "card", "Ramp"),
  charge(3, 3, "OPENAI", 486.12, "jordan.kim@acme.example", "Jordan Kim", "openai-api", "OpenAI API", "expense", "SAP Concur", "Q4 pilot costs"),
  charge(4, 4, "ANTHROPIC CLAUDE.AI", 100, "dana.lee@acme.example", "Dana Lee", "claude", "Claude", "card", "Ramp"),
  charge(5, 6, "OTTER.AI", 16.99, "chris.ng@acme.example", "Chris Ng", "otter", "Otter.ai", "expense", "SAP Concur", "November expenses"),
  charge(6, 7, "PERPLEXITY.AI", 20, "priya.shah@acme.example", "Priya Shah", "perplexity", "Perplexity", "card", "Ramp"),
  charge(7, 9, "ANTHROPIC", 318.5, "jordan.kim@acme.example", "Jordan Kim", "anthropic-api", "Anthropic API", "expense", "SAP Concur", "Q4 pilot costs"),
  charge(8, 11, "MIDJOURNEY INC.", 60, "alex.wong@acme.example", "Alex Wong", "midjourney", "Midjourney", "card", "Ramp"),
  charge(9, 12, "OPENAI *CHATGPT SUBSCR", 200, "sam.rivera@acme.example", "Sam Rivera", "chatgpt", "ChatGPT", "card", "Ramp"),
  charge(10, 14, "CURSOR, AI POWERED IDE", 40, "casey.okafor@acme.example", "Casey Okafor", "cursor", "Cursor", "card", "Ramp"),
  charge(11, 16, "GAMMA.APP", 18, "alex.wong@acme.example", "Alex Wong", "gamma", "Gamma", "expense", "SAP Concur", "November expenses"),
  charge(12, 19, "OPENAI *CHATGPT SUBSCR", 20, "chris.ng@acme.example", "Chris Ng", "chatgpt", "ChatGPT", "expense", "SAP Concur", "November expenses"),
  charge(13, 22, "FIREFLIES.AI", 19, "dana.lee@acme.example", "Dana Lee", "fireflies", "Fireflies.ai", "card", "Ramp"),
  charge(14, 25, "ELEVENLABS.IO", 99, "alex.wong@acme.example", "Alex Wong", "elevenlabs", "ElevenLabs", "card", "Ramp"),
  charge(15, 27, "CURSOR USAGE", 188.2, "marco.diaz@acme.example", "Marco Diaz", "cursor", "Cursor", "card", "Ramp"),
  charge(16, 40, "OPENAI", 512.8, "jordan.kim@acme.example", "Jordan Kim", "openai-api", "OpenAI API", "expense", "SAP Concur", "October pilot"),
  charge(17, 55, "ANTHROPIC CLAUDE.AI", 100, "dana.lee@acme.example", "Dana Lee", "claude", "Claude", "card", "Ramp"),
  charge(18, 70, "CURSOR USAGE", 176, "marco.diaz@acme.example", "Marco Diaz", "cursor", "Cursor", "card", "Ramp"),
];
const onPosterra = new Set(["dana.lee@acme.example", "sam.rivera@acme.example", "casey.okafor@acme.example"]);
function expensesFor(days) {
  const rows = charges.filter((c) => c.day >= day(days));
  const group = (key) => rows.reduce((m, c) => ((m[key(c)] = [...(m[key(c)] || []), c]), m), {});
  const total = (cs) => +cs.reduce((a, c) => a + c.amount, 0).toFixed(2);
  const vendors = Object.values(group((c) => c.app_id)).map((cs) => ({ app_id: cs[0].app_id, name: cs[0].app_name, vendor: "", provider: "", charges: cs.length, people: new Set(cs.map((c) => c.employee)).size, cost_usd: total(cs) }));
  const people = Object.values(group((c) => c.employee)).map((cs) => ({ employee: cs[0].employee, name: cs[0].employee_name, charges: cs.length, cost_usd: total(cs), apps: [...new Set(cs.map((c) => c.app_name))].sort(), uses_posterra: onPosterra.has(cs[0].employee) }));
  const sources = Object.values(group((c) => c.source)).map((cs) => ({ id: cs[0].source === "Ramp" ? "ramp" : "concur", charges: cs.length, cost_usd: total(cs) }));
  return {
    charges: rows.length, cost_usd: total(rows), people: people.length, unassigned: 0, other_currencies: {},
    by_vendor: vendors.sort((a, b) => b.cost_usd - a.cost_usd), by_person: people.sort((a, b) => b.cost_usd - a.cost_usd), by_source: sources,
    by_day: Object.values(group((c) => c.day)).map((cs) => ({ day: cs[0].day, cost_usd: total(cs) })).sort((a, b) => (a.day < b.day ? -1 : 1)),
    recent: rows,
  };
}
const expenseSource = (id, name, kind, kind_name, msg) => ({ id, name, kind, kind_name, category: "expenses", client_id: `${id}-posterra`, enabled: true, provider: "", base_url: "", includes_posterra: false, secret_set: true, secret_hint: "…k2", ingest_url: "", last_sync_at: iso(0.2), last_outcome: "ok", last_message: msg, created_by: "admin" });
usage.sources = [
  ...usage.sources.map((s) => ({ ...s, category: "usage", client_id: "" })),
  expenseSource("concur", "SAP Concur", "concur", "SAP Concur", "Read 1,284 lines from the last 30 days; 7 were AI vendors."),
  expenseSource("ramp", "Ramp", "ramp", "Ramp", "Read 3,906 lines from the last 30 days; 11 were AI vendors."),
];
usage.kinds = { ...usage.kinds, concur: "SAP Concur", ramp: "Ramp", brex: "Brex", expenses_csv: "Card or expense export (CSV)" };

const myDays = Array.from({ length: 30 }, (_, i) => ({ day: day(29 - i), calls: Math.round(wave(i, 18, 6)), spend_usd: wave(i, 1.1, 0.4) / 1 }));
const myai = { username: 'admin', days: 30, usage: { calls: 512, spend_usd: 31.4, tokens: 1840000, by_day: myDays, by_model: [{ alias: 'agent-default', provider: 'anthropic', calls: 401, spend_usd: 29.9 }, { alias: 'agent-local', provider: '', calls: 111, spend_usd: 1.5 }], by_app: [{ name: 'Help desk triage', kind: 'agent', calls: 300, spend_usd: 20.1 }, { name: "Alex's laptop", kind: 'key', calls: 212, spend_usd: 11.3 }] },
  keys: [{ name: "Alex's laptop", hint: 'sk-…a1f9', status: 'active', models: ['agent-default', 'agent-local'], budget_usd: 50, budget_duration: '30d', spent_30d_usd: 11.3, expires_at: null }], policies: [{ name: 'Block secrets', description: 'Blocks API keys and passwords in prompts and connector arguments.', mode: 'enforce', points: ['gateway', 'connector'] }],
  decisions: [{ at: iso(3), policy: 'Block secrets', mode: 'enforce', action: 'deny', reasons: ['An AWS access key was found in the prompt'], model: 'agent-default', target: '' }], apps: [{ name: 'ChatGPT', status: 'sanctioned', label: 'Approved', last_seen: iso(1), note: 'Use the company workspace only.' }], record: { enabled: true, retention_days: 365 } };

const app = (id, name, vendor, cat, status, score, people, o = {}) => ({ id, name, vendor, category: cat, category_name: cat, status, owner: '', notes: '', decided_by: '', decided_at: null, first_seen: iso(60), last_seen: iso(1), people, events: people * 41, bytes: people * 2e6, sources: ['entra', 'proxy'], entra_apps: [], scopes: [], org_consent: false, onboard: 'gateway', setup: '', note: '', domains: [], key_id: '', risk: { score, level: score > 60 ? 'high' : score > 30 ? 'medium' : 'low', reasons: ['Sends company data to a third party'] }, ...o });
const estate = { summary: { apps: 9, people: 214, undecided_high_risk: 2, onboardable: 3, by_status: { discovered: 4, sanctioned: 2, onboarded: 1, blocked: 1, ignored: 1 } },
  apps: [app('chatgpt', 'ChatGPT', 'OpenAI', 'Chat assistant', 'sanctioned', 35, 120, { sources: ['entra', 'proxy', 'expense'] }), app('claude', 'Claude', 'Anthropic', 'Chat assistant', 'onboarded', 20, 60), app('otter', 'Otter.ai', 'Otter', 'Meeting notes', 'blocked', 80, 14), app('perplexity', 'Perplexity', 'Perplexity', 'Search', 'discovered', 65, 31), app('cursor', 'Cursor', 'Anysphere', 'Coding', 'discovered', 55, 22, { sources: ['entra', 'expense'] }), app('gamma', 'Gamma', 'Gamma', 'Slides', 'discovered', 70, 9), app('fireflies', 'Fireflies', 'Fireflies', 'Meeting notes', 'discovered', 40, 6), app('copilot', 'Microsoft 365 Copilot', 'Microsoft', 'Assistant', 'sanctioned', 15, 90), app('jasper', 'Jasper', 'Jasper', 'Writing', 'ignored', 30, 2)],
  scans: [{ id: 's1', kind: 'entra', source: 'Entra ID', started_at: iso(0.3), finished_at: iso(0.29), outcome: 'ok', message: '', steps: [], apps_found: 9, new_apps: 1, by: 'admin' }], entra_connections: [{ id: 'entra-id', name: 'Entra ID', enabled: true, can_block: true }] };

const ledger = shift(ledgerJson);
const policies = shift(policiesJson);
const inventory = shift(inventoryJson);
// Agents read from other platforms (definition only, or the platform's own logs)
const found = (id, kind, name, owner, env, telemetry, score, reasons, imp) => ({
  ...inventory.agents[0], id, kind, name, owner, workspace: env, description: "", owner_status: "active", attested_at: null, attested_by: "",
  attestation_overdue: false, state: "active", status: "active", killed: false, frozen: false, telemetry,
  risk_score: score, risk_level: score >= 60 ? "high" : score >= 30 ? "medium" : "low", risk_reasons: reasons,
  signals: { model_calls: 0, actions: 0, error_rate: 0, spend_usd: 0, models: imp.models || [], providers: imp.providers || [], writes: [], can_write: imp.writes_to || [], data: imp.data_classes || [], policy_hits: 0, budget_usd: null, last_used: null },
  imported: { telemetry, ...imp },
});
inventory.agents = [
  ...inventory.agents.map((a) => ({ ...a, telemetry: a.kind === "copilot-studio" ? "import" : "full" })),
  found("copilot-studio:acme.crm.dynamics.com:hr", "copilot-studio", "HR policy helper", "maya.patel@acme.example", "acme.crm.dynamics.com", "config", 35,
    [{ points: 15, reason: "Anyone can talk to it without signing in" }, { points: 15, reason: "Can change data in Power Platform connectors" }, { points: 5, reason: "Reaches knowledge sources" }],
    { public: true, actions: 2, writes_to: ["Power Platform connectors"], data_classes: ["knowledge sources"], url: "https://copilotstudio.microsoft.com", source: "copilot-studio" }),
  found("salesforce:acme.my.salesforce.com:0Xx1", "salesforce", "Service Agent", "lee.chan@acme.example", "acme.my.salesforce.com", "config", 15,
    [{ points: 15, reason: "Reaches customer records" }], { platform_type: "ExternalCopilot", data_classes: ["customer records"], source: "salesforce" }),
  found("databricks:adb-1.azuredatabricks.net:e1", "databricks", "agents_main-sales-quote_bot", "ana.silva@acme.example", "adb-1.azuredatabricks.net", "logged", 10,
    [{ points: 10, reason: "Sends data to cloud models (openai)" }], { models: ["main.sales.quote_bot v3"], providers: ["openai"], source: "databricks" }),
  found("servicenow:acme.service-now.com:a1", "servicenow", "Password reset agent", "sam.rivera", "acme.service-now.com", "config", 30,
    [{ points: 15, reason: "Can change data in ServiceNow records" }, { points: 15, reason: "Reaches IT service records" }], { actions: 2, writes_to: ["ServiceNow records"], data_classes: ["IT service records"], source: "servicenow" }),
  found("bedrock:us-east-1:ABCDE12345", "bedrock", "claims-bot", "pat.okafor@acme.example", "us-east-1", "config", 25,
    [{ points: 15, reason: "Can change data in AWS Lambda action groups" }, { points: 10, reason: "Sends data to cloud models (bedrock)" }],
    { models: ["anthropic.claude-sonnet-4"], providers: ["bedrock"], actions: 1, writes_to: ["AWS Lambda action groups"], platform_type: "Bedrock Agent with guardrail", state: "prepared", source: "bedrock" }),
  found("vertex:acme-ai:us-central1:987", "vertex", "Travel planner", "dee.wong@acme.example", "acme-ai · us-central1", "config", 10,
    [{ points: 10, reason: "Sends data to cloud models (vertex)" }], { providers: ["vertex"], platform_type: "Agent Engine google-adk", source: "vertex" }),
  found("foundry:acme.services.ai.azure.com:sales:asst_1", "foundry", "Quote helper", "kim.lee@acme.example", "acme · sales", "config", 30,
    [{ points: 15, reason: "Can change data in openapi" }, { points: 15, reason: "Reaches knowledge sources" }],
    { models: ["gpt-4.1"], providers: ["azure-openai"], actions: 1, writes_to: ["openapi"], data_classes: ["knowledge sources"], platform_type: "prompt agent", source: "foundry" }),
  found("oracle:o1", "oracle", "Invoice matching agent", "fin.ops@acme.example", "Oracle Fusion", "import", 15,
    [{ points: 15, reason: "Reaches financial records" }], { data_classes: ["financial records"], source: "" }),
];
inventory.summary = { ...inventory.summary, total: inventory.summary.total + 8, by_kind: { ...inventory.summary.by_kind, salesforce: 1, databricks: 1, servicenow: 1, bedrock: 1, vertex: 1, oracle: 1, foundry: (inventory.summary.by_kind.foundry || 0) + 1, "copilot-studio": (inventory.summary.by_kind["copilot-studio"] || 0) + 1 } };
const agentSource = (id, name, platform, platform_name, agents, msg) => ({ id, name, platform, platform_name, config: {}, secret_hint: "…k2", enabled: true, agents, last_sync_at: iso(0.1), last_outcome: "ok", last_message: msg, created_by: "admin" });
const agentSources = {
  platforms: { "copilot-studio": "Microsoft Copilot Studio", salesforce: "Salesforce Agentforce", databricks: "Databricks Mosaic AI", servicenow: "ServiceNow AI agents", bedrock: "Amazon Bedrock", vertex: "Google Vertex AI", foundry: "Azure AI Foundry" },
  sources: [
    agentSource("copilot-studio", "Copilot Studio (Acme)", "copilot-studio", "Microsoft Copilot Studio", 1, "Found 1 agent: 0 new, 0 gone."),
    agentSource("salesforce", "Salesforce production", "salesforce", "Salesforce Agentforce", 1, "Found 1 agent: 0 new, 0 gone."),
    agentSource("databricks", "Databricks analytics", "databricks", "Databricks Mosaic AI", 1, "Found 1 agent: 1 new, 0 gone."),
    agentSource("servicenow", "ServiceNow", "servicenow", "ServiceNow AI agents", 1, "Found 1 agent: 0 new, 0 gone."),
    agentSource("bedrock", "AWS production", "bedrock", "Amazon Bedrock", 1, "Found 1 agent: 0 new, 0 gone."),
    agentSource("vertex", "Google Cloud (acme-ai)", "vertex", "Google Vertex AI", 1, "Found 1 agent: 1 new, 0 gone."),
    agentSource("foundry", "Foundry sales project", "foundry", "Azure AI Foundry", 1, "Found 1 agent: 0 new, 0 gone."),
  ],
};
const compliance = shift(complianceJson);

const res = (o) => ({ samples: 200, scored: 196, errors: 4, quality: 0.93, verdicts: { better_or_same: 150, acceptable: 32, worse: 14 }, avg_cost_current: 0.0124, avg_cost_candidate: 0.0019, cost_change: -0.85, p50_ms_current: 1800, p50_ms_candidate: 950, monthly_calls: 120000, projected_monthly_saving: 1260, recommendation: 'switch', calls_since_applied: 0, estimated_saved_since_applied: 0, ...o });
const savings = { tests: [{ id: 't1', name: 'Help desk on a local model', source_alias: 'agent-default', candidate_alias: 'agent-local', judge_alias: 'agent-reasoning', sample_rate: 0.05, max_samples: 200, workspaces: [], quality_bar: 0.85, status: 'done', message: '', last_run_at: iso(0.1), applied_at: null, applied_by: '', created_by: 'admin', created_at: iso(6), results: res() },
  { id: 't2', name: 'Sales drafts on Haiku', source_alias: 'sales-writer', candidate_alias: 'agent-fast', judge_alias: 'agent-reasoning', sample_rate: 0.1, max_samples: 300, workspaces: ['sales'], quality_bar: 0.9, status: 'running', message: '', last_run_at: iso(0.05), applied_at: null, applied_by: '', created_by: 'admin', created_at: iso(2), results: res({ samples: 90, scored: 88, quality: 0.88, recommendation: 'collecting', projected_monthly_saving: 540 }) }],
  aliases: [{ name: 'agent-default', location: 'cloud', providers: ['anthropic'], calls_30d: 120000, cost_30d: 1488 }, { name: 'agent-local', location: 'local', providers: [], calls_30d: 30000, cost_30d: 0 }, { name: 'agent-reasoning', location: 'cloud', providers: ['anthropic'], calls_30d: 9600, cost_30d: 2140 }], totals: { projected_monthly_saving: 1260, saved_since_applied: 2310, running: 1, applied: 2 } };

// AI operations: agent runs from traces, gateway calls, health targets (aiops/reliability.py)
const opsStats = (count, error_rate, p50_ms, p95_ms, cost_per_run_usd, extra = {}) => ({ count, errors: Math.round(count * error_rate), error_rate, p50_ms, p95_ms, cost_usd: +(count * cost_per_run_usd).toFixed(2), cost_per_run_usd, ...extra });
const opsAgents = [
  { agent: "IT helper", owner: "sam.rivera", traced: false, runs: null, base: [1900, 0.004, 1800, 5200, 0.012] },
  { agent: "Claims assistant", owner: "", traced: true, base: [640, 0.031, 9400, 24800, 0.083], tools: 3.4 },
  { agent: "HR policy bot", owner: "casey.okafor@acme.example", traced: true, base: [410, 0.007, 4100, 9800, 0.021], tools: 1.2 },
  { agent: "Pipeline bot", owner: "drew.kim", traced: false, runs: null, base: [880, 0.011, 2600, 7400, 0.019] },
  { agent: "Website chatbot", owner: "morgan.lee", traced: false, runs: null, base: [2400, 0.002, 1100, 3100, 0.004] },
];
function opsFor(hours) {
  const f = hours / 24;
  const agents = opsAgents.map((a) => {
    const [n, er, p50, p95, c] = a.base;
    const s = opsStats(Math.max(1, Math.round(n * f)), er, p50, p95, c, a.traced ? { model_calls: Math.round(n * f * 2.6), tool_calls: Math.round(n * f * a.tools), failed_calls: Math.round(n * f * 0.05) } : {});
    return { agent: a.agent, owner: a.owner, traced: a.traced, runs: a.traced ? s : null, calls: a.traced ? null : s };
  });
  const runs = agents.filter((a) => a.runs).map((a) => a.runs);
  const sum = (xs, k) => xs.reduce((t, x) => t + x[k], 0);
  const runCount = sum(runs, "count");
  const runErr = sum(runs, "errors");
  const calls = opsStats(Math.round(18400 * f), 0.009, 1500, 6900, 0.011);
  const byHour = Array.from({ length: hours }, (_, i) => {
    const h = new Date(Math.floor(now / 36e5) * 36e5 - (hours - 1 - i) * 36e5).toISOString().slice(0, 13) + ":00";
    const hr = new Date(h + ":00Z").getUTCHours();
    const load = 0.35 + 0.65 * Math.max(0, Math.sin(((hr - 7) / 12) * Math.PI));
    const c = Math.round((calls.count / hours) * load * 1.6);
    const r = Math.round((runCount / hours) * load * 1.6);
    const spike = i === hours - 5 ? 6 : 1;
    return { hour: h, calls: c, failed: Math.round(c * 0.008 * spike), runs: r, failed_runs: Math.round(r * 0.02 * spike) };
  });
  const aliases = [
    { alias: "agent-default", fallbacks: ["agent-local"], calls: opsStats(Math.round(11200 * f), 0.006, 1600, 6100, 0.012) },
    { alias: "agent-local", fallbacks: [], calls: opsStats(Math.round(4100 * f), 0.004, 900, 2800, 0.0006) },
    { alias: "agent-reasoning", fallbacks: [], calls: opsStats(Math.round(2300 * f), 0.028, 7800, 21400, 0.09) },
    { alias: "sales-writer", fallbacks: ["agent-default"], calls: opsStats(Math.round(800 * f), 0.003, 2100, 5400, 0.006) },
  ];
  const errs = ["Tool lookup_policy timed out after 30 s", "Model returned an empty answer after 3 retries", "Claims system returned 503", "Tool update_claim was refused: write access not granted"];
  const failed_runs = Array.from({ length: 6 }, (_, i) => ({
    trace_id: ["4bf92f3577b34da6a3ce929d0e0e4736", "0af7651916cd43dd8448eb211c80319c", "5b8efff798038103d269b633813fc60c", "d4cda95b652f4a1592b449d5929fda1b", "80f198ee56343ba864fe8b2a57d3eff7", "c1a2e37f9b5d4e60a8f3b7d2e91c0f45"][i],
    agent: i % 3 === 2 ? "HR policy bot" : "Claims assistant",
    at: new Date(now - (i * 2.3 + 0.4) * 36e5).toISOString(),
    duration_ms: [30420, 12800, 4100, 31050, 9800, 18200][i],
    error: errs[i % errs.length],
    model_calls: [3, 5, 2, 4, 2, 3][i],
    tool_calls: [2, 1, 1, 3, 0, 2][i],
    failed_calls: [1, 2, 1, 1, 1, 1][i],
  }));
  const targets = [
    { id: "claims-assistant-error-rate", name: "Claims assistant: error rate", scope: "agent", target: "Claims assistant", metric: "error_rate", threshold: 0.02, window_minutes: 60, min_volume: 20, enabled: true, owner: "claims-ops", state: "breached", state_since: new Date(now - 4.2 * 36e5).toISOString(), last_value: 0.031, checked_at: new Date(now - 2 * 6e4).toISOString() },
    { id: "agent-default-p95", name: "agent-default answers fast", scope: "alias", target: "agent-default", metric: "p95_ms", threshold: 8000, window_minutes: 60, min_volume: 20, enabled: true, owner: "platform", state: "ok", state_since: new Date(now - 3 * 864e5).toISOString(), last_value: 6100, checked_at: new Date(now - 2 * 6e4).toISOString() },
    { id: "hr-policy-bot-cost", name: "HR policy bot cost per run", scope: "agent", target: "HR policy bot", metric: "cost_per_run_usd", threshold: 0.05, window_minutes: 1440, min_volume: 20, enabled: true, owner: "casey.okafor@acme.example", state: "ok", state_since: new Date(now - 6 * 864e5).toISOString(), last_value: 0.021, checked_at: new Date(now - 2 * 6e4).toISOString() },
    { id: "everything-error-rate", name: "Everything: error rate", scope: "all", target: "", metric: "error_rate", threshold: 0.03, window_minutes: 15, min_volume: 50, enabled: true, owner: "platform", state: "ok", state_since: new Date(now - 2 * 864e5).toISOString(), last_value: 0.009, checked_at: new Date(now - 2 * 6e4).toISOString() },
  ];
  return {
    hours,
    totals: {
      runs: runCount ? { count: runCount, errors: runErr, error_rate: +(runErr / runCount).toFixed(4), p50_ms: null, p95_ms: 24800, cost_usd: sum(runs, "cost_usd"), cost_per_run_usd: +(sum(runs, "cost_usd") / runCount).toFixed(4) } : null,
      calls,
      agents: agents.length,
      traced_agents: runs.length,
      targets_breached: targets.filter((t) => t.state === "breached").length,
      aliases_without_fallback: aliases.filter((a) => !a.fallbacks.length).length,
    },
    by_hour: byHour,
    agents: agents.sort((a, b) => (b.runs || b.calls).count - (a.runs || a.calls).count),
    aliases,
    failed_runs: failed_runs.filter((r) => new Date(r.at).getTime() > now - hours * 36e5),
    targets,
    scopes: { all: "Everything", agent: "Agent", alias: "Model alias", key: "Gateway key", workspace: "Workspace" },
    metrics: { error_rate: "Error rate", p95_ms: "p95 latency", cost_per_run_usd: "Cost per run" },
  };
}

// Key governance (governance/keys.py)
const kf = (code, label, severity, detail) => ({ code, label, severity, detail });
const kg = (id, kind, name, owner, o = {}) => ({ id, record_id: id, kind, name, owner, workspace: o.workspace || "it", key_hint: kind === "agent" ? "" : `sk-…${id.slice(-3)}`, blocked: false, created_at: iso(o.age ?? 40), rotated_at: null, expires_at: o.expires == null ? null : iso(-o.expires), age_days: o.age ?? 40, last_used: o.last == null ? null : iso(o.last), calls_30d: o.calls ?? 0, agents_30d: o.agents ?? [], findings: o.findings ?? [] });
const keyGovernance = (() => {
  const keys = [
    kg("k-ci-runner", "service", "ci-runner", "platform-eng", { age: 61, last: 0.2, calls: 3120, expires: 120, blocked: true, findings: [kf("leaked", "Leaked", "critical", `Found in github.com/acme/payments-api .github/workflows/eval.yml on ${iso(1).slice(0, 10)}. Blocked. Rotate it to give the owner a new key.`)] }),
    kg("k-batch", "service", "batch-summariser", "data-eng", { age: 210, last: 0.1, calls: 18400, expires: 155, agents: ["Pipeline bot", "Invoice matcher", "Weekly digest"], findings: [kf("shared_by_agents", "Shared by agents", "high", "Used by 3 agents in 30 days (Pipeline bot, Invoice matcher, Weekly digest). Give each agent its own key, so each can be traced, limited and stopped on its own.")] }),
    kg("k-alex", "user", "alex-laptop", "alex.wong", { age: 35, last: 0.3, calls: 2210, expires: 55, agents: ["Meeting notes helper"], findings: [kf("person_key_in_agent", "A person's key in an agent", "high", "alex.wong's personal key is used by the agent Meeting notes helper. The agent acts as that person, and stops when they leave. Publish it with its own key.")] }),
    kg("k-marketing", "workspace", "marketing", "marketing", { workspace: "marketing", age: 120, last: 1, calls: 940, expires: 9, findings: [kf("expiring", "Expires soon", "medium", `Expires in 9 days, on ${iso(-9).slice(0, 10)}. Extend it: the owner keeps using the same key.`)] }),
    kg("k-legal", "workspace", "legal-research", "legal", { workspace: "legal", age: 365, last: 4, calls: 310, expires: -4, findings: [kf("frozen", "Frozen: expired", "high", "Frozen since it expired 4 days ago: calls are refused. Restart it by extending the expiry (the owner keeps the same key), change it, or revoke it.")] }),
    kg("k-website", "service", "website-chatbot", "morgan.lee", { age: 70, last: 0.05, calls: 24800 }),
    kg("k-poc", "user", "rag-poc", "jordan.kim", { age: 140, last: 92, calls: 0, expires: 225, findings: [kf("unused", "Unused", "low", "Last used 92 days ago. Revoke it if nobody needs it.")] }),
    kg("agent:it-helper", "agent", "IT helper", "sam.rivera", { age: 21, last: 0.02, calls: 1900 }),
    kg("agent:hr-policy", "agent", "HR policy bot", "casey.okafor", { age: 12, last: 0.1, calls: 410 }),
    kg("agent:pipeline", "agent", "Pipeline bot", "drew.kim", { age: 33, last: 0.04, calls: 880 }),
    kg("k-dana", "user", "default", "dana.lee", { age: 18, last: 0.4, calls: 640, expires: 72 }),
    kg("k-finance", "workspace", "finance", "finance", { workspace: "finance", age: 44, last: 0.2, calls: 3100, expires: 46 }),
  ];
  keys[0].blocked = true;
  const codes = ["leaked", "frozen", "expiring", "rotation_due", "no_expiry", "shared_by_agents", "person_key_in_agent", "shared_by_people", "unused"];
  const labels = { leaked: "Leaked", frozen: "Frozen: expired", expiring: "Expires soon", rotation_due: "Rotation overdue", no_expiry: "No expiry date", shared_by_agents: "Shared by agents", person_key_in_agent: "A person's key in an agent", shared_by_people: "Shared by people", unused: "Unused" };
  return {
    policy: { max_age_days: 0, warn_days: 14, idle_days: 60, require_expiry: false, max_expiry_days: 365, auto_block_leaked: true, scan_prompts: true },
    keys,
    leaks: [
      { id: 3, key_id: "k-ci-runner", key_name: "ci-runner (service: platform-eng)", found_in: "report", where: "github.com/acme/payments-api .github/workflows/eval.yml", reported_by: "GitHub secret scanning", action: "blocked", found_at: iso(1), resolved_at: null, resolved_by: "" },
      { id: 2, key_id: "k-sam", key_name: "default (user: sam.rivera)", found_in: "prompt", where: "r_8f2c41d09a", reported_by: "prompt scan", action: "blocked", found_at: iso(19), resolved_at: iso(18.9), resolved_by: "rotated or revoked" },
    ],
    totals: { keys: keys.length, clean: keys.filter((k) => !k.findings.length).length, needs_attention: keys.filter((k) => k.findings.length).length, by_finding: Object.fromEntries(codes.map((c) => [c, keys.filter((k) => k.findings.some((f) => f.code === c)).length])), agents_with_own_key: keys.filter((k) => k.kind === "agent").length, open_leaks: 1 },
    findings: labels,
  };
})();

// Ways to save (finops/suggestions.py): consistent with the ledger, savings and expenses above
const way = (id, kind, title, detail, monthly_saving_usd, spend_usd, confidence, page, action) => ({ id, kind, title, detail, monthly_saving_usd, spend_usd, confidence, page, action, dismissed: false });
const waysAll = [
  way("seats:cgpt:80:59", "idle_seats", "Drop 21 idle seats on ChatGPT Enterprise", "59 of 80 seats were used in the last 30 days. At $60.00 a seat, the unused ones cost $1,260 a month. Reassign them or reduce the plan at renewal.", 1260, null, "measured", "ledger", "Open the seat plan"),
  way("switch:t1", "switch_model", "Switch agent-default to agent-local", "The shadow test scored 93% quality against a bar of 85%, at $1.90 per thousand calls instead of $12.40. Switching keeps the old models as a fallback and can be undone.", 1260, null, "measured", "savings", "Review the test"),
  way("twice:chatgpt", "paid_twice", "Stop paying twice for ChatGPT", "3 people paid $240 for ChatGPT on cards or expenses in the last 30 days, while the company already pays for ChatGPT Enterprise. Give them a seat (there are 21 idle) and stop the claims.", 240, null, "measured", "usage", "See who pays"),
  way("repeat:agent-default", "repeated_calls", "Cache repeated calls to agent-default", "3,840 calls to agent-default in the last 30 days sent exactly the same messages as an earlier call, costing $47.62. Caching the answer in the app or agent that sends them saves the repeats. Search the prompt record in Legal discovery to see which apps send them.", 47.62, null, "estimated", "discovery", "Find the calls"),
  way("failed:batch-summariser", "failed_calls", "Fix failing calls from batch-summariser", "212 calls from batch-summariser failed in the last 30 days but were still billed, costing $31.80. Timeouts and retries that resend long prompts are the usual cause.", 31.8, null, "measured", "gateway", "Open the key"),
  way("test:agent-reasoning", "test_model", "Try a cheaper model for agent-reasoning", "agent-reasoning cost $2,140 over 9,600 calls in the last 30 days and no cheaper model has been tried on it. A shadow test replays a sample of its real calls on a cheaper or local model and shows the saving and the quality before anything changes.", null, 2140, "estimated", "savings", "Start a shadow test"),
];
const waysHidden = new Set();
function waysFor(all) {
  const items = waysAll.map((x) => ({ ...x, dismissed: waysHidden.has(x.id) }));
  const live = items.filter((x) => !x.dismissed);
  const sum = (xs) => +xs.reduce((a, x) => a + (x.monthly_saving_usd || 0), 0).toFixed(2);
  return {
    suggestions: (all ? items : live).sort((a, b) => a.dismissed - b.dismissed),
    totals: { monthly_saving_usd: sum(live), measured_usd: sum(live.filter((x) => x.confidence === "measured")), count: live.length, dismissed: items.length - live.length },
  };
}

const copilot = { settings: { alias: 'agent-local', connection_id: '' }, aliases: ['agent-default', 'agent-local'], servicenow: [{ id: 'servicenow', name: 'ServiceNow', ready: true }], suggestions: ['Why did spend change yesterday?', 'Which workspaces spent the most this month?', 'Are any models or connectors failing right now?', 'What did policies block this week?', 'Which agents are the riskiest, and who owns them?', 'Which keys are close to their budget?'], traces_url: '' };

const m = (id, source, served, status, o = {}) => ({ id, source, served_name: served, type: 'chat', status, status_detail: '', settings: {}, used_by: ['agent-local'], present_on_server: true, live: { size_bytes: 9e9, loaded: status === 'ready', memory_bytes: 1.1e10, gpu_memory_bytes: 1e10 }, ...o });
const models = { servers: [{ id: 'ollama', name: 'Ollama on the Spark', kind: 'ollama', url: 'http://ollama:11434', reachable: true, error: '', version: '0.9', models: [m('llama', 'llama4:scout', 'llama4', 'ready'), m('qwen', 'qwen3:32b', 'qwen3', 'ready'), m('embed', 'nomic-embed-text', 'nomic', 'ready', { type: 'embedding', used_by: ['embed-default'] })], untracked: [] }, { id: 'vllm', name: 'vLLM', kind: 'vllm-managed', url: '', reachable: true, error: '', version: '0.8', models: [m('gpt-oss', 'openai/gpt-oss-120b', 'gpt-oss', 'pulling', { status_detail: 'Downloading 41%' })], untracked: [] }], can_deploy_vllm: true };
const providers = { catalog: [], accounts: [{ id: 'anthropic', name: 'Anthropic', provider: 'anthropic', provider_name: 'Anthropic', config: {}, secrets: {}, last_test: { ok: true, at: iso(1), message: 'ok' }, models: [{ id: 'sonnet', model: 'claude-sonnet', type: 'chat', used_by: ['agent-default'], pricing: {} }], updated_at: iso(3), created_by: 'admin' }] };
const alias = (name, models, o = {}) => ({ name, type: 'chat', description: '', models: models.map((x, i) => ({ id: x, name: x, server: i ? 'cloud' : 'ollama', status: 'ready' })), fallbacks: [], live_deployments: models.length, ...o });
const gateway = { gateway: { reachable: true, error: '' }, aliases: [alias('agent-default', ['claude-sonnet'], { fallbacks: ['agent-local'] }), alias('agent-local', ['llama4']), alias('agent-reasoning', ['claude-opus']), alias('embed-default', ['nomic'], { type: 'embedding' })] };
const spend = Array.from({ length: 40 }, (_, i) => ({ at: iso(i / 48), alias: ['agent-default', 'agent-local', 'agent-reasoning'][i % 3], model: ['claude-sonnet', 'llama4', 'claude-opus'][i % 3], key_alias: ['help-desk', 'alex-laptop', 'pipeline-bot'][i % 3], tokens: 800 + i * 37, spend_usd: i % 3 === 1 ? 0 : 0.004 * (i + 1), status: i % 13 === 0 ? 'failure' : 'success', api_base: '' }));
const catalog = { components: ['Chat input', 'Chat output', 'Prompt', 'Agent', 'Posterra model', 'Posterra connector', 'Text splitter', 'Vector store', 'Python code', 'API request'].map((n, i) => ({ key: n, category: ['Inputs', 'Outputs', 'Prompts', 'Agents', 'Models', 'Tools', 'Data', 'Data', 'Code', 'Code'][i], name: n, description: `${n} component`, legacy: i === 9, posterra: i === 4 || i === 5, approved: i !== 8, visible: true })), templates: [{ key: 't1', name: 'Help desk triage', approved: true }, { key: 't2', name: 'Document Q&A', approved: true }], providers: ['Posterra'], in_sync: true, revision: 12 };
const conn = (id, name, type, status, o = {}) => ({ id, name, type, connector: type, icon: '', description: '', settings: {}, secrets: {}, secret_refs: {}, enabled: true, enabled_actions: ['find_users'], allow_write: false, workspaces: [], draft_access: 'read', rate_limit: 60, actions: [], status, status_detail: '', tested_at: iso(1), created_by: 'admin', updated_at: iso(2), mcp_url: '', calls_24h: 120, ...o });
const connections = [conn('entra-id', 'Entra ID', 'microsoft-graph', 'ok', { allow_write: true }), conn('servicenow', 'ServiceNow', 'servicenow', 'ok'), conn('workday', 'Workday', 'workday', 'ok'), conn('salesforce', 'Salesforce', 'salesforce', 'failed', { status_detail: '401 Unauthorized' })];
const connectorTypes = [{ type: 'microsoft-graph', name: 'Microsoft Entra ID', vendor: 'Microsoft', description: 'Users and groups', icon: '', settings: [], actions: [], dynamic: false, docs: '' }];
const calls = Array.from({ length: 30 }, (_, i) => ({ id: i, at: iso(i / 30), connection: ['entra-id', 'servicenow', 'workday'][i % 3], action: ['find_users', 'create_incident', 'get_worker'][i % 3], write: i % 3 === 1, via: ['flow', 'mcp', 'console'][i % 3], caller: 'sam', agent: 'IT helper', workspace: 'it', outcome: i % 9 === 0 ? 'failed' : i % 11 === 0 ? 'denied' : 'ok', status_code: 200, duration_ms: 120 + i * 9, error: '', trace_id: '' }));
const observability = { enabled: true, collector: { ok: true, message: 'Applied' }, applied_hash: 'abc', links: { grafana: '#', traces: '#' }, destinations: [{ id: 'd1', name: 'Datadog', type: 'datadog', type_name: 'Datadog', settings: {}, secrets_set: {}, signals: ['traces', 'metrics'], enabled: true, created_by: 'admin', updated_at: iso(3), last_test: { at: iso(1), ok: true, message: 'ok' }, stats: { sent: 182000, failed: 12, queue: 0 } }], catalog: [] };
const alerts = Array.from({ length: 8 }, (_, i) => ({ id: i, at: iso(i / 3), name: ['GatewayErrorRate', 'ModelServerDown', 'BudgetNearLimit'][i % 3], status: i < 2 ? 'firing' : 'resolved', severity: ['critical', 'warning', 'info'][i % 3], summary: 'Gateway error rate above 5% for 10 minutes', labels: {}, delivered: { pagerduty: 'ok' } }));
const users = { users: ['alex.morgan', 'sam.rivera', 'dana.lee', 'morgan.lee', 'casey.okafor'].map((u, i) => ({ id: u, username: u, email: `${u}@acme.example`, first_name: u.split('.')[0], last_name: u.split('.')[1], enabled: i !== 4, federated: i > 1, roles: i === 0 ? ['posterra-platform-admins'] : ['posterra-builders'], workspaces: ['it', 'sales'].slice(0, (i % 2) + 1) })), roles: [{ group: 'posterra-platform-admins', label: 'Platform admin' }, { group: 'posterra-builders', label: 'Builder' }, { group: 'posterra-compliance', label: 'Compliance officer' }], workspaces: ['it', 'sales', 'platform-eng'] };
const audit = Array.from({ length: 25 }, (_, i) => ({ id: i, at: iso(i / 6), actor: ['admin', 'sam.rivera', 'chart'][i % 3], action: ['policy.publish', 'key.create', 'model.deploy', 'inventory.kill', 'gateway.alias.update'][i % 5], target: ['block-secrets', 'help-desk', 'llama4', 'pipeline-bot', 'agent-default'][i % 5], outcome: i % 7 === 0 ? 'failed' : 'ok', detail: {} }));
const keys = { keys: ['help-desk', 'alex-laptop', 'pipeline-bot', 'website-chatbot'].map((k, i) => ({ id: k, kind: ['agent', 'user', 'service', 'workspace'][i], owner: 'sam', name: k, description: '', workspace: 'it', key_alias: k, key_hint: 'sk-…' + i, models: ['agent-default'], budget_usd: [100, 50, 200, 0][i], budget_duration: '30d', spend_usd: [72, 11.3, 188, 4][i], budget_resets_at: iso(-10), tpm_limit: 0, rpm_limit: 0, expires_at: null, status: 'active', revoke_at: null, replaced_by: '', rotated_from: '', created_by: 'admin', created_at: iso(40), can_revoke: true })).concat([{ id: 'legal-research', kind: 'workspace', owner: 'legal', name: 'legal-research', description: '', workspace: 'legal', key_alias: 'legal-research', key_hint: 'sk-…4', models: ['agent-default'], budget_usd: 40, budget_duration: '30d', spend_usd: 6.1, budget_resets_at: iso(-10), tpm_limit: 0, rpm_limit: 0, expires_at: iso(4), status: 'frozen', revoke_at: null, replaced_by: '', rotated_from: '', created_by: 'admin', created_at: iso(365), can_revoke: true }]), gateway_error: '' };
const teams = [{ workspace: 'it', team_id: 't', models: [], budget_usd: 500, budget_duration: '30d', tpm_limit: 0, rpm_limit: 0, spend_usd: 311, budget_resets_at: iso(-10), updated_by: 'admin' }];
const discovery = { records: 182340, purged: 1203, awaiting_topic_index: 12, oldest_record: iso(300), active_holds: 2, retention_days: 365, retention_next_run: { expired: 210, held: 12, to_purge: 198 }, topic_search: { alias: 'embed-default', engine: 'pgvector' }, roles: [], export_max_records: 50000 };


// ---------------------------------------------------------------- generated by period
const DAY = 864e5;
// Steady growth over the quarter, quieter weekends, a little noise.
function level(daysAgo, base, seed) {
  const d = new Date(now - daysAgo * DAY);
  const weekend = d.getUTCDay() === 0 || d.getUTCDay() === 6 ? 0.45 : 1;
  const growth = 1 - daysAgo / 180;
  const noise = 1 + 0.12 * Math.sin(daysAgo * 1.7 + seed) + 0.06 * Math.sin(daysAgo * 0.43 + seed * 2);
  return base * weekend * growth * noise;
}

function usageFor(days) {
  const daily = Array.from({ length: days }, (_, i) => {
    const ago = days - 1 - i;
    const lt = level(ago, 48e6, 1);
    const ot = level(ago, 24e6, 2) * (1 - ago / 400);
    return { day: day(ago), posterra_tokens: Math.round(lt), posterra_cost_usd: +(lt / 1e6 * 4.4).toFixed(2), outside_tokens: Math.round(ot), outside_cost_usd: +(ot / 1e6 * 5.1).toFixed(2) };
  });
  const sum = (k) => daily.reduce((a, d) => a + d[k], 0);
  const lt = sum("posterra_tokens"), lc = sum("posterra_cost_usd"), ot = sum("outside_tokens"), oc = sum("outside_cost_usd");
  const f = days / 30;
  const ex = expensesFor(days);
  return {
    ...usage,
    period: { days, from: day(days) },
    totals: {
      posterra: { requests: Math.round(lt / 2900), tokens: lt, cost_usd: +lc.toFixed(2) },
      outside: { requests: Math.round(ot / 3400), tokens: ot, cost_usd: +oc.toFixed(2) },
      expenses: { charges: ex.charges, cost_usd: ex.cost_usd },
      share_through_posterra: { by_cost: lc / (lc + oc + ex.cost_usd), by_tokens: lt / (lt + ot) },
    },
    expenses: ex,
    daily,
    by_source: usage.by_source.map((s) => ({ ...s, requests: Math.round(s.requests * f), tokens: Math.round(s.tokens * f), cost_usd: +(s.cost_usd * f).toFixed(2) })),
    by_provider: usage.by_provider.map((p) => ({ ...p, posterra_tokens: Math.round(p.posterra_tokens * f), posterra_cost_usd: +(p.posterra_cost_usd * f).toFixed(2), outside_tokens: Math.round(p.outside_tokens * f), outside_cost_usd: +(p.outside_cost_usd * f).toFixed(2) })),
    top_models: usage.top_models.map((m) => ({ ...m, tokens: Math.round(m.tokens * f), requests: Math.round(m.requests * f), cost_usd: +(m.cost_usd * f).toFixed(2) })),
  };
}

function ledgerFor(month) {
  const cur = new Date(now).toISOString().slice(0, 7);
  const [y, m] = month.split("-").map(Number);
  const [cy, cm] = cur.split("-").map(Number);
  const back = (cy - y) * 12 + (cm - m);
  if (back < 0) return { ...ledger, month, totals: Object.fromEntries(Object.entries(ledger.totals).map(([k, v]) => [k, typeof v === "number" && k !== "allocated_share" ? 0 : v])), by_cost_centre: [], lines: [], line_count: 0 };
  const f = Math.pow(0.88, back);
  const scale = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, typeof v === "number" && !/share|count|per_/.test(k) ? +(v * f).toFixed(2) : v]));
  return { ...ledger, month, totals: scale(ledger.totals), by_cost_centre: ledger.by_cost_centre.map(scale), lines: ledger.lines.map(scale) };
}

const policyIds = policies.policies.map((p) => [p.id, p.name, p.mode]);
const reasons = {
  "block-secrets": ["contains a secret (AWS_ACCESS_KEY)", "contains a secret (GITHUB_TOKEN)", "contains a password"],
  pii: ["personal data: EMAIL", "personal data: PHONE", "personal data: IBAN"],
};
const people = ["sam", "dana", "casey", "drew", "morgan", "priya", "lee"];
const spaces = ["it", "sales", "platform-eng", "finance", "hr"];
const decisions = Array.from({ length: 160 }, (_, i) => {
  const [id, , mode] = policyIds[i % policyIds.length];
  const redact = /pii|personal/.test(id);
  return {
    at: iso((i * 0.55) % 89 + ((i * 7) % 10) / 24),
    policy_id: id,
    mode,
    action: redact ? "redact" : "deny",
    reasons: [(reasons[id] ?? ["write action from an MCP client"])[i % 3] ?? "blocked by policy"],
    user: people[i % people.length],
    key: "",
    workspace: spaces[i % spaces.length],
    agent: i % 4 === 0 ? "IT helper" : "",
    model: "agent-default",
    point: id.includes("mcp") ? "connector" : "gateway",
    target: id.includes("mcp") ? "servicenow.create_incident" : "",
  };
}).sort((a, b) => b.at.localeCompare(a.at));
const policiesDemo = { ...policies, decisions };

const copilotAnswer = (question) => ({
  answer:
    "Spend through Posterra rose 18% on Tuesday, almost all of it in the sales workspace. The Sales drafts agent moved from agent-fast to agent-default on Monday afternoon, so the same 3,100 calls ran on a frontier model at about 6 times the price. Nothing else changed: other workspaces were flat and no new keys were issued.\n\nTo bring it back down, the shadow test Sales drafts on Haiku already shows 88% quality at a fifth of the cost. Switching would save about $540 a month.\n\n(In demo mode, Ask Posterra shows this one worked example, whatever you ask.)",
  steps: [
    { tool: "usage_by_day", args: { days: 14 }, summary: "Daily spend for the last two weeks" },
    { tool: "usage_by_workspace", args: { day: day(1) }, summary: "Spend by workspace on the day of the change" },
    { tool: "audit_log", args: { area: "gateway", days: 3 }, summary: "Gateway changes in the last three days" },
    { tool: "savings_tests", args: {}, summary: "Shadow tests that cover the agent" },
  ],
  incident: null,
  alias: "agent-default",
  trace_id: "",
  question,
});

const homeless = (path) => {
  if (path.startsWith("/api/policies/")) {
    const p = policies.policies.find((x) => x.id === path.split("/")[3]);
    return p ? { ...p, rego: (policies.templates.find((t) => t.name === p.name) ?? policies.templates[0])?.rego ?? "", draft_rego: "" } : null;
  }
  if (path.startsWith("/api/savings/tests/")) {
    const t = savings.tests.find((x) => x.id === path.split("/")[4]);
    return t ? { ...t, samples: [] } : null;
  }
  if (path.startsWith("/api/estate/apps/")) {
    const id = path.split("/")[4];
    const a = estate.apps.find((x) => x.id === id);
    if (!a) return null;
    if (path.endsWith("/steps")) return { onboard: false, steps: [] };
    return { ...a, users: people.slice(0, 5).map((u, i) => ({ user: `${u}@acme.example`, events: 40 - i * 6, last_seen: iso(i) })), history: [] };
  }
  if (path.startsWith("/api/health/services/")) return { events: [] };
  if (path.startsWith("/api/keys/") && path.endsWith("/activity")) return { events: [], calls: spend.slice(0, 10) };
  return undefined;
};

// My workspace for the builder and the employee the demo can be viewed as.
const personDays = (base, amp, seed) => Array.from({ length: 30 }, (_, i) => ({ day: day(29 - i), calls: Math.round(wave(i, base, amp, seed)), spend_usd: wave(i, base, amp, seed) / 40 }));
const redacted = { name: 'No personal data to cloud models', description: 'Removes names, ID numbers and contact details from prompts before they reach a cloud model.', mode: 'enforce', points: ['gateway'] };
const blockSecrets = myai.policies[0];
const myaiFor = {
  builder: { username: 'priya.shah', days: 30, usage: { calls: 186, spend_usd: 6.2, tokens: 610000, by_day: personDays(6, 3, 2), by_model: [{ alias: 'agent-default', provider: 'anthropic', calls: 140, spend_usd: 5.6 }, { alias: 'agent-fast', provider: '', calls: 46, spend_usd: 0.6 }], by_app: [{ name: 'Procurement FAQ', kind: 'agent', calls: 120, spend_usd: 3.9 }, { name: 'Supplier contract checker (Playground)', kind: 'agent', calls: 66, spend_usd: 2.3 }] },
    keys: [], policies: [blockSecrets, redacted],
    decisions: [{ at: iso(2), policy: redacted.name, mode: 'enforce', action: 'redact', reasons: ['A supplier contact’s phone number was removed from the prompt'], model: 'agent-default', target: '' }],
    apps: [{ name: 'ChatGPT', status: 'sanctioned', label: 'Approved', last_seen: iso(2), note: 'Use the company workspace only.' }], record: { enabled: true, retention_days: 365 } },
  employee: { username: 'casey.okafor', days: 30, usage: { calls: 238, spend_usd: 9.8, tokens: 720000, by_day: personDays(8, 4, 3), by_model: [{ alias: 'agent-default', provider: 'anthropic', calls: 238, spend_usd: 9.8 }], by_app: [{ name: 'HR policy bot', kind: 'agent', calls: 171, spend_usd: 7.1 }, { name: 'IT helper', kind: 'agent', calls: 67, spend_usd: 2.7 }] },
    keys: [], policies: [blockSecrets, redacted],
    decisions: [{ at: iso(4), policy: redacted.name, mode: 'enforce', action: 'redact', reasons: ['An employee ID number was removed from the prompt'], model: 'agent-default', target: '' }],
    apps: [{ name: 'ChatGPT', status: 'sanctioned', label: 'Approved', last_seen: iso(1), note: 'Use the company workspace only.' }, { name: 'Otter.ai', status: 'blocked', label: 'Blocked', last_seen: iso(9), note: 'Meeting recordings stay in Teams. Use Teams transcription instead.' }], record: { enabled: true, retention_days: 365 } },
};

/** The sample organisation's name. */
export const DEMO_NAME = "Acme";

// The response for a GET in demo mode, or undefined when the demo has none.
// Two agents waiting for a reviewer, and the last few decisions.
const ago = (h) => new Date(now - h * 3600e3).toISOString();
const wouldGet = { models: ["agent-default", "agent-fast", "embed-default"], budget_usd: 50, budget_duration: "30d" };
const reviewsDemo = {
  required: true,
  can_change: true,
  me: "posterra-admin",
  pending: [
    {
      flow_id: "demo-review-1", name: "Supplier contract checker", owner: "priya.shah", workspace: "procurement", status: "pending",
      requested_at: ago(3), reviewed_by: "", reviewed_at: null, review_note: "",
      description: "Reads a supplier contract and flags clauses that differ from our standard terms: liability caps, auto-renewal, data processing and payment terms.",
      components: ["Chat Input", "Chat Output", "Posterra Model", "Read File", "Split Text", "Prompt Template"], component_count: 7, would_get: wouldGet,
    },
    {
      flow_id: "demo-review-2", name: "New starter buddy", owner: "sam.rivera", workspace: "it", status: "pending",
      requested_at: ago(26), reviewed_by: "", reviewed_at: null, review_note: "",
      description: "Answers new starters' questions about laptops, accounts and first-week setup, and opens a ServiceNow ticket when it can't help.",
      components: ["Agent", "Chat Input", "Chat Output", "Posterra Model", "Posterra Connector: ServiceNow", "Posterra Knowledge"], component_count: 6, would_get: wouldGet,
    },
  ],
  decided: [
    { flow_id: "demo-review-3", name: "Invoice coder", owner: "drew.kim", workspace: "finance", status: "published", requested_at: ago(98), reviewed_by: "alex.morgan", reviewed_at: ago(95), review_note: "Approved for the finance workspace only.", description: "", components: [], component_count: 0, would_get: wouldGet },
    { flow_id: "demo-review-4", name: "Candidate screener", owner: "jo.lee", workspace: "people", status: "rejected", requested_at: ago(140), reviewed_by: "alex.morgan", reviewed_at: ago(120), review_note: "Screening candidates is high risk under the EU AI Act. Let's talk to Legal first.", description: "", components: [], component_count: 0, would_get: wouldGet },
  ],
};

// Value: use cases over the demo ledger (scaled with it for earlier months)
const useCaseDefs = [
  { id: "support-deflection", name: "IT support deflection", owner: "sam.rivera", outcome_name: "resolved ticket", measure: "manual", value: 0, minutes: 14, hourly: 55, cost: 3200, outcomes: 2140,
    rules: [{ match: "agent", pattern: "IT helper" }, { match: "workspace", pattern: "it" }] },
  { id: "sales-proposals", name: "Sales proposals", owner: "vp-sales", outcome_name: "drafted proposal", measure: "manual", value: 0, minutes: 90, hourly: 85, cost: 5100, outcomes: 410,
    rules: [{ match: "workspace", pattern: "sales-*" }, { match: "seat_plan", pattern: "ChatGPT Enterprise" }] },
  { id: "coding-assistants", name: "Coding assistants", owner: "eng-director", outcome_name: "merged pull request", measure: "manual", value: 0, minutes: 25, hourly: 95, cost: 6900, outcomes: 1850,
    rules: [{ match: "workspace", pattern: "engineering" }, { match: "expense_vendor", pattern: "Cursor" }, { match: "outside_source", pattern: "Kong*" }] },
  { id: "contract-summaries", name: "Contract summaries", owner: "legal-ops", outcome_name: "summary", measure: "requests", value: 0, minutes: 6, hourly: 120, cost: 1400, outcomes: 3800,
    rules: [{ match: "workspace", pattern: "legal" }] },
  { id: "marketing-content", name: "Marketing content", owner: "cmo", outcome_name: "published piece", measure: "manual", value: 40, minutes: 120, hourly: 70, cost: 1650, outcomes: 0,
    rules: [{ match: "workspace", pattern: "marketing" }] },
];
function valueFor(month) {
  const l = ledgerFor(month);
  const f = ledger.totals.total_usd ? l.totals.total_usd / ledger.totals.total_usd : 0;
  const cases = useCaseDefs.map((c) => {
    const cost = +(c.cost * f).toFixed(2);
    const n = Math.round(c.outcomes * f);
    const per = c.value + (c.minutes / 60) * c.hourly;
    const value = +(n * per).toFixed(2);
    return { id: c.id, name: c.name, description: "", owner: c.owner, outcome_name: c.outcome_name, measure: c.measure, value_per_outcome_usd: c.value, minutes_saved_per_outcome: c.minutes,
      hourly_cost_usd: c.hourly, rules: c.rules, cost_usd: cost, cost_by_category: {}, outcomes: n, cost_per_outcome_usd: n ? +(cost / n).toFixed(4) : null, value_usd: value,
      hours_saved: +((n * c.minutes) / 60).toFixed(1), roi: n && cost ? +((value - cost) / cost).toFixed(4) : null, has_value: per > 0 };
  });
  const assigned = cases.reduce((a, c) => a + c.cost_usd, 0);
  const measured = cases.filter((c) => c.outcomes).reduce((a, c) => a + c.cost_usd, 0);
  const value = cases.reduce((a, c) => a + c.value_usd, 0);
  const total = l.totals.total_usd;
  return { month, period: l.period, use_cases: cases,
    totals: { ai_cost_usd: total, assigned_usd: +assigned.toFixed(2), unassigned_usd: +(total - assigned).toFixed(2), assigned_share: total ? +(assigned / total).toFixed(4) : null,
      value_usd: +value.toFixed(2), hours_saved: +cases.reduce((a, c) => a + c.hours_saved, 0).toFixed(1), roi: measured ? +((value - measured) / measured).toFixed(4) : null, measured_cost_usd: +measured.toFixed(2) },
    unassigned_top: total > assigned ? [{ match: "workspace", value: "hr", cost_usd: +((total - assigned) * 0.6).toFixed(2) }, { match: "user", value: "zed", cost_usd: +((total - assigned) * 0.25).toFixed(2) }] : [],
    matches: ledger.matches, measures: { manual: "Recorded or posted counts", requests: "Model calls" } };
}
const valueOutcomes = { outcomes: [
  { id: 3, use_case_id: "support-deflection", day: iso(1).slice(0, 10), count: 74, note: "ServiceNow flow: resolved by IT helper", created_by: "servicenow-flow" },
  { id: 2, use_case_id: "support-deflection", day: iso(2).slice(0, 10), count: 81, note: "ServiceNow flow: resolved by IT helper", created_by: "servicenow-flow" },
  { id: 1, use_case_id: "sales-proposals", day: iso(3).slice(0, 10), count: 18, note: "From the CRM weekly report", created_by: "alex.morgan" },
] };

// Budgets: forecasts from the demo ledger, as if part of the month has passed
function finopsFor(month) {
  const l = ledgerFor(month);
  const d = new Date(now);
  const cur = d.toISOString().slice(0, 7) === month;
  const days = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0)).getUTCDate();
  const elapsed = cur ? Math.max(0.1, (d.getUTCDate() - 0.5) / days) : 1;
  const so = (full, fixed = 0) => +(fixed + (full - fixed) * elapsed).toFixed(2);
  const cc = (id) => l.by_cost_centre.find((c) => c.id === id) || { total_usd: 0, seats: 0 };
  const budget = (id, name, scope, target, target_name, monthly, full, fixed = 0, owner = "") => {
    const spent = so(full, fixed);
    const fc = +full.toFixed(2);
    const used = spent / monthly;
    const status = used >= 1 ? "over" : fc > monthly ? "will_exceed" : used >= 0.8 ? "near" : "ok";
    return { id, name, scope, target, target_name, monthly_usd: monthly, thresholds: [0.8, 1], alert_on_forecast: true, owner, spent_usd: spent, forecast_usd: fc,
      used: +used.toFixed(4), forecast_share: +(fc / monthly).toFixed(4), status, alerted: status === "will_exceed" ? ["forecast"] : [] };
  };
  const budgets = [
    budget("all-ai-spend", "All AI spend", "total", "", "All AI spend", 24000, l.totals.total_usd, l.totals.seats_usd, "cfo"),
    budget("coding-assistants", "Coding assistants", "use_case", "coding-assistants", "Coding assistants", 6500, 6900 * (l.totals.total_usd / ledger.totals.total_usd), 0, "eng-director"),
    budget("cursor", "Cursor on cards", "expense_vendor", "Cursor", "AI vendor on cards and expenses: Cursor", 1500, 1240 * (l.totals.total_usd / ledger.totals.total_usd), 0, "eng-director"),
    budget("engineering", "Engineering", "cost_centre", "cc-200", "Engineering", 11500, cc("cc-200").total_usd, cc("cc-200").seats, "eng-director"),
    budget("sales", "Sales", "cost_centre", "cc-100", "Sales", 9000, cc("cc-100").total_usd, cc("cc-100").seats, "vp-sales"),
  ];
  const day = (n) => new Date(now - n * 864e5).toISOString().slice(0, 10);
  return {
    month,
    forecast: { month_to_date_usd: so(l.totals.total_usd, l.totals.seats_usd), forecast_usd: l.totals.total_usd, elapsed: +elapsed.toFixed(4), days_left: cur ? days - d.getUTCDate() : 0 },
    by_category: Object.fromEntries(["gateway", "gpu", "outside", "seats", "expenses"].map((k) => [k, so(l.totals[`${k}_usd`] || 0, k === "seats" ? l.totals.seats_usd : 0)])),
    budgets,
    totals: { budgeted_usd: budgets.filter((b) => b.scope !== "total").reduce((a, b) => a + b.monthly_usd, 0), at_risk: budgets.filter((b) => b.status === "over" || b.status === "will_exceed").length },
    anomalies: cur ? [
      { day: day(1), match: "key", match_name: "Gateway key", value: "key_marketing_ops", spent_usd: 412.5, usual_usd: 61.2, times: 6.7 },
      { day: day(3), match: "expense_vendor", match_name: "AI vendor on cards and expenses", value: "Midjourney", spent_usd: 240, usual_usd: 8, times: 30 },
    ] : [],
    scopes: { total: "All AI spend", cost_centre: "Cost centre", use_case: "Use case", ...ledger.matches },
    min_anomaly_usd: 25,
  };
}

/** The demo data's answer to a GET, or undefined when the demo has none. */
export function demoGet(url: string) {
  const u = new URL(url, "http://demo");
  const p = u.pathname;
  const days = Number(u.searchParams.get("days")) || 30;
  const skillFiles = p.match(/^\/api\/skills\/([a-z0-9-]+)\/versions\/(\d+)$/);
  if (skillFiles) return skillVersionDemo(skillFiles[1], Number(skillFiles[2]));
  switch (p) {
    case "/api/inventory/studio%3Af-it/workflow":
      return {
        nodes: [
          { id: "request", label: "Support request", kind: "step", alias: "" },
          { id: "model", label: "Posterra Model", kind: "model_binding", alias: "agent-default" },
          { id: "tool", label: "Look up directory", kind: "step", alias: "" },
          { id: "agent", label: "Triage request", kind: "model", alias: "agent-default" },
          { id: "answer", label: "Return answer", kind: "step", alias: "" },
        ],
        edges: [
          { source: "request", target: "agent", label: "" },
          { source: "model", target: "agent", label: "Model input" },
          { source: "tool", target: "agent", label: "Tool input" },
          { source: "agent", target: "answer", label: "" },
        ],
      };
    case "/api/usage":
      return usageFor(Math.min(365, Math.max(1, days)));
    case "/api/ledger":
      return ledgerFor(u.searchParams.get("month") || new Date(now).toISOString().slice(0, 7));
    case "/api/finops":
      return finopsFor(u.searchParams.get("month") || new Date(now).toISOString().slice(0, 7));
    case "/api/value":
      return valueFor(u.searchParams.get("month") || new Date(now).toISOString().slice(0, 7));
    case "/api/key-governance":
      return keyGovernance;
    case "/api/aiops":
      return opsFor(Math.min(168, Math.max(1, Number(u.searchParams.get("hours")) || 24)));
    case "/api/finops/suggestions":
      return waysFor(u.searchParams.get("include_dismissed") === "true");
    case "/api/value/outcomes":
      return { outcomes: valueOutcomes.outcomes.filter((o) => !u.searchParams.get("use_case_id") || o.use_case_id === u.searchParams.get("use_case_id")) };
    case "/api/policies":
      return policiesDemo;
    case "/api/agents":
      if (u.searchParams.get("mine") === "true") return demoRole() === "builder" ? builderPublications : [reviewsDemo.pending[0]];
      break;
    case "/api/my-ai":
      return demoRole() === "admin" ? myai : myaiFor[demoRole()];
    case "/api/inventory/mine":
      return myAgents();
    case "/api/my-ai/coding-tools":
      return codingToolsFor(demoRole());
  }
  const table = {
    "/api/health": health, "/api/estate": estate, "/api/inventory": inventory, "/api/inventory/sources": agentSources, "/api/savings": savings,
    "/api/compliance": compliance, "/api/copilot": copilot, "/api/models": models, "/api/providers": providers, "/api/gateway": gateway,
    "/api/gateway/spend": spend, "/api/studio/catalog": catalog, "/api/connections": connections, "/api/connectors": connectorTypes,
    "/api/connector-calls": calls, "/api/identity/entra": { configured: true, alias: "entra", enabled: true, display_name: "Acme", redirect_uri: "" },
    "/api/observability": observability, "/api/observability/alerts": alerts, "/api/observability/alerts/firing": alerts.filter((a) => a.status === 'firing'), "/api/users": users, "/api/audit": audit, "/api/keys": keys,
    "/api/keys/teams": teams, "/api/keys/pricing": { local_price_per_mtok: 0.5, default: 0.5 }, "/api/discovery/overview": discovery,
    "/api/discovery/facets": { users: people, keys: [], workspaces: spaces, models: ["agent-default"], agents: ["IT helper"] },
    "/api/discovery/holds": [], "/api/discovery/exports": [], "/api/discovery/audit": [], "/api/usage/sources": usage.sources, "/api/workspaces": spaces,
    "/api/agents/reviews": reviewsDemo,
    "/api/setup/recommended": recommendedDemo,
    "/api/key-requests": keyRequestsDemo,
    "/api/ide/settings": ideSettingsDemo(),
    "/api/skills": skillsDemo(),
    "/api/skills/reviews/queue": skillReviewsDemo(),
  };
  if (p in table) return table[p];
  const detail = homeless(p);
  return detail === null ? undefined : detail;
}

// The recommended setup, as the sample organisation has it: secrets watched and
// approvals on, with the budget per person still to do.
const recommendedDemo = {
  audience: "a company of 50 to 500 people",
  done: 2,
  of: 3,
  items: [
    { id: "secrets", title: "Block secrets, in monitor mode", state: "done", page: "policies", now: "On, in monitor mode (Block secrets).",
      what: "Watches every model call, connector action and coding-agent action for API keys, tokens, private keys and passwords, and logs what it would have blocked. Nothing is blocked until you switch it to enforce on the Policies page." },
    { id: "approval", title: "Approval before publishing", state: "done", page: "approvals", now: "On.",
      what: "A reviewer approves each agent before it's first published. Admins can still publish directly." },
    { id: "budget", title: "A budget per person", state: "todo", page: "gateway", now: "", budget_usd: 50, budget_duration: "30d",
      what: "Each person's key for coding tools starts with a spending limit that resets every period. Keys people already have keep theirs; change one under Gateway, Keys and budgets." },
    { id: "break-glass", title: "An emergency-stop break-glass key", state: "later", now: "Comes with the emergency stop.",
      what: "A named key that keeps working during an emergency stop, for the people who fix things." },
    { id: "backups", title: "A backup schedule", state: "later", now: "Comes with proven backups in 0.9.",
      what: "Encrypted backups every night, with a weekly test restore that proves they work." },
  ],
};

// Coding tools for whoever the demo shows: Alex has a key, Priya has none yet,
// and Casey's request is waiting for its ServiceNow approval.
function codingToolsFor(role) {
  const base = {
    gateway_url: "https://gateway.acme.example", openai_base_url: "https://gateway.acme.example/v1", mcp_url: "https://connectors.acme.example/mcp",
    models: ["agent-default", "agent-reasoning"], chat_models: ["agent-default", "agent-reasoning"],
    offered_models: ["agent-default", "agent-fast", "agent-reasoning", "agent-frontier", "embed-default"],
    itsm: { kind: "catalog", name: "ServiceNow" },
    auto: { group: "", budget_usd: 25, budget_duration: "30d" },
    request: null,
    key: null,
  };
  // The demo builder is in engineering, which an admin chose for automatic approval.
  if (role === "builder") return { ...base, models: [], chat_models: [], auto: { ...base.auto, group: "engineering" } };
  if (role === "employee") return { ...base, models: [], chat_models: [], request: keyRequestsDemo.pending[1] };
  return {
    ...base,
    key: { hint: "sk-…9f2c", status: "active", models: ["agent-default", "agent-reasoning"], created_at: ago(240), expires_at: new Date(now + 80 * 864e5).toISOString(), budget_usd: 50, budget_duration: "30d", spend_usd: 18.42, checked_at: ago(0.2), budget_resets_at: new Date(now + 12 * 864e5).toISOString(), spent_30d_usd: 18.42 },
  };
}

// Agents the person owns, and the builder's drafts on their way to publishing.
function myAgents() {
  const role = demoRole();
  if (role === "employee") return inventory.agents.filter((agent) => agent.owner.startsWith("casey.okafor"));
  const live = inventory.agents.filter((agent) => agent.kind === "studio" && agent.state === "active").slice(0, 1);
  if (role === "admin") return live;
  return live.map((agent) => ({ ...agent, id: "studio:procurement-faq", name: "Procurement FAQ", owner: "priya.shah", workspace: "procurement", attestation_overdue: false }));
}
const builderPublications = [
  reviewsDemo.pending[0],
  { ...reviewsDemo.pending[0], flow_id: "demo-review-5", name: "Purchase order lookup", status: "approved", requested_at: ago(30), reviewed_by: "alex.morgan", reviewed_at: ago(6),
    review_note: "Approved for the procurement workspace. Keep it on agent-default with the $50 monthly budget.",
    description: "Finds a purchase order by number or supplier and says where it is in approval." },
  { ...reviewsDemo.pending[0], flow_id: "demo-review-6", name: "Supplier onboarding helper", status: "rejected", requested_at: ago(75), reviewed_by: "alex.morgan", reviewed_at: ago(52),
    review_note: "It writes to the supplier master in ServiceNow. Make that step ask the user first, then send it again.",
    description: "Collects a new supplier's details and creates the record in ServiceNow." },
];

const keyRequest = (id: string, who: string, name: string, tool: string, purpose: string, models: string[], budget: number, ticket: string, approval: string, hours: number) => ({
  id, status: "pending", tool, purpose, models, budget_usd: budget, ticket, ticket_kind: "catalog",
  ticket_link: "https://acme.service-now.com/nav_to.do?uri=sc_req_item.do", ticket_approval: approval, decided_by: "", auto_group: "", decided_at: null, note: "",
  collect_by: null, collected_at: null, created_at: ago(hours), requester: who, requester_name: name, requester_email: `${who}@acme.example`,
  ticket_state: approval === "approved" ? "2" : "1", ticket_error: "", key_id: "", waiting_on_itsm: approval !== "approved", can_approve: approval === "approved", can_override: approval !== "approved", current_key: null,
});
const keyRequestsDemo = {
  pending: [
    keyRequest("kr1", "sam.rivera", "Sam Rivera", "Cline", "Automating service desk scripts and writing runbooks for the new VPN client.", ["agent-default", "agent-reasoning"], 40, "RITM0010042", "approved", 5),
    keyRequest("kr2", "casey.okafor", "Casey Okafor", "Claude Code", "Building the onboarding checklist agent and its tests.", ["agent-default"], 25, "RITM0010043", "requested", 1),
  ],
  recent: [
    { ...keyRequest("kr0", "riley.novak", "Riley Novak", "Cursor", "Sales dashboards in Python.", ["agent-default"], 20, "RITM0010039", "approved", 50), status: "collected", decided_by: "jordan.patel", decided_at: ago(47), can_approve: false, can_override: false, waiting_on_itsm: false },
    { ...keyRequest("kr0b", "morgan.lee", "Morgan Lee", "Posterra Code", "Fixing flaky tests in the billing service.", ["agent-default"], 0, "RITM0010041", "requested", 20), status: "collected", decided_by: "posterra", auto_group: "engineering", decided_at: ago(20), note: "Approved automatically for members of engineering.", can_approve: false, can_override: false, waiting_on_itsm: false },
  ],
  itsm: { connection: "servicenow", connection_id: "servicenow", connection_name: "ServiceNow", catalog_item: "posterra-ai-key", wait_for_approval: true, kind: "catalog", problem: "", connections: [{ id: "servicenow", name: "ServiceNow", enabled: true }] },
  offered_models: ["agent-default", "agent-fast", "agent-reasoning", "agent-frontier", "embed-default"],
  auto: { groups: ["engineering"], groups_seen: ["engineering", "workspaces/payments", "workspaces/support"] },
  defaults: { budget_usd: 25, budget_duration: "30d", days: 90, collect_days: 7 },
};

// Ask Posterra answers one worked example in demo mode.
export function demoPost(url: string, body: unknown) {
  const p = new URL(url, "http://demo").pathname;
  if (p === "/api/copilot/ask") return copilotAnswer((body as { question?: string })?.question ?? "");
  const dismiss = p.match(/^\/api\/finops\/suggestions\/(.+)\/dismiss$/);
  if (dismiss) {
    const id = decodeURIComponent(dismiss[1]);
    const hide = (body as { dismissed?: boolean })?.dismissed !== false;
    if (hide) waysHidden.add(id);
    else waysHidden.delete(id);
    return { id, dismissed: hide };
  }
  return undefined;
}

// Coding agents page: what admins see at /api/ide/settings.
const ideCheck = (ok: boolean, hours: number, ms: number, steps: [string, boolean, string][]) => ({
  ok, at: ago(hours), latency_ms: ms, steps: steps.map(([name, passed, detail]) => ({ name, ok: passed, detail })),
});
function ideSettingsDemo() {
  const caps = (context_window: number | null, max_output_tokens: number | null, tool_calling: boolean | null, vision: boolean | null, reasoning: boolean | null, input: number | null, output: number | null) =>
    ({ context_window, max_output_tokens, tool_calling, vision, reasoning, input_cost_per_mtok: input, output_cost_per_mtok: output });
  const passed: [string, boolean, string][] = [["tool call", true, "Called get_time with valid arguments."], ["tool result", true, "Used the tool's result in its answer."]];
  return {
    settings: {
      rules: "- Never commit secrets, keys or .env files.\n- Install packages from the internal registry (npm.acme.example), not public mirrors.\n- Ask before running database migrations or changing CI pipelines.\n- Customer data stays out of prompts: use the anonymised fixtures in /testdata.",
      defaults: { plan: "agent-reasoning", act: "", fast: "" },
      fail: "open",
      levels: { default: "guided", groups: { "platform-team": "expert", payments: "standard" } },
      skill_sources: { built_in: true, repository: true, user: false },
    },
    automatic: { plan: "agent-reasoning", act: "agent-default", fast: "agent-fast" },
    gateway_url: "https://gateway.acme.example",
    config_url: "https://gateway.acme.example/api/ide/config",
    policies: [{ id: "ide-risky", name: "Coding agents: no risky commands", mode: "monitor" }],
    aliases: [
      { alias: "agent-default", description: "General chat and coding", capabilities: caps(200000, 64000, true, true, true, 3, 15), set: {}, agent_check: ideCheck(true, 26, 3400, passed) },
      { alias: "agent-fast", description: "Small, quick jobs", capabilities: caps(200000, 8192, true, false, false, 0.8, 4), set: {}, agent_check: null },
      {
        alias: "agent-local", description: "On our own servers", capabilities: caps(131072, 32768, false, false, true, 0, 0), set: { input_cost_per_mtok: 0, output_cost_per_mtok: 0 },
        agent_check: ideCheck(false, 50, 9100, [["tool call", true, "Called get_time with valid arguments."], ["tool result", false, "Didn't use the tool's result: I don't have access to real-time data, so I can't tell you the current time."]]),
      },
      { alias: "agent-reasoning", description: "Hard problems and planning", capabilities: caps(200000, 64000, true, true, true, 15, 75), set: {}, agent_check: ideCheck(true, 26, 7800, passed) },
    ],
    known_groups: ["data-analysts", "payments", "platform-team", "support", "workspaces/default"],
    skills_live: 3,
    clients: [
      { agent: "ide:k-dana", user: "dana", client: "posterra-vscode", version: "0.1.0", first_seen: ago(24 * 129), last_seen: ago(0.3), checks: 1412, denied: 3 },
      { agent: "ide:k-dana", user: "dana", client: "claude-code-hook", version: "0.1.0", first_seen: ago(24 * 60), last_seen: ago(5), checks: 386, denied: 1 },
    ],
  };
}

// Skills page and Approvals: the organisation's skill library.
const skillMd = (name: string, description: string, steps: string) => `---\nname: ${name}\ndescription: ${description}\n---\n\n${steps}\n`;
const SKILL_SOURCES = {
  "query-sales-warehouse": {
    md: skillMd("query-sales-warehouse", "Answer a question about sales from the warehouse with one read-only query. Use when someone asks for sales numbers.", "1. Ask which numbers they need and for which period.\n2. Write one read-only SQL query with the warehouse tool. Never write to the warehouse.\n3. Explain the answer in plain words, with the query you ran."),
    yml: "title: Query the sales warehouse\nicon: search\nlevel: guided\nread_only: true\ntools: [warehouse.query]\nask:\n  - id: question\n    question: What do you want to know?\n",
  },
  "draft-jira-ticket": {
    md: skillMd("draft-jira-ticket", "Draft a Jira ticket from the code you're looking at. Use when you find a bug or a follow-up.", "1. Read the code the developer points at.\n2. Draft a title, the steps to reproduce and what should happen.\n3. Show the draft. Create it with jira.create_issue only after the developer agrees."),
    yml: "title: Draft a Jira ticket\nicon: plus\nlevel: standard\ntools: [jira.search, jira.create_issue]\n",
  },
  "payments-release-check": {
    md: skillMd("payments-release-check", "Check a payments-service change against the release checklist. Use before asking for review.", "1. Read the uncommitted changes.\n2. Check each item on the payments release checklist in docs/release.md.\n3. List what's missing, with the file and line."),
    yml: "title: Payments release check\nicon: eye\nlevel: guided\nread_only: true\nattach: [git-diff]\n",
  },
};
const skillVersion = (name: string, version: number, title: string, description: string, o: Record<string, unknown> = {}) => ({
  version, title, description, level: "guided", read_only: false, tools: [], settings: {}, groups: [],
  files: [{ path: "SKILL.md", size: 512 }, { path: "posterra.yaml", size: 140 }], sha256: `${name}-${version}`.padEnd(64, "0"), size: 652,
  change_note: "", status: "approved", submitted_by: "jordan.patel", submitted_at: ago(24 * 9), reviewed_by: "rita.mendes", reviewed_at: ago(24 * 8), review_note: "", ...o,
});
function skillsDemo() {
  const sales = skillVersion("query-sales-warehouse", 2, "Query the sales warehouse", "Answer a question about sales from the warehouse with one read-only query.", {
    read_only: true, tools: ["warehouse.query"], groups: ["data-analysts", "payments"], change_note: "Asks for the period first", submitted_at: ago(24 * 3), reviewed_at: ago(24 * 2), review_note: "Good: read-only and asks first.",
  });
  const jira = skillVersion("draft-jira-ticket", 1, "Draft a Jira ticket", "Draft a Jira ticket from the code you're looking at.", { level: "standard", tools: ["jira.search", "jira.create_issue"] });
  const release = skillVersion("payments-release-check", 1, "Payments release check", "Check a payments-service change against the release checklist.", { read_only: true, groups: ["payments"], submitted_by: "sam.rivera", reviewed_by: "jordan.patel" });
  return {
    me: "alex.morgan", is_admin: true, can_review: true,
    skills: [
      { name: "draft-jira-ticket", owner: "jordan.patel", retired: false, live_version: 1, live: jira, pending: 2, versions: [skillVersion("draft-jira-ticket", 2, "Draft a Jira ticket", jira.description, { level: "standard", tools: jira.tools, status: "pending", submitted_by: "casey.okafor", submitted_at: ago(5), reviewed_by: "", reviewed_at: null, change_note: "Adds the component field" }), jira], created_at: ago(24 * 9), updated_at: ago(5), can_change: true },
      { name: "payments-release-check", owner: "sam.rivera", retired: false, live_version: 1, live: release, pending: null, versions: [release], created_at: ago(24 * 20), updated_at: ago(24 * 8), can_change: true },
      { name: "query-sales-warehouse", owner: "jordan.patel", retired: false, live_version: 2, live: sales, pending: null, versions: [sales, skillVersion("query-sales-warehouse", 1, sales.title, sales.description, { read_only: true, tools: ["warehouse.query"], groups: ["data-analysts"] })], created_at: ago(24 * 30), updated_at: ago(24 * 2), can_change: true },
    ],
  };
}
function skillVersionDemo(name: string, version: number) {
  const lib = skillsDemo().skills.find((s) => s.name === name);
  const v = lib?.versions.find((x) => x.version === version);
  const src = SKILL_SOURCES[name];
  if (!v || !src) return undefined;
  return { name, ...v, contents: [{ path: "SKILL.md", size: src.md.length, text: src.md }, { path: "posterra.yaml", size: src.yml.length, text: src.yml }] };
}
function skillReviewsDemo() {
  const src = SKILL_SOURCES["draft-jira-ticket"];
  return {
    me: "alex.morgan",
    pending: [
      {
        name: "draft-jira-ticket", owner: "jordan.patel", mine: false,
        ...skillVersion("draft-jira-ticket", 2, "Draft a Jira ticket", "Draft a Jira ticket from the code you're looking at. Use when you find a bug or a follow-up.", {
          level: "standard", tools: ["jira.search", "jira.create_issue"], groups: [], status: "pending", submitted_by: "casey.okafor", submitted_at: ago(5), reviewed_by: "", reviewed_at: null, change_note: "Adds the component field",
        }),
        skill_md: src.md.replace("what should happen.", "what should happen, and the component."), posterra_yaml: src.yml,
        live: { version: 1, groups: [], level: "standard" }, changed: ["SKILL.md"],
      },
      {
        name: "refactor-legacy-billing", owner: "sam.rivera", mine: false,
        ...skillVersion("refactor-legacy-billing", 1, "Refactor legacy billing", "Move a legacy billing module to the new ledger API, one file at a time.", {
          level: "expert", groups: ["payments"], status: "pending", submitted_by: "sam.rivera", submitted_at: ago(26), reviewed_by: "", reviewed_at: null,
          files: [{ path: "SKILL.md", size: 1400 }, { path: "posterra.yaml", size: 90 }, { path: "references/ledger-api.md", size: 5200 }],
        }),
        skill_md: skillMd("refactor-legacy-billing", "Move a legacy billing module to the new ledger API, one file at a time.", "1. Read references/ledger-api.md.\n2. Pick one file in billing/legacy and move its calls to the ledger API.\n3. Run the billing tests after each file."),
        posterra_yaml: "title: Refactor legacy billing\nlevel: expert\nroles: { plan: plan, edit: act }\n",
        live: null, changed: [],
      },
    ],
    decided: [],
  };
}
