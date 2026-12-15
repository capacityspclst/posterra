# Posterra that runs itself: the plan

**Status:** Proposed · **Date:** 2026-12-15 · Decisions in [ADR-0024](adr/0024-posterra-cares-for-itself.md)

## The goal

The founder set these goals on 2026-12-15:

- A small IT department, even one that isn't very technical, can **deploy Posterra quickly**.
- Admins **understand the UI and every setting**.
- **Executive reports** are clear and insightful.
- **Posterra Code** is easy to distribute, and developers are up and running quickly.
- Posterra is **easy to keep up to date** when its components release new versions, and it needs little **ongoing care**.
- An admin can **stop all AI activity** with a kill switch, and Posterra **blocks agents and models automatically** when they meet criteria the admin sets. AIOps teams get what they need to run it.

Most self-hosted AI platforms hand the customer twenty components and a Helm chart, and leave keeping them current to the customer. Posterra should be the opposite: **an appliance that looks after itself.** The customer sees one version, updates arrive tested and reversible, backups are proven, problems are explained in plain words, and one switch stops everything.

## Where we are (checked on `main` at `4483ebc`)

| Area | Today |
|---|---|
| Releases | Only `v0.4.0` was ever tagged, and it predates `deploy/install.sh`. The release workflow has never run, so no Posterra image or chart is published: the installer's own image check fails for every customer. 0.7.0 is cut in the changelog and waits for its tag. |
| Components | About 20 third-party images (Keycloak, oauth2-proxy, PostgreSQL with pgvector, Valkey, LiteLLM, Langflow, Langfuse with ClickHouse and SeaweedFS, OPA, Ollama, vLLM, the OpenTelemetry Collector, Prometheus, Alertmanager, Grafana, Loki, Tempo) pinned by tag in `values.yaml`. No bot watches for new versions. [Architecture §5.5](architecture.md) plans scanning and a fast path for Langflow and LiteLLM security releases; it isn't built. |
| Upgrades | From a terminal: `git checkout`, then the same `make`, `bootstrap.sh` or `helm upgrade`. Keycloak realm settings and gateway models are seeded on first install only, so new defaults never reach existing installs. |
| Backups | By hand, with the cluster stopped. Nothing checks that a backup restores. |
| Stopping things | A kill switch per agent, freezing of agents whose owner left, automatic blocking of leaked keys, and Rego policies that block single calls. **No way to stop everything at once.** The gateway's policy check fails open when the Platform API is down. |
| Automatic action | Health targets (error rate, p95 latency, cost per run) **alert**. Nothing acts on its own except leaked-key blocking. |
| Setup | A guided installer (AKS, EKS, one Linux VM), a setup checklist that ticks itself off, demo data. Server sizing is "ask your infrastructure team". |
| Reports | A monthly executive report, printed to PDF by hand. Nothing is sent. |
| Posterra Code | Request a key, wait for approval, download the VSIX from GitHub, install from VSIX, paste the gateway address, paste the key. |

## Principles

1. **One version.** The customer runs "Posterra 0.9.2", never a list of component versions. Every component is pinned to an image digest and tested together.
2. **Nothing reaches a customer untested.** Each component's update passes the same contract tests that prove what Posterra relies on still works.
3. **Every change can be undone.** Updates take a backup first and roll themselves back when the checks after them fail.
4. **Stop first, ask later.** Stopping AI activity is one click, works when the console is broken, and is fully audited. Starting again is deliberate.
5. **Automate the routine, ask for the important.** Security patches install themselves in the maintenance window; feature releases wait for an admin. Automatic blocks start in monitor mode.
6. **Plain words.** Every setting, check and alert says what it means, why it matters and what to do.

## Workstreams

### R. Releases that install

- **R1** Tag `v0.7.0` on the release merge `809dded`, publish the image and chart, make both packages public, create the GitHub release. *Founder approval.*
- **R2** **Install from the release** in CI: after every tag (and in the release rehearsal with a locally built image), run `deploy/install.sh` from the release's own source archive on a fresh cluster, then `helm test`, then sign in. A release that doesn't install isn't announced.
- **R3** **Upgrade from the last two releases** in CI, with data in place, before every release.
- **R4** Published sizing: a table of users to vCPU, memory and disk, measured on the CI install.
- **R5** A one-command VM install (`curl … | sh` that downloads the verified release), then ready-made VM images (Azure, AWS, OVA).
- **R6** An **Essentials** profile: sign-in, console, gateway, database. Studio, Langfuse and the Grafana stack are add-ons.
- **R7** Rename what the customer sees from `loom` (`loom-admin`, the namespace, `loom-tls`) with a compatible migration for existing installs.

