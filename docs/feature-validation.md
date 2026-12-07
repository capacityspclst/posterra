# Posterra 0.4.0 feature validation

Reviewed December 5–6, 2026 against the local `k3d-loom` Helm release, revision 33, and the repository test inventory. A workflow earns validated status when its main path and relevant role or failure checks pass in a deployed environment. The portal uses **Beta** where that evidence is incomplete. Each result applies to the environment and path exercised.

The live checks below ran on the 0.4.0 deployment. The validation changes have since been rebased onto the 0.6.0 source tree. Deployed results for 0.6.0 are pending.

## Validated on the local deployment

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
| Console sign-in | Successful manual login as `loom-admin` | Existing platform admin account in the `loom` realm |
| Keycloak discovery | Helm smoke test | Realm discovery endpoint responds |
| Langflow health | Helm smoke test | Studio backend health endpoint responds |
| Gateway | [Browser functional tests](../tests/functional/test_gateway.py), [model switch test](../tests/functional/test_models.py) | Scoped key lists only its allowed alias, completes a chat and rejects an out-of-scope chat, enforces the dollar budget, and stops accepting the key after revocation. A separate key returns two embedding vectors. The model switch test verifies live vLLM and Ollama chat. |

The [Helm smoke test](../deploy/helm/loom/templates/tests/smoke-test.yaml) passed on December 5. It covers sign-in discovery, service health, gateway model listing and default chat. The remaining Beta features have separate exit checks below.

## Repository verification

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
