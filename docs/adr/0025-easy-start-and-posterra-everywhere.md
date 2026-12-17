# ADR-0025: Easy start first, and Posterra everywhere

**Status:** Accepted · **Date:** 2026-12-17 · Plan: [runs-itself.md](../runs-itself.md) · Supersedes part of [ADR-0021](0021-rename-to-posterra.md)

## Context

The founder's goal for Posterra and Posterra Code is to be easy to use and set up for IT departments that aren't very technical, while still supporting the most complex use cases.

A review on `main` at `e2740f8` (0.7.1 plus comments) found that what stops a small team comes first, not last:

- **A heavy start.** A new install runs about 20 pods and downloads 18 GB of images, and needs at least 16 GB of memory. Langfuse, ClickHouse and the Grafana stack are installed even when nobody uses them. Each can already be switched off in the chart.
- **Install prerequisites.** The VM install needs a public IP address, ports 80 and 443 open to the internet for Let's Encrypt, and a wildcard DNS record, and starts from an unpacked source archive. Many small teams run internal-only servers.
- **Two names.** [ADR-0021](0021-rename-to-posterra.md) renamed what people see and kept the codename `loom` for internal identifiers. Admins still meet it every day: they sign in as `loom-admin`, run `kubectl -n loom`, create `loom-tls` and set `LOOM_*` settings. Loom is also another company's trademark.
- **Setup choices are left to the admin,** and Posterra Code takes six steps to start.
- **The complex end isn't proven yet.** The enterprise profile (AKS, Entra ID, managed PostgreSQL, high availability) has never run on real infrastructure, nothing has been load-tested, upgrades aren't tested, and there is no documented install for internal-only networks that use a private registry.

The plan in [runs-itself.md](../runs-itself.md) put Control first, then Care, then Simple, and left the Essentials profile, the one-command install and the rename for later.

## Decision

**1. Easy start comes first.** Releases are 0.8 Easy start, 0.9 Care and 0.10 Control and depth. A separate enterprise track proves the complex cases alongside them. The emergency stop (K1) moves into 0.8, because a small team needs it as much as a large one.

**2. Simple by default, deep on demand.** One product, one chart, one code base. Small teams start with **Essentials**: sign-in, the console and its API, the gateway, the database and cache. Studio (the agent builder), traces (Langfuse and ClickHouse) and dashboards (the Grafana stack) are **add-ons** that the same chart installs when switched on. The guided installer offers Essentials by default and the full set as one choice. Enterprise installs switch on what they need, with the same tests behind every combination. There is no separate edition for either end.

**3. No trace of `loom`.** Every identifier becomes Posterra: the Helm chart and release, the Kubernetes namespace, the `loom_platform` package, `LOOM_*` settings, the internal-token header, the Keycloak realm, groups and the `loom-admin` account, the local hostnames, Secrets, ConfigMaps, labels, database names and roles, metric names, trace and spend metadata keys, and the published chart's address. This replaces ADR-0021's decision to keep the codename internally. It ships first in 0.8, before the rest of 0.8 and before there are customer installs to move.

Only three places may still say `loom`, all as records of the past:
- ADR-0021 and this ADR;
- release notes for versions that shipped with the old names;
- the migration that moves an install from the old names, which has to recognise them.

**4. Existing installs move with a tested migration.** The migration takes a backup first. It then installs Posterra under the new names, restores the databases with renamed databases, roles and metadata keys, moves file storage, and checks sign-in, a gateway call and an agent run. Only then does it remove the old namespace. People keep their accounts, passwords, keys and history. Everyone signs in again once, because the sign-in address changes. Traces recorded before the move keep their old metadata keys until they age out. The upgrade test (R3) runs this migration from 0.7.1 in CI before 0.8 is released, and the founder's Spark install is the first real move.

**5. Easy is measured.** Each release records:
- the time to install on a fresh VM with one command, with a target of 15 minutes;
- the time to the first governed AI call, with a target of 30 minutes from the start;
- the time from key approval to a developer working in Posterra Code, with a target of 5 minutes.

After 0.8, three IT admins who aren't specialists try five tasks in the demo (S5).

**6. Publishing to the VS Code Marketplace doesn't block progress.** The trademark search is still in flight. Until it clears, Posterra Code ships as signed GitHub releases and as a download from the console.

## Consequences

- A small team can try Posterra on an 8 GB machine without public DNS, and add the agent builder, traces or dashboards later.
- The rename touches about 3,570 mentions in 256 files and every running install. It has to land alone, before other 0.8 work, so that other branches don't conflict with it. Its migration is the riskiest change in 0.8 and gets the heightened review the [development workflow](../development/development-workflow.md) asks for.
- Dashboards and alerts built on `loom_*` metric names must be updated. Posterra's own dashboards and rules are updated with the rename, and the release notes say so.
- The console must work when an add-on is missing. It says what the add-on adds and how to turn it on, instead of failing.
- Enterprise claims wait for the enterprise track's evidence: a real AKS install with Entra ID and managed PostgreSQL, then a load test.
