# Renaming loom to Posterra (0.8, step 1)

How [ADR-0025](adr/0025-easy-start-and-posterra-everywhere.md) decision 3 ("no trace of `loom`") and decision 4 (a tested migration) are carried out. This is the first change in 0.8. It lands alone, on top of the 0.7.2 tag, before any other 0.8 work.

Status: **the rename is applied (December 22, on the 0.7.2 tag `ecd3beb`), and the migration is built and tested locally.** Nothing is released or deployed yet.

## 1. The code: one repeatable script

[`scripts/rename/posterra_rename.py`](../scripts/rename/posterra_rename.py) rewrites file contents and moves files. It handles each letter case separately, so it only matches whole names and leaves words such as `bloom` alone:

| Case | Example before | After |
|---|---|---|
| `LOOM` | `LOOM_DATABASE_URL` | `POSTERRA_DATABASE_URL` |
| `Loom` | `LoomModelComponent`, `X-Loom-Trace-Id` | `PosterraModelComponent`, `X-Posterra-Trace-Id` |
| `loom` (no lower-case letter before it) | `loom-platform-admins`, `loom_platform`, `deploy/helm/loom` | `posterra-platform-admins`, `posterra_platform`, `deploy/helm/posterra` |

It keeps what ADR-0025 allows: ADR-0021, ADR-0025, this record, the release notes of versions that shipped under the old names, the migration (`scripts/migrate-to-posterra/`, a folder whose name doesn't say `loom`, so links to it survive the rename) and itself. `--check` lists what's left and changes nothing.

**Trial on 0.7.2 plus the admin-access fix (`9abeb8c`), discarded afterwards:** 256 files changed, 173 paths moved, and no mention left outside the kept files. The chart linted and every profile rendered. All 236 API tests passed, the starter template check passed, and the console and demo builds passed. Afterwards, `ruff format` must be run on 28 files and a few long lines wrapped, because `posterra` is longer than `loom`.

**The real run, December 22, on 0.7.2 (`ecd3beb`):** the same 256 files and 173 paths. Afterwards `--check` lists only two files, on purpose: the upgrade guide's section for installs under the old names, and the changelog's upgrade notes, which must name `loom` to tell people what moves. Ruff check and format, 237 API tests, the migration's 14 tests, the template check, Helm lint and all five profiles, and the console, demo and VS Code builds pass, and the rendered chart and console contain no `loom`.

**Hand-made follow-ups, as separate commits after the script.** These are names that already exist outside the repository:

- **Tokens already issued.** Ingest tokens start with `loom_ingest_` and generated keys with `sk-loom-…`. Ingest tokens are checked only by their SHA-256 hash (`routers/usage.py`), never by prefix, so old ones keep working, and the gateway keys are opaque to LiteLLM. New ones get the new prefix. The secret detector (`policy/detect.py`) must still match both prefixes.
- **Published addresses.** The chart moves from `oci://ghcr.io/capacityspclst/posterra/charts/loom` to `…/charts/posterra`, and the release asset from `loom-X.tgz` to `posterra-X.tgz`. Releases before 0.8 stay where they are.
- **Install docs and `~/.loom`.** Not needed: the installer never wrote a credentials file (the Spark's `~/.loom/access.txt` was made by hand).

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

`scripts/migrate-to-posterra/` is the one place, besides history, that knows the old names. It runs as one command with a maintenance window of minutes:

1. **Back up.** `pg_dumpall`, the Secrets, Helm values and the realm export go to a folder only the admin can read, the same way the Spark upgrades are backed up today.
2. **Rename in Keycloak while the old install still runs.** Rename the realm, clients, roles and groups. Allow username edits for a moment, rename `loom-admin` to `posterra-admin`, and turn username edits off again. *Proven on Keycloak 26.8.2:* the user then signed in with their old password through the renamed client with its old secret, and their token carried `iss …/realms/posterra`, the renamed role and the renamed group. User IDs don't change, so nothing that refers to a user breaks.
3. **Rename in PostgreSQL.** Rename the database and role, the column, and the data in section 2's exact list. LiteLLM metadata keys and Studio flows are renamed the same way.
4. **Stop the old release and move the volumes.** Remove the old Ingresses (saved in the backup), because the new release serves the same hostnames and the ingress controller would otherwise keep routing them to stopped services. Set each volume to Retain, delete the old claim, release the volume, and create a claim under the new name in `posterra` that points at it. *Proven on k3d with local-path:* a file written under `mvtest-old/data-loom-postgres-0` was read back from `mvtest-new/data-posterra-postgres-0`. Nothing is copied, so the 30 GiB of models stay put.
5. **Install `posterra`** with the old values renamed, the copied Secret values and the moved volumes. Only `loom-secrets` (the generated credentials) and Secrets the chart doesn't make are copied. The chart writes its own realm import, and a copied one would keep `loom-realm.json` next to `posterra-realm.json`, so Keycloak would import a second, empty `loom` realm. Keycloak doesn't import `posterra` again, because that realm now exists.
6. **Check.** Sign in, list users, make a gateway call with an existing key, run an existing agent and open the Studio flows. Only after every check passes does `finish` delete namespace `loom` and the old Helm release. Until then, `undo` puts the old install back: it removes the new release, returns the volumes under their old names, restores every database from the backup and rolls the old release back to the revision it had (not the one before it, which on the Spark would be an older chart).

Everyone signs in once more, because the sign-in cookie name and realm address change. Passwords, keys and history stay.

**Limits:**
- On local-path storage, the folder on the node keeps its old name (`…_loom_data-loom-postgres-0`). Admins don't see it, and it is not an identifier anyone types.
- Moving to a different cluster, or to managed PostgreSQL on AKS, needs the backup-and-restore path instead. That belongs to the enterprise track (X1), not 0.8.

## 4. Tests before release

- **R3 upgrade test in CI.** Install 0.7.2 under the old names, add a user, a key, a flow, a prompt record and a model server, run the migration, then run the section 3 checks and the existing `helm test`. Built: see "Automated migration test" below.
- **The Spark is the first real move,** with a fresh backup, after the CI test passes and with the founder's approval.

### End-to-end test on the preview cluster, 2026-12-18

The `posterra-preview` k3d cluster was converted with the founder's approval. It started on 0.7.2 under the old names, built from `2ec35cf`. It held 34 Studio flows (8 using Posterra's components, 150 connections), Studio variables, 2 gateway keys, a model, 5 connections, 9 prompt records, an audit trail and a key request. Two test users were added: alice (builders) and bob (platform admins). The new release used a Platform API image built from the renamed code: the rename script, the detector follow-up and `ruff format`, with all 237 API tests passing.

The first run found six problems, all fixed in the script:
1. The old Ingresses kept the hostnames, so sign-in returned 503.
2. A copied realm import recreated an empty `loom` realm.
3. The stop step waited on the finished smoke-test pod.
4. A row with two renamed columns kept one of the old names, because rows are found by `ctid` and the first update moved the row.
5. The demo accounts kept `@loom.local` addresses, which Langfuse uses to link sign-ins.
6. `helm rollback` without a revision would have gone back one revision too far.

`undo` was added and used twice. Each time the old install came back with every database restored, the same users, flows, keys and models, and a passing `helm test`.

The third run, with every fix in place, needed no manual step. It took under two minutes from backup to a passing `helm test`.
- **People:** the same user IDs, with groups renamed. Alice, bob and `posterra-admin` signed in through the console with their old passwords; `posterra-admin` was `loom-admin`. Bob listed users and alice was refused.
- **Studio:** all 8 flows now use the renamed components and keep all 150 connections. The variables are `POSTERRA_GATEWAY_*`. "Email triage" ran end to end through the renamed component and gateway.
- **Gateway and data:** gateway keys and models carry `posterra_` metadata, and the model points at `posterra-ollama`. Key-request groups and `decided_by` are renamed.
- **History:** the original prompt records and the whole audit trail have the same checksums as before the move.

After `finish`, nothing in the cluster is named `loom` except the old Prometheus volume. It is labelled `old-prometheus-metrics`, with a delete-after date of 2027-01-17.

Limits of this test:
- Two other flows stopped on preview settings, not on the move: they ask for the `agent-default` model alias, which the preview cluster doesn't have, or for an uploaded file.
- The preview has no Langfuse, ClickHouse or S3, so those volumes and the Langfuse e-mail step were not exercised here. The R3 CI test should switch them on.
- The production image lacks `libatomic`, which only the in-process policy evaluator needs. In a cluster, policies run on the OPA sidecar. This is not related to the rename.

### Automated migration test (R3)

`.github/workflows/migration-test.yml` runs on demand, and on pull requests that change the migration or the workflow. Run it by hand before a release. It has one input, `from`: the release to move from, 0.7.1 by default. The harness is in `scripts/migrate-to-posterra/ci`:
1. **Old install.** `old-install.sh` installs k3s at the old installer's version and runs that release's own `deploy/install.sh`, as a VM install. It uses an organisation domain (`acme.localtest.me`), which the move must keep. Langfuse, ClickHouse and S3 are on. `old-models.yaml` adds a small Ollama model (`qwen2.5:0.5b`), because the runner has no GPU.
2. **Seed.** `seed.py` does what people do through the console:
   - the admin adds two users, alice (builders) and bob (platform admins), who sign in and set their passwords;
   - the admin adds a model server, a model and the `team-chat` alias;
   - alice requests a coding-tool key, the admin approves it, and alice uses it at the gateway;
   - a builder saves four flows from that release's templates and runs two of them, email triage and agent team.
3. **Snapshot.** `snapshot.py` records the old side: Keycloak users, groups, clients and roles; row counts for every platform table; checksums of prompt records and the audit trail; Studio flows, connections and variables; gateway metadata; database names.
4. **Move.** The workflow builds the Platform API image from the branch, then runs `migrate.py plan` and `run`.
5. **Check.** `check.py` compares the two snapshots: the same rows, the expected renames, unchanged history. It then repeats what people do the day after: `posterra-admin`, alice and bob sign in, bob can list users and alice is refused, alice's old key works, and both flows run.
6. **Finish.** After `finish`, `check.py --finished` checks that nothing named `loom` is left except the labelled metrics volume, and no old DNS entry.

Passwords and keys stay off command lines; they reach pods on standard input. The harness's state file is readable only by its owner.

Building the harness found and fixed more cases in `migrate.py`:
- Installer-made Secrets (`loom-initial-admin`) keep old key names, so Keycloak would not start. Keys are now renamed in every copied Secret.
- cert-manager Issuers and Certificates (installer's AKS and EKS paths) are copied under the new names.
- The installer's CoreDNS entry gets a `posterra.override` twin before the install. `finish` removes the old entry and waits for CoreDNS to restart.
- Flows saved from the 0.7.1 templates use component ids and fields that the 0.7.2 trial didn't show. This was hidden because Studio re-syncs its starter projects. A unit test now checks the migration against the rename tool on those templates (`fixtures/studio-flows-0.7.1.json`).
- An organisation's own base domain is kept. Only the default `loom.localtest.me` becomes `posterra.localtest.me`.

The seed also works around a 0.7.1 bug: adding a platform admin from the console fails with a Keycloak 403, which 0.7.2 fixes. The seed then joins the group through Keycloak's admin API.

The 14 unit tests in `scripts/migrate-to-posterra` also run in the main CI workflow.

**First CI run, December 22 (PR #86).** Every data check passed after the move, and so did the sign-in checks before `finish`. After `finish`, the first sign-in got a 502: `finish` removes the old CoreDNS key and restarts CoreDNS, whose new pod is Ready before lookups work again, so the console's proxy couldn't resolve the Platform API for a moment. `finish` and `undo` now wait until the release's services and sign-in host resolve from inside it, three times in a row.

**Local result, 2026-12-18.** The workflow's steps ran on the `posterra-preview` k3d cluster: the published 0.7.1 chart and image, with the installer's settings, the default local domain and Langfuse on, moved to an image built from the renamed trial branch. The third clean run passed all 192 checks, before and after `finish`. The whole run took about 8 minutes; the move itself, from backup to a passing `helm test`, took 154 seconds.

Limits:
- The local runs used Helm with the installer's settings, not `install.sh` itself, which needs a VM with sudo. `old-install.sh` runs for the first time in CI.
- The workflow exists only on the trial branch until the real rename run on the 0.7.2 tag.
- The seed caps the agent at 3 steps and 200 tokens, because the test model runs on the CPU.

## 5. Decisions

Founder, 2026-12-17:

1. **Names.** Namespace and Helm release `posterra`, admin account `posterra-admin`, settings prefix `POSTERRA_`.
2. **Metrics start fresh.** Prometheus starts with an empty volume under the new metric names. The migration keeps the old Prometheus volume, unattached and labelled with its delete-after date, for 30 days, then the admin deletes it. Langfuse traces keep their old keys until they age out, as ADR-0025 says.
