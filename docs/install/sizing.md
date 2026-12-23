# Sizing

How big a machine Posterra needs, from what it uses on a real install. These numbers cover Posterra itself. Models run at your providers (Azure OpenAI, Anthropic, OpenAI, Bedrock and others) unless you also host them; for models on your own GPUs, see [DGX Spark](dgx-spark.md).

## What a fresh install uses

From 0.8 a new install runs **Essentials**: sign-in, the console, the gateway, the Connector Hub and the database. Studio, traces and dashboards are [add-ons](add-ons.md). Every release's install test installs both on a fresh 4 vCPU, 16 GB Linux VM and records these numbers in its run summary. The figures below are from the install test of the Essentials change on 2026-12-23, right after the guided installer finished, before anyone signed in.

| | Essentials | With every add-on |
|---|---|---|
| Workloads | 8 | 19 |
| Memory, Posterra's pods | 1.8 GiB | 5.2 GiB |
| Memory, whole machine (with k3s and the operating system) | 3.4 GiB | 7.6 GiB |
| CPU, whole machine, at rest | about 0.1 core | about 0.6 core |
| Container images on disk | 6.3 GB | 18 GB |
| Data on disk | under 1 GB | under 1 GB |
| Storage the volumes ask for | 22 GB | 77 GB |
| Install time (images not yet downloaded) | under 2½ minutes | under 4 minutes |
| Memory limits added together (the most it can use) | 7.2 GiB | 22 GiB |

The largest parts at rest: the gateway (LiteLLM) 1.0 GiB and Keycloak 0.6 GiB in Essentials; Studio (Langflow) 1.2 GiB and Langfuse 1.4 GiB (web and worker) when you add them.

Memory grows with use: the gateway with traffic, Studio while flows run, ClickHouse and Langfuse with traces. Each part has a memory limit, so a part that needs more is restarted rather than taking memory from the rest.

## What we recommend

| You are | Run Posterra on | vCPU | Memory | Disk |
|---|---|---|---|---|
| Trying it, or a pilot with a few teams, with Essentials | One Linux VM | 4 | 8 GB | 50 GB |
| Trying it, or a pilot, with add-ons | One Linux VM | 4 | 16 GB | 100 GB |
| Running it for a department or a small organisation | One Linux VM | 8 | 32 GB | 200 GB |
| Running it for a larger organisation, or with high availability | AKS or EKS, managed PostgreSQL ([Kubernetes guide](kubernetes.md)) | 3 nodes × 8 | 3 nodes × 32 GB | per node 100 GB, plus managed storage |

- **Essentials fits in 8 GB:** it uses 3.4 GiB at rest, and its memory limits add up to 7.2 GiB. Before you add an add-on, move to 16 GB: with every add-on, a fresh install already uses 7.6 GiB before anyone signs in.
- **Disk** holds the images (more after upgrades, until old images are cleaned up) and your data: the database, traces and prompts, metrics, and uploaded files. Traces grow fastest, with every model call and flow run. Essentials asks for 20 GB for PostgreSQL and 2 GB for the cache. The add-ons ask for 20 GB each for ClickHouse and file storage, 10 GB for metrics and 5 GB for Studio. On one VM the volumes share its disk and only take what they hold; on AKS or EKS each is a cloud disk of that size.
- **CPU** matters most for Studio runs and for many people at once in the console. Model calls are mostly waiting for the provider and use little CPU in Posterra.

These recommendations come from the measured install and the limits each part has. Posterra hasn't yet been load-tested at a given number of people; until it is, watch **Health** in the console and Grafana's Posterra overview, and add memory first if pods restart with `OOMKilled`.