### M. Keeping components current (our side)

- **M1** **Component register** (`deploy/components.yaml`): for each component its image and digest, licence, upstream release feed, end-of-life date, what Posterra uses it for, the contract test that covers it, and how hard it is to replace. CI fails when `values.yaml` and the register disagree.
- **M2** **Upstream watch**: Renovate opens a pull request per component update, with its release notes and security advisories.
- **M3** **Contract tests per component**, run on a full install in CI: Keycloak sign-in and token claims, oauth2-proxy session, LiteLLM keys, budgets and the policy hook, Langflow flow run and Posterra components, Langfuse trace ingest, PostgreSQL migrations, Valkey, OPA policy evaluation, the collector, Prometheus rules, Grafana dashboards.
- **M4** **Security fast path**: a component update that fixes a known vulnerability becomes a patch release within 72 hours once its contract tests pass. Everything else rides the monthly release.
- **M5** **Image scanning** of every running image against its SBOM, in CI and daily after release, which feeds the customer's daily checks (C4).
- **M6** Each release publishes a signed **release manifest**: every image digest, the minimum version that can upgrade to it, whether it is a security release, and plain-words notes.

### C. Care in the console (the customer's side)

- **C1** **Updates page**: the running version, what's new in plain words, security fixes marked, channel (*Security patches automatically*, the default, or *Ask before every update*), and a maintenance window.
- **C2** **Safe update**: pre-flight (health, disk, certificate, a fresh backup, a supported upgrade path), backup, apply, then the same checks CI runs (sign-in, a gateway call, an agent run). If they fail, roll back, database included. Each update leaves a plain report.
- **C3** **Proven backups**: scheduled and encrypted, to local disk, S3 or Azure Blob, without stopping anything; a weekly **restore drill** into a scratch database that compares row counts. The Care page shows "Last proven restore: 2 days ago".
- **C4** **Daily checks** in plain words, each with a safe **Fix it** where one exists: certificate expiry, disk filling up, database growth, pods restarting, a component past end of life, a known vulnerability in a running image, backups not proven, sign-in or gateway settings drifted from what Posterra expects.
- **C5** **Settings that follow upgrades**: Keycloak realm and gateway defaults reconciled on upgrade instead of seeded once, without overwriting what the admin changed.
- **C6** **Support bundle**: one click, secrets removed, for whoever helps the customer.

### K. Control: stop everything, block automatically, run it like a service

- **K1** **Emergency stop.** One switch in the console header, with a reason, that refuses every model call through the gateway and every Connector Hub action. It works even when the console or the Platform API is down, because the gateway reads the stop flag directly. Scopes: everything, one workspace, one model provider or alias, all agents, all coding tools. Exempt: named break-glass keys, so the response team can still use AI to respond. Also from the command line (`deploy/stop.sh`) and from SOAR (PagerDuty, ServiceNow) through a signed webhook. Every stop and start is audited and sent to the SIEM. **Resume** is deliberate: by scope, with a reason.
- **K2** **Automatic blocking rules**: *when* a measure crosses a limit, *then* an action, for *a scope*.
  - Measures: error rate, p95 latency, cost per run, spend rate against budget, policy hits (for example ten secret blocks in ten minutes), unusual token volume, a leaked key, an agent's risk score, an overdue attestation, a provider's outage, deprecation or price change.
  - Actions: alert, slow down (rate limit), switch to the fallback model, block the agent, block the model alias, require approval before the next publish.
  - Safety: every rule starts in **monitor** mode and shows what it *would* have blocked, replayed on past data as policies are. Then it enforces, with a cooldown, a maximum number of automatic blocks per hour, a notice to the owner, and **automatic release** after a set time or only by a person. Break-glass keys are never blocked automatically.
