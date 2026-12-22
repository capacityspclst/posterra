# ADR-0009: A Posterra-owned record of prompts for legal discovery

**Status:** Accepted · **Date:** 2026-11-30

## Context

Posterra needs an admin tool for legal discovery: search and review every prompt and response by person, key, agent, workspace, date and topic, place legal holds, and export with a chain of custody. Only a dedicated role may use it.

Prompts and responses already reach Langfuse (traces) and LiteLLM (spend logs, without content). Neither is a sound legal record:

- Langfuse traces can be sampled (the OpenTelemetry design tail-samples), project members can delete them, its retention deletes on a timer with no notion of a hold, and its content capture can be turned off per workspace.
- LiteLLM spend logs don't keep content unless told to, have no holds, and belong to the gateway's own schema.

## Decision

- The **Platform API keeps its own prompt record store** in its PostgreSQL database (`prompt_records`), written by a small LiteLLM callback (`posterra_prompt_record.py`) for every chat/completion call, success or failure, including calls to cloud providers. Langfuse stays the builders' tracing tool and is not the record.
- Records are **append-only and hash-chained**: each record stores the SHA-256 of its identity and content fields and a chain hash over the previous record. Any later edit, deletion or insertion breaks the chain, which the console checks on demand and every export carries.
- **Retention** blanks the content of expired records that no active **legal hold** covers, and keeps the row and its hashes, so the chain still verifies. Holds are saved filters (person, key, agent, workspace, dates, words) plus hand-picked records, so records recorded later that match a hold are held too. Topic matches can't define a hold, because they aren't deterministic.
- **Search**: PostgreSQL full text for words and **pgvector** with the existing `embed-default` alias (bge-m3) for topics. Embedding runs in the background in small batches through the gateway.
- **Access**: a dedicated Keycloak role, `posterra-compliance` (group `posterra-compliance-officers`). Platform admins don't have it unless someone adds them, and builders never do. The console shows compliance officers only the Legal discovery page. Discovery is not reachable through Studio's host.
- **Audit**: every discovery call (searches with their filters, views, holds, exports, integrity checks and refused attempts) goes to the audit log with the matter it was made for. Platform admins see that discovery happened and by whom, but not what was searched, in case an investigation concerns an admin.
- **Export**: a ZIP with `records.jsonl`, `custody.json` (all discovery actions for the matter), `manifest.json` (SHA-256 of every file, criteria, counts) and `manifest.sig` (HMAC with a key derived from the installation's encryption key), plus instructions for verifying it. Every export is registered with its hashes.

## Consequences

- A second copy of prompt content exists, in PostgreSQL. It is protected by the role, the audit log and retention, but anyone with database access can read it (as with Langfuse and ClickHouse today). Column encryption would block full-text search; it is a follow-up if required.
- Memory cost on the DGX Spark is close to nothing (no new service; one HNSW index in the existing PostgreSQL). Disk grows by roughly 10 KB per call including the vector and indexes; 1 million calls is about 10 GB.
- The record is what the gateway saw. If PII redaction runs before the model call, the record holds the redacted prompt.
- If the Platform API is down, the callback queues up to 20,000 calls in memory and retries; beyond that, or if the gateway restarts while the queue is full, calls are lost and logged. Reconciling against LiteLLM's spend logs to detect gaps is a follow-up.
- Granting `posterra-compliance` is itself an audited user change, but a platform admin can grant it to themselves. Organizations that need strict separation of duties should manage that group in Entra ID, outside Posterra.
