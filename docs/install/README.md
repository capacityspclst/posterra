# Installing Posterra

This guide walks you through installing Posterra from nothing to a working agent, one step at a time. Pick the page that matches where you are installing, follow it top to bottom, then go to [First steps](first-steps.md).

## Choose your path

| Where Posterra will run | Guide |
|---|---|
| Azure Kubernetes Service | [Guided install on AKS](guided.md#azure-kubernetes-service-aks) |
| Amazon Elastic Kubernetes Service | [Guided install on EKS](guided.md#amazon-elastic-kubernetes-service-eks) |
| One Linux VM | [Guided install on a Linux VM](guided.md#one-linux-vm) |
| Another Kubernetes cluster or a customized deployment | [Advanced Kubernetes installation](kubernetes.md) |
| A laptop or workstation | [Local development and evaluation](local.md) |
| An NVIDIA DGX Spark | [GPU and shared-model profiles](dgx-spark.md) |

## What you end up with

```mermaid
flowchart LR
    B([Your browser]) --> T[Ingress<br/>Traefik or your controller]
    T --> A[auth.&lt;domain&gt;<br/>Keycloak sign-in]
    T --> S[studio.&lt;domain&gt;<br/>Posterra Studio]
    T --> C[console.&lt;domain&gt;<br/>Admin console]
    T --> G[gateway.&lt;domain&gt;<br/>AI gateway]
    T --> L[traces.&lt;domain&gt;<br/>Langfuse]
    G --> M[(Models<br/>Ollama · vLLM · cloud)]
```

One Kubernetes namespace (`posterra`) holds it all. A new install runs **Essentials**, about 8 pods: sign-in, the console and its API, the gateway, the Connector Hub and the databases. Studio, traces and dashboards are [add-ons](add-ons.md) from the same chart, about 20 pods with all three. Every URL is `<service>.<base domain>`. On a laptop the base domain is `posterra.localtest.me`, a public name that always points at your own machine, so there is nothing to configure in DNS.

## The pages in this guide

1. [Guided installation](guided.md): set up AKS, EKS, or a single Linux VM and choose the initial password.
2. [DGX Spark](dgx-spark.md): local GPU models, or sharing a Spark that already serves a model.
3. [Kubernetes (enterprise)](kubernetes.md): your own cluster, TLS, Entra ID, managed databases.
4. [First steps](first-steps.md): sign in, check health, add people, connect a cloud model, build and publish a first agent.
5. [Upgrade, back up and remove](upgrade-and-remove.md).
6. [Essentials and add-ons](add-ons.md): what a new install runs, and adding Studio, traces or dashboards.
7. [Troubleshooting](troubleshooting.md): the problems people actually hit, and the fix for each.

The reference for every profile and setting stays in [deploy/README.md](../../deploy/README.md).
