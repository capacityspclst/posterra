# Renaming loom to Posterra (0.8, step 1)

How [ADR-0025](adr/0025-easy-start-and-posterra-everywhere.md) decision 3 ("no trace of `loom`") and decision 4 (a tested migration) are carried out. This is the first change in 0.8. It lands alone, on top of the 0.7.2 tag, before any other 0.8 work.

Status: **design, with the code rename and the two riskiest migration steps proven.** Nothing is released or deployed.

## 1. The code: one repeatable script

[`scripts/rename/posterra_rename.py`](../scripts/rename/posterra_rename.py) rewrites file contents and moves files. It handles each letter case separately, so it only matches whole names and leaves words such as `bloom` alone:

| Case | Example before | After |
|---|---|---|
| `LOOM` | `LOOM_DATABASE_URL` | `POSTERRA_DATABASE_URL` |
| `Loom` | `LoomModelComponent`, `X-Loom-Trace-Id` | `PosterraModelComponent`, `X-Posterra-Trace-Id` |
| `loom` (no lower-case letter before it) | `loom-platform-admins`, `loom_platform`, `deploy/helm/loom` | `posterra-platform-admins`, `posterra_platform`, `deploy/helm/posterra` |

It keeps what ADR-0025 allows: ADR-0021, ADR-0025, the release notes of versions that shipped under the old names, the migration (`scripts/migrate-from-loom/`) and itself. `--check` lists what's left and changes nothing.

**Trial on 0.7.2 plus the admin-access fix (`9abeb8c`), discarded afterwards:** 256 files changed, 173 paths moved, and no mention left outside the kept files. The chart linted and every profile rendered. All 236 API tests passed, the starter template check passed, and the console and demo builds passed. Afterwards, `ruff format` must be run on 28 files and a few long lines wrapped, because `posterra` is longer than `loom`.

**Hand-made follow-ups, as separate commits after the script.** These are names that already exist outside the repository:

- **Tokens already issued.** Ingest tokens start with `loom_ingest_` and generated keys with `sk-loom-…`. Ingest tokens are checked only by their SHA-256 hash (`routers/usage.py`), never by prefix, so old ones keep working, and the gateway keys are opaque to LiteLLM. New ones get the new prefix. The secret detector (`policy/detect.py`) must still match both prefixes.
- **Published addresses.** The chart moves from `oci://ghcr.io/capacityspclst/posterra/charts/loom` to `…/charts/posterra`, and the release asset from `loom-X.tgz` to `posterra-X.tgz`. Releases before 0.8 stay where they are.
- **Install docs and `~/.loom`.** The installer writes credentials to `~/.posterra/access.txt` and reads the old file once, if it's there.

## 2. What an existing install holds under old names

Taken from the Spark install (0.7.1) on 2026-12-17, read-only:

| Where | What | Migration step |
|---|---|---|
| Kubernetes | namespace `loom`, Helm release `loom` (rev 46), Secrets `loom-secrets` and `loom-keycloak-realm`, `loom-tls` and `loom-ca` where used | new release `posterra` in namespace `posterra`; Secret values copied under the new names |
| Volumes | `data-loom-postgres-0`, `-clickhouse-0`, `-s3-0`, `-valkey-0`, `loom-langflow-data`, `models-loom-ollama-0` (30 GiB of models); `data-loom-prometheus-0` | moved, not copied (section 3); Prometheus starts fresh and its old volume is kept for 30 days (section 5) |
| Keycloak | realm `loom`; clients `loom-oauth2-proxy`, `loom-platform-api`, `loom-langfuse`; `loom-*` roles and groups; user `loom-admin`; token claim `loom_group_paths` | renamed in place (section 3) |
| PostgreSQL | database and role `loom_platform`; column `prompt_records.loom_key_id` | `ALTER DATABASE … RENAME`, `ALTER ROLE … RENAME` (passwords are SCRAM, which a rename keeps), and a schema-upgrade step for the column |
| Platform data | group names in `api_keys.groups` and `key_requests.groups`; agent owner `loom-admin`; internal addresses such as `http://loom-ollama:11434` (model servers) and `http://loom-mock-saas` (5 demo connections, a setting) | rewritten by an exact list of old → new values, never by find-and-replace |
| Studio | 13 of 45 saved flows use `Loom*` components (class names and embedded component code) | flow JSON rewritten by the same component map that the code rename uses |
| Gateway | 8 keys and 20 of 2,857 spend logs carry `loom_*` metadata keys | metadata keys renamed in LiteLLM's tables |
| Policies | Rego packages `loom.policies.*` and `loom.drafts.*` | nothing to migrate: stored policies have no package line, and `policy/engine.py` writes it each time it loads them into OPA |
| Metrics, traces | `loom_*` metric series in Prometheus, `loom_*` keys in Langfuse traces | not rewritten. Dashboards and alerts use the new names; old series and traces age out, as ADR-0025 says |

