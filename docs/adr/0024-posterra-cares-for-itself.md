# ADR-0024: Posterra cares for itself, and can be stopped in one step

**Status:** Proposed · **Date:** 2026-12-15 · Plan: [runs-itself.md](../runs-itself.md)

## Context

On 2026-12-15 the founder set Posterra's next direction: simple enough for a small IT department that isn't very technical, easy to keep current when its components release, little ongoing care, a kill switch that stops all activity, and automatic blocking of agents and models by criteria the admin sets.

Posterra is built from about twenty third-party components pinned by tag in the Helm chart. Upgrades are run from a terminal, backups are taken by hand with the cluster stopped, and no release has ever been published with images. Posterra can switch off one agent, freeze agents whose owner left and block leaked keys, but it can't stop everything at once, and its health targets only alert. The gateway's policy hook fails open when the Platform API is unreachable, which is right for availability but means a stop that relies on it fails exactly when things are going wrong.

## Decision

**1. One version, tested together.** A customer runs one Posterra version. Every component is pinned by image digest in a component register (`deploy/components.yaml`) that records its licence, end of life, upstream feed and contract test. Upstream updates arrive as pull requests from a bot and merge only when the component's contract tests pass on a full install. Security fixes ship as patch releases within 72 hours; other updates ride the monthly release. Each release publishes a signed manifest of its digests, the oldest version that may upgrade to it, and whether it is a security release.

**2. Posterra updates itself, safely.** A care service in Posterra's namespace checks the release feed, and applies an update only after a pre-flight check and a backup. It then runs the same post-install checks as CI and rolls back, database included, if they fail. It installs only charts and images signed by Posterra's release workflow (cosign, keyless, checked against the repository identity), and its Kubernetes permissions are limited to Posterra's namespace.

**3. Default update policy.** Security releases install automatically in the customer's maintenance window. Feature releases wait for a platform admin. Admins can choose to be asked for every update.

**4. Backups are proven.** Backups are scheduled, encrypted and taken without downtime, and a restore drill into a scratch database checks them regularly. The console shows when a backup was last proven.

**5. An emergency stop that doesn't depend on the console.** The stop state is written to Valkey, which the gateway already uses, as well as to PostgreSQL for the audit record. The gateway's pre-call hook reads it **before** it asks for policies, and **fails closed while a stop is set**, whether or not the Platform API answers. The Connector Hub refuses actions under the same flag. Stops are scoped (everything, a workspace, a provider or alias, agents, coding tools), exempt named break-glass keys, and can be set from the console, a command-line script with cluster access, or a signed SOAR webhook. Only a platform admin clears one, with a reason.

**6. Automatic blocking is a rule with a monitor mode.** A blocking rule pairs a measure (the health-target measures, spend rate, policy hits, token volume, leaked keys, risk score, attestation, provider events) with an action (alert, rate limit, switch to fallback, block an agent, block an alias, require approval) for a scope. Every rule starts in monitor mode and is replayed on past data, as policies are. Enforcement has a cooldown, an hourly limit on automatic blocks, a notice to the owner, and release after a set time or by a person. Break-glass keys and admins' console access are never blocked automatically.

## Consequences

- Customers stop seeing components and versions they don't need to understand, and stay patched without a terminal.
- The maintainers take on the register, the contract tests and a monthly release. Contract tests make component replacement (for example after a licence change) a tested change, not a rewrite.
- The care service and the stop are new high-privilege paths; they need heightened review and their own tests, including failure of the Platform API, Valkey and the registry.
- A stop that fails closed can stop work by mistake. Break-glass keys, scoped stops and a deliberate resume limit the damage.
- Updating from inside the cluster doesn't fit installs managed by GitOps tools. Those customers turn the care service's updates off and take the same signed releases through their own pipeline.
