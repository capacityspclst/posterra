# Project status

**December 3, 2026 · Phase 0 baseline recorded. Phase 1 in progress.**

- Local scope: `codex/security-hardening` from `main` at `5eefe5c`. Source version 0.6.0. Latest observed release tag v0.4.0.
- Coordination: clean initial checkout, seven Claude branch tips outside main by ancestry, zero open PRs or issues at discovery. Recheck overlap before submission.
- Completed: shared engineering instructions, Contributor Lite, PR template, immutable workflow actions, bounded jobs, checkout credential hardening and dependency updates.
- Decisions: reuse the static demo build for lightweight frontend work. Follow [ADRs](adr) and the [release runbook](runbooks/releasing.md). Keep sensitive findings in a founder-approved private location.
- Validation: portal and demo builds, local preview, workflow lint, Helm lint and four profile renders passed. API tests on Windows reported 167 passed, 7 failed and 1 skipped on both baseline and updated dependencies. Linux CI, privileged settings and published artifact checks remain open.
- Release hardening: separated read-only rehearsal from tag publishing, checked tag ancestry against main, and made the API image install locked runtime dependencies. Workflow lint, local ancestry checks, local locked install and enterprise chart packaging passed. Linux image build and publishing remain unverified.
- Next: verify GitHub controls, Cloudflare preview isolation and an isolated fork PR. Validate the container build and compare audited dependencies with the image inventory.
- Pending decisions: secure reporting destination, GitHub administrative rules and approval to push or open a PR. Deployment, release and publication each require separate authorization.

## December 12 demo version stamp

Branch `claude/demo-version` from `main` at `621ff55`, by Claude Code, after the founder asked to check the hosted demo. demo.thebayesgroup.com served the 2026-12-07 build of `a37f90d` (its main bundle is byte-identical to a local production build of that commit) and missed the nine merges since: the `posterra-demo` Worker was uploaded by hand, not connected to the repository, so no merge redeployed it. Scope: `portal/scripts/demo-assets.mjs` writes `version.json` (commit and build time, `no-store`), `docs/public-demo.md` says how to read it, and the Executive report's **Decisions waiting** list keys items by text instead of page (two savings items shared the key `savings`; React warned in development builds). Expected paths: those two files, `portal/src/pages/Report.tsx`, `CHANGELOG.md` and this file. The open branch `claude/code-gateway-url` (#66) touches none of them.

Validation: both portal builds with the typecheck; `dist-demo/version.json` names the build's commit; a headless browser check of the demo build (nine pages, tour dismissed) showed content on each page, no script errors and no requests outside the demo. Outside the repository, a monitor on the founder's server compares the live `version.json` with `main` and alerts when the demo falls behind. Open items: connect the Worker to the repository in Cloudflare (founder), and deploy. The founder reviews the pull request before merge.

## December 4 runtime hardening

Codex wrote this work on 2026-12-04 and 2026-12-05 as uncommitted changes on `9f997ff`. On 2026-12-10 Claude Code moved it to branch `claude/runtime-hardening` from `main` at `3914dd9`. Agent review decisions keep main's advisory lock and revision check and now write the audit event in the same transaction. The work updates the installer, smoke-test diagnostics, agent review transactions, authentication and health caches, and admin queries. Focused API tests, the portal and demo builds, workflow lint, and the installer summary and port-binding checks passed. Concurrent decisions were exercised against a disposable PostgreSQL 17 instance. Hosted Linux CI and a full k3d install are pending. The founder reviews the pull request before merge.

Follow-up on the same branch adds database readiness, complete gateway pagination for the admin key list with a bounded lookup time, and SQL estate aggregation. All 27 targeted tests, both portal builds, and four Helm profile renders passed. A local SQLite comparison returned identical views for 101 apps and 30,000 usage rows.

## December 12 Posterra Code skills and personal mode (design)

