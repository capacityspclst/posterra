# Essentials and add-ons

Posterra starts small. A new install runs **Essentials**:

- sign-in (Keycloak);
- the console and its API;
- the model gateway, with keys, budgets, policies and spend;
- the Connector Hub;
- the database (PostgreSQL) and its cache (Valkey).

Three **add-ons** come from the same release and the same chart. Each one is optional, and you can add it on the day you need it:

| Add-on | What it adds | Turn it on with |
|---|---|---|
| **Studio** | The visual agent builder: builders make agents from approved templates, test them in the Playground and publish them, each with its own gateway key. Also **Studio catalog** in the console. | `langflow.enabled: true` |
| **Traces** | Every agent run and model call, step by step, in Langfuse, with prompts, tools and timings. Shadow tests on **Ways to save** score their samples there. | `langfuse.enabled: true` |
| **Dashboards** | Metrics, alerts and logs for every Posterra service in Prometheus and Grafana, and sending telemetry and alerts to your own tools (the **Observability** page). | `observability.enabled: true` |

Without an add-on, the console still works. A page that needs one says what it adds and how to turn it on. Everything else, such as keys, budgets, policies, the AI ledger, coding tools and the inventory of agents run elsewhere, is part of Essentials.

## Choosing add-ons

**With the installer** ([guided installation](guided.md)), the installer asks which add-ons to install. Press Enter for Essentials, or enter numbers such as `1,3`. For an unattended install, set `POSTERRA_ADDONS` to a comma-separated list of `studio`, `traces` and `dashboards`, or to `all` or `none`.

To add one later, run the same installer again and choose it. The installer only turns add-ons on. It never removes one an install already has.

**With Helm**, set the add-on's setting in your values file:

```yaml
langflow: { enabled: true }       # Studio
langfuse: { enabled: true }       # Traces
observability: { enabled: true }  # Dashboards
```

Then run your usual `helm upgrade`. Your data and settings stay.

**Profiles:** the DGX Spark and enterprise profiles turn on all three, because people who choose them usually want the full set. Set any of them to `false` in your own values to leave it out.

## What upgrades do

Each setting is `auto` unless you choose `true` or `false`:

- **`auto` on a new install:** off, so a new install is Essentials.
- **`auto` on an upgrade:** on if the install already runs the add-on. An install from before 0.8, which ran every add-on, keeps all of them.
- **`true` or `false`:** always that.

`auto` looks at the cluster during the upgrade. When you render the chart without a cluster, such as with `helm template` or a GitOps tool, it finds nothing and turns add-ons off, so set `true` or `false` there.

The [migration from the old names](upgrade-and-remove.md#upgrading-from-07-or-earlier-the-old-loom-names) writes out the add-ons the old install ran, so a moved install keeps them.

## Turning an add-on off

Set it to `false` and upgrade. The add-on's pods stop. Its volumes (Studio's files, the traces database, metrics) are kept by Kubernetes until you delete them, so turning it on again later finds the data. Agents published from Studio stop running while Studio is off, because Studio runs them.

## Size

Each add-on needs more memory and disk. The [sizing guide](sizing.md) lists what Essentials and the full set use on a fresh install. Every release's install test measures both.