- **K3** **AIOps**:
  - one **incident timeline** that puts updates, policy changes, model and route changes, stops and blocks next to the alerts they may have caused;
  - **Posterra's own health targets** (gateway availability and latency), so Posterra watches itself the way it watches agents;
  - SOAR **in** (stop, block, resume through signed webhooks) as well as **out**;
  - a **status page** people can read: what is stopped or degraded and why;
  - **Ask Posterra** answers "is anything wrong?" from the daily checks, the timeline and the alerts;
  - a **runbook** link in every alert.

### S. Simple to use

- **S1** **Recommended setup** in one click for a company of 50 to 500 people: Block secrets in monitor mode, approval before publishing, a budget per person, an emergency-stop break-glass key, the backup schedule.
- **S2** A **Simple / Advanced** switch. Simple hides the expert tools (Keycloak admin, Grafana, Langfuse, the gateway's own UI) and tuning settings.
- **S3** **Help on every setting**: what it does, when to change it, the safe default, inline.
- **S4** A **plain-words pass**: aliases, fallbacks, OTLP, workspace owner and the rest get plain names or a one-line explanation, and a glossary.
- **S5** **Usability tests**: five tasks, three non-technical IT admins, in the public demo, before and after S1 to S4.

### E. Reports executives read

- **E1** **Send the report**: the monthly PDF by email to a list, and a short weekly summary.
- **E2** **The answer first**: three sentences at the top (spend and why it moved, decisions waiting, savings found), from the figures, checked against them.
- **E3** **What AI bought** suggested from usage, so it isn't empty; hours saved and cost per outcome.
- **E4** Against targets: budget, last quarter, red/amber/green; a one-slide export for board packs.

### P. Posterra Code in minutes

- **P1** **Open in VS Code**: a link on Access & requests that signs the extension in with the gateway address and key, nothing pasted.
- **P2** **Automatic approval** for chosen groups, with a default budget.
- **P3** **Sign in with Microsoft** instead of a key.
- **P4** **Organisation-approved versions**: the console serves the extension version IT approved, and the extension offers "Update available, approved by your IT".
- **P5** VS Code Marketplace and Open VSX listings.
- **P6** A ready **Intune / Group Policy script** that installs the extension and sets organisation mode and the gateway address.

## Releases

| Release | Contents |
|---|---|
| **0.7.0** | Tag what is on `main` at `809dded` (R1). |
| **0.7.1** | The open security fix held for this release, install-from-release in CI (R2), out-of-date Posterra Code text, published sizing (R4). |
| **0.8.0 · Control** | Emergency stop (K1), automatic blocking rules in monitor and enforce (K2), the incident timeline and Posterra's own health targets (K3, first part), component register, upstream watch and contract tests (M1 to M3). |
| **0.9.0 · Care** | Updates page and safe update with rollback (C1, C2), proven backups (C3), daily checks (C4), release manifest (M6), upgrade tests (R3), security fast path (M4, M5). |
| **0.10.0 · Simple** | Recommended setup, Simple / Advanced, help on every setting (S1 to S4), Open in VS Code and automatic approval (P1, P2), sending the executive report with its summary (E1, E2). |
| **Later** | Settings that follow upgrades (C5), support bundle (C6), Essentials profile and VM images (R5, R6), the `loom` rename (R7), Microsoft sign-in and approved versions for Posterra Code (P3 to P6), E3, E4, SOAR in and the status page (K3, rest). |

Each release ends with the public demo and thebayesgroup.com brought up to date.

## Security

The updater (C2) and the emergency stop (K1) are the most powerful parts Posterra adds, so:

- The updater installs only **Posterra releases signed by the release workflow**, checked with cosign against the repository's identity, from the configured registry. Its Kubernetes permissions are limited to Posterra's own namespace. It can't be told to install an arbitrary chart or image.
- The stop flag can be set by platform admins, by the command line with cluster access, and by a SOAR webhook signed with a secret the admin creates. Clearing it needs a platform admin. Every change is audited.
- Automatic blocking can't block break-glass keys or the admin's own access to the console, and it has a rate limit, so a bad rule can't take everything down.

These changes need the heightened review the [development workflow](development/development-workflow.md) asks for.

## Open questions

- Hosting of release manifests and the update feed: GitHub releases (simplest) or a small signed feed on thebayesgroup.com.
- The default maintenance window (proposed: Sunday 02:00 local).
- Whether the weekly restore drill runs on small VMs by default, given the disk it needs.
