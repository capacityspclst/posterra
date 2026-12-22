# Posterra Enterprise: paid features

**Status:** Proposal for review · **Date:** 2026-12-01 · **Licensing rules:** [licensing.md](licensing.md#rules-for-posterra-enterprise)

Posterra's core is Apache-2.0. Posterra Enterprise adds paid features in a separate `ee/` directory under a commercial licence. This page lists candidate features and checks each one against the licences of the software Posterra builds on.

## How to decide what's paid

**Buyer-based open core:** a feature belongs in the open core if one builder or one team needs it to get value from Posterra. It's paid if mainly a large organisation needs it, such as a CISO, a compliance office, finance, or a platform team running Posterra at scale.

- **Everything already shipped (0.1.0 to 0.4.0) stays open.** That includes Studio, the gateway, the Connector Hub, the AI estate, usage, ledger, policies, inventory, savings, compliance packs, Ask Posterra and My AI. Paid features extend them rather than lock them. Moving any of them to `ee/` has to happen before the Apache licence merges ([licensing.md](licensing.md#decide-this-before-the-licence-is-merged)).
- **Paid features are Posterra's own code.** They live in the Platform API's `ee/` package, Posterra's own LiteLLM callbacks and Connector Hub connectors, extra console pages, and extra Helm values and images. None of them requires changing or unlocking someone else's code.

## Candidate features

Licence checks: ✅ clean as described · ⚠️ clean only with the stated care.

### Identity, access and tenancy

| Feature | What the buyer gets | Built where | Licence check |
|---|---|---|---|
| **SCIM provisioning and group sync** | Entra ID or Okta creates, updates and removes Posterra users. Groups map to roles, workspaces and cost centres. | Posterra's own SCIM 2.0 endpoint in the Platform API, writing to Keycloak through its admin API | ✅ Keycloak is Apache-2.0 and is used through its API. Don't bundle third-party Keycloak SCIM plugins, some of which are AGPL or commercial. |
| **Custom roles and delegated admin** | Fine-grained permissions (for example "can approve policies in workspace X") and admins per business unit | Platform API and console | ✅ Posterra code only |
| **Multi-tenant mode** | Several isolated organisations on one install, for MSPs, holding companies and regulated subsidiaries | Platform API, a Keycloak realm per tenant, LiteLLM teams and keys per tenant | ✅ Uses open source LiteLLM teams and keys. ⚠️ Don't use LiteLLM's enterprise "organizations" features. |
| **Just-in-time and break-glass access** | Time-boxed admin access with approval and full audit | Platform API, Keycloak roles | ✅ |

### Governance, risk and compliance

| Feature | What the buyer gets | Built where | Licence check |
|---|---|---|---|
| **More frameworks** | SOC 2 (AI controls), DORA, HIPAA, GDPR and DPIA generator, Colorado AI Act, Singapore Model AI Governance, ISO/IEC 23894, with control mappings updated by Posterra | Platform API `ee/compliance/frameworks` | ✅ Posterra's own mappings. ⚠️ Paraphrase standards. Don't copy ISO's copyrighted control text. |
| **Auditor portal** | Read-only, time-limited access for external auditors to evidence packs, with comments and sign-off | Platform API and console | ✅ |
| **Customer-managed keys and WORM storage** | Evidence packs and the prompt record signed with Azure Key Vault, AWS KMS or an HSM, and stored with S3 Object Lock or Azure immutable blobs | Platform API using the cloud SDKs (Apache-2.0 and MIT) | ✅ |
| **eDiscovery connectors** | Export holds and records to Microsoft Purview, Relativity and EDRM XML | Platform API | ✅ |
| **Advanced data protection** | Better PII, PHI and PCI detectors (Microsoft Presidio models, custom classifiers), Microsoft Purview sensitivity labels as policy input, and file and image scanning | Posterra's policy detectors in the Platform API | ✅ Presidio is MIT, spaCy is MIT. ⚠️ Check each NER model's licence (some spaCy and Hugging Face models are CC-BY-NC). |
| **Curated policy packs** | Rego libraries maintained by Posterra for jailbreaks, regulated industries and coding agents, updated monthly | Policy templates delivered from `ee/` | ✅ Posterra's own Rego on OPA (Apache-2.0) |
| **Policy workflow and GitOps** | Two-person approval to publish a policy, and policies synced from a Git repository with CI tests | Platform API | ✅ |
| **Data residency and retention per workspace** | Separate retention, region and storage per workspace, and legal holds across systems | Platform API and storage | ✅ |
| **Agent approval workflow** | Publishing an agent needs review (security, data owner, CAB), with change tickets in ServiceNow | Platform API and the existing Connector Hub | ✅ |
| **Pre-publish red-teaming and evals** | Automatic jailbreak, prompt-injection and quality suites before an agent or alias change goes live | Platform API, reusing the shadow-test runner | ✅ ⚠️ If an open source eval suite is bundled (for example garak, Apache-2.0, or promptfoo, MIT), keep its notices. |

### Cost and FinOps

| Feature | What the buyer gets | Built where | Licence check |
|---|---|---|---|
| **Finance system integrations** | Chargeback posted to SAP, Oracle, Workday Financials or NetSuite, plus cost-centre sync from HR | Connector Hub connectors in `ee/` | ✅ Uses vendors' public APIs. The customer supplies their own credentials and licences. |
| **Forecasts, anomalies and commitments** | Spend forecasts, anomaly alerts, and advice on reserved capacity and provisioned throughput | Platform API on ledger data | ✅ |
| **Automatic routing optimiser** | Continuous shadow tests across aliases, with automatic switching inside guardrails and rollback | Platform API on top of the open Savings feature | ✅ ⚠️ Route through open source LiteLLM routing only, not LiteLLM enterprise budget or routing features. |
| **Multi-currency and showback portals** | Business-unit views and monthly PDFs for budget owners | Platform API and console | ✅ |

### Discovery and integrations

| Feature | What the buyer gets | Built where | Licence check |
|---|---|---|---|
| **CASB and secure web gateway feeds** | Live AI estate discovery from Zscaler, Netskope, Microsoft Defender for Cloud Apps and Palo Alto | Connector Hub connectors | ✅ Uses public APIs. The customer owns those subscriptions. |
| **Premium connectors** | SAP, Oracle, Jira and Confluence, Snowflake, Databricks, Microsoft 365 write actions, with certified MCP tool sets | Connector Hub in `ee/` | ✅ |
| **SIEM and SOAR export** | Policy hits, kill-switch events and the audit log to Splunk, Sentinel, QRadar and Chronicle | OpenTelemetry Collector exporters (Apache-2.0) plus Posterra formatters | ✅ |
| **More providers through outside gateways** | Usage import from Azure API Management, Kong, Cloudflare AI Gateway and Portkey | Platform API usage importers | ✅ |

### Developer tools (Posterra Code)

| Feature | What the buyer gets | Built where | Licence check |
|---|---|---|---|
| **Org-wide Posterra Code control at scale** | Rollout rings, per-team policy packs, skill analytics across teams, and the Posterra Code mode lock through device management, for thousands of developers. The basic organisation skill library (publish, approve, limit to groups) and the extension, including personal mode, stay in the Apache-2.0 core ([ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md)). | Platform API `/api/ide/*` additions in `ee/`. The extension stays Apache-2.0. | ✅ Cline is Apache-2.0. ⚠️ Rebrand fully (no Cline name or logo), keep its LICENSE, and mark changed files. |
| **IDE action policies at scale** | Enforce policies on terminal, file and MCP actions, with replay and per-team packs | OPA target `ide` | ✅ |
| **Secret and IP scanning before send** | Blocks keys, credentials and marked code (for example `@confidential` paths) before they reach a model | Posterra detectors | ✅ |
| **Developer analytics** | Adoption, accepted changes, cost per pull request and per team | Platform API on OpenTelemetry data | ✅ |

### Operations, scale and security

| Feature | What the buyer gets | Built where | Licence check |
|---|---|---|---|
| **High availability and disaster recovery** | Multi-replica gateway and API, Postgres HA (CloudNativePG operator, Apache-2.0), backup and restore, multi-region | Helm values and runbooks | ✅ ⚠️ Avoid operators under commercial or SSPL licences. |
| **Hardened, signed images** | Minimal images, FIPS 140-3 crypto builds, SBOMs, cosign signatures, CIS benchmark reports | Posterra's own images and build pipeline | ✅ Posterra rebuilds only its own images and those with permissive licences. ⚠️ Don't rebuild or patch Grafana, Loki or Tempo (AGPL); use upstream images. |
| **Air-gapped bundle** | Images, chart, models and the Posterra Code VSIX in one signed offline bundle, with an update channel | Release tooling | ✅ Redistributing unmodified images is allowed by every licence above. ⚠️ Include each component's licence and NOTICE. Include only models whose licences allow redistribution. |
| **Managed install modules** | Terraform for AKS, EKS and GKE, plus private marketplace listings | Terraform (Posterra's own modules) | ✅ ⚠️ Terraform itself is BUSL. Ship modules only, which customers run with Terraform or OpenTofu (MPL-2.0). |
| **AIOps remediation** | Ask Posterra can propose and, with approval, apply fixes (roll back an alias, raise a budget, restart a service) | Platform API | ✅ |
| **Pre-built SLO and dashboard packs** | Grafana dashboards, Prometheus rules and runbooks per service | Configuration files | ✅ Dashboards are configuration, not modified Grafana code. |

### Commercial terms (often the biggest share of revenue)

| Offer | Licence check |
|---|---|
| Support with SLAs, named engineers, upgrade help | ✅ |
| Long-term-support releases with backported security fixes | ✅ Backports to Apache-2.0 code are allowed. Backports to AGPL components aren't part of the offer. |
| Indemnity for Posterra's own code | ✅ ⚠️ Covers Posterra's code only, not third-party components |
| Early security advisories | ✅ |
| White-label and partner theming (OEM licence) | ✅ ⚠️ Partners still keep third-party notices and must not use the Langflow, LiteLLM, Grafana or Cline marks as their product name. |

## Not allowed (these would break a licence or the rules)

- Turning on LiteLLM's enterprise features, setting `LITELLM_LICENSE`, or shipping code from `litellm/enterprise/`. The same goes for Langfuse `ee/` and its licence key, and for Grafana Enterprise plugins.
- Patching another project to remove or get around its licence checks.
- Changing Grafana, Loki or Tempo source in a paid build without publishing those changes under AGPL-3.0.
- Selling the extension under the Cline name, or with Cline's logo or marketplace identity.
- Bundling models whose licences ban commercial use or redistribution (for example CC-BY-NC weights) in a paid bundle.
- Making a feature already released under Apache-2.0 "paid only" in a way that tries to take back rights already granted. Released versions stay usable under Apache-2.0.

## Suggested packaging

| Tier | For | Contents |
|---|---|---|
| **Posterra (open source)** | Individuals, teams, evaluation | Everything in the repository today |
| **Posterra Enterprise** | Organisations rolling Posterra out widely | Identity and tenancy, governance and compliance, FinOps, discovery and integrations, Posterra Code control, high availability and hardened images, support |
| **Posterra Enterprise Regulated** | Banks, healthcare, public sector | Enterprise, plus customer-managed keys and WORM storage, FIPS images, the air-gapped bundle, the auditor portal, LTS and indemnity |

Price per active user per month, with optional platform fees for air-gapped and multi-tenant installs. AI tools are usually priced this way, and it matches what My AI and the ledger already count.
