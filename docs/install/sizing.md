# Sizing

How big a machine Posterra needs, from what it uses on a real install. These numbers cover Posterra itself. Models run at your providers (Azure OpenAI, Anthropic, OpenAI, Bedrock and others) unless you also host them; for models on your own GPUs, see [DGX Spark](dgx-spark.md).

## What a fresh install uses

From 0.8 a new install runs **Essentials** unless you choose [add-ons](add-ons.md). The install test now measures Essentials and the full set separately, and this page gets both tables from the 0.8 install test. The table below is the full set, which every install ran before 0.8.

Measured by the [install test](../runbooks/releasing.md) on a fresh 4 vCPU, 16 GB Linux VM, right after the guided installer finished (Posterra 0.7.1 release candidate, 2026-12-16). Every release's install test records the same table in its run summary.

| | Measured |
|---|---|
| Memory, Posterra's pods | 5.1 GiB |
| Memory, whole machine (with k3s and the operating system) | 7.3 GiB |
| CPU, whole machine | about 1 core, settling |
| Container images on disk | 18 GB |
| Data on disk | under 1 GB |
| Install time (images not yet downloaded) | under 3 minutes |

The largest parts at rest: Studio (Langflow) 1.2 GiB, the gateway (LiteLLM) 1.1 GiB, Langfuse 1.4 GiB (web and worker), Keycloak 0.6 GiB.

Memory grows with use: Studio while flows run, the gateway with traffic, ClickHouse and Langfuse with traces. Each part has a memory limit, and together they may use up to 22 GiB at their busiest.

## What we recommend

| You are | Run Posterra on | vCPU | Memory | Disk |
|---|---|---|---|---|
| Trying it, or a pilot with a few teams | One Linux VM | 4 | 16 GB | 100 GB |
| Running it for a department or a small organisation | One Linux VM | 8 | 32 GB | 200 GB |
| Running it for a larger organisation, or with high availability | AKS or EKS, managed PostgreSQL ([Kubernetes guide](kubernetes.md)) | 3 nodes × 8 | 3 nodes × 32 GB | per node 100 GB, plus managed storage |

- **Don't go below 16 GB:** a fresh install already uses 7.3 GiB before anyone signs in.
- **Disk** holds the images (18 GB, more after upgrades until old images are cleaned up) and your data: the database, traces and prompts, metrics, and uploaded files. Traces grow fastest, with every model call and flow run. The volumes ask for 77 GB in all (20 GB each for PostgreSQL, ClickHouse and file storage, 10 GB for metrics, 5 GB for Studio, 2 GB for the cache). On one VM they share its disk and only take what they hold; on AKS or EKS each is a cloud disk of that size.
- **CPU** matters most for Studio runs and for many people at once in the console. Model calls are mostly waiting for the provider and use little CPU in Posterra.

These recommendations come from the measured install and the limits each part has. Posterra hasn't yet been load-tested at a given number of people; until it is, watch **Health** in the console and Grafana's Posterra overview, and add memory first if pods restart with `OOMKilled`.
