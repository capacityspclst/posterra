# Posterra feature validation

A workflow earns validated status when its main path and relevant role or failure checks pass in a deployed environment. The console marks a page **Beta** where that evidence is incomplete. Each result applies to the environment and path exercised.

## 0.7.1 on the DGX Spark, December 17, 2026

Every browser test in [tests/functional](../tests/functional) ran against the founder's DGX Spark install (Helm release under the old internal name, revision 46, Posterra 0.7.1 from the published image) with the founder's approval. The tests create and remove their own users, keys, agents, flows and model aliases. Their model calls and audit records stay in that install's history.

**Why it was needed.** The suite hadn't run since 0.4.0. The console's navigation changed in 0.7.0, and the tests weren't updated with it. 19 of 21 files failed before reaching what they test. The 0.7.2 branch updates them:
- a shared sidebar helper, [console.py](../tests/functional/console.py);
- the My workspace pages;
- the current setup checklist, dialogs and Studio buttons.

**How it ran.** The API, Studio, gateway and models were the live 0.7.1 install. Two kinds of file came from the 0.7.2 branch:
- **The console:** the branch build, served for the console's address in the test browser. This tests the console fixes below against live data.
- **The tests:** the branch's test files, with Studio flow templates from 0.7.1 so that they match the components Studio runs.

**Result.** The run covered 21 files: every test file except Agent fleet, which runs separately against synthetic data.
- 20 files passed first time, with 22 tests.
- In the 21st file, Gateway, the embeddings test timed out once. Its model, `bge-m3`, had to load into the Spark's CPU-only Ollama after another model had been in use. Both Gateway tests passed when the file was run again.
- Agent fleet passed against a static copy of the branch console.