Branch `claude/code-modes-design` from `main` at `97c7829` (after PR #66), by Claude Code. The founder wants Posterra Code to be a very simple extension that lets novice users use skills, MCP tools and the right model for their task, in a controlled and guided way, and to work directly with Anthropic or OpenAI when there is no Posterra gateway. Scope: design only, no code. A design note (`docs/posterra-code-next.md`) and [ADR-0023](adr/0023-posterra-code-skills-and-personal-mode.md), proposed, which updates ADR-0022. Expected paths: those two files, a pointer in `docs/posterra-code.md` and `docs/vscode-extension.md`, and this file. The founder answered the five open questions the same day (free/paid line, the eight built-in skills, Gemini through its OpenAI-compatible endpoint, the catalog shipped with each release, publishing after personal mode and the trademark search). The design records them, and the Posterra Code row in `docs/enterprise.md` now matches the free/paid line. Overlap: `claude/demo-version` (another session) also edits this file and `CHANGELOG.md`; only this file overlaps, in separate sections.

## December 12 Posterra Code gateway address

Branch `claude/code-gateway-url` from `main` at `621ff55` (after PR #65), by Claude Code. The founder's first install of Posterra Code reported "no coding agents API" and no chat models: the sign-in had the OpenAI base URL (`…/v1`) that My AI shows for other tools, so `/api/ide/config` answered 404. Scope: the extension drops a trailing `/v1` (or `/api/ide/config`) from the address and names the address in the 404 message (version 0.1.1); My AI gets a **Posterra Code** tab with the right address. Expected paths: `clients/vscode/{src/posterra.ts,test/posterra.test.ts,package*.json}`, `portal/src/pages/CodingTools.tsx`, `docs/posterra-code.md`, `CHANGELOG.md`, this file. No other branch is open, so nothing overlaps.

## December 12 console views and key approvals

Branch `claude/console-views` from `main` at `f1915db` (after PR #64), by Claude Code. Scope, as the founder asked: (1) separate what an admin sees from what a developer sees, with an "Admin console | My workspace" switch in the header for admins, reviewers and compliance users, where My workspace is exactly the developer view; (2) a "Key requests" section on Governance → Approvals so an admin approves coding-tools keys in Posterra without opening LiteLLM, and when a ServiceNow catalog approval is still pending, an admin can approve ahead of it with a reason that goes on the ticket and in the audit log; (3) the key request form says why Send is unavailable (purpose of 10+ characters, at least one model). Expected paths: `portal/src/App.tsx`, `portal/src/pages/{Approvals,Keys,CodingTools}.tsx`, a shared key requests component, `portal/src/api.ts`, demo data, `platform-api/loom_platform/routers/key_requests.py`, `platform-api/tests/test_coding_tools.py`, and docs (`docs/coding-tools.md`, `CHANGELOG.md`, this file). No other branch is open, so nothing overlaps.

## December 12 Posterra Code extension

Branch `claude/vscode-extension` from `main` at `677cc24` (after PR #63), by Claude Code. Scope: **Posterra Code**, a VS Code extension in `clients/vscode/`. It is Posterra's own coding agent harness under [ADR-0022](adr/0022-vendor-agnostic-coding-agents.md), and it takes the place of the Cline fork in [ADR-0020](adr/0020-loom-code-extension-from-cline.md). The founder asked for Cline-like features, provider-agnostic models and a spend badge at the top of the panel that changes color as the developer nears their budget. It signs in with the developer's Posterra coding-tools key, talks only to the Posterra gateway (OpenAI-compatible chat with tools, Connector Hub MCP), and uses `GET /api/ide/config` and `POST /api/ide/actions/check` from PR #62. Expected paths: `clients/vscode/**`, a CI job for it, and docs (`docs/posterra-code.md`, `docs/vscode-extension.md`, `docs/ide-api.md`, `CHANGELOG.md`, this file). No server changes planned. No other branch is open, so nothing overlaps.

Built: an agent panel with Plan and Act modes, approvals with VS Code's diff view, commands, `@` mentions, Connector Hub tools over MCP, task history and undo, organisation and workspace rules, and a policy check before every action. The spend badge is green, yellow, orange and red at 50, 75 and 90 percent, and solid red when the budget is used up. The status bar shows the same figure. The kill switch stops the agent at its next call. The new CI job runs the type check, the unit tests and the VSIX package.

Validation, all local in containers: the type check, 49 unit tests (budget levels, streaming and tool-call assembly, exact edits, the API client's 401, 403 and fail modes, MCP, `@` mentions, and the agent loop with a fake model and host), and a clean `npm ci` with the VSIX package.

`e2e/agent.ts` ran the extension's agent without VS Code against gpt-oss-120b on the Spark, through a local stand-in for Posterra (`e2e/fake-posterra.mjs`). All nine checks passed, twice:
- a bug fix guided by a Connector Hub ticket, with approvals, after which the tests pass;
- a package install blocked by policy. The model then tried `pip install -r requirements.txt`, and that was blocked too;
- Plan mode changing nothing.

Screenshots of the built panel in Chromium covered every state at 280, 360 and 560 pixels in VS Code's Dark Modern and Light Modern colors, with no script errors.

Not run: the extension inside VS Code itself. The VS Code server on the Spark has no browser UI, and downloading one wasn't approved. The agent hasn't run against the live Posterra either, because that needs a coding-tools key. The founder reviews the pull request before merge.

## December 11 coding agents page

Branch `claude/ide-console` from `main` at `a4395a1` (after PR #62), by Claude Code. It adds the console's **Coding agents** page under Build for the admin API from #62, and extends `GET /api/ide/settings` with what automatic picks for each role, the gateway and config addresses, the live `ide` policies and each client's inventory id. The demo build has sample data for the page. No other branch is open, so nothing overlaps.

Validation: `tests/test_ide.py` (9 passed), both portal builds with the typecheck, and screenshots of the demo build at 1440 and 390 pixels and in dark mode with no script errors. The same day the founder approved upgrading the Spark install (`dgx-spark-shared`) to `a4395a1`: Helm revision 34, chart 0.6.0, all pods ready, `helm test` passed, the gateway kept every alias, and the two `/api/ide` routes answer through the gateway proxy (401 without a key) while `/api/ide/settings` still needs a sign-in. On its PostgreSQL the upgrade created `ide_clients`, `ide_actions` and the `aliases.capabilities` column. The agent check passed for `agent-default` (gpt-oss-120b on vLLM, 5 s) and timed out for `agent-fast` (qwen3:8b on CPU Ollama, 120 s). Open items: the companion extension and Claude Code hook, the harness, an `ask` decision, and IDE sign-in without a key. The founder reviews the pull request before merge.

## December 11 coding agents API

Branch `claude/ide-api` from `main` at `3a27464`, by Claude Code. It builds the server side of step 2 in [vscode-extension.md](vscode-extension.md) under the founder's 2026-12-10 decision that every Posterra coding client uses one Posterra-issued key, whatever model provider is behind the gateway ([ADR-0022](adr/0022-vendor-agnostic-coding-agents.md)). The branch adds `GET /api/ide/config`, `POST /api/ide/actions/check`, admin settings and per-alias capabilities with an agent check, an `ide` policy point with replay, coding agents in the inventory with the kill switch, the Policies page changes and the gateway proxy route ([ide-api.md](ide-api.md)). No other branch was open, so nothing overlaps.

Validation: the full API suite on rego-cpp and on OPA 1.4.2 in CI's order (217 passed, 1 skipped), ruff, the CI lint for studio and scripts, the template check, both portal builds, shellcheck, and Helm lint and renders for five profiles passed locally in containers. Screenshots of the demo build's Policies and Fleet pages at 1440 and 390 pixels showed no script errors. Not yet run: PostgreSQL, and a k3d install with a live key through the gateway proxy. PR #62 merged 2026-12-11. Open items: a console page for IDE settings (done on `claude/ide-console`), the companion extension and Claude Code hook, the harness, an `ask` decision, and IDE sign-in without a key. The founder reviews the pull request before merge.
