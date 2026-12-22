# Posterra functional browser tests

Use a dedicated browser context and a test deployment. The Home test uses an
existing local administrator, reads live console data and changes only the
browser's checklist preferences. It intercepts one usage response to exercise
the empty chart. The Executive report test reads live report data and uses
Poppler’s `pdftotext` and `pdfinfo` to inspect a Chromium-generated PDF.

Tests open admin pages with `nav_link` and `open_page` from `console.py`, which
open the page's section in the grouped sidebar first. When the console's
navigation or page names change, update `console.py` and the page names in the
tests in the same pull request. Run the suite before a release: it found five
bugs in 0.7.1 that unit tests missed ([feature validation](../../docs/feature-validation.md)).

Install pytest and Playwright in a virtual environment, then install Chromium
with `python -m playwright install chromium` or set `POSTERRA_TEST_CHROME` to
the path to an existing Chrome executable.

Ask Posterra uses the deployment’s configured model. Set
`POSTERRA_TEST_LOCAL_ALIAS` to that alias after confirming it points to a local
model. Set `POSTERRA_TEST_BUILDER_PASSWORD` privately for the non-admin account.
`POSTERRA_TEST_BUILDER_USER` defaults to `builder`. The test drafts a synthetic
incident without submitting it. The API suite covers creation against mock
ServiceNow.

Models checks for two ready chat models on distinct local upstreams. Set
`POSTERRA_TEST_LOCAL_ALIAS` and `POSTERRA_TEST_MODELS_CANDIDATE` to existing
single-target aliases for those models. The test sends one synthetic request
to each upstream by switching a disposable alias, then deletes that alias.

Gateway uses disposable scoped keys and a synthetic request to a priced local
chat alias (`POSTERRA_TEST_LOCAL_ALIAS`). It checks that the live gateway
enforces a tiny dollar budget after a successful completion. Set
`POSTERRA_TEST_GATEWAY_OTHER_ALIAS` and `POSTERRA_TEST_GATEWAY_EMBED_ALIAS` to
override the defaults of `agent-fast` and `embed-default`.

My AI provisions and deletes a disposable builder and two synthetic agents.
It requests a one-day, single-model key and revokes it after use. Test requests
and audit records remain available for inspection. Run against a test
deployment with external ticketing disabled or with the bundled simulator.
For the simulator, set `POSTERRA_TEST_MOCK_SERVICENOW_URL` to the exact internal
ServiceNow instance URL configured in the connection.

Set `POSTERRA_TEST_MOCK_SAAS_URL` to the bundled simulator's internal base
URL, without a path, to also exercise Connections from the My AI test. It
creates and deletes a disposable MCP connection, checks the recent-call
audit, and verifies that workspace scoping and disabling the connection
remove access for the existing coding key.

AI estate requires the bundled Entra simulator. Set
`POSTERRA_TEST_MOCK_ENTRA_URL` to its internal base URL, without `/graph` or
`/entra`. This test records scans and imports a small synthetic proxy log.
Re-runs use the same synthetic source and user.

AI usage makes one call using a disposable key scoped to
`POSTERRA_TEST_LOCAL_ALIAS` and imports a synthetic two-date CSV source. It
revokes the key and removes the source on exit. The model call stays in the
gateway's usage history.

AI ledger uses the previous full UTC month and creates a temporary cost centre,
allocation rule, CSV source, seat subscription and invoice. It deletes those
records on exit. Exports and edits are recorded in the audit log.

Savings uses a dedicated `functional-savings` gateway workspace for synthetic
prompts and disables backfill. Set `POSTERRA_TEST_SAVINGS_CANDIDATE` to a local
chat alias distinct from `POSTERRA_TEST_LOCAL_ALIAS`. The source alias is also
the default judge. Set `POSTERRA_TEST_SAVINGS_JUDGE` to override it with another
local chat alias. The default runs one sample. Set `POSTERRA_TEST_SAVINGS_SAMPLES=20`
to exercise the recommendation threshold. Set `POSTERRA_TEST_SAVINGS_TIMEOUT`
in seconds to match candidate replay speed. Run one Savings test at a time
because it uses the background worker and the shared test workspace. It deletes
the shadow test and revokes the key on exit. Synthetic calls stay in the prompt
record.