| Area | Test | Result |
|---|---|---|
| Overview and setup checklist | [test_home.py](../tests/functional/test_home.py) | Passed (with the stale-answer fix below) |
| Executive report | [test_report.py](../tests/functional/test_report.py) | Passed: A4, decisions on page one |
| Ask Posterra | [test_copilot.py](../tests/functional/test_copilot.py) | Passed, live local model |
| My workspace and coding keys | [test_my_ai.py](../tests/functional/test_my_ai.py) | Passed: request, simulated ServiceNow, approval, one-time key, scoped model and MCP calls, revocation |
| Policies | [test_policies.py](../tests/functional/test_policies.py) | Passed, OPA in the gateway |
| Agents and Studio publishing | [test_agents.py](../tests/functional/test_agents.py) | Passed: ownership, review, endpoint key, kill switch |
| Studio starter templates | [test_studio_bot_templates.py](../tests/functional/test_studio_bot_templates.py) | Passed, both templates |
| Approvals | [test_approvals.py](../tests/functional/test_approvals.py) | Passed |
| Compliance | [test_compliance.py](../tests/functional/test_compliance.py) | Passed: signed evidence pack |
| Legal discovery | [test_discovery.py](../tests/functional/test_discovery.py) | Passed: search, hold, signed export |
| Health | [test_health.py](../tests/functional/test_health.py) | Passed: failing workload, audited restart |
| Observability | [test_observability.py](../tests/functional/test_observability.py) | Passed: trace, alert delivery |
| Activity | [test_activity.py](../tests/functional/test_activity.py) | Passed |
| Users | [test_users.py](../tests/functional/test_users.py) | Passed (doesn't add a platform admin) |
| Releases | [test_releases.py](../tests/functional/test_releases.py) | Passed |
| Gateway | [test_gateway.py](../tests/functional/test_gateway.py) | Passed on the second run (CPU model load) |
| Models (Beta) | [test_models.py](../tests/functional/test_models.py) | Passed: vLLM and Ollama, alias switch |
| AI estate (Beta) | [test_estate.py](../tests/functional/test_estate.py) | Passed, Entra simulator |
| AI usage (Beta) | [test_usage.py](../tests/functional/test_usage.py) | Passed |
| AI ledger (Beta) | [test_ledger.py](../tests/functional/test_ledger.py) | Passed |
| Savings (Beta) | [test_savings.py](../tests/functional/test_savings.py) | Passed, one sample |
| Agent fleet | [test_fleet.py](../tests/functional/test_fleet.py) | Passed, synthetic data |

### Bugs the run found, fixed in 0.7.2

1. **"Alerts firing" counted alerts that had cleared.** The Spark's header showed "50 alerts firing" while nothing was firing. The badge now counts alerts still firing, using a new endpoint.
2. **Stale answers on pages.** Changing a period while a page was loading could let the older answer land last. Overview then showed "Loading spend…" until its next refresh. This happened on the Spark and was confirmed with live data.
3. **Testing a slow model** on Gateway returned "Internal Server Error" after three minutes. Seen when a CPU model loaded cold. It now reports that the model didn't answer in time.
4. **The executive report** had grown past one page, with the decisions printed last. Decisions now come right after the headline figures.
5. **Adding a platform admin** from Users failed with a Keycloak 403, and left behind a user with no groups. This was found the same day outside the suite and fixed in 0.7.2 by a separate change.

The demo home page's long owner names, which ran under their badge, were fixed in the same release.

### Beta labels

They stay. The six Beta workflows passed their browser tests here, as they did on 0.4.0. Their exit checks below need real provider accounts: OpenAI and Anthropic usage, real bills, an Entra test tenant, and a 20-judgement savings run on an approved model pair. A local install can't supply those.

## 0.4.0, December 5–6, 2026

Reviewed against the local `k3d-posterra` Helm release, revision 33, and the repository test inventory.

### Validated on the local deployment

| Check | Evidence | Coverage |
| --- | --- | --- |
| Home and setup checklist | [Browser functional test](../tests/functional/test_home.py) | Live admin dashboard, period change, seven checklist states, navigation, skip and undo, hide and reopen, and empty-spend rendering with an intercepted response |
| Executive report | [Browser functional test](../tests/functional/test_report.py) | Previous and current month ledger costs and policy counts, current usage share and savings, and one-page A4 PDF on the local deployment |
| Ask Posterra | [Browser functional test](../tests/functional/test_copilot.py), [AIOps API tests](../platform-api/tests/test_aiops.py) | Live local model with alert evidence checked against the alerts API, builder denied access, recovery after an intercepted gateway error, and synthetic incident drafting. Incident creation passed against mock ServiceNow. |
| My AI and coding tools | [Browser functional test](../tests/functional/test_my_ai.py) | Fresh builder sign-in, owned agent isolation, simulated ServiceNow catalog and admin approval, one-time key collection, scoped live model and MCP access, own usage attribution, and revocation on both endpoints |
| Policies | [Browser test](../tests/functional/test_policies.py), [policy API and callback tests](../platform-api/tests/test_policies.py) | Live OPA gateway allow, monitor, block and redact behavior, workspace isolation, policy audit, and injected timeout and HTTP 503 behavior in both failure modes |
| Agents | [Browser functional test](../tests/functional/test_agents.py) and a controlled Studio proxy timeout check | Builder publication, ownership and non-owner denial, endpoint-key invocation, kill switch and restore. The revised Studio proxy returned HTTP 200 for a 35-second response. |
| Approvals | [Browser functional test](../tests/functional/test_approvals.py) and [Agents API tests](../platform-api/tests/test_agents.py) | Separate-role review, rejection and resubmission, denial of self-review and stale revision decisions, renewed review for drafts changed before publication, and coding-key rejection, approval and one-time collection |
| Compliance | [Browser functional test](../tests/functional/test_compliance.py), [Compliance API tests](../platform-api/tests/test_compliance.py) | Officer and admin access, builder denial, deployed inventory and prompt-chain evidence, HTML and JSON downloads, tamper detection, and verification of the signed copy after deletion |
| Legal discovery | [Browser functional test](../tests/functional/test_discovery.py), [discovery API tests](../platform-api/tests/test_discovery.py) | Live gateway record search and integrity, compliance-only access, scoped hold and release, masked ZIP export with file hashes and a signed manifest, and restricted audit detail |
| Studio | [Browser functional test](../tests/functional/test_agents.py) | Builder single sign-on, creation of a flow with approved components, editor publication, a live response through its keyed endpoint, and denial of direct flow access to another builder. The administrative catalog matched the live policy and denied builder access. |
| Health | [Browser functional test](../tests/functional/test_health.py), [Health API tests](../platform-api/tests/test_services.py) | A disposable Kubernetes workload appeared Down at zero ready replicas, then Healthy with a new ready pod after an admin restarted it from the console. The test verified the audit reason, duplicate restart rejection, and builder denial. |
| Observability | [Browser functional test](../tests/functional/test_observability.py), [Observability API tests](../platform-api/tests/test_observability.py) | The same trace ID appeared in a live API response, audit event and exported OTLP span. An isolated Alertmanager delivered firing and resolved events through Posterra to a disposable webhook, and both delivery results appeared in the console. |
| Activity | [Browser functional test](../tests/functional/test_activity.py), [audit redaction tests](../platform-api/tests/test_core.py) | Successful admin and refused builder actions appeared with the correct outcomes. The browser verified area filters, expandable details, trace ID correlation, and restricted legal discovery details. Audit sanitization also covers credentials inside nested lists. |
| Users | [Browser functional test](../tests/functional/test_users.py), [principal claim regression](../platform-api/tests/test_core.py) | Admin created a workspace and a local builder, then added and removed reviewer and workspace membership. Fresh sign-ins verified review access and workspace publication before and after the change. The test also verified builder denial for Users, self-disable protection, and refusal to delete an occupied workspace. |
| Releases | [Browser functional test](../tests/functional/test_releases.py), [release API tests](../platform-api/tests/test_releases.py) | Administrators and builders saw the same shipped release history and running version. The test verified builder navigation, older notes expansion, the changelog link, the build mismatch warning, and signed-out denial. |
| Console sign-in | Successful manual login as `posterra-admin` | Existing platform admin account in the `posterra` realm |
| Keycloak discovery | Helm smoke test | Realm discovery endpoint responds |
| Langflow health | Helm smoke test | Studio backend health endpoint responds |
| Gateway | [Browser functional tests](../tests/functional/test_gateway.py), [model switch test](../tests/functional/test_models.py) | Scoped key lists only its allowed alias, completes a chat and rejects an out-of-scope chat, enforces the dollar budget, and stops accepting the key after revocation. A separate key returns two embedding vectors. The model switch test verifies live vLLM and Ollama chat. |

The [Helm smoke test](../deploy/helm/posterra/templates/tests/smoke-test.yaml) passed on December 5. It covers sign-in discovery, service health, gateway model listing and default chat. The remaining Beta features have separate exit checks below.

### Repository verification

- Platform API suite passed 134 tests. The PostgreSQL schema-upgrade case skipped because a dedicated test database URL was unavailable. Policy lifecycle tests ran with the embedded Rego engine. The live OPA integration requires a configured test server.
- The portal TypeScript check and production build passed using Node 22. The build reported a runtime theme stylesheet and a bundle size warning.

## Portal workflows marked Beta

The test files listed here identify source coverage. Their presence alone does not establish a passing result or live integration coverage.

| Workflow | Existing evidence or related tests | Checks needed to remove Beta |
| --- | --- | --- |
| AI estate | [Browser test](../tests/functional/test_estate.py) passed against the bundled Entra simulator. Repeated scans and proxy imports did not double-count findings. An intercepted outage appeared in the scan dialog. [API tests](../platform-api/tests/test_estate.py) covered partial scans. | API regressions now verify that complete consent scans clear revoked grants per tenant and that incomplete reads preserve prior consent. Validate drift and permissions against a real Entra test tenant. |
| AI usage | [Browser test](../tests/functional/test_usage.py) verified a live gateway call, per-key model and token attribution, CSV import, and cost and token totals across 7- and 30-day windows. [API tests](../platform-api/tests/test_usage.py) cover OTLP ingestion, mocked provider sync, and deductions bounded by enabled overlapping sources and UTC day. | Reconcile costs, tokens, and attribution against live OpenAI and Anthropic test organisations. |
| AI ledger | [Browser test](../tests/functional/test_ledger.py) verified a synthetic bill and seat plan, cost centre allocation, invoice reconciliation after a correction, month boundaries, and FOCUS and chargeback CSV downloads. [API tests](../platform-api/tests/test_ledger.py) verify that the monthly gateway deduction applies once per provider. | Reconcile against real billing and seat records. |
| Savings | [Browser test](../tests/functional/test_savings.py) verified one isolated live replay, a judge score, projected savings arithmetic, and the collecting state. [API tests](../platform-api/tests/test_savings.py) cover the recommendation threshold and simulated route switch and undo. | Complete a 20-judgement live run on an approved model pair. The local `agent-fast` candidate took about a minute per replay during the longer trial. |
| Models | [Browser test](../tests/functional/test_models.py) verified readiness for deployed vLLM and Ollama models, switched a disposable alias between them, and made a successful chat call on each upstream. The console proxy now allows the model test to finish past its former 30-second deadline. [API tests](../platform-api/tests/test_providers_keys.py) cover simulated valid and invalid cloud credentials. | Verify a fresh local model deployment and test live cloud provider discovery and credential rejection against test accounts. |
| Connections | [Browser test](../tests/functional/test_my_ai.py) verified simulator tool discovery, read-only defaults, a successful scoped MCP call, the Recent calls audit row, workspace exclusion, and immediate loss of MCP access after disabling the connection. [Connector API tests](../platform-api/tests/test_connectors.py) cover simulated provider authentication and permission boundaries. | Exercise provider-side consent, scoped calls, audit and revocation with real provider sandbox accounts. |

## Deployment profiles

The checks above cover this local release. DGX Spark installation and GPU scheduling, shared vLLM, and enterprise Kubernetes with TLS, Entra and managed services each require validation on their target infrastructure. Use the [installation guides](install/README.md) for profile-specific setup.
