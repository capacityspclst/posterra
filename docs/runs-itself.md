# Posterra that runs itself: the plan

**Status:** Accepted, order revised 2026-12-17 · **Date:** 2026-12-15 · Decisions in [ADR-0024](adr/0024-posterra-cares-for-itself.md) and [ADR-0025](adr/0025-easy-start-and-posterra-everywhere.md)

## Revised 2026-12-17: easy start first

The founder's goal is for Posterra and Posterra Code to be easy to use and to set up for IT departments that aren't very technical, while still supporting the most complex use cases. A review on `main` at `e2740f8` found that what stops a small team should come first, not last. The founder decided (ADR-0025):

1. **Easy start first.** The releases are 0.8 Easy start, 0.9 Care and 0.10 Control and depth, with an enterprise track (X) alongside them. The [table below](#releases) is the current order.
2. **Essentials by default.** A new install starts with sign-in, the console, the gateway and the database. Studio, traces and dashboards are add-ons from the same chart.
3. **No trace of the old name.** The rename (R7) covers every identifier, not only what people see. It ships first in 0.8, with a tested migration for existing installs.
4. **Enterprise validation on real AKS** happens when the founder is ready to fund a test subscription.
5. **The Marketplace waits for the trademark search,** and nothing else waits for it.

What a small team runs into today, and which item fixes it:

| Today | Fixed by |
|---|---|
| About 20 pods and 18 GB of images, at least 16 GB of memory, even with no need for the agent builder, traces or dashboards | Essentials (R6), target 8 GB |
| The VM install needs a public IP address, ports 80 and 443 open to the internet, a wildcard DNS record and an unpacked source archive | One-command install with an internal option (R5) |
| The old internal name in the admin account, the namespace, Secrets and settings | No trace of the old name (R7) |
| Every governance choice left to the admin | Recommended setup (S1) |
| Posterra Code takes six steps: request a key, wait, download, install, paste the address, paste the key | Open in VS Code and automatic approval (P1, P2) |
| Upgrades and backups from a terminal | Care (0.9) |

What the complex end still needs to show is listed under [X. Proven at scale](#x-proven-at-scale).

### How we measure easy

Each release's install test records three times:

- **Install:** from one command on a fresh VM to the console. Target: 15 minutes.
- **First governed AI call:** from the start of the install to a model call through the gateway with a policy applied. Target: 30 minutes.
- **Posterra Code:** from key approval to a developer running a task. Target: 5 minutes.

After 0.8, three IT admins who aren't specialists try five tasks in the public demo (S5), and again after 0.10.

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
- **R5** A **one-command VM install**: a short script attached to each release downloads that release, checks its checksum and signature, and runs the guided installer. It offers three ways to reach Posterra:
  - a public name with Let's Encrypt, as today;
  - the organisation's own certificate;
  - **internal only**, with no public DNS and no open ports: Posterra creates its own certificate authority and gives the admin a file to trust on their devices, or uses an automatic name that points at the VM's address.

  Ready-made VM images (Azure, AWS, OVA) come later.
- **R6** **Essentials**, the default for new installs: sign-in, the console and its API, the gateway, PostgreSQL and Valkey, with a target of 8 GB of memory.
  - **Add-ons:** Studio (the agent builder), traces (Langfuse with ClickHouse and file storage) and dashboards (Prometheus, Grafana, Loki, Tempo). Each is turned on through the installer or a values setting, and from the console once the care service exists (0.9).
  - **Missing add-ons:** the console works without them. Pages that need one say what it adds and how to turn it on.
  - **Measured:** the install test measures Essentials and the full set.
- **R7** **No trace of the old name** (ADR-0025). Every identifier becomes Posterra:
  - the chart, release and namespace;
  - the Python package and `POSTERRA_*` settings;
  - the internal-token header;
  - the Keycloak realm, groups and `posterra-admin`;
  - the local hostnames;
  - Secrets, ConfigMaps and labels;
  - database names and roles;
  - metric names, and trace and spend metadata keys;
  - the published chart's address.

  The only remaining mentions are records of the past: ADR-0021 and ADR-0025, release notes for versions that shipped with the old names, and the migration itself.

  **The migration** takes a backup first. It then installs under the new names, restores the databases with renamed databases, roles and metadata keys, moves file storage, and checks sign-in, a gateway call and an agent run before it removes the old namespace. People keep their accounts, passwords, keys and history, and sign in again once.

  CI runs the migration from 0.7.1 with data in place. The founder's Spark install is the first real move.

### X. Proven at scale

The complex end is supported only where there is evidence for it. Each item ends with a run summary and a row in [feature validation](feature-validation.md).

- **X1** The **enterprise profile on real AKS** with Entra ID sign-in, managed PostgreSQL, the organisation's certificate and three nodes, installed from the release and checked with the same sign-in, gateway and agent checks as the install test. This happens when the founder makes a test subscription available.
- **X2** A **load test**: concurrent console users, gateway calls per second through the policy hook, and Studio runs. It replaces "not yet load-tested" in [sizing](install/sizing.md) with numbers of people.
- **X3** **Internal-only and offline installs**: images from a private registry or mirror, an outbound proxy, no internet from the cluster, and the organisation's certificate authority. Documented and tested on a VM with outbound access blocked.
- **X4** **High availability**: more than one replica for the console, its API, the gateway and sign-in, with disruption budgets, plus a tested node loss on the X1 cluster.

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
| **0.7.2** | An honest baseline: feature validation re-run on 0.7.1 and Beta labels updated to match; the install guide's sizing line and the My workspace guide brought up to date; the demo home page's overlapping owner and badge fixed. |
| **0.8.0 · Easy start** | First, alone: **no trace of the old name** (R7, merged December 22 in #86) with its migration, tested from 0.7.1 in CI (the first part of R3). Then **Essentials** with add-ons (R6); a **one-command install** that also works without public DNS (R5, first part); **recommended setup** (S1); **Open in VS Code** and **automatic approval** (P1, P2); the **emergency stop** (K1). |
| **0.9.0 · Care** | Updates page and safe update with rollback (C1, C2), one-click add-ons from the console, proven backups (C3), daily checks (C4), component register, upstream watch and contract tests (M1 to M3), release manifest (M6), upgrade tests from the last two releases (R3), security fast path (M4, M5). |
| **0.10.0 · Control and depth** | Automatic blocking rules in monitor and enforce (K2), the incident timeline and Posterra's own health targets (K3, first part), Simple / Advanced and help on every setting (S2 to S4), sending the executive report with its summary (E1, E2). |
| **Alongside** | The enterprise track, X1 to X4, as the founder makes infrastructure available. |
| **Later** | Settings that follow upgrades (C5), support bundle (C6), ready-made VM images (R5, rest), Microsoft sign-in and approved versions for Posterra Code (P3, P4, P6), the Marketplace listings once the trademark search clears (P5), E3, E4, SOAR in and the status page (K3, rest). |

Each release ends with the public demo and thebayesgroup.com brought up to date, and records the three times in [How we measure easy](#how-we-measure-easy).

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
