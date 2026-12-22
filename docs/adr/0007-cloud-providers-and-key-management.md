# ADR-0007: Cloud LLM providers and central key management

**Status:** Accepted · **Date:** 2026-11-30

## Context

Phase 1 runs only local models (vLLM, Ollama), and each published agent gets its own LiteLLM key with a token budget. Admins now need two more things:

1. Adding frontier and cloud providers (Anthropic, OpenAI, Azure OpenAI, AWS Bedrock, Google Vertex AI, Gemini, Databricks, Groq, Mistral and others) should be a short form in the console, not a LiteLLM config edit.
2. Keys for people, workspaces and services, not only agents, managed in one place: issued, scoped to aliases, given budgets, rate limits and expiry, blocked, rotated and revoked, with an audit trail.

We still use only LiteLLM's open source features ([ADR-0001](0001-builder-and-runtime.md), [architecture §4.2](../architecture.md#42-ai-gateway-litellm-proxy)).

## Decision

**Providers**

- A **provider catalog** in the Platform API (`posterra_platform/providers.py`) describes each provider: the form fields, which are secret, how they map to LiteLLM `litellm_params`, and how to list its models. Adding a provider is one catalog entry, with no console change.
- A connected provider account is a `ModelServer` of kind `cloud` plus a `ProviderConfig`. Its models are ordinary `Model` rows, so aliases, fallbacks, keys and the reconcile loop treat local and cloud models the same way. An alias can mix them, for example Claude first with a local model as fallback.
- **Credentials are write-only.** They are encrypted at rest with the Platform API's Fernet key and passed to LiteLLM when deployments are created (LiteLLM stores them encrypted with its salt key, `store_model_in_db`). The API returns only "set" and the last four characters. Changing a credential bumps a revision, and the reconcile loop then replaces the affected deployments (it adds the new one before deleting the old one, so there is no gap).
- **Test connection** runs in two steps. It checks the sign-in against the provider's model list where there is one. Then it makes one real call through LiteLLM's `/health/test_connection`, so request signing for Bedrock and service-account sign-in for Vertex use LiteLLM's code, not ours.
- **Discover models** lists the provider's own models for OpenAI, Anthropic, Gemini, Databricks, Groq, Mistral, xAI, OpenRouter and OpenAI-compatible endpoints. For Azure (deployments are only visible through the management API), Bedrock and Vertex, it shows suggested models plus a free-text model id.

**Budgets in dollars** (John's choice, 2026-11-30)

- LiteLLM gives each key a single budget number, counted in money. Budgets are now in **US dollars** for keys, agents and workspaces.
- Cloud models count at LiteLLM's built-in price list. Admins can set a price per model (or a `base_model` to price it as) for custom deployments such as Azure deployment names and Databricks endpoints.
- Local models count at a **set price per million tokens** (default $1, editable on the Gateway page), so a budget still limits GPU use. Existing agent token budgets are converted once at that same rate, which changes nothing in the gateway.

**Keys**

- New `ApiKey` records for **people, workspaces and services**. Agent keys stay on `Agent` but appear in the same list and take the same actions, except revoke (retiring the agent does that).
- Every key is scoped to **aliases**, never to raw model names. An empty list would mean "all models" in LiteLLM, so it is refused.
- A user key sets LiteLLM `user_id` to the Keycloak username. Workspace keys, and user or service keys tied to a workspace, are placed in the workspace's LiteLLM **team** (`ws-<slug>`). The team carries the **workspace budget**, its limits and its allowed aliases.
- LiteLLM metadata on every key: `posterra_owner_type`, `posterra_owner`, `posterra_workspace`, and `posterra_key_id`, which stays the same across rotations. Logging and discovery features can filter on these.
- The key is **shown once** and never stored. Only LiteLLM's hashed token id and a short hint are kept.
- **Rotation** is built in the Platform API, because LiteLLM's `/key/regenerate` is an enterprise feature. Posterra issues a new key with the same scope and limits, marks the old one `retiring`, and a background sweep deletes it when the grace period ends (0 minutes to 7 days). Agents fetch their key at run time, so rotating an agent key needs no change in Studio.
- **Audit:** issue, change, block, unblock, rotate, revoke, team and pricing changes are all written to the Posterra audit log, with no secrets. Each key's Activity view shows its history across rotations and its recent calls.

## Consequences

- Moving an alias from a local model to Claude, or back, is a console change with no agent change. This is the Phase 5 exit check, available early.
- Admins never edit LiteLLM config or touch provider keys outside Posterra. The LiteLLM UI stays break-glass only.
- Data classification is not enforced yet: any alias can point at a cloud model. PII redaction and "Restricted data stays local" policy remain Phase 2 and Phase 5 work and should land before real company data goes to cloud providers.
- Enterprise profile: provider credentials currently live in the Platform API database (encrypted). Reading them from Azure Key Vault or OpenBao through External Secrets is a follow-up.
- Self-service "my keys" for builders is not built. Admins issue keys and hand them over.
- Enterprise LiteLLM features that would replace parts of this (key regenerate, audit logs, secret manager integration) are listed in the [backlog](../mvp-plan.md#backlog-to-do-later).
