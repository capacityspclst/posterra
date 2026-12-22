# Legal discovery

Compliance officers can search and review every prompt and response that went through the Posterra gateway, place legal holds, and export records with a chain of custody. It lives in the admin console under **Legal discovery**. The design and its trade-offs are in [ADR-0009](adr/0009-legal-discovery-record-store.md).

## Who can use it

Only members of the Keycloak group `posterra-compliance-officers` (realm role `posterra-compliance`). Platform admins don't have it by default. To give someone access, open **Users** in the console, edit the person and tick **Compliance officer**, or with Entra ID map an Entra group to `posterra-compliance-officers`. A compliance officer who isn't a platform admin sees only the Legal discovery page.

Everything a compliance officer does is recorded in the audit log against a **matter** (case reference) that they must enter first. Platform admins see these events on the Activity page without their details.

## How records are captured

```mermaid
flowchart LR
    A[Agent or app] --> GW[LiteLLM gateway]
    GW --> M[Model]
    GW -- callback, batched --> PAPI[Platform API<br/>/internal/prompt-records]
    PAPI --> PG[(PostgreSQL<br/>prompt_records, hash chain)]
    PAPI -- background --> E[embed-default<br/>bge-m3] --> V[(pgvector index)]
    GW -. traces .-> LF[Langfuse]
```

Each record keeps: time, request id, status, person (when the key belongs to a person), key name, key hash and Posterra key id (stable across rotations), agent and workspace, model alias and model, provider, the prompt messages, the response, tokens and cost. For agent keys the agent's builder is noted separately (`meta.agent_owner`); they aren't recorded as the person who sent the prompt.

Embedding calls aren't recorded unless `platform.discovery.recordEmbeddingCalls` is true.

## Searching

- **People, keys, agents, workspaces, models, dates**: exact filters. A key can be its name, its Posterra key id or its LiteLLM hash.
- **Words**: full-text search. `"quoted phrase"`, `OR`, and `-word` to exclude. Words are matched as written (no stemming), so search for `merger OR mergers` if needed.
- **Topic**: describe what you're looking for; records are ranked by meaning using the embedding model. The minimum match slider trades recall for precision. Records are indexed a few seconds after they're recorded.

## Legal holds

Place a hold from a set of search results (its filters become the hold) and add single records from the record view. While a hold is active, retention never purges what it covers, including records that arrive later and match. Releasing a hold needs a reason, which is recorded.

## Retention

`platform.discovery.retentionDays` (default 365, 0 = forever). Every `retentionIntervalHours` the Platform API blanks the prompt, response and topic vector of expired records that no active hold covers. The record's metadata and hashes stay, so the integrity chain still verifies and an export shows that a record existed and was purged.

## Exports

An export is a ZIP:

| File | Contents |
|---|---|
| `records.jsonl` | One record per line, with `content_sha256`, `prev_chain_sha256` and `chain_sha256` |
| `custody.json` | Every discovery action recorded for the matter, ending with this export |
| `manifest.json` | Who, when, matter, criteria, counts, and the SHA-256 of each file |
| `manifest.sig` | HMAC-SHA256 of the manifest with this installation's export key |
| `VERIFY.txt` | How to check all of it |

The console's **Exports** tab lists every export with its file hash and can check a manifest and signature. **Mask PII** on export (API flag `redact_pii`) masks emails, phone, card and SSN-like numbers; the stored records are never changed. Exports are limited to `exportMaxRecords` (default 5,000) at a time to keep the Platform API's memory small; split larger matters by date.

## Integrity

**Integrity > Check the whole chain** recomputes every record's content hash and chain link. It reports records that were changed, removed or inserted after the fact.

## Settings

```yaml
platform:
  discovery:
    enabled: true
    role: posterra-compliance
    group: posterra-compliance-officers
    retentionDays: 365
    retentionIntervalHours: 6
    embeddingAlias: embed-default
    embeddingDims: 1024        # must match the embedding model
    recordEmbeddingCalls: false
    exportMaxRecords: 5000
```

`embeddingDims` fixes the size of the pgvector column when it is first created. To change embedding models later, drop the `vec` column of `prompt_embeddings`, clear `prompt_records.embedded_at`, and restart the Platform API to re-index.

## Resources on the DGX Spark

No new pods. The callback adds a few MB to LiteLLM; the Platform API's background indexer embeds 16 records at a time through the already-loaded bge-m3. PostgreSQL holds the records and one HNSW index; plan for about 10 KB of disk per call.

## API

All under `/api/discovery`, compliance role required: `overview`, `facets`, `search` (POST), `records/{id}?matter=`, `holds` (GET, POST), `holds/{id}/records`, `holds/{id}/release`, `export` (POST, returns the ZIP), `exports`, `exports/verify`, `integrity`, `audit`. The gateway posts to `/internal/prompt-records` with the internal token.