Policies requires the OPA-enabled deployment. It creates a temporary policy
scoped to the `functional-policies` workspace and issues two disposable gateway
keys for synthetic prompts. It removes the policy and revokes both keys on
exit. Model calls and policy decisions remain in the local records.

Agents and Studio use the configured builder to create a synthetic flow and
publish it from the editor, a disposable second builder to verify ownership
and direct flow isolation, and the administrator to check the component
catalog and the kill switch. It deletes the flow and observer, revokes the Studio endpoint
key, and retires the agent on exit. The retired agent and its audit history
remain available for inspection.

Approvals creates separate disposable builder and reviewer accounts. If
agent approval starts disabled, the test enables it for the agent review
workflow and restores the starting setting before moving to coding-key
requests. The coding-key test requires external ticketing to be disabled or
pointed at the bundled ServiceNow simulator. The test cleans up its flow,
accounts and keys. The decision records and audit history remain available.

Compliance creates a disposable compliance officer, agent, gateway key, and
evidence pack. It makes one synthetic model call, tests HTML and JSON
downloads, and deletes the pack. It removes or revokes the other test
resources on exit. The prompt record and audit history retain the test events.

Legal discovery uses one gateway request with a synthetic email and scopes
search, hold and export to its disposable key. The test releases the hold
and removes the test officer and key. The synthetic prompt, released hold,
export registration and audit events remain under normal retention.

Health requires `kubectl` access to the same test cluster as
`POSTERRA_TEST_URL`. Set `POSTERRA_TEST_HEALTH_CONTEXT` explicitly and
provide the builder password. The namespace and Helm release default to
`posterra`; override them with `POSTERRA_TEST_HEALTH_NAMESPACE` and
`POSTERRA_TEST_HEALTH_RELEASE`. The test uses the installed Platform API
image to run a disposable workload with a failing readiness check. It
removes the workload and configuration after exercising console recovery.

Observability requires `kubectl` access to the same test cluster as the
console. Set `POSTERRA_TEST_OBSERVABILITY_CONTEXT` explicitly. The namespace
and release default to `posterra` and can be overridden with
`POSTERRA_TEST_OBSERVABILITY_NAMESPACE` and `POSTERRA_TEST_OBSERVABILITY_RELEASE`.
Use a deployment without active alert destinations. The test runs an isolated
Alertmanager and temporary in-cluster receivers. Adding and removing the
temporary OTLP destination rolls the collector. Synthetic alerts and audit
records remain in the console after the test removes its destinations and
Kubernetes resources.

Activity uses the configured builder password. It creates and deletes a
disposable user as an administrator and generates a denied discovery read as
the builder. The audit records remain after cleanup.

Users creates a temporary local builder and workspace. The test uses fresh
Keycloak sessions to verify changes to reviewer and workspace access. It
retires or withdraws the disposable agent and removes the flow, account and
workspace. Roll out the workspace-path Keycloak mapper and the matching
Platform API before running this test on an existing realm.

Releases needs the builder password and `POSTERRA_TEST_RELEASE_VERSION`,
the base version from the deployed Platform API image. Use a checkout of the
changelog included in that image.

Agent fleet has a standalone browser check using synthetic API responses. Set
`POSTERRA_TEST_FLEET_PREVIEW` to a portal preview that includes the fleet view.
The test verifies environment filters, linked key deduplication, Grafana
filters, a saved workflow with a labeled model call, and the private run-stage timeline.

Studio bot templates need the builder password and a working
`agent-default` chat alias. The test imports, publishes and runs both starter
graphs with synthetic input, checks one and two metered calls respectively,
and removes the test endpoints and flows.

Set `POSTERRA_TEST_URL` to the console origin and provide
`POSTERRA_TEST_PASSWORD` privately through the environment.
`POSTERRA_TEST_USER` defaults to `posterra-admin`.

```sh
python -m pytest -q tests/functional
```