**Never rewritten:** the audit trail (`audit_events`), people's prompts and responses, and spend history text. The audit trail is tamper evidence, and the rest is what people wrote. Old entries keep saying `loom-admin`, which records what happened at the time.

## 3. Migration: in place, on the same cluster

`scripts/migrate-from-loom/` is the one place, besides history, that knows the old names. It runs as one command with a maintenance window of minutes:

1. **Back up.** `pg_dumpall`, the Secrets, Helm values and the realm export go to a folder only the admin can read, the same way the Spark upgrades are backed up today.
2. **Rename in Keycloak while the old install still runs.** Rename the realm, clients, roles and groups. Allow username edits for a moment, rename `loom-admin` to `posterra-admin`, and turn username edits off again. *Proven on Keycloak 26.8.2:* the user then signed in with their old password through the renamed client with its old secret, and their token carried `iss …/realms/posterra`, the renamed role and the renamed group. User IDs don't change, so nothing that refers to a user breaks.
3. **Rename in PostgreSQL.** Rename the database and role, the column, and the data in section 2's exact list. LiteLLM metadata keys and Studio flows are renamed the same way.
4. **Stop the old release and move the volumes.** Set each volume to Retain, delete the old claim, release the volume, and create a claim under the new name in `posterra` that points at it. *Proven on k3d with local-path:* a file written under `mvtest-old/data-loom-postgres-0` was read back from `mvtest-new/data-posterra-postgres-0`. Nothing is copied, so the 30 GiB of models stay put.
5. **Install `posterra`** with the old values renamed, the copied Secret values and the moved volumes. Keycloak doesn't import the realm again, because realm `posterra` now exists.
6. **Check.** Sign in, list users, make a gateway call with an existing key, run an existing agent and open the Studio flows. Only after every check passes does the migration delete namespace `loom` and the old Helm release. If a check fails, it stops and prints the rollback: rename back, re-point the volumes and `helm rollback`.

Everyone signs in once more, because the sign-in cookie name and realm address change. Passwords, keys and history stay.

**Limits:**
- On local-path storage, the folder on the node keeps its old name (`…_loom_data-loom-postgres-0`). Admins don't see it, and it is not an identifier anyone types.
- Moving to a different cluster, or to managed PostgreSQL on AKS, needs the backup-and-restore path instead. That belongs to the enterprise track (X1), not 0.8.

## 4. Tests before release

- **R3 upgrade test in CI.** Install 0.7.2 under the old names, add a user, a key, a flow, a prompt record and a model server, run the migration, then run the section 3 checks and the existing `helm test`.
- **The Spark is the first real move,** with a fresh backup, after the CI test passes and with the founder's approval.

## 5. Decisions

Founder, 2026-12-17:

1. **Names.** Namespace and Helm release `posterra`, admin account `posterra-admin`, settings prefix `POSTERRA_`.
2. **Metrics start fresh.** Prometheus starts with an empty volume under the new metric names. The migration keeps the old Prometheus volume, unattached and labelled with its delete-after date, for 30 days, then the admin deletes it. Langfuse traces keep their old keys until they age out, as ADR-0025 says.
